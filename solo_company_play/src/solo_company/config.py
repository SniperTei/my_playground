"""Settings loading (YAML) + per-role LLM factory."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

PACKAGE_ROOT = Path(__file__).resolve().parent

AGENT_SLOTS = ("employee0", "employee1", "finance")

# providers without a dedicated langchain integration: routed through the
# OpenAI-compatible endpoint of their official API
PROVIDER_SUGAR: dict[str, dict[str, Any]] = {
    "qwen": {
        "base_url": "https://dashscope.aliyuncs.com/compatible/v1",
        "key_env": ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
    },
    "glm": {
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "key_env": ("GLM_API_KEY", "ZHIPU_API_KEY"),
    },
}


class CompanySettings(BaseModel):
    initial_capital: float = 10000
    max_discussion_rounds: int = 4
    daily_token_budget: int = 60000
    total_token_budget: int = 600000
    discussion_window: int = 12
    max_tool_iterations: int = 4


class Settings(BaseModel):
    models: dict[str, str] = Field(default_factory=lambda: {"default": "anthropic:claude-sonnet-4-5"})
    company: CompanySettings = Field(default_factory=CompanySettings)
    scenarios: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def model_spec(self, slot: str = "default") -> str:
        """Resolve spec for an agent slot; unknown slot falls back to default."""
        return self.models.get(slot) or self.models.get("default") or "anthropic:claude-sonnet-4-5"


def load_settings(path: str | Path | None = None) -> Settings:
    """Load settings: given path > ./config/settings.yaml > bundled default."""
    candidates: list[Path] = []
    if path:
        candidates.append(Path(path))
    else:
        candidates.append(Path.cwd() / "config" / "settings.yaml")
    for cand in candidates:
        if cand.is_file():
            data = yaml.safe_load(cand.read_text(encoding="utf-8")) or {}
            return Settings.model_validate(data)
    default = PACKAGE_ROOT / "config_default" / "settings.yaml"
    data = yaml.safe_load(default.read_text(encoding="utf-8")) or {}
    return Settings.model_validate(data)


def _first_env(names: tuple[str, ...] | list[str]) -> str | None:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def make_llm(spec: str):
    """Build a chat model from a 'provider:model' spec.

    Supported: anthropic: / openai: / deepseek: (official integrations) plus
    sugar providers qwen: / glm: (OpenAI-compatible endpoints). '/' is accepted
    in place of ':'. Env SOLO_LLM_MODEL overrides the default-slot spec at the
    make_llms() level.
    """
    spec = spec.strip().replace("/", ":")
    if ":" not in spec:
        spec = f"anthropic:{spec}"
    provider, _, model = spec.partition(":")
    if provider in PROVIDER_SUGAR:
        from langchain_openai import ChatOpenAI

        sugar = PROVIDER_SUGAR[provider]
        base_url = os.environ.get(f"{provider.upper()}_BASE_URL", "").strip() or sugar["base_url"]
        api_key = _first_env(sugar["key_env"])
        return ChatOpenAI(model=model, base_url=base_url, api_key=api_key)
    from langchain.chat_models import init_chat_model

    return init_chat_model(spec)


def make_llms(settings: Settings) -> dict[str, Any]:
    """Instantiate one LLM per agent slot (missing slots reuse default).

    Env SOLO_LLM_MODEL, when set, forces every slot to that spec.
    """
    override = os.environ.get("SOLO_LLM_MODEL", "").strip()
    return {slot: make_llm(override or settings.model_spec(slot)) for slot in AGENT_SLOTS}
