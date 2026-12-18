from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from app.core.expiry import BatchInfo, DailyDemand, assess_batches
from app.core.rebalance import AtRiskStock, BranchStock, transfer_candidates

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


def stock(branch: int, position: int, target: float, daily: float) -> BranchStock:
    return BranchStock(1, branch, position, target, daily, math.sqrt(daily), 7000)


def test_excess_transfers_only_from_stock_above_target() -> None:
    rows = [stock(1, 100, 40, 2), stock(2, 5, 50, 4), stock(3, 45, 40, 3)]
    cands = transfer_candidates(rows)
    excess = [c for c in cands if c.kind == "excess"]
    sources = {c.from_branch for c in excess}
    assert sources == {1, 3}
    from1 = next(c for c in excess if c.from_branch == 1 and c.to_branch == 2)
    assert from1.source_available == 60
    assert from1.max_units == 45  # destination need
    assert from1.value_per_unit == 0  # the optimiser values relief via the source's holding cost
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
