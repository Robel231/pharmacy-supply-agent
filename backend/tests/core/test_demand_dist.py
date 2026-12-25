from __future__ import annotations

import itertools

import pytest

from app.core.demand_dist import DemandDistribution


@pytest.mark.parametrize(("mean", "std"), [(0.05, 0.3), (2.0, 1.0), (4.0, 5.5), (29.0, 9.0)])
def test_expected_shortage_is_the_sum_over_every_demand(mean: float, std: float) -> None:
    """The lookup table must give Σ (k − level)+ · P(D = k), between whole units as well."""
    dist = DemandDistribution.of(mean, std)
    assert dist._pmf is not None
    for level in (-2.0, 0.0, 0.4, 1.0, 3.7, mean, 17.25, 60.0, 1000.0):
        served = sum(min(k, level) * p for k, p in enumerate(dist._pmf))
        assert dist.expected_shortage(level) == pytest.approx(max(0.0, mean - served), abs=1e-9)


def test_expected_shortage_falls_with_stock_and_never_below_zero() -> None:
    dist = DemandDistribution.of(6.0, 4.0)
    losses = [dist.expected_shortage(level / 2) for level in range(120)]
    assert all(a >= b >= 0.0 for a, b in itertools.pairwise(losses))
