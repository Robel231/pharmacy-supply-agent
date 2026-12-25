from __future__ import annotations

import itertools
import math
from dataclasses import replace

import pytest

from app.core.inventory_policy import stock_policy
from app.core.optimizer import (
    LineDemand,
    PlanConfig,
    PriceTier,
    SupplierOffer,
    SupplierTerms,
    TransferCandidate,
    marginal_value_curve,
    solve_plan,
)

ETB = 100  # santim


def line(
    pid: int,
    bid: int = 1,
    *,
    daily: float = 5.0,
    position: int = 0,
    price: int = 100 * ETB,
    cost: int = 70 * ETB,
    essential: bool = False,
    lead_time: float = 3.0,
    review: float = 7.0,
    service: float = 0.95,
) -> LineDemand:
    daily_std = math.sqrt(daily * 1.5)
    pol = stock_policy(daily, daily_std, lead_time, 0.5, service, review)
    return LineDemand(
        product_id=pid,
        branch_id=bid,
        position=position,
        cover_mean=pol.cover_mean,
        cover_std=pol.cover_std,
        cover_days=pol.cover_days,
        daily_mean=daily,
        daily_std=daily_std,
        unit_price=price,
        unit_cost=cost,
        target_stock=pol.target_stock,
        reorder_point=pol.reorder_point,
        is_essential=essential,
    )


def offer(
    pid: int,
    sid: int = 1,
    *,
    pack: int = 10,
    moq: int = 1,
    price_per_pack: int = 700 * ETB,
    tiers: tuple[PriceTier, ...] = (),
    shelf: int = 540,
    lt: float = 3.0,
    p_late: float = 0.1,
    delay: float = 2.0,
) -> SupplierOffer:
    return SupplierOffer(
        product_id=pid,
        supplier_id=sid,
        pack_size=pack,
        moq_packs=moq,
        tiers=(PriceTier(moq, price_per_pack), *tiers),
        shelf_life_days=shelf,
        lead_time_mean=lt,
        lead_time_std=0.5,
        p_late=p_late,
        mean_delay_when_late=delay,
    )


def terms(*ids: int, mov: int = 0) -> list[SupplierTerms]:
    return [SupplierTerms(i, f"S{i}", mov) for i in ids]


def cfg(budget_birr: float, **kw: float) -> PlanConfig:
    return PlanConfig(budget=round(budget_birr * ETB), num_workers=1, time_limit_s=10, **kw)  # type: ignore[arg-type]


def test_buys_up_to_about_the_target_when_cash_is_plentiful() -> None:
    d = line(1, daily=5, position=0)
    plan = solve_plan([d], [offer(1)], terms(1), [], cfg(1_000_000))
    assert plan.status == "optimal"
    assert len(plan.lines) == 1
    units = plan.lines[0].units
    assert d.cover_mean <= units <= d.target_stock + 20
    assert plan.protected_sales > 0
    assert not plan.budget_binding


def test_budget_is_never_exceeded_and_scarce_cash_goes_to_best_lines() -> None:
    lines = [line(p, daily=3 + p % 4, position=0, price=(80 + 10 * p) * ETB) for p in range(1, 21)]
    offers = [offer(p, price_per_pack=(500 + 70 * p) * ETB) for p in range(1, 21)]
    plan = solve_plan(lines, offers, terms(1), [], cfg(20_000))
    assert plan.spend <= 20_000 * ETB
    assert plan.spend > 15_000 * ETB  # the cash is put to work
    assert plan.budget_binding
    assert any(d.reason == "budget" for d in plan.deferred)
    assert sum(ln.cost for ln in plan.lines) == plan.spend


def test_quantities_are_whole_packs() -> None:
    lines = [line(p, daily=2.3 * p) for p in range(1, 6)]
    offers = [offer(p, pack=12) for p in range(1, 6)]
    plan = solve_plan(lines, offers, terms(1), [], cfg(1_000_000))
    assert plan.lines
    for ln in plan.lines:
        assert ln.units == ln.packs * 12
        assert ln.cost == ln.packs * ln.price_per_pack


def test_moq_is_all_or_nothing() -> None:
    # Need is about 4 packs, MOQ is 8: buy 8 or none, never 1–7.
    d = line(1, daily=3, position=0, price=300 * ETB, cost=100 * ETB)
    plan = solve_plan([d], [offer(1, moq=8, price_per_pack=1000 * ETB)], terms(1), [], cfg(1e6))
    assert len(plan.lines) == 1
    assert plan.lines[0].packs >= 8
    assert "moq" in plan.lines[0].why.binding


