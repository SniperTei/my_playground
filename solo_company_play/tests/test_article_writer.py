"""Article writer: LLM writes real markdown when an article is published."""

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from solo_company.finance.ledger import Ledger
from solo_company.scenarios.base import Decision
from solo_company.scenarios.content.scenario import ContentScenario
from solo_company.scenarios.content.writer import make_llm_writer


def test_writer_saves_markdown(tmp_path):
    fake = GenericFakeChatModel(messages=iter([AIMessage(content="# AI 工具测评\n\n正文第一段。\n\n正文第二段。")]))
    writer = make_llm_writer(fake, tmp_path / "contents")
    path = writer({"ref": "c1-01", "topic": "AI工具", "day": 1, "quality": 5483.0, "cost": 100})
    text = path.read_text(encoding="utf-8")
    assert "ref: c1-01" in text and "topic: AI工具" in text
    assert "# AI 工具测评" in text and "正文第一段。" in text


def test_writer_degrades_gracefully(tmp_path):
    class Boom:
        def invoke(self, _msgs):
            raise RuntimeError("api down")

    writer = make_llm_writer(Boom(), tmp_path / "contents")
    path = writer({"ref": "c2-01", "topic": "游戏娱乐", "day": 2, "quality": 100.0, "cost": 100})
    assert "生成失败" in path.read_text(encoding="utf-8")


def test_scenario_execute_invokes_writer(tmp_path):
    led = Ledger(tmp_path / "l.db", initial_capital=10000)
    sc = ContentScenario({"seed": 7})
    sc.setup(led)
    fake = GenericFakeChatModel(messages=iter([AIMessage(content="# 测试标题\n\n正文。")]))
    sc.set_article_writer(make_llm_writer(fake, tmp_path / "contents"))

    result = sc.execute(Decision("produce_article", {"topic": "AI工具"}, "r", "employee1"), led, day=1)
    assert "正文已生成" in result["summary"]
    saved = tmp_path / "contents" / "c1-01.md"
    assert saved.is_file()
    # ledger flow unaffected
    assert len(led.open_positions("content")) == 1
    assert led.balance("cash") == 10000
