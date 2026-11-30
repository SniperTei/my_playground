"""意图路由（F2/T7）：队长一条自然语言消息 → 判断意图 → 调对应服务 → 回复文本。

Web 模拟对话通道与未来的微信通道共用本路由（通道只管收发，业务都在这）。
llm 参数可注入 mock。
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import csv_export, prompts, record_service, stats
from .nl2sql import SQLRejected, run_query


def reply_for(conn: sqlite3.Connection, text: str, llm=None) -> dict:
    """返回 {text: 自然语言回复, table_md: markdown 表格或 None, action: 意图}。"""
    llm = llm or __import__("app.llm", fromlist=["chat_json"])
    intent = _intent(llm, text)

    t = intent.get("type")
    start, end = intent.get("start"), intent.get("end")
    player, opponent = intent.get("player"), intent.get("opponent")

    if t == "record":
        res = record_service.parse_message(conn, text, llm)
        return _record_reply(conn, res, llm)

    if t == "player_totals" and player:
        r = stats.player_totals(conn, player, start, end)
    elif t == "top_scorer":
        r = stats.top_scorers(conn, start, end)
    elif t == "top_assister":
        r = stats.top_assisters(conn, start, end)
    elif t == "win_rate":
        r = stats.win_rate(conn, start, end)
    elif t == "win_rate_vs" and opponent:
        r = stats.win_rate_vs(conn, opponent, start, end)
    elif t == "export_csv":
        from .paths import export_dir
        out = csv_export.export_csv(conn, export_dir())
        return {"action": "export_csv",
                "text": f"已导出 {out['rows']} 行到：{out['path']}", "table_md": None}
    else:
        # 意图不明确 → 尝试 NL2SQL（Web 端的诉求），再不行给友好提示
        try:
            res = run_query(conn, text, llm)
            table = _to_table_md(res["columns"], res["rows"])
            return {"action": "sql", "table_md": table,
                    "text": f"{res['explain'] or '查询结果：'}\nSQL: {res['sql']}"}
        except SQLRejected as e:
            return {"action": "unknown",
                    "text": f"没听懂这条消息（{e}）。\n可以试试：「11月对闪电队几比几」"
                            f"「张三这个月进了几个球」「球队胜率」「导出CSV」。",
                    "table_md": None}

    return {"action": t, "text": r.sentence, "table_md": r.to_table_md()}


# ---------- 录入回复（含确认状态机） ----------

def _record_reply(conn, res: dict, llm) -> dict:
    st = res["status"]
    if st == "ok":
        return {"action": "record", "text": res["summary"], "table_md": None}
    if st == "missing":
        return {"action": "record", "text": "信息不全，还差：\n" +
                "\n".join(f"- {q}" for q in res["questions"]), "table_md": None}
    if st == "confirm":
        parsed = res["parsed"]
        preview = (f"{parsed['match_date']} 对 {parsed['opponent']}，"
                   f"{parsed['score_for']}:{parsed['score_against']}，"
                   f"出场：{'、'.join(a['player'] for a in parsed['appearances']) or '无'}")
        return {"action": "record_confirm", "pending_id": res["pending_id"],
                "text": "请确认以下记录：\n" + preview + "\n待确认问题：\n" +
                        "\n".join(f"- {q}" for q in res["questions"]),
                "table_md": None}
    return {"action": "record", "text": "会话已过期，请重发消息。", "table_md": None}


def confirm(conn: sqlite3.Connection, pending_id: str, yes: bool) -> dict:
    """确认/取消挂起的录入。"""
    res = record_service.confirm_pending(conn, pending_id, yes)
    if res["status"] == "ok":
        return {"action": "record", "text": res["summary"], "table_md": None}
    return {"action": "record", "text": res.get("summary") or "记录已失效。", "table_md": None}


# ---------- 辅助 ----------

def _intent(llm, text: str) -> dict:
    out = llm.chat_json(prompts.INTENT_SYSTEM, prompts.intent_user(text, date.today().isoformat()))
    return out if isinstance(out, dict) else {"type": "unknown"}


def _to_table_md(columns: list[str], rows: list[list]) -> str:
    if not columns:
        return ""
    head = "| " + " | ".join(str(c) for c in columns) + " |"
    sep = "|" + "---|" * len(columns)
    body = "\n".join("| " + " | ".join("" if c is None else str(c) for c in r) + " |"
                     for r in rows)
    return f"{head}\n{sep}\n{body}"