def test_moq_far_beyond_demand_is_not_bought() -> None:
    d = line(1, daily=0.2, position=0)
    plan = solve_plan([d], [offer(1, moq=50)], terms(1), [], cfg(1e6))
    assert plan.lines == ()


def test_min_order_value_per_supplier_and_branch() -> None:
    # Supplier 1 is cheaper but needs a 50,000 birr order; one small line can't reach it.
    d = line(1, daily=2, position=0)
    offers = [offer(1, 1, price_per_pack=650 * ETB), offer(1, 2, price_per_pack=700 * ETB)]
    sup = [SupplierTerms(1, "Big MOV", 50_000 * ETB), SupplierTerms(2, "No MOV", 0)]
    plan = solve_plan([d], offers, sup, [], cfg(1e6))
    assert [ln.supplier_id for ln in plan.lines] == [2]
    for order in plan.orders:
        assert order.value >= order.min_order_value
    alt = {a.supplier_id: a.reason for a in plan.lines[0].why.alternatives}
    assert 1 in alt


def test_min_order_value_reached_when_enough_lines() -> None:
    lines = [line(p, daily=6, position=0) for p in range(1, 11)]
    offers = [offer(p, 1, price_per_pack=650 * ETB) for p in range(1, 11)]
    sup = [SupplierTerms(1, "MOV", 20_000 * ETB)]
    plan = solve_plan(lines, offers, sup, [], cfg(1e6))
    assert plan.orders and all(o.value >= 20_000 * ETB for o in plan.orders)


def test_order_not_placed_when_budget_below_min_order_value() -> None:
    lines = [line(p, daily=6, position=0) for p in range(1, 11)]
    offers = [offer(p, 1, price_per_pack=650 * ETB) for p in range(1, 11)]
    sup = [SupplierTerms(1, "MOV", 20_000 * ETB)]
    plan = solve_plan(lines, offers, sup, [], cfg(10_000))
    assert plan.lines == ()
    assert plan.spend == 0


def test_price_break_rounds_up_when_cheaper() -> None:
    # About 18 packs needed; 20+ packs get 15% off the whole order.
    d = line(1, daily=14, position=0, price=120 * ETB)
    o = offer(1, price_per_pack=700 * ETB, tiers=(PriceTier(20, 595 * ETB),))
    plan = solve_plan([d], [o], terms(1), [], cfg(1e6))
    ln = plan.lines[0]
    assert ln.packs >= 20
    assert ln.price_per_pack == 595 * ETB
    assert "price_break" in ln.why.binding


def test_shelf_life_cap_limits_quantity() -> None:
    # Slow line (0.3/day) from a short-dated supplier (120 days, 30-day sell-by margin):
    # at most 0.3 * 90 = 27 units in stock after the order.
    d = line(1, daily=0.3, position=4, review=60)  # long review period: wants a lot
    o = offer(1, pack=5, shelf=120, price_per_pack=300 * ETB)
    plan = solve_plan([d], [o], terms(1), [], cfg(1e6, min_sell_margin_days=30))
    assert plan.lines
    ln = plan.lines[0]
    assert d.position + ln.units <= 27
    assert d.target_stock > 27  # the cap, not the target, is what stopped it


def test_shelf_life_cap_below_moq_excludes_offer() -> None:
    d = line(1, daily=0.1, position=0)  # below its reorder point
    o = offer(1, pack=10, moq=3, shelf=150)  # cap 0.1 * 120 = 12 units < 30
    plan = solve_plan([d], [o], terms(1), [], cfg(1e6))
    assert plan.lines == ()
    assert [x.reason for x in plan.deferred] == ["shelf_life_cap"]


def test_longer_shelf_life_supplier_preferred_for_slow_movers() -> None:
    d = line(1, daily=0.4, position=0, review=30)
    offers = [
        offer(1, 1, pack=10, shelf=100, price_per_pack=680 * ETB),
        offer(1, 2, pack=10, shelf=700, price_per_pack=700 * ETB),
    ]
    plan = solve_plan([d], offers, terms(1, 2), [], cfg(1e6))
    assert [ln.supplier_id for ln in plan.lines] == [2]


