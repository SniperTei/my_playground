"""决策提取（regex → LLM 兜底）、动作校验、确定性执行器。

Agent 无写权限：讨论产出只是 pending 决策，用户确认后才由
EXECUTORS 确定性执行；涉钱动作走 ledger（幂等 ref_id）。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .ledger import Ledger

ACTIONS = (
    "set_price",
    "build_feature",
    "marketing_seo",
    "pause_product",
    "book_expense",
    "record_revenue",
    "no_op",
)

# 各动作要求的 params 字段（no_op 无要求）
PARAM_SPECS: dict[str, set[str]] = {
    "set_price": {"product", "price"},
    "build_feature": {"product", "feature"},
    "marketing_seo": {"product"},
    "pause_product": {"product"},
    "book_expense": {"amount"},
    "record_revenue": {"amount"},
    "no_op": set(),
}

# LLM 常见的同义键 → 规范键（如 price_cny → price）
PARAM_ALIASES: dict[str, tuple[str, ...]] = {
    "price": ("price", "price_cny", "price_usd", "price_rmb", "unit_price"),
    "feature": ("feature", "scope", "description", "item"),
    "amount": ("amount", "amount_cny", "amount_usd", "amount_rmb", "cost"),
    "product": ("product", "product_name", "target"),
}


def _normalize_params(params: dict) -> dict:
    canon = dict(params)
    for canonical, aliases in PARAM_ALIASES.items():
        for alias in aliases:
            if alias in params and canonical not in canon:
                canon[canonical] = params[alias]
                break
    return canon

DECISION_RE = re.compile(r"DECISION\s*:?\s*(\[.*\]|\{.*\})", re.DOTALL)


class DecisionError(ValueError):
    pass


# ---------------------------------------------------------------- 校验


def validate_decision(raw: dict[str, Any]) -> dict[str, Any]:
    """硬卡动作空间与 params 形状。返回规范化后的决策 dict。"""
    action = raw.get("action")
    if action not in ACTIONS:
        raise DecisionError(f"非法 action: {action!r}，合法枚举 {ACTIONS}")
    params = raw.get("params") or {}
    if not isinstance(params, dict):
        raise DecisionError(f"params 必须是对象: {params!r}")
    params = _normalize_params(params)
    missing = PARAM_SPECS[action] - set(params)
    if missing:
        raise DecisionError(f"{action} 缺少 params 字段: {missing}")
    if action in ("book_expense", "record_revenue"):
        try:
            amount = float(params["amount"])
        except (TypeError, ValueError):
            raise DecisionError(f"{action}.amount 必须是数字: {params['amount']!r}")
        if amount <= 0:
            raise DecisionError(f"{action}.amount 必须为正数: {amount}")
        params["amount"] = round(amount, 2)
    if action == "set_price":
        try:
            params["price"] = round(float(params["price"]), 2)
        except (TypeError, ValueError):
            raise DecisionError(f"set_price.price 必须是数字: {params['price']!r}")
    return {
        "action": action,
        "params": params,
        "rationale": str(raw.get("rationale", ""))[:500],
    }


# ---------------------------------------------------------------- 提取


def extract_decisions_regex(text: str) -> list[dict] | None:
    """regex 抓 DECISION 后的 JSON 数组（或单对象）。抓不到返回 None。"""
    m = DECISION_RE.search(text)
    if not m:
        return None
    blob = m.group(1)
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        data = data.get("decisions", [data])
    if not isinstance(data, list):
        return None
    return data


async def extract_decisions_llm(client, text: str) -> list[dict] | None:
    """regex 失败后单独调一次 LLM 提取（json_object 模式）。失败返回 None。"""
    from .prompts import DECISION_EXTRACT_SYSTEM

    try:
        from autogen_core.models import UserMessage

        result = await client.create(
            [UserMessage(content=DECISION_EXTRACT_SYSTEM + "\n\n发言原文：\n" + text[-4000:], source="extractor")],
            json_output=True,
        )
        content = result.content
        if isinstance(content, list):
            content = "".join(str(c) for c in content)
        data = json.loads(content)
        decisions = data.get("decisions")
        return decisions if isinstance(decisions, list) else None
    except Exception:
        return None


async def extract_decisions(client, text: str) -> tuple[list[dict], list[str]]:
    """双通道提取。返回 (合法决策列表, 非法原因列表)。"""
    raw_list = extract_decisions_regex(text)
    channel = "regex"
    if raw_list is None:
        channel = "llm"
        raw_list = await extract_decisions_llm(client, text)
    if raw_list is None:
        return [], ["no_decision"]
    valid: list[dict] = []
    errors: list[str] = []
    for raw in raw_list:
        try:
            valid.append(validate_decision(raw))
        except DecisionError as e:
            errors.append(f"[{channel}] {e}")
    if not valid and not errors:
        return [], ["no_decision"]
    return valid, errors


# ---------------------------------------------------------------- 执行器


def _memo_of(params: dict, default: str) -> str:
    return str(params.get("memo") or default)


def execute_decision(conn, ledger: Ledger, day: int, decision_id: int,
                           action: str, params: dict) -> str:
    """确定性执行一条已确认决策。返回执行说明；不抛账务错误（幂等跳过返回提示）。"""
    ref_id = f"day-{day}-decision-{decision_id}"

    if action == "set_price":
        return (f"定价记录：{params.get('product')} 定价 {params.get('price')} 元"
                f"（{params.get('billing', '一次性')}），不涉及账务")

    if action == "build_feature":
        return f"功能规划：{params.get('product')} 新增「{params.get('feature')}」，待排期实现"

    if action == "marketing_seo":
        return f"SEO 动作：{params.get('product')} 执行「{params.get('action', '内容优化')}」"

    if action == "pause_product":
        return f"产品暂停：{params.get('product')} 暂停投入"

    if action == "book_expense":
        amount = float(params["amount"])
        account = params.get("account", "misc_expense")
        ledger.ensure_account(account, "expense")
        txn = ledger.post(
            ref_id, day=day, memo=_memo_of(params, "Agent 决策支出"),
            lines=[(account, amount, 0.0), ("cash", 0.0, amount)],
        )
        if txn is None:
            return f"支出 {amount} 元已入账过（幂等跳过）"
        return f"支出 {amount} 元入账（{account}）"

    if action == "record_revenue":
        amount = float(params["amount"])
        source = params.get("source", "产品收款")
        txn = ledger.post(
            ref_id, day=day, memo=_memo_of(params, source),
            lines=[("cash", amount, 0.0), ("product_income", 0.0, amount)],
        )
        if txn is None:
            return f"收入 {amount} 元已入账过（幂等跳过）"
        return f"真实收入 {amount} 元入账 🎉"

    if action == "no_op":
        return f"无操作：{params.get('reason', '维持现状')}"

    raise DecisionError(f"unknown action: {action}")


EXECUTORS = {
    "set_price": execute_decision,
    "build_feature": execute_decision,
    "marketing_seo": execute_decision,
    "pause_product": execute_decision,
    "book_expense": execute_decision,
    "record_revenue": execute_decision,
    "no_op": execute_decision,
}
