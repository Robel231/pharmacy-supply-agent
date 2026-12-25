from __future__ import annotations

import pytest

from app.core.inventory_policy import stock_policy
from app.core.stock_status import (
    OVERSTOCK_DAYS,
    daily_demand,
    days_of_cover,
    stock_status,
    stockout_risk,
)

# 10 a day, 5 days of lead time: ROP about 66, target about 145.
FAST = stock_policy(10, 4, 5, 1, 0.95)
DEAD = stock_policy(0, 0, 5, 1, 0.95)


def test_risk_at_the_reorder_point_is_one_minus_the_service_level() -> None:
    at_rop = round(FAST.reorder_point)
    assert stockout_risk(at_rop, at_rop, FAST) == pytest.approx(0.05, abs=0.01)
    # and it falls as the position grows
    risks = [stockout_risk(p, p, FAST) for p in (10, 30, 50, 70, 90)]
    assert risks == sorted(risks, reverse=True)
    assert risks[0] > 0.99 and risks[-1] < 0.005


def test_a_longer_or_less_certain_lead_time_raises_the_risk() -> None:
    slow = stock_policy(10, 4, 9, 1, 0.95)
    erratic = stock_policy(10, 4, 5, 3, 0.95)
    base = stockout_risk(70, 70, FAST)
    assert stockout_risk(70, 70, slow) > base
    assert stockout_risk(70, 70, erratic) > base


def test_an_empty_shelf_is_a_stockout_even_with_an_order_coming() -> None:
    assert stock_status(0, 200, 200, FAST) == "out"
    assert stockout_risk(0, 200, FAST) == 1.0


def test_no_demand_means_no_risk_and_any_stock_is_too_much() -> None:
    assert stockout_risk(0, 0, DEAD) == 0.0
    assert stock_status(0, 0, 0, DEAD) == "out"
    assert stock_status(5, 0, 5, DEAD) == "overstocked"
    assert days_of_cover(5, DEAD) is None


def test_status_follows_the_position_not_the_shelf() -> None:
    rop = FAST.reorder_point
    below, above = int(rop) - 1, int(rop) + 1
    assert stock_status(below, 0, below, FAST) == "below_reorder"
    # the same shelf with enough on order is fine
    assert stock_status(below, 40, below + 40, FAST) == "ok"
    # a full shelf that will mostly expire is not
    assert stock_status(200, 0, 20, FAST) == "below_reorder"
    assert stock_status(above, 0, above, FAST) == "ok"


def test_overstock_is_measured_in_days_beyond_the_target() -> None:
    limit = FAST.target_stock + OVERSTOCK_DAYS * daily_demand(FAST)
    assert stock_status(int(limit) - 1, 0, int(limit) - 1, FAST) == "ok"
    assert stock_status(int(limit) + 1, 0, int(limit) + 1, FAST) == "overstocked"


def test_days_of_cover() -> None:
    assert daily_demand(FAST) == pytest.approx(10)
    assert days_of_cover(35, FAST) == pytest.approx(3.5)
    assert days_of_cover(0, FAST) == 0
