"""The backtest behind the "what would the agent have done" page: the last 90 days
replayed under the agent's policy and under the habit baseline (`core.backtest`).

It runs on the seed generator's in-memory history for the tenant's history end date
(the demo tenant's data *is* that history), on a reduced product set so a slider
change answers in seconds. The expensive part, forecasts for every plan day, is
prepared once per (seed, end date, product count) and kept in memory; results are
cached per parameter set. Reading a real pharmacy's history from the database into
`BacktestData` is the step left for real tenants (see docs/PROGRESS.md).
"""

from __future__ import annotations

import threading
from dataclasses import asdict
from datetime import date
from typing import Any

from sqlalchemy import func, select

from app.core.backtest import BacktestContext, BacktestParams, prepare_backtest, run_backtest
from app.models import Sale
from app.seed.backtest_input import select_products, to_backtest_data
from app.seed.generator import generate
from app.services.context import Ctx

SEED = 42
DEFAULT_PRODUCTS = 12
_lock = threading.Lock()
_contexts: dict[tuple[int, date, int], BacktestContext] = {}
_results: dict[tuple[Any, ...], dict[str, Any]] = {}


def history_end(ctx: Ctx) -> date:
    end: date | None = ctx.session.scalar(select(func.max(Sale.day)))
    if end is None:
        raise LookupError("no sales history")
    return end


def context_for(end: date, products: int, seed: int = SEED) -> BacktestContext:
    key = (seed, end, products)
    with _lock:
        if key not in _contexts:
            data = generate(seed=seed, end=end)
            bt, _ = to_backtest_data(data, products=select_products(data, products))
            _contexts[key] = prepare_backtest(bt)
        return _contexts[key]


def run(
    ctx: Ctx,
    *,
    service_level: float | None = None,
    weekly_budget: int | None = None,
    products: int = DEFAULT_PRODUCTS,
    transfers: bool = True,
) -> dict[str, Any]:
    """Metrics and daily series for both arms; cached per parameter set."""
    end = history_end(ctx)
    key = (SEED, end, products, service_level, weekly_budget, transfers)
    if key in _results:
        return {**_results[key], "cached": True}
    bctx = context_for(end, products)
    params = BacktestParams(
        weekly_budget=weekly_budget,
        service_level=service_level,
        transfers=transfers,
        num_workers=1,  # deterministic, and the server has other work to do
        plan_time_limit_s=5.0,
        emergency_time_limit_s=1.0,
    )
    r = run_backtest(bctx, params)
    days = [r.window_start.toordinal() + i for i in range(r.window_days)]
    out: dict[str, Any] = {
        "window_start": r.window_start,
        "window_days": r.window_days,
        "lines": r.lines,
        "products": products,
        "weekly_budget": r.weekly_budget,
        "service_levels": r.service_levels,
        "agent": asdict(r.agent.metrics),
        "baseline": asdict(r.baseline.metrics),
        "savings": asdict(r.savings),
        "daily": [
            {
                "day": date.fromordinal(d),
                "agent_inventory": r.agent.daily_inventory_value[i],
                "baseline_inventory": r.baseline.daily_inventory_value[i],
                "agent_lost_sales": r.agent.daily_lost_sales[i],
                "baseline_lost_sales": r.baseline.daily_lost_sales[i],
                "agent_expired": r.agent.daily_expired_value[i],
                "baseline_expired": r.baseline.daily_expired_value[i],
            }
            for i, d in enumerate(days)
        ],
        "agent_weekly_spend": list(r.agent.weekly_spend),
        "baseline_weekly_spend": list(r.baseline.weekly_spend),
        "prepare_seconds": round(bctx.seconds, 2),
        "run_seconds": round(r.seconds, 2),
        "cached": False,
    }
    _results[key] = out
    return out
