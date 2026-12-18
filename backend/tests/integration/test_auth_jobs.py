"""Login and the worker under row-level security (Phase 1 review note 3):

- login finds a user before the tenant is known only through the SECURITY DEFINER
  `app_auth_lookup`, which returns that one row; the app role itself sees no users;
- the app role cannot become the definer role;
- the worker claims jobs across tenants through `app_claim_job`, and runs each in a
  transaction scoped to the job's own tenant; failures retry with backoff, then die;
- enqueueing is idempotent per (tenant, job, period).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import DBAPIError

from app.config import get_settings
from app.db import tenant_session
from app.models import Job, Product, User
from app.models.enums import JobStatus
from app.services import job_handlers, jobs
from app.services.auth import authenticate, issue_session, read_session, tenant_ids
from app.services.context import Ctx
from tests.integration.conftest import SeededTenant

pytestmark = pytest.mark.db


def test_login_through_the_definer_function(app_engine: Engine, selam: SeededTenant) -> None:
    pw = get_settings().demo_owner_password
    user = authenticate("Owner@Selam-Test.example ", pw, app_engine)
    assert user is not None and user.tenant_id == selam.tenant_id and user.role == "owner"
    assert authenticate("owner@selam-test.example", "wrong", app_engine) is None
    assert authenticate("nobody@nowhere.example", pw, app_engine) is None
    # Without a tenant the app role itself sees no users at all.
    with app_engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(User)) == 0


def test_session_token_round_trip_and_tamper(selam: SeededTenant, app_engine: Engine) -> None:
    user = authenticate("owner@selam-test.example", get_settings().demo_owner_password, app_engine)
    assert user is not None
    token = issue_session(user)
    assert read_session(token) == user
    head, _, sig = token.rpartition(".")
    assert read_session(f"{head}.{'A' if sig[0] != 'A' else 'B'}{sig[1:]}") is None
    assert read_session(issue_session(user, now=0)) is None  # expired


def test_app_role_cannot_become_the_definer(app_engine: Engine) -> None:
    with app_engine.connect() as conn, pytest.raises(DBAPIError):
        conn.execute(text("SET ROLE pharmacy_definer"))


def test_tenant_ids_lists_every_tenant(
    app_engine: Engine, selam: SeededTenant, other: SeededTenant
) -> None:
    assert {selam.tenant_id, other.tenant_id} <= set(tenant_ids(app_engine))


@pytest.fixture
def probe_handlers(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    """Test-only jobs: one records what its transaction can see, one always fails."""
    seen: dict[str, list[Any]] = {"probe": [], "boom": []}

    def probe(ctx: Ctx, job: Job) -> dict[str, Any]:
        s = ctx.session
        scoped = s.scalar(text("SELECT current_setting('app.tenant_id', true)"))
        products = s.scalar(select(func.count()).select_from(Product))
        tenants = set(s.scalars(select(Product.tenant_id).distinct()))
        seen["probe"].append((job.tenant_id, scoped, products, tenants))
        return {"products": products}

    def boom(ctx: Ctx, job: Job) -> dict[str, Any]:
        seen["boom"].append(job.attempts)
        raise RuntimeError("handler failed")

    monkeypatch.setitem(job_handlers.HANDLERS, "probe", probe)
    monkeypatch.setitem(job_handlers.HANDLERS, "boom", boom)
    return seen


def test_worker_runs_each_job_scoped_to_its_tenant(
    app_engine: Engine,
    selam: SeededTenant,
    other: SeededTenant,
    probe_handlers: dict[str, list[Any]],
) -> None:
    period = f"probe-{uuid.uuid4().hex[:8]}"
    first = jobs.enqueue_all(app_engine, "probe", period=period)
    again = jobs.enqueue_all(app_engine, "probe", period=period)
    assert all(v is not None for v in first.values())
    assert all(v is None for v in again.values())  # idempotent per tenant and period
    statuses = jobs.drain(app_engine, "test-worker")
    assert statuses.count(JobStatus.SUCCEEDED) >= 2
    by_tenant = {row[0]: row for row in probe_handlers["probe"]}
    for t in (selam, other):
        _, scoped, products, tenants = by_tenant[t.tenant_id]
        assert scoped == str(t.tenant_id)
        assert products == len(t.data.products)
        assert tenants == {t.tenant_id}
    with tenant_session(selam.tenant_id, app_engine) as s:
        job = s.scalar(select(Job).where(Job.name == "probe", Job.period == period))
        assert job is not None and job.status == JobStatus.SUCCEEDED
        assert job.payload["result"] == {"products": len(selam.data.products)}


def test_failed_job_retries_with_backoff_then_dies(
    app_engine: Engine, selam: SeededTenant, probe_handlers: dict[str, list[Any]]
) -> None:
    with tenant_session(selam.tenant_id, app_engine) as s:
        job_id = jobs.enqueue(s, selam.tenant_id, "boom", period="once", max_attempts=2)
    assert job_id is not None
    claimed = jobs.claim(app_engine, "w")
    while claimed is not None and claimed[0] != job_id:  # run anything queued before it
        jobs.run_claimed(app_engine, *claimed)
        claimed = jobs.claim(app_engine, "w")
    assert claimed == (job_id, selam.tenant_id)
    assert jobs.run_claimed(app_engine, *claimed) == JobStatus.QUEUED
    with tenant_session(selam.tenant_id, app_engine) as s:
        job = s.get(Job, job_id)
        assert job is not None and job.attempts == 1 and "handler failed" in (job.last_error or "")
        assert job.run_after > job.created_at  # backed off
        job.run_after = job.created_at  # make it due now
    claimed = jobs.claim(app_engine, "w")
    assert claimed == (job_id, selam.tenant_id)
    assert jobs.run_claimed(app_engine, *claimed) == JobStatus.DEAD
    assert probe_handlers["boom"] == [1, 2]
