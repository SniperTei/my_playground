"""模型客户端：DeepSeek（OpenAI 兼容）+ Replay 测试替身。

关键事实：OpenAIChatCompletionClient 接非 OpenAI 模型必须显式传
model_info，否则初始化报错。只用 deepseek-chat（禁 deepseek-reasoner，
其 <think> 会污染 transcript）。
"""

from __future__ import annotations

import os
from typing import Callable

from autogen_core.models import ChatCompletionClient
from autogen_ext.models.openai import OpenAIChatCompletionClient

from .paths import load_env

BASE_URL = os.environ.get("SOLO_LLM_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("SOLO_LLM_MODEL", "deepseek-chat")


def get_model_client(api_key: str | None = None,
                     model: str | None = None) -> OpenAIChatCompletionClient:
    """真实 DeepSeek 客户端（每次新建，AutoGen 客户端不可复用于并发场景）。

    model: 覆盖全局 SOLO_LLM_MODEL（按角色配不同模型时用）。
    """
    load_env()
    key = api_key or os.environ.get("SOLO_LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("缺少 API key：请设置 DEEPSEEK_API_KEY 或 SOLO_LLM_API_KEY")
    return OpenAIChatCompletionClient(
        model=model or MODEL,
        base_url=BASE_URL,
        api_key=key,
        model_info={
            "vision": False,
            "function_calling": True,
            "json_output": True,
            "family": "unknown",
        },
    )


def get_replay_client(responses: list[str]) -> ChatCompletionClient:
    """测试用：按序回放固定 completions（autogen_ext ReplayChatCompletionClient）。"""
    from autogen_ext.models.replay import ReplayChatCompletionClient

    return ReplayChatCompletionClient(responses)


def get_role_clients(factory: Callable | None = None) -> tuple[
        dict[str, ChatCompletionClient], ChatCompletionClient]:
    """按角色取客户端：返回 (各角色 client 字典, selector/决策提取共用 client)。

    SOLO_<ROLE>_MODEL（如 SOLO_CEO_MODEL）覆盖该角色模型；未配置的角色
    直接复用共用 client（即默认全员同模型，与旧行为一致）。
    factory 仅测试注入用。
    """
    from .prompts import AGENT_NAMES

    make = factory or get_model_client
    shared = make()
    agents: dict[str, ChatCompletionClient] = {}
    for name in AGENT_NAMES:
        override = os.environ.get(f"SOLO_{name.upper()}_MODEL")
        agents[name] = get_model_client(model=override) if override else shared
    return agents, shared
