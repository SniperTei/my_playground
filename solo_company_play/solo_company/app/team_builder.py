"""SelectorGroupChat 组装：4 角色 + 自定义 selector_prompt + 终止三重保险。"""

from __future__ import annotations

from autogen_agentchat.agents import AssistantAgent
from autogen_agentchat.conditions import (
    MaxMessageTermination,
    TextMentionTermination,
    TokenUsageTermination,
)
from autogen_agentchat.teams import SelectorGroupChat
from autogen_core.models import ChatCompletionClient  # noqa: F401 (re-export)


from .budget import DAY_PROMPT_LIMIT
from .prompts import AGENT_NAMES, ROLE_SYSTEMS, SELECTOR_PROMPT


def termination() -> MaxMessageTermination | TextMentionTermination:
    """三重保险（每天新建实例，规避 termination reset 版本差异）。"""
    return (
        TextMentionTermination("DECISION", sources=list(AGENT_NAMES))
        | MaxMessageTermination(max_messages=16)
        | TokenUsageTermination(max_prompt_token=DAY_PROMPT_LIMIT)
    )


def build_team(
    client: ChatCompletionClient,
    selector_func=None,
    max_selector_attempts: int = 3,
):
    """build_team(client, selector_func=None) -> SelectorGroupChat。

    selector_func: Optional[Callable[[Sequence[msg]], str | None]] —— 固定顺序
    路由（测试确定性），或 LLM selector 不稳时的启发式兜底。
    """
    participants = [
        AssistantAgent(name=name, system_message=ROLE_SYSTEMS[name], model_client=client)
        for name in AGENT_NAMES
    ]
    return SelectorGroupChat(
        participants,
        model_client=client,
        selector_prompt=SELECTOR_PROMPT,
        allow_repeated_speaker=False,
        termination_condition=termination(),
        selector_func=selector_func,
        max_selector_attempts=max_selector_attempts,
    )
