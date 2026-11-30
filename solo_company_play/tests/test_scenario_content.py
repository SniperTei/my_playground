"""ContentScenario contract tests: validate/execute/settle numbers."""

import json

import pytest

from solo_company.finance.ledger import Ledger
from solo_company.scenarios.base import Decision
from solo_company.scenarios.content.market import ContentMarket
from solo_company.scenarios.content.scenario import ContentScenario


@pytest.fixture()
def env(tmp_path):
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = ContentScenario({"seed": 7, "rpm": 6.0, "article_cost": 100, "video_cost": 500})
    sc.setup(led)
    return sc, led


def _decide(action, **params):
    return Decision(action=action, params=params, rationale="test", submitted_by="employee1")


def test_validate(env):
    sc, led = env
    assert sc.validate(_decide("produce_article", topic="AI工具"), led)[0]
    assert sc.validate(_decide("produce_video", topic="AI工具"), led)[0]  # cash 10000 > 500
    assert not sc.validate(_decide("produce_article", topic="不存在话题"), led)[0]
    assert sc.validate(_decide("hold"), led)[0]
    assert not sc.validate(_decide("fly_to_moon"), led)[0]


def test_validate_insufficient_cash(tmp_path):
    led = Ledger(tmp_path / "l.db", initial_capital=50)
    sc = ContentScenario({"article_cost": 100, "video_cost": 500})
    sc.setup(led)
    ok, reason = sc.validate(_decide("produce_article", topic="AI工具"), led)
    assert not ok and "现金不足" in reason


def test_execute_defers_money_postings(env):
    sc, led = env
    result = sc.execute(_decide("produce_article", topic="AI工具"), led, day=1)
    assert "制作成本" in result["summary"]
    # position opened immediately...
    assert len(led.open_positions("content")) == 1
    # ...but money NOT posted yet (finance_agent records postings)
    assert led.balance("cash") == 10000
    p = result["postings"][0]
    assert p["lines"] == [["production_expense", 100, 0], ["cash", 0, 100]]
    debit = sum(l[1] for l in p["lines"])
    credit = sum(l[2] for l in p["lines"])
    assert debit == credit == 100


def test_settle_matches_market_model(env):
    sc, led = env
    sc.execute(_decide("produce_article", topic="AI工具"), led, day=1)
    # same-day settle: nothing (revenue starts D+1)
    same_day = sc.settle(1, led)
    assert same_day["total"] == 0
    # D+1 settle must equal the market model exactly
    pos = led.open_positions("content")[0]
    quality = json.loads(pos["meta"])["quality"]
    expected = sc.market.revenue(quality, "AI工具", at_day=2, publish_day=1)
    s = sc.settle(2, led)
    assert s["total"] == pytest.approx(expected)
    assert s["postings"][0]["lines"][0] == ["cash", expected, 0]
    assert s["postings"][0]["lines"][1] == ["content_income", 0, expected]


def test_full_day_accounting_cycle(env):
    sc, led = env
    day = 1
    exec_r = sc.execute(_decide("produce_article", topic="AI工具"), led, day)
    settle_r = sc.settle(day + 1, led)
    # finance_agent's job: post both results (exactly what the safety net does)
    for p in exec_r["postings"] + settle_r["postings"]:
        led.post(p["ref_id"], p["day"], p["memo"], p["lines"])
    d, c = led.trial_balance()
    assert d == c
    assert led.balance("cash") == pytest.approx(10000 - 100 + settle_r["total"])
    assert led.pnl()["net"] == pytest.approx(settle_r["total"] - 100)
