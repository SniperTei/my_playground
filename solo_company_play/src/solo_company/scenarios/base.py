"""Scenario abstraction — the architectural pivot.

The graph skeleton only depends on this interface; adding a business
line = implementing Scenario + @register("id"), zero graph changes.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..finance.ledger import Ledger


@dataclass
class ActionSpec:
    name: str
    description: str
    params: str  # param spec text for the prompt
    example: str  # example submit_decision call


@dataclass
class ActionSpace:
    description: str
    actions: list[ActionSpec] = field(default_factory=list)

    def render(self) -> str:
        lines = [self.description, ""]
        for a in self.actions:
            lines.append(f"### {a.name}\n{a.description}\n参数：{a.params}\n示例：{a.example}")
        return "\n".join(lines)


@dataclass
class MarketSnapshot:
    day: int
    text: str  # narrative injected into discussion prompt
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Decision:
    action: str
    params: dict[str, Any]
    rationale: str
    submitted_by: str = "unknown"


class Scenario(ABC):
    id: str = ""

    @abstractmethod
    def setup(self, ledger: Ledger) -> None:
        """Register scenario-specific accounts. Called once per run."""

    @abstractmethod
    def action_space(self) -> ActionSpace: ...

    @abstractmethod
    def market_snapshot(self, day: int) -> MarketSnapshot:
        """Called once at market_open; advances the simulated market."""

    @abstractmethod
    def validate(self, decision: Decision, ledger: Ledger) -> tuple[bool, str]:
        """Cash / holdings feasibility check before execution."""

    @abstractmethod
    def execute(self, decision: Decision, ledger: Ledger, day: int) -> dict[str, Any]:
        """Mutate positions; return {'summary': str, 'postings': [posting, ...]}.

        Money postings are NOT written here — the finance_agent records them
        from the returned `postings` list via ledger.post() (single entry point,
        idempotent by ref_id). posting := {"ref_id", "day", "memo", "lines":
        [[account, debit, credit], ...]}.
        """

    @abstractmethod
    def settle(self, day: int, ledger: Ledger) -> dict[str, Any]:
        """Compute end-of-day cash effects; same return shape as execute()."""

    @abstractmethod
    def position_summary(self, ledger: Ledger) -> str:
        """Holdings digest injected into the discussion prompt."""

    def on_day_end(self, day: int) -> None:
        """Hook; default no-op."""
