"""End-to-end graph tests with GenericFakeChatModel (no real LLM calls).

Covers: decision interception, execution, settlement, finance safety-net
posting, report files, budget circuit breaker, and the stock scenario
running on the same graph skeleton (zero graph changes).
"""

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from solo_company.config import CompanySettings
from solo_company.finance.ledger import Ledger
from solo_company.graph import build_company_graph
from solo_company.scenarios.content.scenario import ContentScenario
from solo_company.scenarios.stock.scenario import StockScenario


def _llms(fake):
    return {slot: fake for slot in ("employee0", "employee1", "finance")}


def _msg(content="", **tool_call):
    if tool_call:
        return AIMessage(content=content, tool_calls=[{"type": "tool_call", **tool_call}])
    return AIMessage(content=content)


def _fake_llm_content():
    return GenericFakeChatModel(
        messages=iter(
            [
                _msg("我先说说想法：今天热点是 AI 工具，建议发一篇文章试试水。"),
                _msg(
                    "",
                    name="submit_decision",
                    args={"action": "produce_article", "params": {"topic": "AI工具"}, "rationale": "热点匹配，成本低"},
                    id="call_submit",
                ),
                _msg("", name="get_balance", args={"account": "cash"}, id="call_bal"),
                _msg("现金核对无误，已入账并保存报告。"),
            ]
        )
    )


def _fake_llm_stock():
    return GenericFakeChatModel(
        messages=iter(
            [
                _msg("TECH 走势不错，买入 10 股长期持有。"),
                _msg(
                    "",
                    name="submit_decision",
                    args={"action": "buy", "params": {"ticker": "TECH", "shares": 10}, "rationale": "科技股成长"},
                    id="call_submit",
                ),
                _msg("", name="get_balance", args={"account": "cash"}, id="call_bal"),
                _msg("买入已复核入账，报告已保存。"),
            ]
        )
    )


INPUT = {
    "scenario_id": "content",
    "total_days": 1,
    "day": 0,
    "round_count": 0,
    "tokens_used": 0,
    "day_tokens": 0,
    "budget_exceeded": False,
    "discussion": [],
    "finance_messages": [],
}


def test_content_e2e(tmp_path):
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = ContentScenario({"seed": 7, "rpm": 6.0})
    sc.setup(led)
    company = CompanySettings()
    graph = build_company_graph(sc, _llms(_fake_llm_content()), company, led, reports_dir=tmp_path / "reports")

    final = graph.invoke(dict(INPUT), {"recursion_limit": 60})

    assert final["day"] == 1
    # decision was intercepted from the tool call
    decision = final["execution_result"]["decision"]
    assert decision["action"] == "produce_article"
    assert decision["submitted_by"] == "employee1"
    assert not final["execution_result"].get("rejected")
    # position opened, money posted by finance safety net (fake LLM only called get_balance)
    assert len(led.open_positions("content")) == 1
    settle_total = final["settlement_result"]["total"]
    assert led.balance("cash") == pytest.approx(10000 - 100 + settle_total)
    d, c = led.trial_balance()
    assert d == c
    # ledger wrote the produce posting exactly once; settle posting only when revenue > 0
    assert led.has_ref("content:d1:produce:c1-01")
    settle_total = final["settlement_result"]["total"]
    assert led.has_ref("content:d1:settle") == (settle_total > 0)
    # report saved
    report = tmp_path / "reports" / "day_001.md"
    assert report.is_file()
    assert "营业日 D1" in report.read_text(encoding="utf-8")


def test_stock_e2e_same_graph(tmp_path):
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = StockScenario({"seed": 11})
    sc.setup(led)
    company = CompanySettings()
    graph = build_company_graph(sc, _llms(_fake_llm_stock()), company, led, reports_dir=tmp_path / "reports")

    final = graph.invoke(
        {**INPUT, "scenario_id": "stock"},
        {"recursion_limit": 60},
    )

    assert final["day"] == 1
    assert final["execution_result"]["decision"]["action"] == "buy"
    qty = sum(r["qty"] for r in led.open_positions("stock"))
    assert qty == 10
    # buy at day-1 price (price0, no drift on day 1) with 0.1% commission
    price = 100.0
    total = round(10 * price * 1.001, 2)
    assert led.balance("cash") == pytest.approx(10000 - total)
    assert led.balance("stock_asset") == pytest.approx(10 * price)
    d, c = led.trial_balance()
    assert d == c
    assert (tmp_path / "reports" / "day_001.md").is_file()


def test_budget_circuit_breaker(tmp_path):
    """Tiny budget + no submitted decision -> routed straight to finance."""
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = ContentScenario({"seed": 7})
    sc.setup(led)
    company = CompanySettings(daily_token_budget=0, total_token_budget=10**9)
    # employees only chat, never submit a decision; finance still runs
    fake = GenericFakeChatModel(
        messages=iter(
            [
                _msg("我建议发文章，但预算好像紧张。"),
                _msg("同意，先观望。"),
                _msg("", name="get_balance", args={"account": "cash"}, id="call_bal"),
                _msg("当日未执行任何交易，仅保存报告。"),
            ]
        )
    )
    graph = build_company_graph(sc, _llms(fake), company, led, reports_dir=tmp_path / "reports")

    final = graph.invoke(dict(INPUT), {"recursion_limit": 60})

    assert final["budget_exceeded"] is True
    # execution & settlement skipped -> no positions, no money postings
    assert led.open_positions("content") == []
    assert led.balance("cash") == 10000
    assert (tmp_path / "reports" / "day_001.md").is_file()


def _fake_llm_two_days():
    def day_pair(tag):
        return [
            _msg(f"第{tag}天：我建议发一篇文章。"),
            _msg(
                "",
                name="submit_decision",
                args={"action": "produce_article", "params": {"topic": "AI工具"}, "rationale": "热点"},
                id=f"call_submit_{tag}",
            ),
            _msg("", name="get_balance", args={"account": "cash"}, id=f"call_bal_{tag}"),
            _msg(f"第{tag}天入账完成。"),
        ]

    return GenericFakeChatModel(messages=iter(day_pair(1) + day_pair(2)))


def test_interrupt_resume_and_idempotent_ledger(tmp_path):
    """Run is cut short by recursion_limit; resume with input=None finishes it.

    The ledger must show no duplicate refs and stay balanced (idempotent post).
    """
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = ContentScenario({"seed": 7, "rpm": 6.0})
    sc.setup(led)
    conn = sqlite3.connect(tmp_path / "checkpoints.db", check_same_thread=False)
    saver = SqliteSaver(conn)
    company = CompanySettings()
    graph = build_company_graph(sc, _llms(_fake_llm_two_days()), company, led, reports_dir=tmp_path / "reports", checkpointer=saver)

    cfg = {"configurable": {"thread_id": "t1"}, "recursion_limit": 6}
    with pytest.raises(Exception):  # GraphRecursionError mid-run
        graph.invoke({**INPUT, "total_days": 2}, cfg)

    # resume: bump the limit, pass input=None
    cfg["recursion_limit"] = 60
    final = graph.invoke(None, cfg)
    assert final["day"] == 2

    d, c = led.trial_balance()
    assert d == c
    # every transaction ref appears exactly once (no double-record on resume)
    refs = [r["ref_id"] for r in led.conn.execute("SELECT ref_id FROM transactions").fetchall()]
    assert len(refs) == len(set(refs))
    assert led.has_ref("content:d1:produce:c1-01")
    assert (tmp_path / "reports" / "day_001.md").is_file()
    assert (tmp_path / "reports" / "day_002.md").is_file()
