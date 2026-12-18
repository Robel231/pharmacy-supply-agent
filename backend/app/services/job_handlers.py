"""What each scheduled job does, for one tenant (the worker sets the tenant).

- `morning_plan` (06:00 Addis Ababa): forecast, plan, draft orders, RFQs and
  transfer orders as actions, apply the policy, write the briefings.
- `hourly_sweep`: read the inbox (quotes, confirmations), follow up silent suppliers
  and flag late deliveries (order state machine timeouts), award sourcing events whose
  reply deadline passed.
- `nightly`: refresh the weather forecast and the holiday calendar, and poll openFDA
  for drug recalls reported in the last two weeks (matches quarantine at once and
  draft a supplier return for approval).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from app.adapters.fda import OpenFDAClient
from app.models import Job
from app.services import inbox, orders, planner, recalls, sourcing
from app.services.context import Ctx
from app.services.external_signals import refresh_signals
from app.telegram import notify as telegram_notify


def morning_plan(ctx: Ctx, job: Job) -> dict[str, Any]:
    opts = job.payload.get("options", {})
    run = planner.morning_plan(
        ctx,
        curve=bool(opts.get("curve", True)),
        force=bool(opts.get("force", False)),
        time_limit_s=float(opts.get("time_limit_s", 20.0)),
        curve_time_limit_s=float(opts.get("curve_time_limit_s", 4.0)),
    )
    messaged = telegram_notify.after_morning_plan(ctx, run)  # no-op without a bot token
    return {
        "plan_run_id": run.id,
        "telegram_messaged": messaged,
        "needs": run.needs,
        "budget": run.budget,
        "spend": run.spend,
        "protected_sales": run.protected_sales,
        "protected_margin": run.protected_margin,
    }


def hourly_sweep(ctx: Ctx, job: Job) -> dict[str, Any]:
    return {
        "inbox": inbox.sweep_inbox(ctx),
        "timeouts": orders.sweep_timeouts(ctx),
        "awards": sourcing.award_overdue(ctx),
    }


def nightly(ctx: Ctx, job: Job) -> dict[str, Any]:
    r = refresh_signals(ctx)
    since = ctx.now.date() - timedelta(days=14)
    rc = recalls.poll_recalls(ctx, OpenFDAClient(), since=since)
    return {
        "weather_days": r.weather_days,
        "holidays_added": r.holidays_added,
        "errors": r.errors + rc.errors,
        "recalls": {k: v for k, v in rc.__dict__.items() if k != "errors"},
    }


HANDLERS: dict[str, Callable[[Ctx, Job], dict[str, Any]]] = {
    "morning_plan": morning_plan,
    "hourly_sweep": hourly_sweep,
    "nightly": nightly,
}
