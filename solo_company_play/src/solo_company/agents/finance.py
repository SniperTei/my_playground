"""finance_agent: verify -> record via ledger tools -> analyze & report."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool

from ..finance.reports import save_daily_report
from ..state import CompanyState
from .base import bind_tools_safe, run_agent_loop


def make_finance_node(llm, company_settings, ledger, reports_dir: str | Path) -> Any:
    def node(state: CompanyState) -> dict:
        day = state.get("day", 0)
        exec_r = state.get("execution_result") or {}
        settle_r = state.get("settlement_result") or {}
        sys_text = _template().render(
            day=day,
            execution_result=json.dumps(exec_r, ensure_ascii=False, indent=1, default=str),
            settlement_result=json.dumps(settle_r, ensure_ascii=False, indent=1, default=str),
        )

        # tools built per-invocation as closures over current state
        @tool
        def get_balance(account: str) -> str:
            """查询指定科目的当前余额。account: 科目名，如 cash / content_income / production_expense。"""
            try:
                return f"{account}: {ledger.balance(account):.2f}"
            except Exception as exc:
                return f"查询失败：{exc}"

        @tool
        def record_transaction(ref_id: str, day: int, memo: str, lines_json: str) -> str:
            """把一笔复核过的分录入账。lines_json: JSON 数组字符串，元素为 [科目, 借方金额, 贷方金额]，借贷恰有一侧大于 0。"""
            try:
                lines = json.loads(lines_json)
                txn_id = ledger.post(ref_id, day, memo, lines)
                if txn_id is None:
                    return f"ref_id={ref_id} 已存在，幂等跳过。"
                return f"已入账 ref_id={ref_id} (txn#{txn_id})。"
            except Exception as exc:
                return f"入账失败：{exc}"

        @tool
        def save_report(day: int, analysis: str) -> str:
            """保存当日经营报告。day: 营业日序号；analysis: 经营分析文字（≤200 字）。"""
            path = _save(day, analysis)
            return f"报告已保存：{path}"

        def _save(rep_day: int, analysis: str) -> Path:
            return save_daily_report(
                reports_dir,
                rep_day,
                (exec_r or {}).get("decision"),
                exec_r,
                settle_r,
                ledger,
                analysis,
            )

        tools = [get_balance, record_transaction, save_report]
        bound = bind_tools_safe(llm, tools)
        messages = [SystemMessage(content=sys_text), HumanMessage(content="请开始今日财务处理：先核对、再入账、最后保存报告。")]
        out, captures, final_text, tokens = run_agent_loop(
            bound,
            messages,
            tool_impls={t.name: t.invoke for t in tools},
            max_iters=company_settings.max_tool_iterations + 2,
        )

        # --- safety nets (idempotent): post anything the LLM missed, save report anyway ---
        for p in (exec_r.get("postings") or []) + (settle_r.get("postings") or []):
            if not ledger.has_ref(p["ref_id"]):
                ledger.post(p["ref_id"], p["day"], p["memo"], p["lines"])
        if "save_report" not in captures:
            _save(day, final_text)

        return {
            "finance_messages": out,
            "finance_report": final_text,
            "tokens_used": tokens,  # add-reducer
            "day_tokens": state.get("day_tokens", 0) + tokens,  # plain key, absolute
        }

    def _template():
        from jinja2 import Environment, PackageLoader

        env = Environment(loader=PackageLoader("solo_company", "prompts"))
        return env.get_template("finance_system.j2")

    return node
