"""CompanyState for the business-day graph."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict  # noqa: F401 (operator used below)

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class CompanyState(TypedDict, total=False):
    # --- identity / config (set once at start, persists across resume) ---
    scenario_id: str
    total_days: int
    model_spec: str

    # --- per-business-day fields (reset by market_open) ---
    # NOTE: day_tokens is a plain (overwrite) key, NOT an add-reducer, so
    # market_open can reset it to 0 each day; employee nodes therefore return
    # the absolute value (state + delta), which is safe because the discussion
    # loop is strictly sequential.
    day: int
    market_snapshot_text: str
    round_count: int
    force_mode: bool
    pending_decision: dict[str, Any] | None  # {action, params, rationale, submitted_by}
    execution_result: dict[str, Any]
    settlement_result: dict[str, Any]
    day_tokens: int
    finance_report: str

    # --- shared discussion area (append-only, add_messages reducer) ---
    discussion: Annotated[list[AnyMessage], add_messages]
    finance_messages: Annotated[list[AnyMessage], add_messages]

    # --- cumulative ---
    tokens_used: Annotated[int, operator.add]
    budget_exceeded: bool
    cycle_action: str  # internal: what the graph should do after finance
