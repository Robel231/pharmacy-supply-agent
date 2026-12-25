"""What each scheduled job does, for one tenant (the worker sets the tenant).

- `morning_plan` (06:00 Addis Ababa): forecast, plan, draft orders, RFQs and
  transfer orders as actions, apply the policy, write the briefings.
- `process_inbox`: read one supplier email. Queued when a message lands, and once a
  minute as a safety net while anything is unread. One message per job, so each reply
  commits (and shows in the web app) on its own; the job queues the next one.
- `hourly_sweep`: read the inbox (quotes, confirmations), follow up silent suppliers
  and flag late deliveries (order state machine timeouts), award sourcing events whose
  reply deadline passed.
- `nightly`: refresh the weather forecast and the holiday calendar, and poll openFDA
  for drug recalls reported in the last two weeks (matches quarantine at once and
  draft a supplier return for approval). Also deletes finished `process_inbox` jobs
  older than two days: they are many, and the audit log keeps what they did.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import delete

from app.adapters.fda import OpenFDAClient
from app.models import Job
from app.models.enums import JobStatus
from app.services import inbox, jobs, orders, planner, recalls, sourcing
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


def process_inbox(ctx: Ctx, job: Job) -> dict[str, Any]:
    done = inbox.sweep_inbox(ctx, limit=1)
    more = inbox.due_messages(ctx, 1)
    if more:
        jobs.enqueue(
            ctx.session, ctx.tenant_id, "process_inbox", period=f"next-{more[0].id}-{job.id}"
        )
    return {"inbox": done, "more": bool(more)}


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
    prune_inbox_jobs(ctx)
    return {
        "weather_days": r.weather_days,
        "holidays_added": r.holidays_added,
        "errors": r.errors + rc.errors,
        "recalls": {k: v for k, v in rc.__dict__.items() if k != "errors"},
    }


def prune_inbox_jobs(ctx: Ctx) -> None:
    ctx.session.execute(
        delete(Job).where(
            Job.name == "process_inbox",
            Job.status == JobStatus.SUCCEEDED,
            Job.finished_at < ctx.now - timedelta(days=2),
        )
    )


HANDLERS: dict[str, Callable[[Ctx, Job], dict[str, Any]]] = {
    "morning_plan": morning_plan,
    "process_inbox": process_inbox,
    "hourly_sweep": hourly_sweep,
    "nightly": nightly,
}
