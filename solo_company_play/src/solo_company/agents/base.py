"""Hand-written ReAct loop shared by employee & finance agents.

Why not create_react_agent: we need a shared discussion area, token
accounting, and tool-call interception (submit_decision) inside the loop.
"""

from __future__ import annotations

from typing import Any, Callable

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool

from ..budget import BudgetGuard


def bind_tools_safe(llm, tools: list[BaseTool]):
    """bind_tools with fallback for fake/test models that don't implement it."""
    try:
        return llm.bind_tools(tools)
    except NotImplementedError:
        return llm


def run_agent_loop(
    bound_llm,
    messages: list[AnyMessage],
    tool_impls: dict[str, Callable[[dict], Any]],
    max_iters: int = 4,
    interceptors: dict[str, Callable[[dict], Any]] | None = None,
) -> tuple[list[AnyMessage], dict[str, Any], str, int]:
    """Run tool loop. Returns (new_messages, captures, final_text, tokens_used).

    interceptors: tool name -> fn(args) -> capture. Intercepted tool calls are
    never executed; after any interception the loop stops (control passes back
    to the graph, e.g. a submitted decision goes to execute).
    """
    out: list[AnyMessage] = []
    captures: dict[str, Any] = {}
    tokens = 0
    final_text = ""
    msgs = list(messages)
    for _ in range(max_iters):
        ai: AIMessage = bound_llm.invoke(msgs)
        tokens += BudgetGuard.tokens_of(ai)
        out.append(ai)
        msgs.append(ai)
        if not getattr(ai, "tool_calls", None):
            final_text = ai.content if isinstance(ai.content, str) else str(ai.content)
            break
        for tc in ai.tool_calls:
            name = tc["name"]
            args = tc.get("args") or {}
            if interceptors and name in interceptors:
                captures[name] = interceptors[name](args)
                content = f"[{name}] 已接收：{args}。流程将进入下一阶段。"
            elif name in tool_impls:
                try:
                    content = str(tool_impls[name](args))
                except Exception as exc:  # surface errors to the model
                    content = f"工具执行错误：{exc}"
            else:
                content = f"未知工具：{name}"
            tm = ToolMessage(content=content, tool_call_id=tc["id"])
            out.append(tm)
            msgs.append(tm)
        if captures:
            break
    return out, captures, final_text, tokens
