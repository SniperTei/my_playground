"""Model config: per-slot resolution, fallback, provider sugar (no network)."""

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

from solo_company.config import AGENT_SLOTS, Settings, make_llms


def test_default_spec_fallback():
    s = Settings(models={"default": "deepseek:deepseek-chat"})
    for slot in AGENT_SLOTS:
        assert s.model_spec(slot) == "deepseek:deepseek-chat"


def test_per_slot_override():
    s = Settings(
        models={
            "default": "anthropic:claude-sonnet-4-5",
            "employee0": "deepseek:deepseek-chat",
            "finance": "qwen:qwen-plus",
        }
    )
    assert s.model_spec("employee0") == "deepseek:deepseek-chat"
    assert s.model_spec("employee1") == "anthropic:claude-sonnet-4-5"  # falls back
    assert s.model_spec("finance") == "qwen:qwen-plus"


def test_make_llms_sugar_endpoints(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-test")
    monkeypatch.setenv("GLM_API_KEY", "glm-test")
    s = Settings(models={"default": "qwen:qwen-plus", "employee0": "glm:glm-4.6"})
    llms = make_llms(s)
    qwen = llms["employee1"]
    assert type(qwen).__name__ == "ChatOpenAI"
    assert qwen.model_name == "qwen-plus"
    assert "dashscope.aliyuncs.com" in str(qwen.openai_api_base)
    glm = llms["employee0"]
    assert glm.model_name == "glm-4.6"
    assert "open.bigmodel.cn" in str(glm.openai_api_base)


def test_slash_spec_accepted(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    s = Settings(models={"default": "deepseek/deepseek-chat"})
    assert s.model_spec() == "deepseek/deepseek-chat"
    from solo_company.config import make_llm

    llm = make_llm(s.model_spec())
    assert type(llm).__name__ == "ChatDeepSeek"


def test_fake_llm_dict_shape():
    fake = GenericFakeChatModel(messages=iter([]))
    llms = {slot: fake for slot in AGENT_SLOTS}
    assert set(llms) == {"employee0", "employee1", "finance"}
