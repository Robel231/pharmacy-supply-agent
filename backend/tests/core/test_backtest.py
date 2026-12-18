from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.core.backtest import (
    BacktestContext,
    BacktestData,
    BacktestParams,
    BacktestResult,
    BtBatch,
    BtOffer,
    BtProduct,
    BtSupplier,
    plan_days_for,
    prepare_backtest,
    run_backtest,
    service_levels_for,
)
from app.seed.backtest_input import select_products, to_backtest_data
from app.seed.generator import generate

FAST = BacktestParams(num_workers=1, plan_time_limit_s=5, emergency_time_limit_s=1)


@pytest.fixture(scope="module")
def seed_ctx() -> BacktestContext:
    data = generate(seed=42, end=date(2026, 12, 17))
    bt, check = to_backtest_data(data, products=select_products(data, 8))
    assert check.mismatched_units == 0  # the rebuilt opening stock explains every sale
    return prepare_backtest(bt)


@pytest.fixture(scope="module")
def seed_result(seed_ctx: BacktestContext) -> BacktestResult:
    return run_backtest(seed_ctx, FAST)


def test_both_arms_face_identical_demand(seed_result: BacktestResult) -> None:
    a, b = seed_result.agent, seed_result.baseline
    assert a.demand_units == b.demand_units > 0
    assert a.demand_checksum == b.demand_checksum
    sold_a = a.metrics.sales_value
    assert sold_a > 0


def test_stock_never_negative(seed_result: BacktestResult) -> None:
    assert seed_result.agent.min_stock_seen >= 0
    assert seed_result.baseline.min_stock_seen >= 0
    assert all(v >= 0 for v in seed_result.agent.daily_inventory_value)


def test_weekly_budget_respected(seed_ctx: BacktestContext, seed_result: BacktestResult) -> None:
    for arm in (seed_result.agent, seed_result.baseline):
        assert max(arm.weekly_spend) <= seed_result.weekly_budget
    tight = seed_ctx.data.habit_weekly_cash // 4
    r = run_backtest(seed_ctx, replace(FAST, weekly_budget=tight, emergency_checks=False))
    assert r.weekly_budget == tight
    for arm in (r.agent, r.baseline):
        assert max(arm.weekly_spend) <= tight
        assert arm.min_stock_seen >= 0


def test_deterministic_with_a_seed(seed_ctx: BacktestContext, seed_result: BacktestResult) -> None:
    again = run_backtest(seed_ctx, FAST)
    assert again.agent.metrics == seed_result.agent.metrics
    assert again.baseline.metrics == seed_result.baseline.metrics
    assert again.agent.daily_inventory_value == seed_result.agent.daily_inventory_value


def test_metrics_add_up(seed_result: BacktestResult) -> None:
    s = seed_result.savings
    a, b = seed_result.agent.metrics, seed_result.baseline.metrics
    assert s.total_money == (
        s.lost_margin_avoided + s.expired_value_avoided + s.holding_cost_saved - s.transfer_cost
    )
    assert s.lost_sales_avoided == b.lost_sales_value - a.lost_sales_value
    assert b.transfer_lines == 0 and b.transfer_cost == 0
    assert len(seed_result.agent.daily_lost_sales) == seed_result.window_days
    for m in (a, b):
        assert 0 <= m.fill_rate <= 1
        assert m.stockout_days_a <= m.stockout_days
        assert m.purchase_spend == sum(
            (seed_result.agent if m is a else seed_result.baseline).weekly_spend
        )


def test_agent_beats_the_habit_baseline_on_service(seed_result: BacktestResult) -> None:
    a, b = seed_result.agent.metrics, seed_result.baseline.metrics
    assert a.lost_sales_value < b.lost_sales_value
    assert a.stockout_days_a <= b.stockout_days_a
    assert a.staff_hours < b.staff_hours


def test_service_level_table_shift() -> None:
    assert service_levels_for(None)["AX"] == pytest.approx(service_levels_for(None)["AX"])
    hi = service_levels_for(0.99)
    assert hi["AX"] == pytest.approx(0.99)
    assert all(0.5 <= v <= 0.995 for v in hi.values())
    lo = service_levels_for(0.6)
    assert all(lo[k] <= hi[k] for k in hi)


# ------------------------------------------------------------- synthetic, no seed


def _tiny(demand: int, stock: int, days: int = 21) -> BacktestData:
    start = date(2026, 1, 5)  # a Monday
    hist = 60
    key = (1, 0)
    return BacktestData(
        history_start=start,
        window_start=hist,
        window_days=days,
        branches=(0,),
        products={1: BtProduct(1, "Amoxicillin 500mg", 500, 800, True, 720)},
        suppliers={7: BtSupplier(7, "S", 0, 3, 180, 0.0, 0.0, False)},
        offers=[BtOffer(1, 7, 10, 1, 4_500)],
        recorded_sales={key: [demand] * (hist + days)},
        recorded_censored={key: [False] * (hist + days)},
        true_demand={key: [demand] * (hist + days)},
        events={key: [frozenset()] * (hist + days + 60)},
        initial_batches=[BtBatch(1, 0, stock, start + timedelta(days=400), 450)] if stock else [],
        in_transit=[],
        deliveries=[],
        lead_time_samples={7: [3]},
        preferred_supplier={1: 7},
        habit_weekly_cash=1_000_000,
    )


def test_zero_demand_orders_nothing_and_never_stocks_out() -> None:
    ctx = prepare_backtest(_tiny(demand=0, stock=5))
    r = run_backtest(ctx, FAST)
    for arm in (r.agent, r.baseline):
        assert arm.metrics.stockout_days == 0
        assert arm.metrics.lost_units == 0
        assert arm.demand_units == 0
    assert r.agent.metrics.supplier_orders == 0


def test_empty_shelf_is_restocked_by_both_arms() -> None:
    data = _tiny(demand=4, stock=0)
    ctx = prepare_backtest(data)
    assert plan_days_for(data)[0] == 0
    r = run_backtest(ctx, FAST)
    for arm in (r.agent, r.baseline):
        m = arm.metrics
        assert m.supplier_orders > 0
        assert m.stockout_days < data.window_days  # deliveries arrive and sell
        assert m.lost_units + round(m.sales_value / 800) == arm.demand_units
