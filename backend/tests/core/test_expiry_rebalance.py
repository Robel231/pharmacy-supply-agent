from __future__ import annotations

import math
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.core.expiry import RESCUE_HORIZON_DAYS, BatchInfo, DailyDemand, assess_batches
from app.core.rebalance import (
    AtRiskStock,
    BranchStock,
    avoided_margin,
    transfer_candidates,
)

TODAY = date(2026, 12, 18)


def batch(
    bid: int,
    qty: int,
    days: int,
    *,
    branch: int = 1,
    supplier: int | None = 7,
    return_days_before_expiry: int | None = 60,
) -> BatchInfo:
    expiry = TODAY + timedelta(days=days)
    deadline = (
        expiry - timedelta(days=return_days_before_expiry)
        if return_days_before_expiry is not None
        else None
    )
    return BatchInfo(
        batch_id=bid,
        product_id=1,
        branch_id=branch,
        qty=qty,
        expiry_date=expiry,
        unit_cost=7000,
        unit_price=10000,
        supplier_id=supplier,
        return_deadline=deadline,
    )


def dd(mean: float) -> DailyDemand:
    return DailyDemand(mean, math.sqrt(mean * 1.2))


def test_fast_seller_is_safe() -> None:
    [a] = assess_batches([batch(1, 50, 200)], {(1, 1): dd(5)}, TODAY)
    assert a.p_sell_all > 0.99
    assert a.expected_unsold < 0.5
    assert not a.at_risk
    assert a.actions == ()


def test_slow_seller_is_at_risk_with_value() -> None:
    [a] = assess_batches([batch(1, 100, 40)], {(1, 1): dd(1)}, TODAY)
    assert a.p_sell_all < 0.01
    assert a.expected_unsold == pytest.approx(60, abs=3)
    assert a.value_at_risk == round(a.expected_unsold * 7000)
    assert a.at_risk
    assert a.actions[-1].kind == "write_off"


def test_fefo_later_batch_sells_after_earlier_ones() -> None:
    early, late = batch(1, 30, 30), batch(2, 30, 60)
    res = {a.batch_id: a for a in assess_batches([late, early], {(1, 1): dd(1)}, TODAY)}
    # ~30 units of demand in 30 days go to the early batch; the late one gets the next 30.
    assert res[1].expected_sold == pytest.approx(min(30, 30), abs=4)
    assert res[2].expected_sold < res[1].expected_sold + 1
    assert res[2].expected_unsold > 0


def test_expired_batch_can_only_be_written_off() -> None:
    [a] = assess_batches([batch(1, 10, 0)], {(1, 1): dd(5)}, TODAY)
    assert a.p_sell_all == 0.0
    assert a.expected_unsold == 10
    assert [x.kind for x in a.actions] == ["write_off"]


def test_zero_demand_means_whole_batch_unsold() -> None:
    [a] = assess_batches([batch(1, 12, 90)], {}, TODAY)
    assert a.expected_unsold == 12


def test_actions_ranked_by_value_transfer_beats_return_when_other_branch_sells() -> None:
    b = batch(1, 80, 45, return_days_before_expiry=30)
    demand = {(1, 1): dd(0.5), (1, 2): dd(6)}
    [a] = assess_batches([b], demand, TODAY, stock_by_branch={(1, 2): 0})
    kinds = [x.kind for x in a.actions]
    assert kinds[0] == "transfer"
    assert a.actions[0].detail["to_branch"] == 2
    assert "return" in kinds
    values = [x.value for x in a.actions]
    assert values == sorted(values, reverse=True)


def test_return_only_inside_window() -> None:
    open_window = batch(1, 50, 120, return_days_before_expiry=60)
    closed = batch(2, 50, 30, return_days_before_expiry=60)
    res = {a.batch_id: a for a in assess_batches([open_window, closed], {}, TODAY)}
    assert any(x.kind == "return" for x in res[1].actions)
    ret = next(x for x in res[1].actions if x.kind == "return")
    assert ret.deadline == TODAY + timedelta(days=60)
    assert ret.value == round(50 * 7000 * 0.9)
    assert all(x.kind != "return" for x in res[2].actions)


def test_discount_offered_when_markdown_sells_more() -> None:
    # ~15 of 60 sell at full price; a 30% markdown sells ~24: worth it.
    [a] = assess_batches([batch(1, 60, 30, supplier=None)], {(1, 1): dd(0.5)}, TODAY)
    kinds = [x.kind for x in a.actions]
    assert kinds[0] == "discount"
    assert a.actions[0].value > 0


