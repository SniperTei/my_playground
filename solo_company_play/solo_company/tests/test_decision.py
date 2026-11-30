"""决策提取与动作校验测试。"""

from __future__ import annotations

import pytest

from app.decision import (
    DecisionError,
    extract_decisions,
    extract_decisions_regex,
    validate_decision,
)
from app.llm import get_replay_client


# ---------------------------------------------------------------- validate


def test_validate_ok():
    d = validate_decision({
        "action": "set_price",
        "params": {"product": "req_agent", "price": "49"},
        "rationale": "x",
    })
    assert d["params"]["price"] == 49.0


def test_validate_bad_action():
    with pytest.raises(DecisionError):
        validate_decision({"action": "hack_the_planet", "params": {}})


def test_validate_missing_params():
    with pytest.raises(DecisionError, match="缺少"):
        validate_decision({"action": "book_expense", "params": {}})


def test_validate_negative_amount():
    with pytest.raises(DecisionError, match="正数"):
        validate_decision({"action": "book_expense", "params": {"amount": -5}})


def test_validate_bad_price():
    with pytest.raises(DecisionError, match="数字"):
        validate_decision({"action": "set_price", "params": {"product": "x", "price": "贵"}})


def test_validate_alias_keys():
    """LLM 常用 price_cny / scope / amount_cny 等键 → 自动归一。"""
    d = validate_decision({
        "action": "set_price",
        "params": {"product": "req_agent", "price_cny": 19.9},
    })
    assert d["params"]["price"] == 19.9

    d = validate_decision({
        "action": "build_feature",
        "params": {"product": "req_agent", "scope": "导出鉴权"},
    })
    assert d["params"]["feature"] == "导出鉴权"

    d = validate_decision({
        "action": "book_expense",
        "params": {"amount_cny": 68, "memo": "域名"},
    })
    assert d["params"]["amount"] == 68.0


# ---------------------------------------------------------------- regex


def test_regex_array():
    text = '讨论完毕。DECISION: [{"action": "no_op", "params": {}}]'
    out = extract_decisions_regex(text)
    assert out and out[0]["action"] == "no_op"


def test_regex_single_object():
    text = 'DECISION: {"action": "pause_product", "params": {"product": "football_assistant"}}'
    out = extract_decisions_regex(text)
    assert out and out[0]["action"] == "pause_product"


def test_regex_miss():
    assert extract_decisions_regex("聊了半天没有任何结论") is None
    assert extract_decisions_regex("DECISION: 不是json") is None


# ---------------------------------------------------------------- 双通道


async def test_extract_via_llm_fallback():
    client = get_replay_client(['{"decisions": [{"action": "no_op", "params": {}, "rationale": "r"}]}'])
    valid, errors = await extract_decisions(client, "一堆没有 DECISION 标记的文字")
    assert len(valid) == 1 and valid[0]["action"] == "no_op"
    assert errors == []


async def test_extract_no_decision():
    client = get_replay_client(['{"decisions": []}'])
    valid, errors = await extract_decisions(client, "没有结论")
    assert valid == [] and errors == ["no_decision"]


async def test_extract_mixed_valid_invalid():
    text = (
        'DECISION: [{"action": "no_op", "params": {}},'
        ' {"action": "bad", "params": {}}]'
    )
    valid, errors = await extract_decisions(get_replay_client([]), text)
    assert len(valid) == 1
    assert errors and "非法 action" in errors[0]
