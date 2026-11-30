"""Content market model tests: determinism, decay, trending boost, revenue."""

import pytest

from solo_company.scenarios.content.market import ContentMarket

CFG = {
    "seed": 7,
    "rpm": 6.0,
    "base_exposure_mu": 10.0,
    "base_exposure_sigma": 0.8,
    "trending_boost": 3.0,
    "trending_topics_per_day": 3,
    "decay_half_life_days": 2,
    "lifetime_days": 7,
}


def make_market():
    return ContentMarket(CFG)


def test_trending_deterministic_and_sized():
    m1, m2 = make_market(), make_market()
    assert m1.trending(1) == m2.trending(1)
    assert m1.trending(5) == m2.trending(5)
    assert len(m1.trending(1)) == 3
    assert set(m1.trending(1)) <= set(ContentMarket.TOPICS)


def test_quality_deterministic():
    m1, m2 = make_market(), make_market()
    assert m1.draw_quality() == m2.draw_quality()
    assert m1.draw_quality() > 0


def test_decay_half_life():
    m = make_market()
    assert m.decay(2) == pytest.approx(0.5)
    assert m.decay(4) == pytest.approx(0.25)
    assert m.decay(1) > m.decay(3) > m.decay(5)


def test_exposure_lifetime_window():
    m = make_market()
    assert m.exposure(1000, "AI工具", at_day=0, publish_day=0) == 0  # publish day: no revenue
    assert m.exposure(1000, "AI工具", at_day=8, publish_day=1) > 0  # D+7: last earning day
    assert m.exposure(1000, "AI工具", at_day=9, publish_day=1) == 0  # expired
    assert m.exposure(1000, "AI工具", at_day=2, publish_day=1) > 0


def test_trending_boost_multiplier():
    m = make_market()
    trending_topic = next(iter(m.trending(1)))
    cold_topic = next(t for t in ContentMarket.TOPICS if t not in m.trending(1))
    q = 1000.0
    hot = m.exposure(q, trending_topic, at_day=1, publish_day=0)
    cold = m.exposure(q, cold_topic, at_day=1, publish_day=0)
    assert hot == pytest.approx(cold * 3.0)


def test_revenue_formula():
    m = make_market()
    trending_topic = next(iter(m.trending(1)))
    rev = m.revenue(1000.0, trending_topic, at_day=1, publish_day=0)
    expected = round(1000.0 * m.decay(1) * 3.0 / 1000 * 6.0, 2)
    assert rev == pytest.approx(expected)
