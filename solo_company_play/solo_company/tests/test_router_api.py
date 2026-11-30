"""router 全链路测试：httpx ASGI + Replay 客户端 + SSE 回放。"""

from __future__ import annotations

import json

import httpx
import pytest

from app import db as app_db
from app.decision import validate_decision
from app.llm import get_replay_client
from app.main import create_app
from app.prompts import AGENT_NAMES

DECISION_TEXT = (
    'DECISION: [{"action": "set_price", "params": {"product": "req_agent", "price_cny": 19.9}, '
    '"rationale": "验证付费意愿"}]'
)
PLAIN = "我同意，被动获客优先。"


def rotation_selector(order):
    def selector(messages):
        n = sum(1 for m in messages if getattr(m, "source", "") in AGENT_NAMES)
        return order[n % len(order)]

    return selector


@pytest.fixture()
async def app_client(tmp_path, monkeypatch):
    from app import paths as app_paths

    monkeypatch.setattr(app_paths, "REPORTS_DIR", tmp_path / "reports")
    app = create_app(tmp_path / "api.db")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        yield app, httpx.AsyncClient(transport=transport, base_url="http://test")


async def _read_sse_until_done(client: httpx.AsyncClient, day: int) -> list[dict]:
    events: list[dict] = []
    async with client.stream("GET", f"/api/days/{day}/stream") as resp:
        async for line in resp.aiter_lines():
            if not line.startswith("data: "):
                continue
            events.append(json.loads(line[6:]))
            if events[-1].get("event") in ("done", "error"):
                break
    return events


async def test_full_flow_over_http(app_client):
    app, client = app_client

    # 建日
    resp = await client.post("/api/days", json={"agenda": "req_agent 定价讨论"})
    assert resp.status_code == 200
    day = resp.json()["day"]

    # 注入 replay 客户端 + 固定路由
    monkey_patch_target = "app.router.get_model_client"

    def fake_client_factory():
        return get_replay_client([PLAIN, PLAIN, DECISION_TEXT])

    import app.router as router_mod

    original = router_mod.get_model_client
    router_mod.get_model_client = fake_client_factory
    app.state.selector_func = rotation_selector(["pm", "growth", "cfo", "cto"])
    try:
        resp = await client.post(f"/api/days/{day}/start", json={})
        assert resp.status_code == 202

        events = await _read_sse_until_done(client, day)
    finally:
        router_mod.get_model_client = original
        app.state.selector_func = None

    kinds = [e["event"] for e in events]
    assert kinds.count("message") == 3
    assert "decision" in kinds
    assert kinds[-1] == "done"

    # 决策确认 → 结算
    decisions = (
        await client.get(f"/api/days/{day}")
    ).json()
    dec_id = None
    stream_events = [e for e in events if e["event"] == "decision"]
    dec_id = stream_events[0]["id"]
    assert stream_events[0]["action"] == "set_price"

    resp = await client.post(
        f"/api/days/{day}/decisions/{dec_id}",
        json={"action": "confirm", "note": "同意"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "confirmed"

    resp = await client.post(f"/api/days/{day}/close")
    assert resp.status_code == 200
    assert resp.json()["status"] == "reported"

    # 状态盘与账本
    company = (await client.get("/api/company")).json()
    assert company["cash"] == 2000.0
    assert company["latest_day"]["status"] == "reported"

    led = (await client.get("/api/ledger")).json()
    d, c = led["trial_balance"]
    assert d == c

    # 已 reported 的日不能再 start / close
    assert (await client.post(f"/api/days/{day}/start", json={})).status_code == 409
    assert (await client.post(f"/api/days/{day}/close")).status_code == 409


async def test_sse_replay_after_completion(app_client):
    """讨论结束后再连 SSE：只回放 DB 并以 done 收尾。"""
    app, client = app_client
    day = (await client.post("/api/days", json={"agenda": "x"})).json()["day"]

    import app.router as router_mod

    original = router_mod.get_model_client
    router_mod.get_model_client = lambda: get_replay_client([DECISION_TEXT])
    app.state.selector_func = rotation_selector(["pm"])
    try:
        await client.post(f"/api/days/{day}/start", json={})
        # 等后台任务完成
        import asyncio

        for _ in range(100):
            await asyncio.sleep(0.05)
            drow = (await client.get(f"/api/days/{day}")).json()
            if drow["status"] == "awaiting_confirm":
                break
    finally:
        router_mod.get_model_client = original
        app.state.selector_func = None

    events = await _read_sse_until_done(client, day)
    assert [e["event"] for e in events] == ["message", "decision", "done"]
    assert events[-1]["status"] == "awaiting_confirm"


async def test_decision_validation_and_errors(app_client):
    app, client = app_client
    day = (await client.post("/api/days", json={"agenda": "x"})).json()["day"]

    # 空 agenda 拒绝
    assert (await client.post("/api/days", json={"agenda": "  "})).status_code == 400
    # 不存在的 day
    assert (await client.get("/api/days/99")).status_code == 404
    assert (await client.post("/api/days/99/start", json={})).status_code == 404
    # 非法 triage 动作
    assert (
        await client.post(f"/api/days/{day}/decisions/1", json={"action": "maybe"})
    ).status_code == 409
    # discuss-more 缺 feedback
    assert (await client.post(f"/api/days/{day}/discuss-more", json={})).status_code == 400


async def test_book_expense_flow_changes_company_cash(app_client):
    app, client = app_client
    day = (await client.post("/api/days", json={"agenda": "买域名吗"})).json()["day"]

    text = (
        'DECISION: [{"action": "book_expense", '
        '"params": {"amount_cny": 68, "account": "seo_expense", "memo": "域名"}}]'
    )
    import app.router as router_mod

    original = router_mod.get_model_client
    router_mod.get_model_client = lambda: get_replay_client([text])
    app.state.selector_func = rotation_selector(["cfo"])
    try:
        await client.post(f"/api/days/{day}/start", json={})
        import asyncio

        for _ in range(100):
            await asyncio.sleep(0.05)
            drow = (await client.get(f"/api/days/{day}")).json()
            if drow["status"] == "awaiting_confirm":
                break
    finally:
        router_mod.get_model_client = original
        app.state.selector_func = None

    dec = validate_decision({"action": "book_expense", "params": {"amount": 68}})
    dec_id = (await client.get(f"/api/days/{day}")).json()
    events = await _read_sse_until_done(client, day)
    dec_id = [e for e in events if e["event"] == "decision"][0]["id"]

    await client.post(
        f"/api/days/{day}/decisions/{dec_id}", json={"action": "confirm"}
    )
    await client.post(f"/api/days/{day}/close")

    company = (await client.get("/api/company")).json()
    assert company["cash"] == 1932.0