def test_discount_not_offered_when_most_would_sell_anyway() -> None:
    # 28 of 40 sell at full price: the markdown given away exceeds the extra sales.
    [a] = assess_batches([batch(1, 40, 30, supplier=None)], {(1, 1): dd(1)}, TODAY)
    assert "discount" not in [x.kind for x in a.actions]


def stock(
    branch: int, position: int, target: float, daily: float, *, price: int = 10_000,
    cost: int = 7000, cover: float = 10.0, product: int = 1,
) -> BranchStock:  # fmt: skip
    return BranchStock(product, branch, position, target, daily, math.sqrt(daily), cost, price,
                       cover)  # fmt: skip


def test_excess_transfers_only_from_stock_above_target() -> None:
    rows = [stock(1, 100, 40, 2), stock(2, 5, 50, 4), stock(3, 45, 40, 3)]
    cands = transfer_candidates(rows)
    excess = [c for c in cands if c.kind == "excess"]
    sources = {c.from_branch for c in excess}
    assert sources == {1, 3}
    from1 = next(c for c in excess if c.from_branch == 1 and c.to_branch == 2)
    assert from1.source_available == 60
    assert from1.max_units == 45  # destination need
    assert from1.value_per_unit == 0  # nothing is saved at the source
    # Nothing goes to a branch already at or above target.
    assert all(c.to_branch == 2 for c in excess)


def test_no_candidates_when_nobody_has_excess() -> None:
    rows = [stock(1, 10, 40, 2), stock(2, 5, 50, 4)]
    assert transfer_candidates(rows) == []


def test_expiry_rescue_goes_where_it_sells_in_time() -> None:
    rows = [stock(1, 30, 40, 0.2), stock(2, 0, 30, 3), stock(3, 0, 1, 0.0)]
    risk = [AtRiskStock(1, 1, units=20, days_left=20, unit_cost=7000)]
    cands = [c for c in transfer_candidates(rows, risk) if c.kind == "expiry_rescue"]
    assert [c.to_branch for c in cands] == [2]
    assert 18 <= cands[0].max_units <= 20  # ~57 units of demand in 19 days, minus its own
    assert 0 < cands[0].value_per_unit <= 7000


def test_rescue_needs_time_left() -> None:
    rows = [stock(1, 30, 40, 0.2), stock(2, 0, 30, 3)]
    risk = [AtRiskStock(1, 1, units=20, days_left=1, unit_cost=7000)]
    assert [c for c in transfer_candidates(rows, risk) if c.kind == "expiry_rescue"] == []


def test_rescue_never_into_a_branch_whose_own_batch_is_expiring() -> None:
    """The backtest's oxytocin case: every branch holds far more than it sells. Branch
    0's batch is long-dated but still more than it will sell; branch 1's own batch
    expires in 84 days with 143 units it will not sell. Under FEFO branch 1 sells its
    own batch first, so stock moved there is never sold: no rescue may go there."""
    rows = [
        stock(0, 41, 1, 0.04, product=221),
        stock(1, 2, 1, 0.05, product=221),  # its 145 units minus 143 expected to expire
        stock(2, 6, 1, 0.05, product=221),
    ]
    risk = [
        AtRiskStock(221, 0, units=101, days_left=574, unit_cost=1871),
        AtRiskStock(221, 1, units=143, days_left=84, unit_cost=1871),
        AtRiskStock(221, 2, units=149, days_left=109, unit_cost=1871),
    ]
    rescues = [c for c in transfer_candidates(rows, risk) if c.kind == "expiry_rescue"]
    assert rescues == []


def test_rescue_capped_by_what_sells_after_the_destinations_own_stock() -> None:
    """A destination with its own expiring units still takes what its demand leaves:
    3 a day for 29 days is ~87 units; 60 of its own sell first, so ~27 remain."""
    rows = [stock(1, 0, 10, 0.2), stock(2, 0, 30, 3)]
    risk = [
        AtRiskStock(1, 1, units=40, days_left=30, unit_cost=7000),
        AtRiskStock(1, 2, units=60, days_left=10, unit_cost=7000),
    ]
    [c] = [c for c in transfer_candidates(rows, risk) if c.to_branch == 2]
    assert c.kind == "expiry_rescue"
    assert 20 <= c.max_units <= 30
    # Without its own at-risk units in the way, it could take (nearly) all 40.
    [free] = [c for c in transfer_candidates(rows, risk[:1]) if c.to_branch == 2]
    assert free.max_units >= 38


