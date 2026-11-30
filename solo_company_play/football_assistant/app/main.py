"""FastAPI 表现层：比赛录入/确认/统计/NL2SQL/备份/CSV 端点 + 静态托管 Web 前端。

会话（录入确认 pending）在 record_service 内；进程重启丢失可接受（单用户）。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import backup, csv_export, db, nl2sql, record_service, router, stats
from .paths import export_dir

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(name)s %(levelname)s %(message)s")


@lru_cache(maxsize=1)
def _conn():
    conn = db.connect()
    db.init_db(conn)
    return conn


@asynccontextmanager
async def lifespan(app: FastAPI):
    _conn()  # 启动即建库
    yield


app = FastAPI(title="Football Assistant", version="0.1.0", lifespan=lifespan)


# ---------- 请求模型 ----------

class TextReq(BaseModel):
    text: str


class ConfirmReq(BaseModel):
    pending_id: str
    yes: bool


class NLQueryReq(BaseModel):
    question: str


# ---------- 对话式接口（Web 模拟对话 & 未来微信共用 router） ----------

@app.post("/api/chat")
def chat(req: TextReq):
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(422, "消息不能为空")
    try:
        return router.reply_for(_conn(), text)
    except Exception as e:
        raise HTTPException(502, f"处理失败：{e}")


@app.post("/api/chat/confirm")
def chat_confirm(req: ConfirmReq):
    return router.confirm(_conn(), req.pending_id, req.yes)


# ---------- 结构化接口（Web 表单） ----------

class MatchReq(BaseModel):
    match_date: str
    opponent: str
    score_for: int
    score_against: int
    appearances: list[dict] = []


@app.post("/api/matches")
def create_match(req: MatchReq):
    """表单直录（不走 LLM）：字段校验后落库。"""
    if not req.opponent.strip():
        raise HTTPException(422, "对手不能为空")
    if req.score_for < 0 or req.score_against < 0:
        raise HTTPException(422, "比分不能为负数")
    import re
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", req.match_date):
        raise HTTPException(422, "日期格式应为 YYYY-MM-DD")
    try:
        aps = [db.AppearanceIn(
            player=str(a.get("player") or "").strip(),
            goals=int(a.get("goals") or 0),
            assists=int(a.get("assists") or 0)) for a in req.appearances]
    except (TypeError, ValueError):
        raise HTTPException(422, "出场明细格式错误")
    for a in aps:
        if not a.player:
            raise HTTPException(422, "球员名不能为空")
    mid = db.record_match(_conn(), db.MatchIn(
        req.match_date, req.opponent.strip(), req.score_for, req.score_against, aps))
    return {"match_id": mid}


@app.get("/api/matches")
def list_matches(limit: int = 100):
    rows = _conn().execute(
        "SELECT id, match_date, opponent, score_for, score_against FROM matches "
        "ORDER BY match_date DESC, id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/matches/{match_id}")
def get_match(match_id: int):
    m = db.get_match(_conn(), match_id)
    if m is None:
        raise HTTPException(404, "比赛不存在")
    return m


@app.get("/api/stats/player")
def api_player_totals(player: str, start: str | None = None, end: str | None = None):
    return stats.player_totals(_conn(), player, start, end).__dict__


@app.get("/api/stats/top")
def api_top(kind: str = "goals", start: str | None = None, end: str | None = None):
    if kind == "goals":
        return stats.top_scorers(_conn(), start, end).__dict__
    if kind == "assists":
        return stats.top_assisters(_conn(), start, end).__dict__
    raise HTTPException(422, "kind 只能是 goals 或 assists")


@app.get("/api/stats/win_rate")
def api_win_rate(opponent: str | None = None, start: str | None = None,
                 end: str | None = None):
    if opponent:
        return stats.win_rate_vs(_conn(), opponent, start, end).__dict__
    return stats.win_rate(_conn(), start, end).__dict__


@app.get("/api/players")
def list_players():
    rows = _conn().execute("SELECT name FROM players ORDER BY name").fetchall()
    return [r["name"] for r in rows]


# ---------- NL2SQL ----------

@app.post("/api/nl2sql")
def api_nl2sql(req: NLQueryReq):
    q = (req.question or "").strip()
    if not q:
        raise HTTPException(422, "问题不能为空")
    try:
        return nl2sql.run_query(_conn(), q)
    except nl2sql.SQLRejected as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(502, f"生成查询失败：{e}")


# ---------- 运维 ----------

@app.post("/api/backup")
def api_backup():
    try:
        r = backup.run_backup(_conn())
    except Exception as e:
        raise HTTPException(502, f"备份失败：{e}")
    out = {"backup_file": str(r["backup_file"]), "pruned": r["pruned"],
           "cloud_copied": r["cloud_copied"]}
    if r["cloud_copied"] is False:
        out["warning"] = "网盘同步失败，详见服务日志"
    return out


@app.post("/api/export/csv")
def api_export_csv():
    try:
        out = csv_export.export_csv(_conn(), export_dir())
    except OSError as e:
        raise HTTPException(502, f"导出失败：{e}")
    return out


# ---------- 静态托管（Vue 构建产物；不存在时给出提示页） ----------

_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


@app.get("/{path:path}")
def spa(path: str):
    if _DIST.exists():
        target = _DIST / path
        if path and target.is_file():
            return FileResponse(target)
        return FileResponse(_DIST / "index.html")
    raise HTTPException(404, "前端未构建：请先 cd web && npm run build，或访问 /docs 使用 API")
