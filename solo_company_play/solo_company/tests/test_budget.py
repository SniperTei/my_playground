"""BudgetGuard 双阈值测试（直接喂 usage dict，不走端到端）。"""

from __future__ import annotations

import pytest

from app.budget import BudgetExceeded, BudgetGuard


def test_under_budget_ok():
    g = BudgetGuard()
    g.add(1000, 500)
    g.add(2000, 800)
    assert g.usage["day_prompt"] == 3000


def test_day_limit_triggers():
    g = BudgetGuard(day_prompt_limit=1000)
    with pytest.raises(BudgetExceeded, match="日预算"):
        g.add(1001, 0)


def test_day_completion_limit_triggers():
    g = BudgetGuard(day_completion_limit=500)
    with pytest.raises(BudgetExceeded):
        g.add(0, 501)


def test_global_limit_triggers():
    g = BudgetGuard(global_prompt_limit=5000, day_prompt_limit=100_000)
    g.add(3000, 0)
    with pytest.raises(BudgetExceeded, match="全局预算"):
        g.add(2001, 0)


def test_global_accumulates_across_days():
    g = BudgetGuard(global_prompt_limit=10_000, day_prompt_limit=60_000)
    g.add(9000, 0)  # day1 全部
    # 新的一天（模拟新 guard 实例共享全局口径：这里直接继续累加）
    with pytest.raises(BudgetExceeded):
        g.add(1001, 0)
