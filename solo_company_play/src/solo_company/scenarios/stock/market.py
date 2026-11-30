"""Stock market simulator: geometric Brownian motion + event shocks.

Narratives are template-generated (no LLM). Events for day N+1 are
pre-generated during snapshot(N) and leaked into the snapshot as
"market rumors" so the agents have information to analyze.
"""

from __future__ import annotations

import math
from typing import Any

TICKERS: dict[str, dict[str, Any]] = {
    "TECH": {"name": "智芯科技", "price0": 100.0, "drift": 0.010, "vol": 0.030},
    "ENERGY": {"name": "远洋能源", "price0": 50.0, "drift": 0.005, "vol": 0.040},
    "STABLE": {"name": "公用事业基金", "price0": 20.0, "drift": 0.003, "vol": 0.008},
}


class StockMarket:
    def __init__(self, cfg: dict[str, Any]) -> None:
        import numpy as np

        self.cfg = cfg
        self.rng = np.random.default_rng(int(cfg.get("seed", 11)))
        self.gbm_rng = np.random.default_rng(int(cfg.get("seed", 11)) + 1)
        self.event_prob = float(cfg.get("event_prob", 0.15))
        self.event_impact = tuple(cfg.get("event_impact", [0.05, 0.15]))
        self.prices: dict[str, float] = {t: float(spec["price0"]) for t, spec in TICKERS.items()}
        self.prev_close: dict[str, float] = dict(self.prices)
        # events keyed by the day they hit: {day: {ticker: (direction, impact)}}
        self.pending: dict[int, dict[str, tuple[int, float]]] = {}

    def price(self, ticker: str) -> float:
        return round(self.prices[ticker], 2)

    # ----- internals -----
    def _step(self, ticker: str) -> None:
        spec = TICKERS[ticker]
        z = self.gbm_rng.normal()
        dt = 1.0
        growth = math.exp((spec["drift"] - 0.5 * spec["vol"] ** 2) * dt + spec["vol"] * math.sqrt(dt) * z)
        self.prices[ticker] = self.prices[ticker] * growth

    def _plan_events(self, day: int) -> dict[str, tuple[int, float]]:
        events: dict[str, tuple[int, float]] = {}
        for ticker in TICKERS:
            if self.rng.random() < self.event_prob:
                impact = float(self.rng.uniform(*self.event_impact))
                direction = 1 if self.rng.random() < 0.5 else -1
                events[ticker] = (direction, impact)
        if events:
            self.pending[day] = events
        return events

    # ----- public -----
    def snapshot(self, day: int) -> tuple[str, dict[str, Any]]:
        self.prev_close = dict(self.prices)
        events_today = self.pending.pop(day, {})
        if day > 1:
            for ticker in TICKERS:
                self._step(ticker)
        for ticker, (direction, impact) in events_today.items():
            self.prices[ticker] *= 1 + direction * impact

        rows = []
        for ticker, spec in TICKERS.items():
            price = self.prices[ticker]
            chg = (price / self.prev_close[ticker] - 1) * 100
            rows.append((ticker, spec["name"], price, chg))

        hints: list[str] = []
        tomorrow = self._plan_events(day + 1)
        for ticker, (direction, impact) in sorted(tomorrow.items()):
            direction_word = "利好" if direction > 0 else "利空"
            hints.append(f"传闻：{TICKERS[ticker]['name']}（{ticker}）明日或现重大{direction_word}，预计影响约 {impact * 100:.0f}%")

        lines = ["今日行情（开盘价即收盘价，市价成交）："]
        for ticker, name, price, chg in rows:
            arrow = "↑" if chg > 0 else ("↓" if chg < 0 else "→")
            lines.append(f"  {ticker} {name}: {price:.2f} ({arrow}{abs(chg):.2f}%)")
        if hints:
            lines.append("市场传闻（未证实，供研判）：")
            lines.extend(f"  - {h}" for h in hints)
        else:
            lines.append("市场传闻：今日无特别消息。")
        return "\n".join(lines), {
            "prices": {t: round(p, 2) for t, p in self.prices.items()},
            "prev_close": {t: round(p, 2) for t, p in self.prev_close.items()},
            "events_today": {t: {"direction": d, "impact": round(i, 3)} for t, (d, i) in events_today.items()},
            "hints": hints,
        }
