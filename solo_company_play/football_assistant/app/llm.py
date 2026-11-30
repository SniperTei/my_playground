"""openai SDK → DeepSeek（JSON mode）。env：FOOTBALL_LLM_* / DEEPSEEK_API_KEY。

.env 查找顺序：football_assistant 根 → app/ → 仓库根（与 req_agent 等共用 key）。
测试可整体替换本模块函数（llm 参数注入）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env")
load_dotenv(Path(__file__).resolve().parent / ".env")
load_dotenv(_ROOT.parent / ".env")

BASE_URL = os.environ.get("FOOTBALL_LLM_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("FOOTBALL_LLM_MODEL", "deepseek-chat")
API_KEY = os.environ.get("FOOTBALL_LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")

_client: OpenAI | None = None


def client() -> OpenAI:
    global _client
    if _client is None:
        if not API_KEY:
            raise RuntimeError("缺少 API key：请设置 DEEPSEEK_API_KEY 或 FOOTBALL_LLM_API_KEY")
        _client = OpenAI(base_url=BASE_URL, api_key=API_KEY)
    return _client


def chat_json(system: str, user: str, temperature: float = 0) -> dict:
    resp = client().chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=temperature,
    )
    return json.loads(resp.choices[0].message.content or "{}")


def chat_text(system: str, user: str, temperature: float = 0.3) -> str:
    resp = client().chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=temperature,
    )
    return resp.choices[0].message.content or ""
