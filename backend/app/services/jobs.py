"""The Postgres job queue: enqueue per tenant, claim with `FOR UPDATE SKIP LOCKED`, run
under row-level security, retry with backoff.

- **Idempotency**: every job has the key `tenant:name:period` (period is the Addis
  Ababa day for `morning_plan` and `nightly`, the hour for `hourly_sweep`, the minute or
  the message that landed for `process_inbox`), unique in the table, so a scheduler that
  fires twice enqueues once.
- **Claiming** crosses tenants, so it goes through `app_claim_job`, a SECURITY DEFINER
  function owned by a NOLOGIN role whose policy covers only `jobs`; the app role
  itself still sees one tenant at a time.
- **Running**: the job's own transaction sets `app.tenant_id` to the job's tenant
  (`tenant_session`), so a handler can only read and write that tenant's rows. A
  failure rolls the work back; the job is then retried after 30 s, 2 min, 8 min...
  and marked `dead` after `max_attempts`.
"""

from __future__ import annotations

import logging
import traceback
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import tenant_session
from app.models import Job
from app.models.enums import JobStatus
from app.services.auth import tenant_ids
from app.services.context import Ctx, make_ctx
from app.timeutil import EAT, now_utc

log = logging.getLogger(__name__)

Handler = Callable[[Ctx, Job], dict[str, Any]]
STALE_SECONDS = 900
BACKOFF_BASE_S = 30


def period_for(name: str, now: datetime) -> str:
    local = now.astimezone(EAT)
    if name == "hourly_sweep":
        return local.strftime("%Y-%m-%dT%H")
    if name == "process_inbox":
        return local.strftime("%Y-%m-%dT%H:%M")
    return local.date().isoformat()


def idempotency_key(tenant_id: uuid.UUID, name: str, period: str) -> str:
    return f"{tenant_id}:{name}:{period}"


def _handlers() -> dict[str, Handler]:
    from app.services import job_handlers  # noqa: PLC0415 - handlers import the whole app

    return job_handlers.HANDLERS


def enqueue(
    session: Any,
    tenant_id: uuid.UUID,
    name: str,
    *,
    now: datetime | None = None,
    period: str | None = None,
    payload: dict[str, Any] | None = None,
    max_attempts: int = 5,
) -> int | None:
    """Queue one job in the session's tenant. Returns its id, or None when a job with
    the same key exists already."""
    if name not in _handlers():
        raise KeyError(f"unknown job {name!r}")
    at = now or now_utc()
    per = period or period_for(name, at)
    stmt = (
        pg_insert(Job)
        .values(
            tenant_id=tenant_id,
            name=name,
            period=per,
            idempotency_key=idempotency_key(tenant_id, name, per),
            status=JobStatus.QUEUED,
            payload=payload or {},
            attempts=0,
            max_attempts=max_attempts,
            run_after=at,
            created_at=now_utc(),
        )
        .on_conflict_do_nothing(index_elements=["idempotency_key"])
        .returning(Job.id)
    )
    job_id: int | None = session.execute(stmt).scalar_one_or_none()
    return job_id


def enqueue_all(
    engine: Engine,
    name: str,
    *,
    now: datetime | None = None,
    period: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, int | None]:
    """Queue `name` for every tenant (the scheduled entry point)."""
    out: dict[str, int | None] = {}
    for tid in tenant_ids(engine):
        with tenant_session(tid, engine) as s:
            out[str(tid)] = enqueue(s, tid, name, now=now, period=period, payload=payload)
    return out


def claim(engine: Engine, worker: str) -> tuple[int, uuid.UUID] | None:
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT * FROM app_claim_job(:w, :stale)"), {"w": worker, "stale": STALE_SECONDS}
        ).first()
    return (int(row.job_id), row.job_tenant_id) if row else None


def run_claimed(
    engine: Engine,
    job_id: int,
    tenant_id: uuid.UUID,
    *,
    ctx_factory: Callable[..., Ctx] = make_ctx,
) -> JobStatus:
    handlers = _handlers()
    error: str | None = None
    try:
        with tenant_session(tenant_id, engine) as s:
            job = s.get(Job, job_id)
            if job is None:  # not visible: wrong tenant (cannot happen through claim)
                raise LookupError(f"job {job_id} not visible for tenant {tenant_id}")
            sim_now = job.payload.get("now")
            ctx = ctx_factory(
                s,
                now=datetime.fromisoformat(sim_now) if sim_now else None,
                actor=f"job:{job.name}",
            )
            result = handlers[job.name](ctx, job)
            job.status = JobStatus.SUCCEEDED
            job.finished_at = now_utc()
            job.last_error = None
            job.payload = {**job.payload, "result": result}
            return JobStatus.SUCCEEDED
    except Exception as e:  # the job's work is rolled back; record and retry
        log.exception("job %s failed", job_id)
        error = "".join(traceback.format_exception_only(type(e), e)).strip()[:2000]
    with tenant_session(tenant_id, engine) as s:
        job = s.get(Job, job_id)
        assert job is not None
        job.last_error = error
        job.locked_at = None
        job.locked_by = None
        if job.attempts >= job.max_attempts:
            job.status = JobStatus.DEAD
            job.finished_at = now_utc()
        else:
            job.status = JobStatus.QUEUED
            job.run_after = now_utc() + timedelta(seconds=BACKOFF_BASE_S * 4 ** (job.attempts - 1))
        return job.status


def work_once(engine: Engine, worker: str, **kw: Any) -> JobStatus | None:
    claimed = claim(engine, worker)
    if claimed is None:
        return None
    return run_claimed(engine, *claimed, **kw)


def drain(engine: Engine, worker: str, max_jobs: int = 100, **kw: Any) -> list[JobStatus]:
    """Run queued jobs until none is due (or `max_jobs`)."""
    out: list[JobStatus] = []
    for _ in range(max_jobs):
        st = work_once(engine, worker, **kw)
        if st is None:
            break
        out.append(st)
    return out
