"""day_cycle 状态机全链路（ReplayChatCompletionClient 驱动，零真实调用）。"""

from __future__ import annotations

import pytest

from app import day_cycle
from app.budget import BudgetGuard
from app.day_cycle import DayCycleError
from app.llm import get_replay_client

DECISION_TEXT = (
    "综合以上分析，我方收敛结论。"
    'DECISION: [{"action": "set_price", '
    '"params": {"product": "req_agent", "price": 49}, '
    '"rationale": "低门槛验证付费意愿"}]'
)
PLAIN_TEXT = "我同意 PM 的判断，被动获客优先。"
Expense_TEXT = (
    'DECISION: [{"action": "book_expense", '
    '"params": {"amount": 68, "account": "seo_expense", "memo": "域名"}, '
    '"rationale": "SEO 前置投入"}]'
)


def rotation_selector(order):
    """固定顺序路由：按已产生的 agent 发言数轮转（绕开 selector LLM 调用）。"""
    from app.prompts import AGENT_NAMES

    def selector(messages):
        n = sum(1 for m in messages if getattr(m, "source", "") in AGENT_NAMES)
        return order[n % len(order)]

    return selector


def mk_clients(responses):
    """(各角色 client 字典, 共用 client) 全指向同一 replay——默认全员同模型。"""
    from app.prompts import AGENT_NAMES

    c = get_replay_client(responses)
    return {n: c for n in AGENT_NAMES}, c


async def test_full_day_to_reported(tmp_db, tmp_path, monkeypatch):
    from app import paths as app_paths

    monkeypatch.setattr(app_paths, "REPORTS_DIR", tmp_path / "reports")
    responses = [PLAIN_TEXT, PLAIN_TEXT, DECISION_TEXT]
    day = day_cycle.create_day(tmp_db, "讨论 req_agent 如何收到第一笔钱")

    events: list[dict] = []

    async def sink(event: dict) -> None:
        events.append(event)

    done = await day_cycle.run_discussion(
        tmp_db, day, *mk_clients(responses), BudgetGuard(), sink=sink,
        selector_func=rotation_selector(["pm", "ceo", "cto"]),
    )

    # 状态机到位
    drow = day_cycle.get_day(tmp_db, day)
    assert drow["status"] == "awaiting_confirm"
    assert "DECISION" in done["stop_reason"]

    # 消息入库 + sink 推送
    msgs = day_cycle.get_messages(tmp_db, day)
    assert len(msgs) == 3
    assert [m["speaker"] for m in msgs] == ["pm", "ceo", "cto"]
    assert sum(1 for e in events if e["event"] == "message") == 3
    assert any(e["event"] == "decision" for e in events)
    assert any(e["event"] == "done" for e in events)

    # 决策提取成功
    decisions = day_cycle.get_decisions(tmp_db, day)
    assert len(decisions) == 1
    assert decisions[0]["action"] == "set_price"
    assert decisions[0]["status"] == "pending"

    # 决策处理：reject 无关项 + confirm 主决策
    day_cycle.triage_decision(tmp_db, day, decisions[0]["id"], "confirm")
    d = day_cycle.get_decisions(tmp_db, day)[0]
    assert d["status"] == "confirmed"

    # 结算：执行 + 日报
    from app.ledger import Ledger

    ledger = Ledger(tmp_path / "ledger.db", initial_capital=2000.0)
    result = day_cycle.settle_day(tmp_db, ledger, day)
    assert result["status"] == "reported"
    assert any("定价记录" in r for r in result["executed"])

    drow = day_cycle.get_day(tmp_db, day)
    assert drow["status"] == "reported"
    assert drow["closed_at"] is not None
    assert "营业日 1 日报" in drow["report_md"]
    assert (tmp_path / "reports" / "day_001.md").exists()

    ledger.close()


async def test_settle_executes_money_decision(tmp_db, tmp_path, monkeypatch):
    from app import paths as app_paths

    monkeypatch.setattr(app_paths, "REPORTS_DIR", tmp_path / "reports")
    day = day_cycle.create_day(tmp_db, "域名要不要买")
    await day_cycle.run_discussion(
        tmp_db, day, *mk_clients([Expense_TEXT]), BudgetGuard(),
        selector_func=rotation_selector(["ceo"]),
    )
    dec = day_cycle.get_decisions(tmp_db, day)[0]
    day_cycle.triage_decision(tmp_db, day, dec["id"], "confirm", note="同意")

    from app.ledger import Ledger

    ledger = Ledger(tmp_path / "ledger.db", initial_capital=2000.0)
    day_cycle.settle_day(tmp_db, ledger, day)
    assert ledger.balance("cash") == 1932.0
    assert ledger.balance("seo_expense") == 68.0

    # 幂等：同一决策重复执行不会重复扣钱（ref_id 唯一）
    from app.decision import execute_decision
    import json

    msg = execute_decision(
        tmp_db, ledger, day, dec["id"], "book_expense", json.loads(dec["params"])
    )
    assert "幂等跳过" in msg
    assert ledger.balance("cash") == 1932.0
    ledger.close()


