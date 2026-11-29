"""会话管理：进程内 dict + TTL 2h 惰性清理（照抄 oneline_books _RECON_SESSIONS 模式）。

单人工具可接受重启丢失——导出的 markdown 即持久化。
"""

from __future__ import annotations

import time
import uuid

TTL = 2 * 60 * 60  # 2 小时

_SESSIONS: dict[str, dict] = {}


def _gc() -> None:
    now = time.time()
    for sid in [k for k, v in _SESSIONS.items() if now - v["updated"] > TTL]:
        _SESSIONS.pop(sid, None)


def new_session(raw_text: str) -> dict:
    _gc()
    now = time.time()
    s = {
        "created": now,
        "updated": now,
        "raw_text": raw_text,
        "brief": raw_text,           # 合并澄清回答后的当前评估输入
        "round": 0,                  # 澄清轮数
        "assessment": None,          # 最近一次评估结果（cleaned）
        "clarify_log": [],           # [{question, answer}] 审计记录
        "amendments": [],            # [{text}] 客户补充/变更记录（进导出报告）
        "spec": None,
        "prd_md": None,
        "tech": None,
        "tasks": None,
    }
    sid = str(uuid.uuid4())
    _SESSIONS[sid] = s
    return sid, s


def get_session(sid: str) -> dict:
    _gc()
    s = _SESSIONS.get(sid)
    if s is None:
        raise KeyError(sid)
    return s


def update_session(sid: str, **fields) -> dict:
    s = _SESSIONS[sid]
    s.update(fields)
    s["updated"] = time.time()
    return s
