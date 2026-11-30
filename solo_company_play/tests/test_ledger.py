"""Double-entry ledger unit tests: balances, idempotency, trial balance, FIFO."""

import pytest

from solo_company.finance.ledger import Ledger, LedgerError


@pytest.fixture()
def ledger(tmp_path):
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    led.ensure_account("content_income", "income")
    led.ensure_account("production_expense", "expense")
    yield led
    led.close()


def test_initial_capital(ledger):
    assert ledger.balance("cash") == 10000
    assert ledger.balance("founder_equity") == -10000  # credit-natural, raw sign
    d, c = ledger.trial_balance()
    assert d == c == 10000


def test_post_and_balance(ledger):
    ledger.post("t1", 1, "发布文章", [("production_expense", 100, 0), ("cash", 0, 100)])
    ledger.post("t2", 2, "流量分成", [("cash", 60, 0), ("content_income", 0, 60)])
    assert ledger.balance("cash") == 9960
    d, c = ledger.trial_balance()
    assert d == c


def test_post_is_idempotent_on_ref_id(ledger):
    lines = [("production_expense", 100, 0), ("cash", 0, 100)]
    assert ledger.post("dup", 1, "x", lines) is not None
    assert ledger.post("dup", 1, "x", lines) is None  # replay no-op
    assert ledger.balance("cash") == 9900
    d, c = ledger.trial_balance()
    assert d == c


def test_unbalanced_raises(ledger):
    with pytest.raises(LedgerError):
        ledger.post("bad", 1, "x", [("cash", 100, 0)])


def test_unknown_account_raises(ledger):
    with pytest.raises(LedgerError):
        ledger.post("bad2", 1, "x", [("nope", 100, 0), ("cash", 0, 100)])


def test_unknown_account_type_raises(ledger):
    with pytest.raises(LedgerError):
        ledger.ensure_account("x", "weird")


def test_pnl_view(ledger):
    ledger.post("e1", 1, "成本", [("production_expense", 100, 0), ("cash", 0, 100)])
    ledger.post("i1", 1, "收入", [("cash", 260, 0), ("content_income", 0, 260)])
    pnl = ledger.pnl()
    assert pnl["income"] == 260
    assert pnl["expense"] == 100
    assert pnl["net"] == 160


def test_positions_fifo(ledger):
    ledger.open_position("stock", "TECH", qty=3, unit_cost=100, day=1)
    ledger.open_position("stock", "TECH", qty=2, unit_cost=120, day=2)
    basis = ledger.reduce_positions_fifo("stock", "TECH", 4, close_day=3)
    assert basis == pytest.approx(3 * 100 + 1 * 120)
    qty_left = sum(r["qty"] for r in ledger.open_positions("stock"))
    assert qty_left == pytest.approx(1)
    with pytest.raises(LedgerError):
        ledger.reduce_positions_fifo("stock", "TECH", 5, close_day=4)


def test_close_expired(ledger):
    ledger.open_position("content", "c1-01", 1, 100, day=1, meta={"topic": "AI工具", "format": "article", "quality": 1.0})
    closed = ledger.close_expired("content", day=9, predicate=lambda meta, opened, d: d - opened > 7)
    assert closed, "content older than 7 days should be closed"
    assert ledger.open_positions("content") == []
