"""BudgetGuard —— 双层 token 预算熔断（继承 v1）。

日上限 60k、全局上限 600k。GroupChat 每轮全量重发 prompt，
靠 MaxMessage 硬上限 + 本模块双阈值兜底。
"""

from __future__ import annotations

DAY_PROMPT_LIMIT = 60_000
DAY_COMPLETION_LIMIT = 60_000
GLOBAL_PROMPT_LIMIT = 600_000
GLOBAL_COMPLETION_LIMIT = 600_000


class BudgetExceeded(RuntimeError):
    """触达预算上限，讨论必须终止。"""


class BudgetGuard:
    """累计 token 用量并在超限时抛 BudgetExceeded。"""

    def __init__(
        self,
        day_prompt_limit: int = DAY_PROMPT_LIMIT,
        day_completion_limit: int = DAY_COMPLETION_LIMIT,
        global_prompt_limit: int = GLOBAL_PROMPT_LIMIT,
        global_completion_limit: int = GLOBAL_COMPLETION_LIMIT,
    ) -> None:
        self.day_prompt = 0
        self.day_completion = 0
        self.global_prompt = 0
        self.global_completion = 0
        self._limits = (
            day_prompt_limit,
            day_completion_limit,
            global_prompt_limit,
            global_completion_limit,
        )

    def add(self, prompt: int, completion: int) -> None:
        self.day_prompt += prompt
        self.day_completion += completion
        self.global_prompt += prompt
        self.global_completion += completion
        self._check()

    def _check(self) -> None:
        dp, dc, gp, gc = self._limits
        if self.day_prompt > dp or self.day_completion > dc:
            raise BudgetExceeded(
                f"日预算熔断：prompt {self.day_prompt}/{dp}, completion {self.day_completion}/{dc}"
            )
        if self.global_prompt > gp or self.global_completion > gc:
            raise BudgetExceeded(
                f"全局预算熔断：prompt {self.global_prompt}/{gp}, completion {self.global_completion}/{gc}"
            )

    @property
    def usage(self) -> dict[str, int]:
        return {
            "day_prompt": self.day_prompt,
            "day_completion": self.day_completion,
            "global_prompt": self.global_prompt,
            "global_completion": self.global_completion,
        }
