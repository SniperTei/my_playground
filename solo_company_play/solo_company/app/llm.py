"""模型客户端：DeepSeek（OpenAI 兼容）+ Replay 测试替身。

关键事实：OpenAIChatCompletionClient 接非 OpenAI 模型必须显式传
model_info，否则初始化报错。只用 deepseek-chat（禁 deepseek-reasoner，
其 <think> 会污染 transcript）。
"""

from __future__ import annotations

import os

from autogen_core.models import ChatCompletionClient
from autogen_ext.models.openai import OpenAIChatCompletionClient

from .paths import load_env

BASE_URL = os.environ.get("SOLO_LLM_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("SOLO_LLM_MODEL", "deepseek-chat")


def get_model_client(api_key: str | None = None) -> OpenAIChatCompletionClient:
    """真实 DeepSeek 客户端（每次新建，AutoGen 客户端不可复用于并发场景）。"""
    load_env()
    key = api_key or os.environ.get("SOLO_LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("缺少 API key：请设置 DEEPSEEK_API_KEY 或 SOLO_LLM_API_KEY")
    return OpenAIChatCompletionClient(
        model=MODEL,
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
