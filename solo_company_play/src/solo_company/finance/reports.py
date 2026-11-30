"""Markdown daily reports + cumulative P&L, written to data/reports/."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .ledger import Ledger


def _fmt_result(result: dict[str, Any] | None) -> str:
    if not result:
        return "（无）"
    summary = result.get("summary", "")
    postings = result.get("postings") or []
    if not postings:
        return summary or "（无分录）"
    lines = [summary]
    for p in postings:
        legs = "，".join(f"{a} 借{d:.2f}" if d else f"{a} 贷{c:.2f}" for a, d, c in p["lines"])
        lines.append(f"  - [{p['ref_id']}] {p['memo']}：{legs}")
    return "\n".join(lines)


def save_daily_report(
    reports_dir: str | Path,
    day: int,
    decision: dict[str, Any] | None,
    execution: dict[str, Any] | None,
    settlement: dict[str, Any] | None,
    ledger: Ledger,
    analysis: str,
) -> Path:
    reports_dir = Path(reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    balances = ledger.balances()
    pnl = ledger.pnl()
    trial = ledger.trial_balance()
    decision_text = (
        f"`{decision['action']}` params=`{json.dumps(decision.get('params', {}), ensure_ascii=False)}`\n\n> {decision.get('rationale', '')}"
        if decision
        else "（无）"
    )
    content = f"""# 营业日 D{day} 报告

## 当日决策
{decision_text}

## 执行结果
{_fmt_result(execution)}

## 结算结果
{_fmt_result(settlement)}

## 科目余额
| 科目 | 余额 |
|---|---|
""" + "\n".join(f"| {k} | {v:.2f} |" for k, v in sorted(balances.items())) + f"""

## 试算平衡
借方合计 {trial[0]:.2f} / 贷方合计 {trial[1]:.2f}（差 {trial[0] - trial[1]:.2f}）

## 累计损益
收入 {pnl['income']:.2f} − 费用 {pnl['expense']:.2f} = **净收益 {pnl['net']:.2f}**

## 财务分析（finance_agent）
{analysis or "（finance_agent 未产出分析）"}
"""
    path = reports_dir / f"day_{day:03d}.md"
    path.write_text(content, encoding="utf-8")
    return path


def cumulative_pnl_text(ledger: Ledger) -> str:
    pnl = ledger.pnl()
    balances = ledger.balances()
    trial = ledger.trial_balance()
    assets = sum(v for k, v in balances.items() if ledger.accounts()[k] == "asset")
    lines = [
        f"累计收入 {pnl['income']:.2f}｜累计费用 {pnl['expense']:.2f}｜净收益 {pnl['net']:.2f}",
        f"资产合计 {assets:.2f}｜试算平衡 借 {trial[0]:.2f} = 贷 {trial[1]:.2f}",
    ]
    return "\n".join(lines)