def test_transfer_preferred_over_purchase_when_cheaper() -> None:
    src = line(1, 1, daily=2, position=120)  # far above its target
    dst = line(1, 2, daily=4, position=0)
    excess = int(src.position - src.target_stock)
    cand = TransferCandidate(
        product_id=1, from_branch=1, to_branch=2,
        max_units=math.ceil(dst.target_stock), source_available=excess,
        handling_cost_per_unit=50, kind="excess", value_per_unit=300,
    )  # fmt: skip
    plan = solve_plan([src, dst], [offer(1)], terms(1), [cand], cfg(1e6))
    assert plan.transfers, plan
    t = plan.transfers[0]
    assert t.from_branch == 1 and t.to_branch == 2
    assert t.units <= excess
    bought_for_dst = sum(ln.units for ln in plan.lines if ln.branch_id == 2)
    assert bought_for_dst < t.units


def test_transfer_never_takes_more_than_source_excess() -> None:
    src = line(1, 1, daily=2, position=40)
    dsts = [line(1, b, daily=6, position=0) for b in (2, 3)]
    excess = max(0, int(src.position - src.target_stock))
    cands = [TransferCandidate(1, 1, b, 60, excess, 50, "excess", 300) for b in (2, 3)]
    plan = solve_plan([src, *dsts], [offer(1)], terms(1), cands, cfg(0))
    assert sum(t.units for t in plan.transfers) <= excess


def test_zero_budget_gives_empty_plan_not_an_error() -> None:
    lines = [line(p, daily=5, position=0) for p in range(1, 4)]
    plan = solve_plan(lines, [offer(p) for p in range(1, 4)], terms(1), [], cfg(0))
    assert plan.status == "optimal"
    assert plan.lines == () and plan.spend == 0
    assert {d.reason for d in plan.deferred} == {"budget"}
    assert plan.budget_binding


def test_budget_smaller_than_any_minimum_order() -> None:
    lines = [line(p, daily=5) for p in range(1, 4)]
    offers = [offer(p, moq=5, price_per_pack=700 * ETB) for p in range(1, 4)]
    plan = solve_plan(lines, offers, terms(1), [], cfg(1_000))  # one MOQ costs 3,500
    assert plan.status == "optimal"
    assert plan.lines == ()


def test_no_offers_and_zero_demand_are_handled() -> None:
    no_offer = line(1, daily=5)
    zero = line(2, daily=0.0)
    plan = solve_plan([no_offer, zero], [offer(2)], terms(1), [], cfg(1e6))
    assert plan.lines == ()
    assert [(d.product_id, d.reason) for d in plan.deferred] == [(1, "no_offer")]


def test_reliable_supplier_preferred_when_stock_is_low() -> None:
    d = line(1, daily=8, position=5, price=150 * ETB)
    offers = [
        offer(1, 1, price_per_pack=700 * ETB, lt=3, p_late=0.6, delay=8),
        offer(1, 2, price_per_pack=705 * ETB, lt=3, p_late=0.05, delay=1),
    ]
    plan = solve_plan([d], offers, terms(1, 2), [], cfg(1e6))
    assert [ln.supplier_id for ln in plan.lines] == [2]
    alt = plan.lines[0].why.alternatives
    assert alt and alt[0].supplier_id == 1 and alt[0].reason.startswith("higher_landed_cost")


def test_cheaper_supplier_wins_when_equally_reliable() -> None:
    d = line(1, daily=8, position=5)
    offers = [offer(1, 1, price_per_pack=650 * ETB), offer(1, 2, price_per_pack=700 * ETB)]
    plan = solve_plan([d], offers, terms(1, 2), [], cfg(1e6))
    assert [ln.supplier_id for ln in plan.lines] == [1]


def test_one_supplier_per_line() -> None:
    lines = [line(p, daily=10) for p in range(1, 6)]
    offers = [offer(p, s, price_per_pack=(690 + s) * ETB) for p in range(1, 6) for s in (1, 2)]
    plan = solve_plan(lines, offers, terms(1, 2), [], cfg(1e6))
    keys = [(ln.product_id, ln.branch_id) for ln in plan.lines]
    assert len(keys) == len(set(keys))


