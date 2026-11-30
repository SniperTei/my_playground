"""比赛录入服务（F1/T2）：LLM 解析 + Python 确定性校验 + 追问/确认状态机。

流程：
  text → [LLM 解析] → [Python 校验]
    ├ 必填缺失            → status=missing，列出缺失项，不写库
    ├ 有歧义（Python/LLM）→ status=confirm，展示解析结果请队长确认（pending 挂起）
    └ 完整无歧义          → status=ok，直接落库，返回摘要

确定性歧义校验（不信任 LLM）：
- 日期格式必须是 YYYY-MM-DD
- 各人进球之和 > 总比分 → 歧义（进球数比总比分还多，必有问题）
- 各人进球之和 < 总比分 → 歧义（可能有未列出的进球者，让队长确认）

pending 会话：进程内存 + TTL 2h（单用户工具，重启丢失可接受）。
llm 参数可注入 mock。
"""

from __future__ import annotations

import re
import time
import uuid
from datetime import date

from . import db, prompts

MAX_AGE = 2 * 60 * 60

_PENDINGS: dict[str, dict] = {}   # pid → {created, parsed}
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------- 解析 ----------

def parse_message(conn, text: str, llm=None) -> dict:
    """解析队长消息。返回统一结构：
    {status: ok|missing|confirm, summary?, match_id?, missing?, questions?, pending_id?, parsed?}
    """
    llm = llm or __import__("app.llm", fromlist=["chat_json"])
    out = llm.chat_json(prompts.PARSE_MATCH_SYSTEM, prompts.parse_match_user(text))

    parsed = _normalize(out)
    problems = _validate(parsed)

    missing = [f for f in ("match_date", "opponent", "score") if f in problems]
    if missing:
        labels = {"match_date": "比赛日期", "opponent": "对手", "score": "比分"}
        return {"status": "missing",
                "questions": [f"请补充{labels[m]}。" for m in missing],
                "parsed": _public(parsed)}

    ambiguities = list(dict.fromkeys(
        problems + [str(a) for a in parsed.get("ambiguities") if str(a).strip()]))
    if ambiguities:
        pid = _save_pending(parsed)
        return {"status": "confirm", "pending_id": pid,
                "questions": ambiguities,
                "parsed": _public(parsed)}

    match_id = db.record_match(conn, _to_match_in(parsed))
    return {"status": "ok", "match_id": match_id,
            "summary": _summary(parsed), "parsed": _public(parsed)}


def confirm_pending(conn, pending_id: str, yes: bool) -> dict:
    """队长对歧义记录的确认：yes 落库，no 丢弃。"""
    p = _PENDINGS.pop(pending_id, None)
    if p is None:
        return {"status": "expired", "summary": None}
    _gc()
    if not yes:
        return {"status": "discarded", "summary": "已取消，未写入。"}
    parsed = p["parsed"]
    match_id = db.record_match(conn, _to_match_in(parsed))
    return {"status": "ok", "match_id": match_id, "summary": _summary(parsed)}


# ---------- Python 侧校验 ----------

def _normalize(out: dict) -> dict:
    """清洗 LLM 输出：类型规整、日期格式、去空格。"""
    aps = []
    for a in out.get("appearances") or []:
        if isinstance(a, dict) and str(a.get("player") or "").strip():
            aps.append({"player": str(a["player"]).strip(),
                        "goals": _int0(a.get("goals")), "assists": _int0(a.get("assists"))})
    return {
        "match_date": str(out.get("match_date") or "").strip() or None,
        "date_inferred": bool(out.get("date_inferred")),
        "opponent": str(out.get("opponent") or "").strip() or None,
        "score_for": _int_or_none(out.get("score_for")),
        "score_against": _int_or_none(out.get("score_against")),
        "appearances": aps,
        "ambiguities": [str(a) for a in (out.get("ambiguities") or []) if str(a).strip()],
    }


def _int0(v) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return 0


def _int_or_none(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _validate(p: dict) -> list[str]:
    """返回问题列表：缺失项（match_date/opponent/score）+ 确定性歧义。"""
    problems: list[str] = []
    if not p["match_date"] or not _DATE_RE.match(p["match_date"]):
        problems.append("match_date")
    elif p["date_inferred"]:
        problems.append(f"消息里没写年份，按 {date.today().year} 年理解：{p['match_date']}，对吗？")
    if not p["opponent"]:
        problems.append("opponent")
    if p["score_for"] is None or p["score_against"] is None:
        problems.append("score")
    else:
        scored = sum(a["goals"] for a in p["appearances"])
        if scored > p["score_for"]:
            problems.append(f"出场球员进球共 {scored} 个，比总比分 {p['score_for']} 还多，请核对进球归属。")
        elif scored < p["score_for"]:
            problems.append(f"总比分 {p['score_for']}，但出场球员只对上 {scored} 个进球"
                            f"（其余进球不是列出的球员进的？），确认按此写入吗？")
    return problems


# ---------- pending 会话 ----------

def _save_pending(parsed: dict) -> str:
    _gc()
    pid = str(uuid.uuid4())
    _PENDINGS[pid] = {"created": time.time(), "parsed": parsed}
    return pid


def _gc() -> None:
    now = time.time()
    for k in [k for k, v in _PENDINGS.items() if now - v["created"] > MAX_AGE]:
        _PENDINGS.pop(k, None)


# ---------- 展示与转换 ----------

def _public(p: dict) -> dict:
    return {k: v for k, v in p.items() if k != "ambiguities"}


def _to_match_in(p: dict) -> db.MatchIn:
    return db.MatchIn(
        match_date=p["match_date"], opponent=p["opponent"],
        score_for=p["score_for"], score_against=p["score_against"],
        appearances=[db.AppearanceIn(**a) for a in p["appearances"]])


def _summary(p: dict) -> str:
    top = "、".join(f"{a['player']} {a['goals']}球{a['assists']}助"
                   for a in p["appearances"]) or "无出场记录"
    return (f"已记录：{p['match_date']} 对 {p['opponent']}，"
            f"{p['score_for']}:{p['score_against']}。{top}")
