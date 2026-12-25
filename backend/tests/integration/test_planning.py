"""The planning service end to end on a small seeded tenant: load from Postgres,
forecast, classify, build the optimiser inputs, solve, and draw the curve."""

from __future__ import annotations

import itertools
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from app.db import tenant_session
from app.services.planning import PlanningInputs, load_inputs, run_plan
from tests.integration.conftest import END, SeededTenant

pytestmark = pytest.mark.db

ETB = 100


def test_plan_end_to_end(app_engine: Engine, selam: SeededTenant) -> None:
    budget = 40_000 * ETB
    budgets = [10_000 * ETB, budget, 80_000 * ETB]
    with tenant_session(selam.tenant_id, app_engine) as s:
        report = run_plan(
            s, END + timedelta(days=1), budget, curve_budgets=budgets,
            time_limit_s=15, curve_time_limit_s=5,
        )  # fmt: skip
    inp, plan = report.inputs, report.plan
    n_products, n_branches = len(selam.data.products), len(selam.data.branches)

    # Inputs: every product-branch line with history has a forecast and a policy.
    assert len(inp.lines) == len(inp.forecasts) <= n_products * n_branches
    assert len(inp.lines) >= 0.9 * n_products * n_branches
    assert {li.abc for li in inp.lines.values()} == {"A", "B", "C"}
    assert all(li.position == li.on_hand + li.on_order - li.expected_to_expire
               for li in inp.lines.values())  # fmt: skip
    assert inp.offers and inp.terms

    # The plan respects the budget, whole packs and the minimum order values.
    assert plan.status in {"optimal", "feasible"}
    assert 0 < plan.spend <= budget
    assert sum(o.value for o in plan.orders) == plan.spend
    assert all(o.value >= o.min_order_value for o in plan.orders)
    assert all(ln.units == ln.packs * ln.pack_size for ln in plan.lines)
    assert plan.protected_sales > 0
    for t in plan.transfers:
        assert t.units > 0 and t.from_branch != t.to_branch

    # The curve covers the requested budgets and never goes down.
    assert [c.budget for c in report.curve] == budgets
    assert all(b.objective >= a.objective for a, b in itertools.pairwise(report.curve))
    assert all(c.spend <= c.budget for c in report.curve)


def test_days_without_recorded_sales_are_unknown_not_zero(
    app_engine: Engine, selam: SeededTenant
) -> None:
    """Nine days after the last recorded sale the forecast must hold its level: a till
    that stopped syncing is not a pharmacy whose customers stopped coming."""
    with tenant_session(selam.tenant_id, app_engine) as s:
        fresh = load_inputs(s, END + timedelta(days=1))
        stale = load_inputs(s, END + timedelta(days=10))

    def units_a_day(inp: PlanningInputs) -> float:
        return sum(f.daily_mean for f in inp.forecasts.values())

    assert units_a_day(stale) == pytest.approx(units_a_day(fresh), rel=0.1)
    # The gap must not make steady lines look erratic or cheap lines important.
    assert {k: (li.abc, li.xyz) for k, li in stale.lines.items()} == {
        k: (li.abc, li.xyz) for k, li in fresh.lines.items()
    }
