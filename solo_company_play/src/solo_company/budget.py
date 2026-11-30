"""Token budget guard: accumulates usage_metadata, answers exceeded()."""

from __future__ import annotations

from langchain_core.messages import AIMessage


class BudgetGuard:
    def __init__(self, daily_limit: int, total_limit: int) -> None:
        self.daily_limit = daily_limit
        self.total_limit = total_limit

    @staticmethod
    def tokens_of(msg: AIMessage) -> int:
        usage = getattr(msg, "usage_metadata", None) or {}
        return int(usage.get("total_tokens", 0))

    def exceeded(self, day_tokens: int, total_tokens: int) -> bool:
        return day_tokens >= self.daily_limit or total_tokens >= self.total_limit
