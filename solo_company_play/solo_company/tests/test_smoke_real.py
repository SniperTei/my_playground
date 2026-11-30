"""真实冒烟（SOLO_SMOKE=1 才运行）：真实 DeepSeek 跑一天。

断言：>=2 个不同 speaker、终止条件触发、产出合法决策 JSON、
日 token < 20k。观测 selector 稳定性与中文质量。
"""

from __future__ import annotations

import os

import pytest

from app import db as app_db, day_cycle
from app.budget import BudgetGuard
from app.llm import get_model_client

pytestmark = pytest.mark.skipif(
    os.environ.get("SOLO_SMOKE") != "1", reason="真实冒烟：需 SOLO_SMOKE=1"
)

AGENDA = (
    "今天只讨论一件事：req_agent 用什么定价能最快收到第一笔钱？"
    "请快速收敛到一个 set_price 决策，控制在 6 条发言以内。"
)


@pytest.fixture()
def smoke_env(tmp_path, monkeypatch):
    monkeypatch.setattr("app.paths.REPORTS_DIR", tmp_path / "reports")
    conn = app_db.connect(tmp_path / "smoke.db")
    app_db.init_db(conn)
    yield conn
    conn.close()


async def test_real_single_day(smoke_env, tmp_path):
    conn = smoke_env
    client = get_model_client()
    day = day_cycle.create_day(conn, AGENDA)

    speakers: list[str] = []
    done = await day_cycle.run_discussion(conn, day, client, BudgetGuard())
    msgs = day_cycle.get_messages(conn, day)
    speakers = [m["speaker"] for m in msgs]

    # 1. 至少 2 个不同 speaker 参与
    assert len(set(speakers)) >= 2, f"发言者过少: {speakers}"

    # 2. 终止触发（DECISION / 消息上限 / token 上限之一），且未崩溃
    assert conn.execute("SELECT status FROM business_days WHERE day=?", (day,)).fetchone()[0] in (
        "awaiting_confirm",
    )

    # 3. token 预算内
    drow = day_cycle.get_day(conn, day)
    total = drow["day_tokens_prompt"] + drow["day_tokens_completion"]
    assert total < 20_000, f"token 超支: {total}"

    # 4. 决策合法（提取通道成功；允许 no_decision 占位但记录警告）
    decisions = day_cycle.get_decisions(conn, day)
    print(f"\n[speakers] {speakers}")
    print(f"[tokens] prompt={drow['day_tokens_prompt']} completion={drow['day_tokens_completion']}")
    for d in decisions:
        print(f"[decision] {d['action']} {d['params']} | {d['rationale'][:80]}")
    assert len(decisions) >= 1
    if decisions[0]["action"] == "no_op" and "no_decision" in decisions[0]["note"]:
        pytest.fail("真实冒烟未收敛出任何决策（no_decision 占位）——selector 或提取通道需要排查")

    # 5. 用户确认 + 结算走一遍（set_price 不涉账务）
    for d in decisions:
        if d["status"] == "pending":
            day_cycle.triage_decision(conn, day, d["id"], "confirm")

    from app.ledger import Ledger

    ledger = Ledger(tmp_path / "ledger.db", initial_capital=2000.0)
    try:
        result = day_cycle.settle_day(conn, ledger, day)
        assert result["status"] == "reported"
    finally:
        ledger.close()
