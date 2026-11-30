"""账本测试：种子/借贷平衡/幂等/损益。"""

from __future__ import annotations

import pytest

from app.ledger import Ledger, LedgerError


def test_seed_initial_cash(ledger: Ledger):
    assert ledger.balance("cash") == 2000.0
    assert ledger.balance("founder_equity") == -2000.0  # 贷方科目原始差为负
    d, c = ledger.trial_balance()
    assert d == c


def test_post_and_balance(ledger: Ledger):
    txn = ledger.post(
        "day-1-book_expense-1",
        day=1,
        memo="买域名",
        lines=[("seo_expense", 68.0, 0.0), ("cash", 0.0, 68.0)],
    )
    assert txn is not None
    assert ledger.balance("cash") == 1932.0
    assert ledger.balance("seo_expense") == 68.0


def test_idempotent_ref_id(ledger: Ledger):
    lines = [("infra_expense", 10.0, 0.0), ("cash", 0.0, 10.0)]
    ledger.post("ref-x", day=1, memo="first", lines=lines)
    result = ledger.post("ref-x", day=1, memo="replay", lines=lines)
    assert result is None
    assert ledger.balance("infra_expense") == 10.0
    assert ledger.balance("cash") == 1990.0


def test_unbalanced_rejected(ledger: Ledger):
    with pytest.raises(LedgerError):
        ledger.post("bad", day=1, memo="", lines=[("seo_expense", 5.0, 0.0), ("cash", 0.0, 4.0)])


def test_unknown_account_rejected(ledger: Ledger):
    with pytest.raises(LedgerError):
        ledger.post("bad2", day=1, memo="", lines=[("nope", 5.0, 0.0), ("cash", 0.0, 5.0)])


def test_pnl(ledger: Ledger):
    ledger.post(
        "income-1", day=2, memo="首笔收入",
        lines=[("cash", 9.9, 0.0), ("product_income", 0.0, 9.9)],
    )
    ledger.post(
        "expense-1", day=2, memo="服务器",
        lines=[("infra_expense", 3.0, 0.0), ("cash", 0.0, 3.0)],
    )
    p = ledger.pnl()
    assert p["income"] == 9.9
    assert p["expense"] == 3.0
    assert p["net"] == 6.9
    assert ledger.balance("cash") == 2006.9
