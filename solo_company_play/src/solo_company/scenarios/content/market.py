"""Content creation market simulator.

Exposure model: each published item gets a base quality drawn once from
LogNormal(mu, sigma). Daily exposure = quality * decay(age) * trending_boost.
Decay is exponential with the configured half-life over a D+1..D+7 lifetime.
Revenue = exposure / 1000 * rpm (virtual currency).
"""

from __future__ import annotations

from typing import Any


class ContentMarket:
    TOPICS = [
        "AI工具",
        "职场效率",
        "理财科普",
        "生活方式",
        "科技数码",
        "情感故事",
        "游戏娱乐",
        "健康健身",
    ]

    def __init__(self, cfg: dict[str, Any]) -> None:
        import numpy as np

        self.k = int(cfg.get("trending_topics_per_day", 3))
        self.rpm = float(cfg.get("rpm", 6.0))
        self.mu = float(cfg.get("base_exposure_mu", 10.0))
        self.sigma = float(cfg.get("base_exposure_sigma", 0.8))
        self.boost = float(cfg.get("trending_boost", 3.0))
        self.half_life = float(cfg.get("decay_half_life_days", 2))
        self.lifetime = int(cfg.get("lifetime_days", 7))
        # separate streams so trending draws never perturb quality draws
        self.trend_rng = np.random.default_rng(int(cfg.get("seed", 7)))
        self.quality_rng = np.random.default_rng(int(cfg.get("seed", 7)) + 1)
        self._trending: dict[int, set[str]] = {}

    def trending(self, day: int) -> set[str]:
        if day not in self._trending:
            picks = self.trend_rng.choice(self.TOPICS, size=min(self.k, len(self.TOPICS)), replace=False)
            self._trending[day] = {str(t) for t in picks}
        return self._trending[day]

    def draw_quality(self) -> float:
        return float(self.quality_rng.lognormal(self.mu, self.sigma))

    def decay(self, age: int) -> float:
        return 0.5 ** (age / self.half_life)

    def exposure(self, quality: float, topic: str, at_day: int, publish_day: int) -> float:
        age = at_day - publish_day
        if not 1 <= age <= self.lifetime:
            return 0.0
        b = self.boost if topic in self.trending(at_day) else 1.0
        return quality * self.decay(age) * b

    def revenue(self, quality: float, topic: str, at_day: int, publish_day: int) -> float:
        return round(self.exposure(quality, topic, at_day, publish_day) / 1000.0 * self.rpm, 2)

    def snapshot_text(self, day: int) -> tuple[str, dict[str, Any]]:
        trending = sorted(self.trending(day))
        text = (
            f"今日热点话题（命中热点的内容曝光量约提升 {self.boost:.0f} 倍）：{'、'.join(trending)}。\n"
            f"内容生命周期 {self.lifetime} 天，曝光量按半衰期 {self.half_life:.0f} 天指数衰减；"
            f"平台分成单价约 {self.rpm:.1f} 虚拟币/千次曝光。"
        )
        return text, {"trending": trending, "day": day}