def test_essential_medicine_wins_under_tight_budget() -> None:
    plain = line(1, daily=5, essential=False)
    essential = line(2, daily=5, essential=True)
    offers = [offer(1), offer(2)]
    plan = solve_plan([plain, essential], offers, terms(1), [], cfg(3_000))
    bought = {ln.product_id for ln in plan.lines}
    assert 2 in bought
    assert sum(ln.units for ln in plan.lines if ln.product_id == 2) >= sum(
        ln.units for ln in plan.lines if ln.product_id == 1
    )


def test_marginal_value_curve_is_non_decreasing_and_concave_ish() -> None:
    lines = [
        line(p, b, daily=1 + (p * 7 + b) % 9, position=(p * 3) % 11, price=(60 + 13 * p) * ETB)
        for p in range(1, 16)
        for b in (1, 2)
    ]
    offers = [offer(p, 1 + p % 2, price_per_pack=(400 + 60 * p) * ETB) for p in range(1, 16)]
    budgets = [0, 10_000 * ETB, 20_000 * ETB, 40_000 * ETB, 80_000 * ETB, 160_000 * ETB]
    curve = marginal_value_curve(
        lines, offers, terms(1, 2), [], cfg(0), budgets, time_limit_per_solve_s=5
    )
    assert [c.budget for c in curve] == budgets
    objs = [c.objective for c in curve]
    sales = [c.protected_sales for c in curve]
    assert all(b >= a for a, b in itertools.pairwise(objs))
    assert all(b >= a * 0.99 for a, b in itertools.pairwise(sales))
    for c in curve:
        assert c.spend <= c.budget
    # Diminishing returns: value per extra birr falls as the budget grows.
    per_birr = [
        (b.protected_sales - a.protected_sales) / (b.budget - a.budget)
        for a, b in itertools.pairwise(curve)
    ]
    assert per_birr[0] > per_birr[-1]
    assert curve[1].top_products  # the first extra cash names the products it protects


def test_plan_reports_why() -> None:
    d = line(1, daily=5, position=3)
    plan = solve_plan([d], [offer(1, 1), offer(1, 2, price_per_pack=760 * ETB)], terms(1, 2),
                      [], cfg(1e6))  # fmt: skip
    why = plan.lines[0].why
    assert why.position == 3
    assert why.need_units == math.ceil(d.target_stock - 3)
    assert why.cover_days_after is not None and why.cover_days_after > 0
    assert [a.supplier_id for a in why.alternatives] == [2]


@pytest.mark.parametrize("budget", [5_000, 50_000])
def test_spend_matches_orders(budget: int) -> None:
    lines = [line(p, b, daily=4) for p in range(1, 8) for b in (1, 2, 3)]
    plan = solve_plan(lines, [offer(p) for p in range(1, 8)], terms(1), [], cfg(budget))
    assert sum(o.value for o in plan.orders) == plan.spend <= budget * ETB


def test_transfer_fixed_cost_stops_tiny_moves() -> None:
    src = line(1, 1, daily=2, position=60)
    excess = int(src.position - src.target_stock)
    # The destination is one unit short: not worth a 400 birr trip.
    full = line(1, 2, daily=4, position=0)
    full = replace(full, position=math.floor(full.target_stock) - 1)
    cand = TransferCandidate(1, 1, 2, 5, excess, 50, "excess", 0, fixed_cost=400 * ETB)
    plan = solve_plan([src, full], [], terms(1), [cand], cfg(0))
    assert plan.transfers == ()
    # An empty destination is worth the trip.
    empty = line(1, 2, daily=4, position=0)
    need = math.ceil(empty.target_stock)
    cand = TransferCandidate(1, 1, 2, need, excess, 50, "excess", 0, fixed_cost=40 * ETB)
    plan = solve_plan([src, empty], [], terms(1), [cand], cfg(0))
    assert len(plan.transfers) == 1 and plan.transfers[0].units > 5
    assert plan.transfers[0].handling_cost == plan.transfers[0].units * 50 + 40 * ETB


def test_deep_price_break_not_taken_on_a_slow_line() -> None:
    """Holding cost grows with time on the shelf, so 25 packs at 10% off are not worth
    it for a line that sells one unit every two days, but they are for a fast mover."""
    brk = (PriceTier(25, 630 * ETB),)
    slow = line(1, daily=0.5, position=0)
    plan = solve_plan([slow], [offer(1, tiers=brk)], terms(1), [], cfg(1e6))
    assert plan.lines and plan.lines[0].packs < 25
    fast = line(2, daily=40, position=0)
    plan = solve_plan([fast], [offer(2, tiers=brk)], terms(1), [], cfg(1e6))
    assert plan.lines and plan.lines[0].packs >= 25
    assert plan.lines[0].price_per_pack == 630 * ETB
    assert "price_break" in plan.lines[0].why.binding


