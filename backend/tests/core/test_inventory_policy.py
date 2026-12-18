from __future__ import annotations

import itertools
import math

import pytest

from app.core.demand_dist import DemandDistribution, normal_loss, z_for_service_level
from app.core.inventory_policy import (
    abc_classify,
    coefficient_of_variation,
    safety_stock,
    service_level_for,
    stock_policy,
    xyz_classify,
)
from app.core.supplier_stats import DeliveryRecord, supplier_stats


def test_abc_by_cumulative_revenue_share() -> None:
    revenue = {"a": 500.0, "b": 300.0, "c": 100.0, "d": 60.0, "e": 30.0, "f": 10.0, "z": 0.0}
    classes = abc_classify(revenue)
    # cumulative before: a 0, b .5, c .8, d .9, e .96, f .99
    assert classes == {"a": "A", "b": "A", "c": "B", "d": "B", "e": "C", "f": "C", "z": "C"}


def test_abc_handles_all_zero_and_single_item() -> None:
    assert abc_classify({"x": 0.0, "y": 0.0}) == {"x": "C", "y": "C"}
    assert abc_classify({"only": 10.0}) == {"only": "A"}


def test_cv_uses_weekly_blocks() -> None:
    steady = [10.0] * 70
    assert coefficient_of_variation(steady) == pytest.approx(0.0)
    lumpy = ([0.0] * 7 + [70.0] * 7) * 5
    cv = coefficient_of_variation(lumpy)
    assert cv is not None and cv > 0.9
    assert coefficient_of_variation([0.0] * 70) is None
    assert coefficient_of_variation([1.0] * 10) is None  # fewer than two weeks


def test_xyz_thresholds() -> None:
    assert xyz_classify({"a": 0.2, "b": 0.5, "c": 0.99, "d": 1.0, "e": None}) == {
        "a": "X",
        "b": "Y",
        "c": "Y",
        "d": "Z",
        "e": "Z",
    }


def test_service_level_lookup_with_override() -> None:
    assert service_level_for("A", "X") == 0.98
    assert service_level_for("C", "Z") == 0.90
    assert service_level_for("A", "X", {"AX": 0.99}) == 0.99
    assert service_level_for("B", "Y", {"AX": 0.99}) == 0.95  # falls back to default


def test_safety_stock_formula() -> None:
    z = z_for_service_level(0.95)
    ss = safety_stock(z, daily_mean=10, daily_std=4, lead_time_mean=5, lead_time_std=2)
    assert ss == pytest.approx(z * math.sqrt(5 * 16 + 100 * 4))
    # No lead-time variability: only demand noise remains.
    assert safety_stock(z, 10, 4, 5, 0) == pytest.approx(z * 4 * math.sqrt(5))
    # Deterministic demand: only lead-time noise remains.
    assert safety_stock(z, 10, 0, 5, 2) == pytest.approx(z * 20)
    with pytest.raises(ValueError):
        safety_stock(z, -1, 1, 1, 1)


def test_safety_stock_grows_with_service_level_and_lead_time_spread() -> None:
    low = stock_policy(10, 4, 5, 1, 0.90)
    high = stock_policy(10, 4, 5, 1, 0.98)
    spread = stock_policy(10, 4, 5, 3, 0.90)
    assert high.safety_stock > low.safety_stock
    assert spread.safety_stock > low.safety_stock


def test_reorder_point_and_target() -> None:
    p = stock_policy(daily_mean=4, daily_std=2, lead_time_mean=3, lead_time_std=1,
                     service_level=0.95, review_period_days=7)  # fmt: skip
    assert p.reorder_point == pytest.approx(12 + p.safety_stock)
    assert p.cover_days == 10
    assert p.target_stock == pytest.approx(40 + p.z * math.sqrt(10 * 4 + 16 * 1))
    assert p.target_stock > p.reorder_point


def test_zero_demand_policy_is_zero() -> None:
    p = stock_policy(0, 0, 5, 2, 0.95)
    assert p.safety_stock == 0 and p.reorder_point == 0 and p.target_stock == 0


def test_invalid_service_level() -> None:
    with pytest.raises(ValueError):
        z_for_service_level(1.0)


def test_normal_loss_known_values() -> None:
    assert normal_loss(0.0) == pytest.approx(0.398942, abs=1e-5)
    assert normal_loss(1.0) == pytest.approx(0.083315, abs=1e-5)


@pytest.mark.parametrize("mean,std", [(2.0, 1.5), (5.0, 4.0), (12.0, 3.0), (80.0, 15.0)])
def test_demand_distribution_identities(mean: float, std: float) -> None:
    d = DemandDistribution.of(mean, std)
    assert d.expected_shortage(0) == pytest.approx(mean, rel=1e-6)
    # E[min(D, L)] + E[(D − L)+] = E[D]
    for level in (0.0, mean / 2, mean, 2 * mean):
        assert d.expected_sales(level) + d.expected_shortage(level) == pytest.approx(mean)
        assert d.expected_leftover(level) >= 0
    # Shortage falls as stock rises; P(D >= k) is non-increasing.
    shortages = [d.expected_shortage(x) for x in range(0, int(3 * mean) + 5)]
    assert all(a >= b - 1e-12 for a, b in itertools.pairwise(shortages))
    probs = [d.prob_at_least(k) for k in range(0, int(3 * mean) + 5)]
    assert all(a >= b - 1e-12 for a, b in itertools.pairwise(probs))


def test_small_means_use_discrete_distribution() -> None:
    d = DemandDistribution.of(0.5, math.sqrt(0.5))  # Poisson(0.5)
    assert d.is_discrete
    assert d.prob_at_least(1) == pytest.approx(1 - math.exp(-0.5), rel=1e-6)
    assert not DemandDistribution.of(100, 10).is_discrete


def test_supplier_stats_measured_lead_time() -> None:
    history = [DeliveryRecord(lt, 3, 10, 10) for lt in (3, 4, 3, 7, 3, 3, 4, 3, 8, 3)]
    s = supplier_stats(history, promised_days=3)
    assert 3.4 < s.lead_time_mean < 4.3
    assert s.lead_time_std > 1.0
    assert s.p_late > 0.2
    assert s.mean_delay_when_late > 1.0
    assert s.fill_rate == 1.0


def test_supplier_without_history_uses_promise_with_default_spread() -> None:
    s = supplier_stats([], promised_days=5)
    assert s.deliveries == 0
    assert s.lead_time_mean == pytest.approx(5)
    assert s.lead_time_std == pytest.approx(1.5)
    assert s.p_late == pytest.approx(0.25)
    assert s.fill_rate == 1.0


def test_supplier_partial_fills_and_short_dated() -> None:
    history = [
        DeliveryRecord(2, 2, 100, 60),
        DeliveryRecord(2, 2, 100, 80, short_dated=True),
        DeliveryRecord(None, 2, 50, 0),
    ]
    s = supplier_stats(history, promised_days=2)
    assert s.fill_rate == pytest.approx(140 / 250)
    assert s.short_dated_rate == pytest.approx(0.5)
    assert s.deliveries == 2