def test_balancing_transfer_only_when_avoided_margin_beats_its_cost() -> None:
    # Low margin (5 ETB a unit) and a small need: 40 ETB fixed + 0.50 ETB a unit is
    # more than the lost margin the move could avoid, so no candidate.
    low = [stock(1, 100, 40, 2, price=7500), stock(2, 2, 8, 0.6, price=7500)]
    assert transfer_candidates(low, handling_cost_per_unit=50, fixed_cost_per_transfer=4000) == []
    # Same shelves at a 30 ETB margin: worth it, and the candidate's size range is
    # exactly where the destination's avoided margin exceeds the cost.
    high = [stock(1, 100, 40, 2), stock(2, 2, 8, 0.6)]
    [c] = transfer_candidates(high, handling_cost_per_unit=50, fixed_cost_per_transfer=4000)
    assert c.kind == "excess" and 1 <= c.min_units <= c.max_units <= 6
    dst = high[1]
    for u in (c.min_units, c.max_units):
        assert avoided_margin(dst, u) > 4000 + 50 * u
    if c.min_units > 1:
        u = c.min_units - 1
        assert avoided_margin(dst, u) <= 4000 + 50 * u
    # Without a fixed cost even a one-unit move can pay.
    [free] = transfer_candidates(high, handling_cost_per_unit=50, fixed_cost_per_transfer=0)
    assert free.min_units == 1


def test_stock_on_order_cannot_be_given_away() -> None:
    """Found by the backtest: a branch with an empty shelf and a delivery on its way was
    asked to give units it did not have yet."""
    full, short = stock(1, 100, 40, 2), stock(2, 5, 50, 4)
    assert transfer_candidates([replace(full, on_order=100), short]) == []
    [c] = transfer_candidates([replace(full, on_order=35), short])
    assert c.source_available == 25  # 65 on the shelf, 40 of them its own target


def test_rescue_only_within_the_horizon_the_forecast_is_good_for() -> None:
    rows = [stock(1, 0, 10, 0.2), stock(2, 0, 30, 3)]
    for days, expected in ((RESCUE_HORIZON_DAYS, 1), (RESCUE_HORIZON_DAYS + 1, 0)):
        risk = [AtRiskStock(1, 1, units=20, days_left=days, unit_cost=7000)]
        assert len(transfer_candidates(rows, risk)) == expected


def test_each_batch_at_risk_is_judged_by_its_own_expiry() -> None:
    """Two batches of one product, 10 and 60 days from expiry: a branch selling one a day
    can take about nine units of the first and nearly all of the second."""
    rows = [stock(1, 0, 10, 0.1), stock(2, 0, 0, 1)]
    risk = [
        AtRiskStock(1, 1, units=30, days_left=10, unit_cost=7000),
        AtRiskStock(1, 1, units=30, days_left=60, unit_cost=7000),
    ]
    first, second = transfer_candidates(rows, risk)
    assert 6 <= first.max_units <= 9
    assert second.max_units >= 28


def test_minimum_protected_sales_applies_to_balancing_not_to_rescues() -> None:
    rows = [stock(1, 100, 40, 2), stock(2, 5, 50, 4)]
    risk = [AtRiskStock(1, 1, units=20, days_left=30, unit_cost=7000)]
    cands = transfer_candidates(rows, risk, min_protected_sales=15_000)
    assert [(c.kind, c.min_protected_sales) for c in cands] == [
        ("excess", 15_000),
        ("expiry_rescue", 0),
    ]


def test_a_transfer_far_ahead_says_from_which_day_the_plan_makes_it() -> None:
    demand = {(1, 1): DailyDemand(0.05, 0.2), (1, 2): DailyDemand(3.0, 2.0)}
    for days in (RESCUE_HORIZON_DAYS, RESCUE_HORIZON_DAYS + 30):
        batch = BatchInfo(1, 1, 1, 60, TODAY + timedelta(days=days), 7000, 9000)
        [a] = assess_batches([batch], demand, TODAY)
        [move] = [x for x in a.actions if x.kind == "transfer"]
        early = days > RESCUE_HORIZON_DAYS
        assert move.not_before == (TODAY + timedelta(days=30) if early else None)