def test_transfer_and_purchase_combine_for_a_large_need() -> None:
    src = line(1, 1, daily=1, position=30)
    excess = int(src.position - src.target_stock)
    dst = line(1, 2, daily=12, position=0)
    cand = TransferCandidate(1, 1, 2, math.ceil(dst.target_stock), excess, 50, "excess", 0)
    plan = solve_plan([src, dst], [offer(1)], terms(1), [cand], cfg(1e6))
    moved = sum(t.units for t in plan.transfers)
    bought = sum(ln.units for ln in plan.lines if ln.branch_id == 2)
    assert 0 < moved <= excess
    assert bought > 0
    assert moved + bought >= dst.target_stock * 0.8
    assert plan.lines[0].why.position == 0  # reported against the stock before transfers


def test_gap_is_reported_and_small_when_optimal() -> None:
    lines = [line(p, b, daily=3 + p % 5) for p in range(1, 9) for b in (1, 2)]
    plan = solve_plan(lines, [offer(p) for p in range(1, 9)], terms(1), [], cfg(20_000))
    assert plan.status == "optimal"
    assert plan.gap is not None and plan.gap <= 0.002


def test_same_input_gives_the_same_plan_or_an_equally_good_one() -> None:
    """One worker in reproducible mode (the backtest) repeats a plan exactly. The live
    plan's eight workers race and stop at the first plan proven within `relative_gap` of
    the best, so on a busy machine a second run may return another plan that is as good."""
    lines = [line(p, b, daily=1 + (p * 5 + b) % 7) for p in range(1, 12) for b in (1, 2, 3)]
    offers = [
        offer(p, s, price_per_pack=(650 + 17 * s + p) * ETB) for p in range(1, 12) for s in (1, 2)
    ]
    supp = terms(1, 2, mov=3_000 * ETB)
    live = PlanConfig(budget=30_000 * ETB, time_limit_s=10)  # default workers
    exact = replace(live, num_workers=1, reproducible=True)

    a, b = (solve_plan(lines, offers, supp, [], exact) for _ in range(2))
    assert a.status == "optimal"
    assert a.lines == b.lines and a.objective == b.objective

    c, d = (solve_plan(lines, offers, supp, [], live) for _ in range(2))
    assert c.status == d.status == "optimal"
    assert c.objective == pytest.approx(d.objective, rel=2 * live.relative_gap)
    assert c.objective == pytest.approx(a.objective, rel=2 * live.relative_gap)
    assert all(o.value >= o.min_order_value for o in (*a.orders, *c.orders, *d.orders))


def test_slow_line_with_big_pack_is_bought_before_the_shelf_is_empty() -> None:
    """Found by the backtest: a pack of 100 on a line selling under one a day. The
    supplier with the cheapest unit price needs 5 packs, which would expire, so it must
    not set the reference cost; and the minimum lot's holding is paid whenever it is
    bought, so it must not stop the purchase while stock runs down."""
    d = line(1, daily=0.75, position=2, price=6 * ETB, cost=429, essential=True, lead_time=5)
    cheap_but_huge = offer(1, 1, pack=100, moq=5, price_per_pack=389 * ETB, shelf=365)
    usable = offer(1, 2, pack=100, moq=1, price_per_pack=421 * ETB, shelf=365)
    plan = solve_plan([d], [cheap_but_huge, usable], terms(1, 2), [], cfg(1e6))
    assert len(plan.lines) == 1
    assert plan.lines[0].supplier_id == 2
    assert plan.lines[0].units == 100
    # With a lot of stock already on the shelf the same pack is not bought.
    full = replace(d, position=60)
    assert solve_plan([full], [cheap_but_huge, usable], terms(1, 2), [], cfg(1e6)).lines == ()


def test_transfer_minimum_size_is_all_or_nothing() -> None:
    """A balancing transfer below its break-even size is never made: the optimiser
    moves nothing or at least `min_units`."""
    src = line(1, 1, daily=1, position=40)
    dst = line(1, 2, daily=1, position=6)
    excess = int(src.position - src.target_stock)
    cand = TransferCandidate(1, 1, 2, max_units=8, source_available=excess,
                             handling_cost_per_unit=50, fixed_cost=0, min_units=5)  # fmt: skip
    plan = solve_plan([src, dst], [], terms(1), [cand], cfg(0))
    moved = sum(t.units for t in plan.transfers)
    assert moved == 0 or 5 <= moved <= 8


