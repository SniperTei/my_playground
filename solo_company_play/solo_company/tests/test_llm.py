"""llm 角色客户端装配：默认全员共享一个 client，SOLO_<ROLE>_MODEL 按角色覆盖。"""

from __future__ import annotations

from app.llm import get_replay_client, get_role_clients


def test_default_all_roles_share_one_client(monkeypatch):
    for k in ("SOLO_CEO_MODEL", "SOLO_CTO_MODEL", "SOLO_PM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    agents, shared = get_role_clients(factory=lambda: get_replay_client(["x"]))
    assert set(agents) == {"ceo", "cto", "pm"}
    assert all(c is shared for c in agents.values())


def test_per_role_override_creates_separate_client(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")  # 仅构造，不真实调用
    monkeypatch.setenv("SOLO_CEO_MODEL", "deepseek-chat")
    agents, shared = get_role_clients(factory=lambda: get_replay_client(["x"]))
    assert agents["ceo"] is not shared          # CEO 独立 client
    assert agents["cto"] is shared              # 未配置的角色仍共享
    assert agents["pm"] is shared
