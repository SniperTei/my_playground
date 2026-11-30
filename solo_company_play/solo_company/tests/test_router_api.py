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
    monkeypatch.setattr(app_paths, "BACKGROUND_PATH", tmp_path / "background.json")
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
    app.state.selector_func = rotation_selector(["pm", "ceo", "cto"])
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


async def test_background_roundtrip_and_injection(app_client, tmp_path, monkeypatch):
    """背景可编辑、落盘持久化（重启接上），且编辑后的内容会注入到讨论 task。"""
    from app import paths as app_paths

    monkeypatch.setattr(app_paths, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(app_paths, "BACKGROUND_PATH", tmp_path / "background.json")
    app, client = app_client

    bg = (await client.get("/api/background")).json()
    assert {"company_goal", "founder_profile", "products_material"} <= set(bg)

    resp = await client.put("/api/background", json={
        "company_goal": "先赚到 1 元",
        "founder_profile": "测试画像：只交代这些",
    })
    assert resp.status_code == 200
    assert resp.json()["company_goal"] == "先赚到 1 元"

    # 落盘验证：独立文件持久化，重启（新建 app 实例）后接得上
    assert app_paths.BACKGROUND_PATH.exists()
    app2 = create_app(tmp_path / "api.db")
    async with app2.router.lifespan_context(app2):
        t2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(transport=t2, base_url="http://test") as client2:
            bg_restarted = (await client2.get("/api/background")).json()
    assert bg_restarted["company_goal"] == "先赚到 1 元"
    assert bg_restarted["founder_profile"] == "测试画像：只交代这些"

    # 注入验证：task 使用新背景
    from app import context

    task = context.build_day_task(app.state.conn, 1, "随便讨论点什么")
    assert "先赚到 1 元" in task
    assert "测试画像：只交代这些" in task

    # 清空 = 真的什么都不注入（无文件兜底）
    await client.put("/api/background", json={
        "founder_profile": "", "products_material": "", "company_goal": "",
    })
    bg2 = (await client.get("/api/background")).json()
    assert bg2["founder_profile"] == ""
    task2 = context.build_day_task(app.state.conn, 1, "随便讨论点什么")
    assert "创始人画像" not in task2
    assert "产品组合现状" not in task2
    assert "公司目标" not in task2
    assert "随便讨论点什么" in task2  # 议程仍在


async def test_background_snapshot_per_day(app_client):
    """开日定格背景：当天内改背景不影响此日，下日生效。"""
    from app import context, day_cycle

    app, client = app_client
    await client.put("/api/background", json={"company_goal": "背景 v1"})

    day1 = day_cycle.create_day(app.state.conn, "议题一")

    # 开日后改背景
    await client.put("/api/background", json={"company_goal": "背景 v2"})

    task1 = context.build_day_task(app.state.conn, day1, "x")
    assert "背景 v1" in task1          # 当天仍用快照
    assert "背景 v2" not in task1

    # 当天 GET ?day= 返回快照；不带参数返回当前值
    assert (await client.get(f"/api/background?day={day1}")).json()["company_goal"] == "背景 v1"
    assert (await client.get("/api/background")).json()["company_goal"] == "背景 v2"

    day2 = day_cycle.create_day(app.state.conn, "议题二")
    assert "背景 v2" in context.build_day_task(app.state.conn, day2, "x")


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
    app.state.selector_func = rotation_selector(["ceo"])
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