# ------------------------------------------------- transfers against the purchase


def spare(pid: int, units: int = 60) -> LineDemand:
    """Branch 1 with `units` more than its own target on the shelf."""
    d = line(pid, 1, daily=2)
    return replace(d, position=math.floor(d.target_stock) + units)


def move(pid: int, to: int = 2, units: int = 60) -> TransferCandidate:
    return TransferCandidate(pid, 1, to, units, units, 50, "excess", fixed_cost=40 * ETB)


def test_transfer_skipped_when_a_purchase_does_the_job_as_well() -> None:
    """Six days of stock and a supplier three days away: the shelf never empties, so the
    move would only save a purchase the budget can afford, for 40 birr of handling."""
    dst = line(1, 2, daily=5, position=30)
    lines = [spare(1), dst]
    plan = solve_plan(lines, [offer(1, p_late=0.0)], terms(1), [move(1)], cfg(1e6))
    assert plan.transfers == ()
    assert [ln.branch_id for ln in plan.lines] == [2]
    # The same move is made when no supplier sells the product.
    alone = solve_plan(lines, [], terms(1), [move(1)], cfg(1e6))
    assert [(t.from_branch, t.to_branch) for t in alone.transfers] == [(1, 2)]


def test_transfer_chosen_when_the_shelf_empties_before_any_supplier_delivers() -> None:
    """An empty shelf and six days to the fastest supplier: the move serves those days and
    the purchase, still worth making, serves the rest."""
    dst = line(1, 2, daily=5, position=0, lead_time=6)
    offers = [offer(1, 1, lt=6), offer(1, 2, lt=9)]
    plan = solve_plan([spare(1), dst], offers, terms(1, 2), [move(1)], cfg(1e6))
    [t] = plan.transfers
    assert t.units >= 5 * 6 * 0.8  # most of the wait
    [bought] = plan.lines
    assert bought.branch_id == 2
    # The move arrives first and is credited first; together they are the whole plan.
    assert t.protected_sales > 0 and bought.protected_sales > 0
    assert t.protected_sales + bought.protected_sales == pytest.approx(plan.protected_sales, abs=2)


def test_surplus_at_the_source_is_not_a_reason_to_move_it() -> None:
    """Found by the backtest: a branch gave away months of a slow, high-margin product
    because the model counted the holding it saved and not the stockouts it risked. The
    surplus sells later where it is, so with a purchase available it stays."""
    src = replace(line(1, 1, daily=0.2, price=900 * ETB, cost=500 * ETB), position=60)
    dst = line(1, 2, daily=1, position=10, price=900 * ETB, cost=500 * ETB)
    o = offer(1, pack=5, price_per_pack=2_500 * ETB, p_late=0.0)
    plan = solve_plan([src, dst], [o], terms(1), [move(1, units=20)], cfg(1e6))
    assert plan.transfers == ()
    assert [ln.branch_id for ln in plan.lines] == [2]


def test_transfer_chosen_when_cash_is_short() -> None:
    """Neither shelf is about to empty. With cash for both lines, both are bought. With
    cash for one, the line that has a sister branch to ask gets a move first."""
    dst, other = line(1, 2, daily=5, position=20), line(2, 2, daily=5, position=20)
    lines, offers = [spare(1, 30), dst, other], [offer(1, p_late=0.0), offer(2, p_late=0.0)]
    moves = [move(1, units=30)]
    rich = solve_plan(lines, offers, terms(1), moves, cfg(1e6))
    assert rich.transfers == ()
    assert {ln.product_id for ln in rich.lines} == {1, 2}
    need = next(ln.cost for ln in rich.lines if ln.product_id == 2)
    poor = solve_plan(lines, offers, terms(1), moves, cfg(need / ETB))
    assert [(t.product_id, t.to_branch) for t in poor.transfers] == [(1, 2)]
    assert 2 in {ln.product_id for ln in poor.lines}
    assert poor.spend <= need
    without = solve_plan(lines, offers, terms(1), [], cfg(need / ETB))
    assert poor.protected_sales > without.protected_sales


