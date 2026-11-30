"""Business-day graph skeleton.

START → market_open → employee0 → employee1 ⇄ (discussion loop)
      → execute → market_settle → finance → (next day | END)

The graph only talks to the Scenario interface — swapping business lines
requires zero changes here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.messages import SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.checkpoint.base import BaseCheckpointSaver

from .agents.employees import make_employee_node
from .agents.finance import make_finance_node
from .config import CompanySettings
from .finance.ledger import Ledger
from .scenarios.base import Decision, Scenario
from .state import CompanyState

DEFAULT_HOLD_DECISION = {
    "action": "hold",
    "params": {},
    "rationale": "（系统兜底：讨论未能产出决策，按持有处理）",
    "submitted_by": "system",
}


def build_company_graph(
    scenario: Scenario,
    llms: dict[str, Any],  # {"employee0": llm, "employee1": llm, "finance": llm}
    company: CompanySettings,
    ledger: Ledger,
    reports_dir: str | Path = "data/reports",
    checkpointer: BaseCheckpointSaver | None = None,
):
    employee0 = make_employee_node("employee0", scenario, llms["employee0"], company, ledger)
    employee1 = make_employee_node("employee1", scenario, llms["employee1"], company, ledger)
    finance_node = make_finance_node(llms["finance"], company, ledger, reports_dir)

    # ----- nodes -----
    def market_open(state: CompanyState) -> dict:
        day = state.get("day", 0) + 1
        snap = scenario.market_snapshot(day)
        return {
            "day": day,
            "market_snapshot_text": snap.text,
            "round_count": 0,
            "force_mode": False,
            "pending_decision": None,
            "execution_result": {},
            "settlement_result": {},
            "finance_report": "",
            "day_tokens": 0,
            "budget_exceeded": False,
            "discussion": [SystemMessage(content=f"—— 第 {day} 个营业日开始 ——")],
        }

    def force_decision(state: CompanyState) -> dict:
        return {"force_mode": True}

    def execute(state: CompanyState) -> dict:
        raw = state.get("pending_decision") or DEFAULT_HOLD_DECISION
        decision = Decision(**raw)
        ok, reason = scenario.validate(decision, ledger)
        if not ok:
            result = {
                "summary": f"决策未通过校验，未执行：{reason}",
                "postings": [],
                "decision": raw,
                "rejected": True,
            }
        else:
            result = scenario.execute(decision, ledger, state["day"])
            result["decision"] = raw
        return {"execution_result": result}

    def market_settle(state: CompanyState) -> dict:
        day = state["day"]
        result = scenario.settle(day, ledger)
        scenario.on_day_end(day)
        return {"settlement_result": result}

    # ----- routing -----
    def route_after_employee0(state: CompanyState) -> str:
        if state.get("pending_decision"):
            return "execute"
        return "employee1"

    def route_after_employee1(state: CompanyState) -> str:
        if state.get("pending_decision"):
            return "execute"
        if state.get("budget_exceeded"):
            return "finance"  # circuit breaker: skip execution & settlement
        if state.get("force_mode"):
            return "execute"  # force exhausted, no decision -> default hold
        if state.get("round_count", 0) >= company.max_discussion_rounds:
            return "force_decision"
        return "employee0"

    def route_after_finance(state: CompanyState) -> str:
        if state.get("budget_exceeded"):
            return "end"
        if state.get("day", 0) >= state.get("total_days", 1):
            return "end"
        return "market_open"

    builder = StateGraph(CompanyState)
    builder.add_node("market_open", market_open)
    builder.add_node("employee0", employee0)
    builder.add_node("employee1", employee1)
    builder.add_node("force_decision", force_decision)
    builder.add_node("execute", execute)
    builder.add_node("market_settle", market_settle)
    builder.add_node("finance", finance_node)

    builder.add_edge(START, "market_open")
    builder.add_edge("market_open", "employee0")
    builder.add_conditional_edges("employee0", route_after_employee0, {"execute": "execute", "employee1": "employee1"})
    builder.add_conditional_edges(
        "employee1",
        route_after_employee1,
        {"execute": "execute", "employee0": "employee0", "force_decision": "force_decision", "finance": "finance"},
    )
    builder.add_edge("force_decision", "employee0")
    builder.add_edge("execute", "market_settle")
    builder.add_edge("market_settle", "finance")
    builder.add_conditional_edges("finance", route_after_finance, {"market_open": "market_open", "end": END})

    return builder.compile(checkpointer=checkpointer)
