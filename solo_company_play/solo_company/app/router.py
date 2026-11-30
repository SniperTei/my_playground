"""REST + SSE 路由。

SSE fan-out：每个订阅者一个 asyncio.Queue，讨论期间 sink 把事件推给所有队列。
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import day_cycle
from .budget import BudgetGuard
from .db import get_meta
from .llm import get_model_client

router = APIRouter(prefix="/api")


class MessageSink(Protocol):
    async def __call__(self, event: dict) -> None: ...


class FanoutSink:
    """把事件广播给所有 SSE 订阅者的 sink。"""

    def __init__(self) -> None:
        self._queues: list[asyncio.Queue] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._queues.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._queues:
            self._queues.remove(q)

    async def __call__(self, event: dict) -> None:
        for q in list(self._queues):
            await q.put(event)


# ---------------------------------------------------------------- models


def _parse_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


# ---------------------------------------------------------------- days


@router.post("/days")
async def create_day(request: Request) -> dict:
    body = await request.json()
    agenda = (body.get("agenda") or "").strip()
    if not agenda:
        raise HTTPException(400, "agenda 不能为空")
    day = day_cycle.create_day(request.app.state.conn, agenda)
    return {"day": day, "status": "agenda_ready"}


@router.get("/days")
async def list_days(request: Request) -> dict:
    rows = request.app.state.conn.execute(
        "SELECT day, status, agenda, round, day_tokens_prompt, day_tokens_completion,"
        " closed_at FROM business_days ORDER BY day"
    ).fetchall()
    return {"days": [dict(r) for r in rows]}


@router.get("/days/{day}")
async def get_day(day: int, request: Request) -> dict:
    drow = day_cycle.get_day(request.app.state.conn, day)
    if drow is None:
        raise HTTPException(404, f"day {day} 不存在")
    error = day_cycle.get_day_error(request.app.state.conn, day)
    if error:
        drow["error"] = error
    return drow


@router.get("/agents")
async def list_agents() -> dict:
    from .prompts import AGENT_NAMES

    return {"agents": list(AGENT_NAMES)}


BACKGROUND_KEYS = ("company_goal", "founder_profile", "products_material")


@router.get("/background")
async def get_background(request: Request, day: int | None = None) -> dict:
    from . import context

    conn = request.app.state.conn
    src = context.day_background(conn, day) if day else {
        "company_goal": context.company_goal(conn),
        "founder_profile": context.founder_profile(conn),
        "products_material": context.products_material(conn),
    }
    return src


@router.put("/background")
async def put_background(request: Request) -> dict:
    from .db import set_meta

    body = await request.json()
    conn = request.app.state.conn
    for key in BACKGROUND_KEYS:
        if key in body:
            text = str(body[key] or "").strip()
            if not text:
                set_meta(conn, key, "")  # 清空 = 回落到文件默认
            else:
                set_meta(conn, key, text)
    return await get_background(request)


@router.get("/days/{day}/messages")
async def list_messages(day: int, request: Request) -> list[dict]:
    if day_cycle.get_day(request.app.state.conn, day) is None:
        raise HTTPException(404, f"day {day} 不存在")
    return day_cycle.get_messages(request.app.state.conn, day)


@router.get("/days/{day}/decisions")
async def list_decisions(day: int, request: Request) -> list[dict]:
    if day_cycle.get_day(request.app.state.conn, day) is None:
        raise HTTPException(404, f"day {day} 不存在")
    out = []
    for d in day_cycle.get_decisions(request.app.state.conn, day):
        d["params"] = _parse_json(d["params"])
        out.append(d)
    return out


@router.post("/days/{day}/start")
async def start_day(day: int, request: Request) -> dict:
    conn = request.app.state.conn
    drow = day_cycle.get_day(conn, day)
    if drow is None:
        raise HTTPException(404, f"day {day} 不存在")
    if drow["status"] not in ("agenda_ready", "awaiting_confirm", "stalled"):
        raise HTTPException(409, f"day {day} 状态为 {drow['status']}，不能开始讨论")
    task = request.app.state.tasks.get(day)
    if task and not task.done():
        raise HTTPException(409, f"day {day} 讨论进行中")
    if drow["status"] == "awaiting_confirm" and drow["round"] >= 3:
        raise HTTPException(409, "已达 3 轮讨论上限，请处理决策并收日")

    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    feedback = (body.get("feedback") or "").strip()
    resume = (body.get("resume") or "").strip()
    mentions = day_cycle.parse_mentions(feedback)
    first_speaker = mentions[0] if mentions else None

    # 全局 token 接续（跨日熔断口径）
    guard = BudgetGuard()
    guard.global_prompt = int(get_meta(conn, "total_tokens_prompt", "0"))
    guard.global_completion = int(get_meta(conn, "total_tokens_completion", "0"))

    client = get_model_client()
    sink = request.app.state.sink
    conn_ref = conn

    async def run() -> None:
        try:
            await day_cycle.run_discussion(
                conn_ref, day, client, guard, sink=sink,
                selector_func=getattr(request.app.state, "selector_func", None),
                user_feedback=feedback,
                resume_transcript=resume,
                first_speaker=first_speaker,
            )
        except Exception as e:
            await sink({"event": "error", "day": day, "message": str(e)})
        finally:
            await client.close()

    task = asyncio.create_task(run())
    request.app.state.tasks[day] = task
    return JSONResponse(status_code=202, content={
        "day": day, "started": True, "status": "discussing",
    })


@router.get("/days/{day}/stream")
async def stream_day(day: int, request: Request):
    conn = request.app.state.conn
    if day_cycle.get_day(conn, day) is None:
        raise HTTPException(404, f"day {day} 不存在")

    async def gen():
        queue = request.app.state.sink.subscribe()
        try:
            # 1) 先回放 DB 中已有消息/决策
            for m in day_cycle.get_messages(conn, day):
                yield _sse("message", {**m, "event": "message", "day": day})
            for d in day_cycle.get_decisions(conn, day):
                yield _sse("decision", {**d, "event": "decision", "day": day})
            drow = day_cycle.get_day(conn, day)
            if drow["status"] in ("awaiting_confirm", "closable", "reported"):
                yield _sse("done", {
                    "event": "done", "day": day, "status": drow["status"],
                    "round": drow["round"],
                })
                return
            if drow["status"] == "stalled":
                t = request.app.state.tasks.get(day)
                if t is None or t.done():
                    yield _sse("error", {
                        "event": "error", "day": day,
                        "message": day_cycle.get_day_error(conn, day) or "讨论中断，可恢复或放弃",
                    })
                    return

            # 2) 推增量，讨论结束后随 done 退出
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield _sse(event.get("event", "message"), event)
                if event.get("event") in ("done", "error"):
                    return
        finally:
            request.app.state.sink.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })


def _sse(event: str, data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


# ---------------------------------------------------------------- decisions


@router.post("/days/{day}/decisions/{decision_id}")
async def triage(day: int, decision_id: int, request: Request) -> dict:
    body = await request.json()
    action = body.get("action")
    params = body.get("params")  # None 表示不修改
    if params is not None and not isinstance(params, dict):
        raise HTTPException(400, "params 必须是对象")
    try:
        result = day_cycle.triage_decision(
            request.app.state.conn, day, decision_id, action, params,
            note=str(body.get("note") or ""),
        )
    except day_cycle.DayCycleError as e:
        raise HTTPException(409, str(e))
    result["params"] = _parse_json(result["params"])
    return result


@router.post("/days/{day}/discuss-more")
async def discuss_more(day: int, request: Request):
    """带用户反馈重开一轮（body: {"feedback": ...}，复用 start 逻辑）。"""
    body = await request.json()
    if not (body.get("feedback") or "").strip():
        raise HTTPException(400, "feedback 不能为空")
    return await start_day(day, request)


# ---------------------------------------------------------------- close / company / ledger


@router.post("/days/{day}/close")
async def close_day(day: int, request: Request) -> dict:
    task = request.app.state.tasks.get(day)
    if task and not task.done():
        raise HTTPException(409, "讨论进行中，等待结束或出错后再结算")
    try:
        result = day_cycle.settle_day(request.app.state.conn, request.app.state.ledger, day)
    except day_cycle.DayCycleError as e:
        raise HTTPException(409, str(e))
    return result


@router.get("/company")
async def company(request: Request) -> dict:
    conn = request.app.state.conn
    ledger = request.app.state.ledger
    drow = conn.execute(
        "SELECT day, status FROM business_days ORDER BY day DESC LIMIT 1"
    ).fetchone()
    return {
        "latest_day": dict(drow) if drow else None,
        "cash": ledger.balance("cash"),
        "pnl": ledger.pnl(),
        "initial_capital": float(get_meta(conn, "initial_capital", "2000")),
        "total_tokens": {
            "prompt": int(get_meta(conn, "total_tokens_prompt", "0")),
            "completion": int(get_meta(conn, "total_tokens_completion", "0")),
        },
        "background_filled": bool(
            get_meta(conn, "founder_profile", "") or get_meta(conn, "products_material", "")
        ),
    }


@router.get("/ledger")
async def ledger_view(request: Request) -> dict:
    conn = request.app.state.conn
    ledger = request.app.state.ledger
    txns = []
    for t in ledger.transactions(limit=100):
        txns.append(dict(t))
    return {
        "balances": ledger.balances(),
        "trial_balance": ledger.trial_balance(),
        "pnl": ledger.pnl(),
        "transactions": txns,
    }