def test_expiry_rescue_happens_although_a_purchase_would_fill_the_shelf() -> None:
    """The write-off avoided at the source does not depend on the destination's purchase."""
    dst = line(1, 2, daily=5, position=30)
    rescue = TransferCandidate(
        1, 1, 2, 20, 20, 50, "expiry_rescue", value_per_unit=60 * ETB, fixed_cost=40 * ETB
    )
    lines = [line(1, 1, daily=0.2, position=5), dst]
    plan = solve_plan(lines, [offer(1, p_late=0.0)], terms(1), [rescue], cfg(1e6))
    assert [(t.kind, t.units) for t in plan.transfers] == [("expiry_rescue", 20)]
    # Not when the units saved are worth less than the trip.
    cheap = replace(rescue, value_per_unit=1 * ETB)
    assert solve_plan(lines, [offer(1, p_late=0.0)], terms(1), [cheap], cfg(1e6)).transfers == ()


@pytest.mark.parametrize("budget", [0, 9_000, 25_000, 1_000_000])
def test_budget_lots_and_source_limits_hold_with_transfers(budget: int) -> None:
    lines: list[LineDemand] = []
    offers: list[SupplierOffer] = []
    moves: list[TransferCandidate] = []
    for p in range(1, 13):
        lines += [
            spare(p),
            line(p, 2, daily=2 + p % 5, position=p % 7),
            line(p, 3, daily=1 + p % 4, position=p % 5),
        ]
        offers.append(offer(p, 1 + p % 2, moq=2, lt=3 + p % 4))
        moves += [move(p, 2), move(p, 3)]
    supp = terms(1, 2, mov=4_000 * ETB)
    plan = solve_plan(lines, offers, supp, moves, cfg(budget))
    assert plan.status == "optimal"
    assert plan.transfers  # the case is about transfers and purchases together
    assert plan.spend == sum(ln.cost for ln in plan.lines) <= budget * ETB
    assert all(o.value >= 4_000 * ETB for o in plan.orders)
    assert all(ln.packs >= 2 for ln in plan.lines)
    given: dict[int, int] = {}
    for t in plan.transfers:
        given[t.product_id] = given.get(t.product_id, 0) + t.units
    assert all(units <= 60 for units in given.values())
    # A branch that gives a product away does not buy it in the same plan.
    assert not {(ln.product_id, ln.branch_id) for ln in plan.lines} & {(p, 1) for p in given}


def test_transfer_that_protects_too_little_is_not_made() -> None:
    lines = [spare(1), line(1, 2, daily=1, position=6)]
    [t] = solve_plan(lines, [], terms(1), [move(1)], cfg(0)).transfers
    ask = replace(move(1), min_protected_sales=t.protected_sales)
    assert solve_plan(lines, [], terms(1), [ask], cfg(0)).transfers == (t,)
    ask = replace(move(1), min_protected_sales=1_000_000 * ETB)
    assert solve_plan(lines, [], terms(1), [ask], cfg(0)).transfers == ()


def test_curve_with_transfers_never_goes_down() -> None:
    lines = [x for p in range(1, 9) for x in (spare(p), line(p, 2, daily=2 + p % 5, position=p))]
    offers, moves = [offer(p, lt=5) for p in range(1, 9)], [move(p) for p in range(1, 9)]
    budgets = [0, 5_000 * ETB, 10_000 * ETB, 20_000 * ETB, 60_000 * ETB]
    curve = marginal_value_curve(lines, offers, terms(1), moves, cfg(0), budgets)
    assert curve[0].spend == 0 and curve[0].protected_sales > 0  # transfers need no cash
    assert all(b.objective >= a.objective for a, b in itertools.pairwise(curve))


def test_reproducible_plan_does_not_depend_on_the_clock() -> None:
    """Stopped early by work done, not by time: the same unfinished plan both times."""
    lines = [line(p, b, daily=1 + (p * 5 + b) % 7) for p in range(1, 30) for b in (1, 2, 3)]
    offers = [
        offer(p, s, price_per_pack=(650 + 17 * s + p) * ETB) for p in range(1, 30) for s in (1, 2)
    ]
    supp = terms(1, 2, mov=9_000 * ETB)
    config = replace(cfg(60_000), reproducible=True, time_limit_s=0.5, relative_gap=0.0)
    a = solve_plan(lines, offers, supp, [], config)
    b = solve_plan(lines, offers, supp, [], config)
    assert a.lines == b.lines and a.objective == b.objective
