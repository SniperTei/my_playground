"""Direction scenario: phase routing, board lifecycle, decision doc."""

import json

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from solo_company.config import CompanySettings
from solo_company.finance.ledger import Ledger
from solo_company.graph import build_company_graph
from solo_company.scenarios.base import Decision
from solo_company.scenarios.direction.scenario import DirectionScenario


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # context.md lookup + relative workdir
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = DirectionScenario({"workdir": tmp_path / "direction"})
    sc.set_horizon(3)
    sc.setup(led)
    return sc, led


def _d(action, **params):
    return Decision(action=action, params=params, rationale="test", submitted_by="employee1")


SHORTLIST = [
    {"name": "AI工具站", "pitch": "做垂直AI工具，SEO获客"},
    {"name": "内容矩阵", "pitch": "自媒体内容变现"},
    {"name": "外包接单", "pitch": "技术服务外包"},
]


def test_shortlist_rules(env):
    sc, led = env
    ok, _ = sc.validate(_d("shortlist", candidates=SHORTLIST), led)
    assert ok
    assert not sc.validate(_d("shortlist", candidates=SHORTLIST[:1]), led)[0]  # too few
    sc.execute(_d("shortlist", candidates=SHORTLIST), led, day=1)
    board = sc._board(led)
    assert len(board["alive"]) == 3
    assert not sc.validate(_d("shortlist", candidates=SHORTLIST), led)[0]  # no re-shortlist


def test_eliminate_rules(env):
    sc, led = env
    sc.execute(_d("shortlist", candidates=SHORTLIST), led, day=1)
    ok, _ = sc.validate(_d("eliminate", cut=["外包接单"], reason="不可规模化"), led)
    assert ok
    assert not sc.validate(_d("eliminate", cut=["不存在"], reason="x"), led)[0]
    assert not sc.validate(_d("eliminate", cut=["AI工具站", "内容矩阵", "外包接单"], reason="全砍"), led)[0]
    sc.execute(_d("eliminate", cut=["外包接单"], reason="不可规模化"), led, day=2)
    board = sc._board(led)
    assert len(board["alive"]) == 2 and len(board["cut"]) == 1
    assert board["cut"][0]["cut_reason"] == "不可规模化"


def test_choose_and_decision_doc(env):
    sc, led = env
    sc.execute(_d("shortlist", candidates=SHORTLIST), led, day=1)
    sc.execute(_d("eliminate", cut=["外包接单"], reason="不可规模化"), led, day=2)
    ok, _ = sc.validate(
        _d("choose", direction="AI工具站", rationale_detail="匹配背景", first_steps=["s1", "s2", "s3"]), led
    )
    assert ok
    sc.execute(_d("choose", direction="AI工具站", rationale_detail="匹配背景", first_steps=["s1", "s2", "s3"]), led, day=3)

    board = sc._board(led)
    alive = board["alive"]
    assert len(alive) == 1 and alive[0]["name"] == "AI工具站" and alive[0]["chosen"]
    decision = sc.workdir / "decision.md"
    assert decision.is_file()
    text = decision.read_text(encoding="utf-8")
    assert "AI工具站" in text and "s1" in text and "不可规模化" in text
    board_md = (sc.workdir / "board.md").read_text(encoding="utf-8")
    assert "已定方向" in board_md


def test_choose_requires_steps(env):
    sc, led = env
    sc.execute(_d("shortlist", candidates=SHORTLIST), led, day=1)
    assert not sc.validate(_d("choose", direction="AI工具站", rationale_detail="x", first_steps=["s1"]), led)[0]


def test_choose_before_shortlist_rejected(env):
    sc, led = env
    assert not sc.validate(_d("choose", direction="x", rationale_detail="x", first_steps=["s1", "s2", "s3"]), led)[0]


def _msg(content="", **tool_call):
    if tool_call:
        return AIMessage(content=content, tool_calls=[{"type": "tool_call", **tool_call}])
    return AIMessage(content=content)


def test_direction_e2e_three_days(tmp_path):
    """D1 shortlist -> D2 eliminate -> D3 choose, via the unchanged graph."""
    led = Ledger(tmp_path / "ledger.db", initial_capital=10000)
    sc = DirectionScenario({"workdir": tmp_path / "direction"})
    sc.set_horizon(3)
    sc.setup(led)

    def day(action_args, tag):
        return [
            _msg(f"D{tag} 我的看法是……"),
            _msg("", name="submit_decision", args=action_args, id=f"call_{tag}"),
            _msg("", name="get_balance", args={"account": "cash"}, id=f"bal_{tag}"),
            _msg(f"D{tag} 处理完成。"),
        ]

    fake = GenericFakeChatModel(
        messages=iter(
            day({"action": "shortlist", "params": {"candidates": SHORTLIST}, "rationale": "发散"}, 1)
            + day({"action": "eliminate", "params": {"cut": ["外包接单"], "reason": "不可规模化"}, "rationale": "收敛"}, 2)
            + day(
                {
                    "action": "choose",
                    "params": {"direction": "AI工具站", "rationale_detail": "匹配", "first_steps": ["a", "b", "c"]},
                    "rationale": "定稿",
                },
                3,
            )
        )
    )
    graph = build_company_graph(
        sc, {s: fake for s in ("employee0", "employee1", "finance")}, CompanySettings(), led,
        reports_dir=tmp_path / "reports",
    )
    final = graph.invoke(
        {
            "scenario_id": "direction", "total_days": 3, "day": 0, "round_count": 0,
            "tokens_used": 0, "day_tokens": 0, "budget_exceeded": False,
            "discussion": [], "finance_messages": [],
        },
        {"recursion_limit": 60},
    )
    assert final["day"] == 3
    assert final["execution_result"].get("direction") == "AI工具站"
    assert (tmp_path / "direction" / "decision.md").is_file()
    d, c = led.trial_balance()
    assert d == c  # bootstrap only
