"""Employee agents: differentiated personas + submit_decision tool."""

from __future__ import annotations

import json
from typing import Any

from jinja2 import Environment, PackageLoader
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langchain_core.tools import tool

from ..budget import BudgetGuard
from ..state import CompanyState
from .base import bind_tools_safe, run_agent_loop

ENV = Environment(loader=PackageLoader("solo_company", "prompts"))

PERSONAS = {
    "employee0": "增长型选题策划，对流量与市场机会敏感，主张积极投入、抢占先机",
    "employee1": "变现型运营分析师，关注成本回收与现金流安全，强调 ROI 与风险控制",
}


@tool
def submit_decision(action: str, params: dict, rationale: str) -> str:
    """提交今日经营决策（每天恰好一次；双方达成一致后由后发言认同的一方调用）。

    action: 动作空间中的动作名; params: 动作参数对象; rationale: 一句话决策理由。
    """
    return "unused"  # intercepted, never executed


def _normalize_params(params: Any) -> dict:
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except json.JSONDecodeError:
            params = {"raw": params}
    if not isinstance(params, dict):
        params = {"value": params}
    return params


def render_discussion(window: list[AnyMessage]) -> str:
    """Render shared discussion messages into a transcript for the prompt."""
    lines: list[str] = []
    for m in window:
        if m.type == "system":
            lines.append(f"—— {m.content} ——")
            continue
        if m.type == "tool":
            lines.append(f"    [提交结果] {m.content}")
            continue
        name = getattr(m, "name", None) or "员工"
        content = m.content if isinstance(m.content, str) else str(m.content)
        tool_note = ""
        tool_calls = getattr(m, "tool_calls", None)
        if tool_calls:
            calls = "；".join(f"{t['name']}({t['args']})" for t in tool_calls)
            tool_note = f"（调用工具：{calls}）"
        lines.append(f"[{name}] {content}{tool_note}")
    return "\n".join(lines) if lines else "（讨论刚刚开始）"


def make_employee_node(
    agent_name: str,
    scenario,
    llm,
    company_settings,
    ledger,
) -> Any:
    """Build a LangGraph node for one employee agent."""
    guard = BudgetGuard(company_settings.daily_token_budget, company_settings.total_token_budget)
    persona = PERSONAS[agent_name]
    bound = bind_tools_safe(llm, [submit_decision])

    def capture_decision(args: dict) -> dict:
        return {
            "action": args.get("action", ""),
            "params": _normalize_params(args.get("params")),
            "rationale": args.get("rationale", ""),
            "submitted_by": agent_name,
        }

    def node(state: CompanyState) -> dict:
        day = state.get("day", 1)
        sys_text = ENV.get_template("employee_system.j2").render(
            agent_name=agent_name,
            persona=persona,
            day=day,
            market_snapshot=state.get("market_snapshot_text", ""),
            cash=f"{ledger.balance('cash'):.2f}",
            position_summary=scenario.position_summary(ledger),
            action_space=scenario.action_space().render(),
        )
        if state.get("force_mode"):
            sys_text += "\n\n" + ENV.get_template("force_decision.j2").render(
                day=day, round_count=state.get("round_count", 0)
            )
        window = state.get("discussion", [])[-company_settings.discussion_window :]
        transcript = render_discussion(window)
        messages = [
            SystemMessage(content=sys_text),
            HumanMessage(content=f"以下是截至当前的讨论记录：\n{transcript}\n\n请你（{agent_name}）发言。"),
        ]
        out, captures, _final, tokens = run_agent_loop(
            bound,
            messages,
            tool_impls={},
            max_iters=company_settings.max_tool_iterations,
            interceptors={"submit_decision": capture_decision},
        )
        for m in out:  # attribute messages to this agent for transcript rendering
            if hasattr(m, "name"):
                m.name = agent_name
        update: dict[str, Any] = {
            "discussion": out,
            "tokens_used": tokens,  # add-reducer
            "day_tokens": state.get("day_tokens", 0) + tokens,  # plain key, absolute
        }
        if "submit_decision" in captures:
            update["pending_decision"] = captures["submit_decision"]
        if agent_name == "employee1":
            update["round_count"] = state.get("round_count", 0) + 1
        update["budget_exceeded"] = guard.exceeded(
            state.get("day_tokens", 0) + tokens, state.get("tokens_used", 0) + tokens
        )
        return update

    return node
