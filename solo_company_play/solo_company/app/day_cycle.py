"""状态机核心。

idle → agenda_ready → discussing（后台 task）→ extracting → awaiting_confirm
  → closable（决策处理完）→ reported（settle 入账 + 日报）
崩溃恢复：discussing 但无后台任务 → stalled → resume（transcript 回灌）或 abandon
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from autogen_agentchat.base import TaskResult
from autogen_agentchat.messages import BaseChatMessage

from . import context, decision as decision_mod, prompts
from .budget import BudgetExceeded, BudgetGuard
from .db import get_meta, set_meta
from .ledger import Ledger
from .team_builder import build_team

# sink 协议：接收事件 dict（router 用它做 SSE fan-out）
Sink = Callable[[dict], Awaitable[None]]


class DayCycleError(ValueError):
    pass


# ---------------------------------------------------------------- 建日 / 查询


def create_day(conn, agenda: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(day), 0) AS d FROM business_days").fetchone()
    day = row["d"] + 1
    conn.execute(
        "INSERT INTO business_days(day, status, agenda) VALUES(?, 'agenda_ready', ?)",
        (day, agenda),
    )
    conn.commit()
    context.snapshot_background(conn, day)  # 开日定格背景，当天内改背景不影响此日
    return day


def get_day(conn, day: int) -> dict | None:
    row = conn.execute("SELECT * FROM business_days WHERE day=?", (day,)).fetchone()
    return dict(row) if row else None


def get_messages(conn, day: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM messages WHERE day=? ORDER BY seq", (day,)
    ).fetchall()
    return [dict(r) for r in rows]


def get_decisions(conn, day: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM decisions WHERE day=? ORDER BY id", (day,)
    ).fetchall()
    return [dict(r) for r in rows]


def _set_status(conn, day: int, status: str) -> None:
    conn.execute("UPDATE business_days SET status=? WHERE day=?", (status, day))
    conn.commit()


# ---------------------------------------------------------------- 讨论


def first_speaker_selector(first_speaker: str | None, inner=None):
    """@ 点名：被点名的 Agent 强制打第一棒，之后回落到 inner / LLM selector。

    selector_func 返回 None 时 AutoGen 会回落到默认的 LLM 选人。
    """
    def selector(messages):
        if first_speaker:
            spoken = any(getattr(m, "source", "") in prompts.AGENT_NAMES for m in messages)
            if not spoken:
                return first_speaker
        return inner(messages) if inner else None

    return selector


def parse_mentions(text: str) -> list[str]:
    """从老板输入中提取 @ 点名的角色（按出现顺序，仅限合法角色名）。"""
    import re

    names = []
    for name in re.findall(r"@([A-Za-z_]+)", text or ""):
        if name in prompts.AGENT_NAMES and name not in names:
            names.append(name)
    return names


async def run_discussion(
    conn,
    day: int,
    agent_clients: dict,
    shared_client,
    guard: BudgetGuard,
    sink: Sink | None = None,
    selector_func=None,
    user_feedback: str = "",
    resume_transcript: str = "",
    first_speaker: str | None = None,
) -> dict[str, Any]:
    """跑一轮讨论：流式消费 run_stream，逐条写库 + 推 sink。

    前置：status 为 agenda_ready / awaiting_confirm（补充讨论）/ stalled（恢复）。
    结束后进入 extracting → 提取决策 → awaiting_confirm。
    """
    drow = get_day(conn, day)
    if drow is None:
        raise DayCycleError(f"day {day} 不存在")
    if drow["status"] not in ("agenda_ready", "awaiting_confirm", "stalled"):
        raise DayCycleError(f"day {day} 状态为 {drow['status']}，不能开始讨论")
    if drow["status"] == "awaiting_confirm" and drow["round"] >= 3:
        raise DayCycleError("已达 3 轮讨论上限，请直接处理决策并收日")

    round_no = drow["round"]
    if drow["status"] == "awaiting_confirm":  # 补充讨论 → 开新一轮
        round_no += 1
        conn.execute("UPDATE business_days SET round=? WHERE day=?", (round_no, day))
        conn.commit()
    task = context.build_day_task(conn, day, drow["agenda"], round_no, user_feedback)
    if resume_transcript:
        task += (
            "\n\n【注意】此前一轮讨论中断，以下是已有发言记录，请接着推进并尽快收敛：\n"
            + resume_transcript
        )

    _set_status(conn, day, "discussing")

    seq = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) AS s FROM messages WHERE day=? AND round=?",
        (day, round_no),
    ).fetchone()["s"]

    team = build_team(
        agent_clients, shared_client,
        selector_func=first_speaker_selector(first_speaker, selector_func),
    )
    stop_reason = ""
    try:
        async for event in team.run_stream(task=task):
            if isinstance(event, BaseChatMessage) and event.source != "user":
                usage = getattr(event, "models_usage", None)
                p = usage.prompt_tokens if usage else 0
                c = usage.completion_tokens if usage else 0
                guard.add(p, c)
                seq += 1
                conn.execute(
                    "INSERT INTO messages(day, round, seq, source, speaker, content,"
                    " tokens_prompt, tokens_completion) VALUES(?,?,?,?,?,?,?,?)",
                    (day, round_no, seq, "agent", event.source, str(event.content), p, c),
                )
                conn.commit()
                if sink:
                    await sink({
                        "event": "message", "day": day, "round": round_no, "seq": seq,
                        "speaker": event.source, "content": str(event.content),
                        "tokens_prompt": p, "tokens_completion": c,
                    })
            elif isinstance(event, TaskResult):
                stop_reason = event.stop_reason
    except BudgetExceeded as e:
        stop_reason = f"budget: {e}"
    except Exception as e:  # 讨论中途崩溃 → stalled，可恢复
        _record_error(conn, day, str(e))
        _set_status(conn, day, "stalled")
        raise

    _accumulate_tokens(conn, day, guard)
    _set_status(conn, day, "extracting")

    # 合并本轮 transcript 提取决策
    msgs = conn.execute(
        "SELECT content FROM messages WHERE day=? AND round=? ORDER BY seq", (day, round_no)
    ).fetchall()
    transcript = "\n\n".join(f"[{i + 1}] {m['content']}" for i, m in enumerate(msgs))
    valid, errors = await decision_mod.extract_decisions(shared_client, transcript)

    for v in valid:
        conn.execute(
            "INSERT INTO decisions(day, action, params, rationale) VALUES(?,?,?,?)",
            (day, v["action"], json.dumps(v["params"], ensure_ascii=False), v["rationale"]),
        )
    if not valid:
        # 兜底：no_decision 占位
        note = "; ".join(errors) or "no_decision"
        conn.execute(
            "INSERT INTO decisions(day, action, params, rationale, note) VALUES(?,?,?,?,?)",
            (day, "no_op", json.dumps({"reason": "no_decision"}), "本轮未提取到有效决策", note),
        )
    conn.commit()

    total = conn.execute("SELECT COUNT(*) AS n FROM decisions WHERE day=?", (day,)).fetchone()["n"]
    if sink:
        for d in get_decisions(conn, day):
            await sink({"event": "decision", "day": day, **d})
    _set_status(conn, day, "awaiting_confirm")
    done = {
        "event": "done", "day": day, "round": round_no,
        "stop_reason": stop_reason, "decisions": total,
        "guard": guard.usage,
    }
    if sink:
        await sink(done)
    return done


def _accumulate_tokens(conn, day: int, guard: BudgetGuard) -> None:
    conn.execute(
        "UPDATE business_days SET day_tokens_prompt=?, day_tokens_completion=? WHERE day=?",
        (guard.day_prompt, guard.day_completion, day),
    )
    set_meta(conn, "total_tokens_prompt", str(guard.global_prompt))
    set_meta(conn, "total_tokens_completion", str(guard.global_completion))


def _record_error(conn, day: int, err: str) -> None:
    set_meta(conn, f"day-{day}-error", err[:2000])


def get_day_error(conn, day: int) -> str:
    return get_meta(conn, f"day-{day}-error", "")


def mark_stalled(conn) -> int:
    """启动时调用：把 discussing 但无人在跑的日记为 stalled。返回处理条数。"""
    cur = conn.execute("UPDATE business_days SET status='stalled' WHERE status='discussing'")
    conn.commit()
    return cur.rowcount


def resume_day(conn, day: int) -> str:
    """回灌 transcript，构造恢复用的 user_feedback。"""
    msgs = get_messages(conn, day)
    return "\n\n".join(f"[{m['speaker']}] {m['content']}" for m in msgs)


# ---------------------------------------------------------------- 决策处理


def triage_decision(conn, day: int, decision_id: int, action: str,
                    params: dict | None = None, note: str = "") -> dict:
    """confirm / edit / reject 一条决策。"""
    row = conn.execute(
        "SELECT * FROM decisions WHERE id=? AND day=?", (decision_id, day)
    ).fetchone()
    if row is None:
        raise DayCycleError(f"decision {decision_id} 不存在")
    if row["status"] != "pending":
        raise DayCycleError(f"decision {decision_id} 已处理（{row['status']}）")
    if action not in ("confirm", "edit", "reject"):
        raise DayCycleError(f"非法 triage 动作: {action}")

    edited = 0
    if action == "reject":
        conn.execute(
            "UPDATE decisions SET status='rejected', note=? WHERE id=?", (note, decision_id)
        )
    else:
        edited = 1 if params is not None and json.loads(row["params"]) != params else 0
        final_params = json.dumps(params, ensure_ascii=False) if params is not None else row["params"]
        conn.execute(
            "UPDATE decisions SET status='confirmed', params=?, edited=?, note=? WHERE id=?",
            (final_params, edited, note, decision_id),
        )
    conn.commit()
    return dict(
        conn.execute("SELECT * FROM decisions WHERE id=?", (decision_id,)).fetchone()
    )


# ---------------------------------------------------------------- 结算 / 日报


def settle_day(conn, ledger: Ledger, day: int) -> dict:
    """执行全部 confirmed 决策 → 生成日报 → reported。"""
    drow = get_day(conn, day)
    if drow is None:
        raise DayCycleError(f"day {day} 不存在")
    if drow["status"] not in ("awaiting_confirm", "closable"):
        raise DayCycleError(f"day {day} 状态为 {drow['status']}，不能结算")

    executed: list[str] = []
    for dec in get_decisions(conn, day):
        if dec["status"] != "confirmed":
            continue
        params = json.loads(dec["params"])
        result = decision_mod.execute_decision(
            conn, ledger, day, dec["id"], dec["action"], params
        )
        conn.execute(
            "UPDATE decisions SET status='executed', note=? WHERE id=?",
            (result, dec["id"]),
        )
        executed.append(result)
    conn.commit()

    report = render_daily_report(conn, ledger, day)
    from .paths import REPORTS_DIR, ensure_dirs

    ensure_dirs()
    (REPORTS_DIR / f"day_{day:03d}.md").write_text(report, encoding="utf-8")
    conn.execute(
        "UPDATE business_days SET status='reported', report_md=?, closed_at=datetime('now') "
        "WHERE day=?",
        (report, day),
    )
    conn.commit()
    return {"day": day, "status": "reported", "executed": executed}


def render_daily_report(conn, ledger: Ledger, day: int) -> str:
    drow = get_day(conn, day)
    decisions = get_decisions(conn, day)
    counts = {"confirmed": 0, "rejected": 0}
    for d in decisions:
        if d["status"] in counts:
            counts[d["status"]] += 1

    lines = []
    for d in decisions:
        flag = {"confirmed": "✅", "rejected": "❌", "executed": "💰"}.get(d["status"], "⏳")
        lines.append(
            f"- {flag} `{d['action']}` {d['params']} — {d['rationale']}"
            + (f"（{d['note']}）" if d["note"] else "")
        )

    closing_analysis = "（本轮无 CEO 收官发言）"
    ceo_rows = conn.execute(
        "SELECT content FROM messages WHERE day=? AND speaker='ceo' ORDER BY seq DESC LIMIT 1",
        (day,),
    ).fetchall()
    if ceo_rows:
        closing_analysis = ceo_rows[0]["content"]

    pnl = ledger.pnl()
    from .prompts import REPORT_TEMPLATE

    return REPORT_TEMPLATE.format(
        day=day,
        agenda=drow["agenda"],
        status=drow["status"],
        decision_count=len(decisions),
        confirmed_count=counts["confirmed"],
        rejected_count=counts["rejected"],
        prompt_tokens=drow["day_tokens_prompt"],
        completion_tokens=drow["day_tokens_completion"],
        decision_lines="\n".join(lines) or "（无）",
        cash=ledger.balance("cash"),
        income=pnl["income"],
        expense=pnl["expense"],
        net=pnl["net"],
        closing_analysis=closing_analysis,
    )