async def test_discuss_more_round_cap(tmp_db):
    day = day_cycle.create_day(tmp_db, "议题")
    round_script = [
        PLAIN_TEXT, DECISION_TEXT,
        "聚焦定价后我认为 49 合理。", DECISION_TEXT,
        "维持结论。", DECISION_TEXT,
    ]
    for round_no in range(3):
        await day_cycle.run_discussion(
            tmp_db, day, *mk_clients(round_script[round_no * 2: round_no * 2 + 2]),
            BudgetGuard(),
            selector_func=rotation_selector(["pm", "cto"]),
            user_feedback="请聚焦定价" if round_no else "",
        )
    assert day_cycle.get_day(tmp_db, day)["round"] == 3
    with pytest.raises(DayCycleError, match="3 轮"):
        await day_cycle.run_discussion(
            tmp_db, day, *mk_clients([PLAIN_TEXT]), BudgetGuard(),
            selector_func=rotation_selector(["pm", "cto"]),
        )


async def test_no_decision_placeholder(tmp_db):
    # 第三条带 DECISION 标记但内容不是 JSON → regex 失败 → LLM 通道也失败 → 占位
    day = day_cycle.create_day(tmp_db, "闲聊")
    await day_cycle.run_discussion(
        tmp_db, day,
        *mk_clients(["没聊出结果", "继续聊也没结果", "DECISION: 实在聊不出啥"]),
        BudgetGuard(),
        selector_func=rotation_selector(["pm", "cto"]),
    )
    decisions = day_cycle.get_decisions(tmp_db, day)
    assert len(decisions) == 1
    assert decisions[0]["action"] == "no_op"
    assert "no_decision" in decisions[0]["note"]


async def test_wrong_state_rejected(tmp_db, tmp_path, monkeypatch):
    from app import paths as app_paths

    monkeypatch.setattr(app_paths, "REPORTS_DIR", tmp_path / "reports")
    day = day_cycle.create_day(tmp_db, "x")
    await day_cycle.run_discussion(
        tmp_db, day, *mk_clients([DECISION_TEXT]), BudgetGuard(),
        selector_func=rotation_selector(["pm"]),
    )
    day_cycle.triage_decision(tmp_db, day, 1, "confirm")
    from app.ledger import Ledger

    ledger = Ledger(tmp_path / "ledger.db", initial_capital=2000.0)
    day_cycle.settle_day(tmp_db, ledger, day)
    with pytest.raises(DayCycleError, match="不能结算"):
        day_cycle.settle_day(tmp_db, ledger, day)
    ledger.close()


def test_mark_stalled_on_startup(tmp_db):
    day = day_cycle.create_day(tmp_db, "x")
    import sqlite3

    tmp_db.execute("UPDATE business_days SET status='discussing' WHERE day=?", (day,))
    tmp_db.commit()
    assert day_cycle.mark_stalled(tmp_db) == 1
    assert day_cycle.get_day(tmp_db, day)["status"] == "stalled"


def test_parse_mentions():
    assert day_cycle.parse_mentions("@ceo 你怎么看？@cto 也说下") == ["ceo", "cto"]
    assert day_cycle.parse_mentions("@增长 表态") == []          # 不存在的角色忽略
    assert day_cycle.parse_mentions("没有点名") == []
    assert day_cycle.parse_mentions("@ceo@ceo 重复") == ["ceo"]


async def test_first_speaker_mention(tmp_db):
    """@ 点名：被点名的 Agent 必须第一个发言。"""
    day = day_cycle.create_day(tmp_db, "议题")
    mentions = day_cycle.parse_mentions("@cto 请你先给可行性判断")
    await day_cycle.run_discussion(
        tmp_db, day, *mk_clients([PLAIN_TEXT, DECISION_TEXT]), BudgetGuard(),
        selector_func=rotation_selector(["pm", "cto"]),
        user_feedback="@cto 请你先给可行性判断",
        first_speaker=mentions[0],
    )
    msgs = day_cycle.get_messages(tmp_db, day)
    assert msgs[0]["speaker"] == "cto"
