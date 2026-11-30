"""Stock trading scenario — second plugin, validates Scenario abstraction."""

from __future__ import annotations

from typing import Any

from ...finance.ledger import Ledger
from ..base import ActionSpace, ActionSpec, Decision, MarketSnapshot, Scenario
from ..registry import register
from .market import TICKERS, StockMarket


@register("stock")
class StockScenario(Scenario):
    id = "stock"

    def __init__(self, cfg: dict[str, Any] | None = None) -> None:
        self.market = StockMarket(dict(cfg or {}))
        self.commission_rate = float((cfg or {}).get("commission_rate", 0.001))

    def setup(self, ledger: Ledger) -> None:
        ledger.ensure_account("stock_asset", "asset")
        ledger.ensure_account("commission_expense", "expense")
        ledger.ensure_account("realized_pnl", "income")

    # ----- helpers -----
    def _held(self, ledger: Ledger, ticker: str) -> tuple[float, float]:
        """(qty, avg_cost) of open lots for ticker."""
        qty = 0.0
        basis = 0.0
        for row in ledger.open_positions("stock"):
            if row["ref"] == ticker:
                qty += row["qty"]
                basis += row["qty"] * row["unit_cost"]
        avg = basis / qty if qty > 0 else 0.0
        return qty, avg

    # ----- contract -----
    def action_space(self) -> ActionSpace:
        tickers = "、".join(f"{t}（{s['name']}，现价 {self.market.price(t):.0f}）" for t, s in TICKERS.items())
        return ActionSpace(
            description="股票模拟交易：市价成交，佣金 0.1%。事件传闻可参考但未必兑现；浮动盈亏平仓时才实现。",
            actions=[
                ActionSpec(
                    name="buy",
                    description="按今日价格买入指定数量的股票。",
                    params=f'{{"ticker": "<标的：{tickers}>", "shares": <整数股数>}}',
                    example='submit_decision(action="buy", params={"ticker": "TECH", "shares": 10}, rationale="...")',
                ),
                ActionSpec(
                    name="sell",
                    description="卖出已持有的股票（按持仓量限额，FIFO 成本）。",
                    params='{"ticker": "<标的>", "shares": <整数股数>}',
                    example='submit_decision(action="sell", params={"ticker": "TECH", "shares": 5}, rationale="...")',
                ),
                ActionSpec(
                    name="hold",
                    description="今天不交易。",
                    params="{}",
                    example='submit_decision(action="hold", params={}, rationale="...")',
                ),
            ],
        )

    def market_snapshot(self, day: int) -> MarketSnapshot:
        text, data = self.market.snapshot(day)
        return MarketSnapshot(day=day, text=text, data=data)

    def validate(self, decision: Decision, ledger: Ledger) -> tuple[bool, str]:
        if decision.action == "hold":
            return True, ""
        if decision.action not in ("buy", "sell"):
            return False, f"未知动作 {decision.action}"
        ticker = decision.params.get("ticker")
        if ticker not in TICKERS:
            return False, f"未知标的 {ticker}"
        shares = decision.params.get("shares")
        if not isinstance(shares, int) or shares <= 0:
            return False, "shares 必须是正整数"
        price = self.market.price(ticker)
        if decision.action == "buy":
            gross = shares * price
            cost = round(gross * (1 + self.commission_rate), 2)
            if ledger.balance("cash") < cost:
                return False, f"现金不足：需要 {cost:.2f}，余额 {ledger.balance('cash'):.2f}"
        else:
            held, _ = self._held(ledger, ticker)
            if held < shares:
                return False, f"持仓不足：持有 {held:.0f} 股，欲卖 {shares} 股"
        return True, ""

    def execute(self, decision: Decision, ledger: Ledger, day: int) -> dict[str, Any]:
        if decision.action == "hold":
            return {"summary": "今日不交易（hold）。", "postings": []}
        ticker = decision.params["ticker"]
        shares = int(decision.params["shares"])
        price = self.market.price(ticker)
        gross = round(shares * price, 2)
        commission = round(gross * self.commission_rate, 2)
        name = TICKERS[ticker]["name"]

        if decision.action == "buy":
            total = round(gross + commission, 2)
            pos_id = ledger.open_position("stock", ticker, qty=shares, unit_cost=price, day=day, meta={})
            return {
                "summary": f"买入 {ticker}（{name}）{shares} 股 @ {price:.2f}，佣金 {commission:.2f}，合计流出 {total:.2f}。",
                "postings": [
                    {
                        "ref_id": f"stock:d{day}:buy:{ticker}:{pos_id}",
                        "day": day,
                        "memo": f"买入 {ticker} {shares} 股 @ {price:.2f}",
                        "lines": [["stock_asset", gross, 0], ["commission_expense", commission, 0], ["cash", 0, total]],
                    }
                ],
            }
        # sell
        net = round(gross - commission, 2)
        basis = ledger.reduce_positions_fifo("stock", ticker, shares, day)
        realized = round(net - basis, 2)
        lines = [["cash", net, 0], ["stock_asset", 0, basis]]
        if realized >= 0:
            lines.append(["realized_pnl", 0, realized])
        else:
            lines.append(["realized_pnl", -realized, 0])
        return {
            "summary": f"卖出 {ticker}（{name}）{shares} 股 @ {price:.2f}，净入 {net:.2f}，成本 {basis:.2f}，已实现盈亏 {realized:+.2f}。",
            "postings": [
                {
                    "ref_id": f"stock:d{day}:sell:{ticker}:{shares}",
                    "day": day,
                    "memo": f"卖出 {ticker} {shares} 股 @ {price:.2f}，已实现盈亏 {realized:+.2f}",
                    "lines": lines,
                }
            ],
            "realized": realized,
        }

    def settle(self, day: int, ledger: Ledger) -> dict[str, Any]:
        """Mark-to-market at close; no cash movements (unrealized)."""
        lines = []
        market_value = 0.0
        unrealized = 0.0
        for ticker, spec in TICKERS.items():
            qty, avg = self._held(ledger, ticker)
            if qty <= 0:
                continue
            price = self.market.price(ticker)
            value = round(qty * price, 2)
            pnl = round((price - avg) * qty, 2)
            market_value += value
            unrealized += pnl
            lines.append(f"{ticker} {spec['name']}: {qty:.0f} 股 × {price:.2f} = {value:.2f}（浮动 {pnl:+.2f}）")
        cash = ledger.balance("cash")
        summary = (
            f"D{day} 收盘重估：现金 {cash:.2f}，持仓市值 {market_value:.2f}，"
            f"总权益 {cash + market_value:.2f}，浮动盈亏 {unrealized:+.2f}（平仓前不入账）。"
        )
        if lines:
            summary += "；" + "；".join(lines)
        return {"summary": summary, "postings": [], "market_value": round(market_value, 2), "unrealized": round(unrealized, 2)}

    def position_summary(self, ledger: Ledger) -> str:
        rows = [t for t in TICKERS if self._held(ledger, t)[0] > 0]
        if not rows:
            return "- 持仓：空仓"
        out = ["- 持仓："]
        for ticker in rows:
            qty, avg = self._held(ledger, ticker)
            price = self.market.price(ticker)
            out.append(
                f"  - {ticker} {TICKERS[ticker]['name']}: {qty:.0f} 股 @ 均价 {avg:.2f}，现价 {price:.2f}，浮动 {(price - avg) * qty:+.2f}"
            )
        return "\n".join(out)
