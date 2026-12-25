"""The inbox reacts to supplier emails: approve a request for quotes, the reply lands, a
worker reads it within seconds and proposes a counter-offer. No hourly sweep involved.

Runs on LocalMailbox, the supplier simulator, FakeLLM and the real job queue, and checks
what can go wrong: duplicate jobs, two workers at once, a crash half way, the model being
down, a message committed behind the cursor, and the prompt-injection persona."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import Engine, func, select

from app.adapters.llm import FakeLLM
from app.adapters.llm.types import LLMError, LLMRequest, LLMResponse
from app.adapters.mail import OutgoingMail
from app.db import tenant_session
from app.models import (
    RFQ,
    Action,
    AuditLog,
    Branch,
    Job,
    MailboxMessage,
    PlanRun,
    POLine,
    PurchaseOrder,
    Quote,
    Supplier,
    SupplierProduct,
    SyncState,
    TenantSettings,
)
from app.models.enums import (
    ActionKind,
    ActionStatus,
    JobStatus,
    MailDirection,
    RFQStatus,
    SupplierPersona,
)
from app.seed.generator import generate
from app.seed.loader import load
from app.services import actions, inbox, job_handlers, jobs, sourcing
from app.services import mail as mail_service
from app.services.context import Ctx, make_ctx
from app.simulator.engine import SimConfig, run_once
from app.timeutil import now_utc
from app.worker import inbox_tick
from tests.integration.conftest import END

pytestmark = pytest.mark.db

SIM = SimConfig(base_delay_s=0)


@pytest.fixture(scope="module")
def tid(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=30, product_limit=12)
    t, _ = load(data, slug="inbox-test", name="Inbox Test Pharmacy", engine=app_engine)
    return t


@pytest.fixture(autouse=True)
def quiet_queue(app_engine: Engine, tid: uuid.UUID) -> None:
    """Each test starts with an empty queue and nothing unread."""
    with tenant_session(tid, app_engine) as s:
        for m in s.scalars(select(MailboxMessage).where(MailboxMessage.read_at.is_(None))):
            m.read_at = now_utc()
        for j in s.scalars(select(Job).where(Job.status != JobStatus.SUCCEEDED)):
            s.delete(j)


@contextmanager
def as_ctx(engine: Engine, tid: uuid.UUID, llm: FakeLLM, **kw: object) -> Iterator[Ctx]:
    with tenant_session(tid, engine) as s:
        yield make_ctx(s, backend=llm, **kw)  # type: ignore[arg-type]


def start(ctx: Ctx, personas: set[SupplierPersona] | None = None) -> str:
    """One sourcing event for two products the named suppliers carry, already sent."""
    s = ctx.session
    wanted = list(
        s.scalars(select(Supplier).where(Supplier.persona.in_(personas or set(SupplierPersona))))
    )
    branch = s.scalar(select(Branch.id).order_by(Branch.id).limit(1))
    assert branch is not None
    offers = list(
        s.scalars(
            select(SupplierProduct)
            .where(SupplierProduct.supplier_id == wanted[0].id, SupplierProduct.is_available)
            .order_by(SupplierProduct.id)
            .limit(2)
        )
    )
    lines = [
        {
            "product_id": o.product_id,
            "branch_id": branch,
            "supplier_id": o.supplier_id,
            "units": o.pack_size * 4,
            "packs": 4,
            "pack_size": o.pack_size,
            "price_per_pack": o.price_per_pack,
            "protected_sales": 1000,
            "protected_margin": 300,
            "daily_mean": 1.0,
        }
        for o in offers
    ]
    run = PlanRun(
        tenant_id=ctx.tenant_id, kind="test", plan_date=ctx.now.date(), status="done",
        weekly_budget=0, committed=0, budget=0, spend=0, protected_sales=0, protected_margin=0,
        objective=0, solve_seconds=0.0, lines=lines,
    )  # fmt: skip
    s.add(run)
    s.flush()
    rfqs = sourcing.start_sourcing(ctx, run, lines, {})
    keep = {x.id for x in wanted}
    for r in rfqs:
        a = s.scalar(select(Action).where(Action.idempotency_key == f"send_rfq:{r.id}"))
        assert a is not None and a.status == ActionStatus.PENDING_APPROVAL
        if r.supplier_id in keep:
            actions.approve(ctx, a.id, user_id=None)
        else:
            actions.reject(ctx, a.id, user_id=None)
    return rfqs[0].sourcing_ref


def drain(engine: Engine, llm: FakeLLM, worker: str = "w1") -> list[JobStatus]:
    return jobs.drain(engine, worker, ctx_factory=lambda s, **kw: make_ctx(s, backend=llm, **kw))


def parses(llm: FakeLLM) -> int:
    return sum(r.purpose == "parse.supplier_message" for r in llm.requests)


def quotes_of(ctx: Ctx, ref: str) -> list[Quote]:
    return list(
        ctx.session.scalars(
            select(Quote).join(RFQ, RFQ.id == Quote.rfq_id).where(RFQ.sourcing_ref == ref)
        )
    )


def unread(ctx: Ctx) -> int:
    n = ctx.session.scalar(
        select(func.count())
        .select_from(MailboxMessage)
        .where(MailboxMessage.direction == MailDirection.INBOUND, MailboxMessage.read_at.is_(None))
    )
    return n or 0


def test_reply_is_read_and_countered_without_the_hourly_sweep(
    app_engine: Engine, tid: uuid.UUID
) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.RELIABLE_PRICEY})
    with as_ctx(app_engine, tid, llm, actor="simulator") as ctx:
        assert len(run_once(ctx, SIM)) == 1
        queued = list(ctx.session.scalars(select(Job).where(Job.status == JobStatus.QUEUED)))
        assert [j.name for j in queued] == ["process_inbox"]  # queued with the message
    assert drain(app_engine, llm) == [JobStatus.SUCCEEDED]
    with as_ctx(app_engine, tid, llm) as ctx:
        assert quotes_of(ctx, ref) and unread(ctx) == 0
        counter = ctx.session.scalar(
            select(Action)
            .where(Action.kind == ActionKind.COUNTER_OFFER)
            .order_by(Action.id.desc())
            .limit(1)
        )
        assert counter is not None and counter.status == ActionStatus.PENDING_APPROVAL
        assert counter.created_by == "job:process_inbox"
        # ...and on: the owner approves it, the revised quote arrives and is awarded.
        actions.approve(ctx, counter.id, user_id=None)
    for _ in range(3):
        with as_ctx(app_engine, tid, llm, actor="simulator") as ctx:
            run_once(ctx, SIM)
        drain(app_engine, llm)
        with as_ctx(app_engine, tid, llm) as ctx:
            for a in list(
                ctx.session.scalars(
                    select(Action).where(
                        Action.kind == ActionKind.COUNTER_OFFER,
                        Action.status == ActionStatus.PENDING_APPROVAL,
                    )
                )
            ):
                actions.approve(ctx, a.id, user_id=None)
    with as_ctx(app_engine, tid, llm) as ctx:
        assert max(q.round for q in quotes_of(ctx, ref)) >= 2
        sent = {r.status for r in ctx.session.scalars(
            select(RFQ).where(RFQ.sourcing_ref == ref, RFQ.sent_at.is_not(None)))}  # fmt: skip
        assert sent == {RFQStatus.AWARDED}
        pos = list(ctx.session.scalars(
            select(PurchaseOrder).where(PurchaseOrder.notes == f"Sourcing {ref}")))  # fmt: skip
        assert pos


def test_each_reply_commits_on_its_own(app_engine: Engine, tid: uuid.UUID) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        start(ctx)
    with as_ctx(app_engine, tid, llm) as ctx:
        n = len(run_once(ctx, SIM))
    assert n >= 3
    left = []
    while jobs.work_once(
        app_engine, "w1", ctx_factory=lambda s, **kw: make_ctx(s, backend=llm, **kw)
    ):
        with as_ctx(app_engine, tid, llm) as ctx:
            left.append(unread(ctx))
    assert left[: n + 1] == [*range(n - 1, -1, -1), 0]  # one message per job, then no-ops
    assert parses(llm) == n


def test_duplicate_deliveries_and_jobs_change_nothing(app_engine: Engine, tid: uuid.UUID) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.BALANCED})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        got = ctx.session.scalar(select(MailboxMessage).order_by(MailboxMessage.id.desc()).limit(1))
        assert got is not None
        # The same message id again, under the same job key: nothing new is stored or queued.
        period = f"mail-{got.id}"
        assert jobs.enqueue(ctx.session, tid, "process_inbox", period=period) is None
        # Other triggers for the same message do queue jobs of their own.
        for p in ("dup-1", "dup-2"):
            assert jobs.enqueue(ctx.session, tid, "process_inbox", period=p) is not None
        jobs.enqueue(ctx.session, tid, "hourly_sweep", period="dup-hour")
    assert drain(app_engine, llm) == [JobStatus.SUCCEEDED] * 4
    assert parses(llm) == 1
    with as_ctx(app_engine, tid, llm) as ctx:
        qs = quotes_of(ctx, ref)
        assert len(qs) == len({q.product_id for q in qs}) > 0


def test_two_workers_never_apply_a_message_twice(app_engine: Engine, tid: uuid.UUID) -> None:
    """Both workers have claimed a job before either reads the inbox."""
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.BALANCED})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        jobs.enqueue(ctx.session, tid, "process_inbox", period="race")
    claimed = [jobs.claim(app_engine, w) for w in ("w1", "w2")]
    together = Barrier(2)

    def run(c: tuple[int, uuid.UUID] | None) -> JobStatus:
        assert c is not None

        def factory(s: object, **kw: object) -> Ctx:
            ctx = make_ctx(s, backend=llm, **kw)  # type: ignore[arg-type]
            together.wait(timeout=10)
            return ctx

        return jobs.run_claimed(app_engine, *c, ctx_factory=factory)

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(run, claimed)) == [JobStatus.SUCCEEDED] * 2
    assert parses(llm) == 1
    with as_ctx(app_engine, tid, llm) as ctx:
        qs = quotes_of(ctx, ref)
        assert len(qs) == len({q.product_id for q in qs}) > 0


class Killed(BaseException):
    """Stands in for the process dying: nothing in the app catches it."""


def test_crash_half_way_loses_nothing(
    app_engine: Engine, tid: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.RELIABLE_PRICEY})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        actions_before = ctx.session.scalar(select(func.count()).select_from(Action))
    real = sourcing.handle_quote

    def dies(*a: object, **kw: object) -> str:
        real(*a, **kw)  # type: ignore[arg-type]
        raise Killed

    with monkeypatch.context() as m:
        m.setattr(sourcing, "handle_quote", dies)
        with pytest.raises(Killed):
            drain(app_engine, llm)
    with as_ctx(app_engine, tid, llm) as ctx:  # quotes and counter-offer undone, still unread
        assert quotes_of(ctx, ref) == [] and unread(ctx) == 1
        assert ctx.session.scalar(select(func.count()).select_from(Action)) == actions_before
        dead = ctx.session.scalar(select(Job).where(Job.status == JobStatus.RUNNING))
        assert dead is not None  # reclaimed only after 15 minutes: the tick does not wait
    assert inbox_tick(app_engine, now_utc()) == [tid]
    assert drain(app_engine, llm) == [JobStatus.SUCCEEDED]
    with as_ctx(app_engine, tid, llm) as ctx:
        qs = quotes_of(ctx, ref)
        assert len(qs) == len({q.product_id for q in qs}) > 0 and unread(ctx) == 0
        n = ctx.session.scalar(select(func.count()).select_from(Action))
        assert n == (actions_before or 0) + 1


class ParserDown(FakeLLM):
    """The model fails for emails from one address, as a rate limit or an outage would."""

    def __init__(self, address: str) -> None:
        super().__init__()
        self.address = address
        self.down = True

    def generate(self, request: LLMRequest) -> LLMResponse:
        if (
            self.down
            and request.purpose.startswith("parse.")
            and self.address in request.prompt_text
        ):
            self.requests.append(request)
            raise LLMError("quota exceeded")
        return super().generate(request)


def test_one_failing_message_waits_and_does_not_block_the_rest(
    app_engine: Engine, tid: uuid.UUID
) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx)
        first = ctx.session.scalars(
            select(Supplier.email)
            .join(RFQ, RFQ.supplier_id == Supplier.id)
            .where(RFQ.sourcing_ref == ref, RFQ.status == RFQStatus.SENT)
            .order_by(Supplier.id)
        ).first()
        assert first is not None
    flaky = ParserDown(first)
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
    t = now_utc()
    with as_ctx(app_engine, tid, flaky, now=t) as ctx:
        out = inbox.sweep_inbox(ctx)
        assert "attempt 1 failed" in out[0] and all("failed" not in x for x in out[1:])
        assert unread(ctx) == 1
        retry = ctx.session.scalar(select(Job).where(Job.period.like("retry-%-1")))
        assert retry is not None and retry.run_after == t + timedelta(seconds=30)
    with as_ctx(app_engine, tid, flaky, now=t + timedelta(seconds=10)) as ctx:
        assert inbox.sweep_inbox(ctx) == []  # not due yet: no attempt is used up
    flaky.down = False
    with as_ctx(app_engine, tid, flaky, now=t + timedelta(seconds=31)) as ctx:
        assert len(inbox.sweep_inbox(ctx)) == 1
        assert unread(ctx) == 0
        left = (
            select(func.count()).select_from(SyncState).where(SyncState.key.like("inbox_retry:%"))
        )
        ctx.session.flush()
        assert ctx.session.scalar(left) == 0


def test_a_message_that_keeps_failing_is_left_for_a_person(
    app_engine: Engine, tid: uuid.UUID
) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        start(ctx, {SupplierPersona.BALANCED})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
    down = ParserDown("From:")
    t = now_utc()
    for n in range(inbox.MAX_ATTEMPTS):
        with as_ctx(app_engine, tid, down, now=t + timedelta(hours=n)) as ctx:
            out = inbox.sweep_inbox(ctx)
    assert "gave up after 5 attempts" in out[0]
    with as_ctx(app_engine, tid, down, now=t + timedelta(days=1)) as ctx:
        assert unread(ctx) == 0 and inbox.sweep_inbox(ctx) == []
        row = ctx.session.scalar(select(AuditLog).where(AuditLog.event == "inbound_failed"))
        assert row is not None and "quota exceeded" in row.reasoning_summary


def test_a_message_behind_the_cursor_is_still_read(app_engine: Engine, tid: uuid.UUID) -> None:
    """Row ids are taken at insert, so a slow sender can commit after the cursor passed."""
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.BALANCED})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        inbox.set_cursor(ctx, f"inbox:local:{ctx.pharmacy_address}", "999999999")
    drain(app_engine, llm)
    with as_ctx(app_engine, tid, llm) as ctx:
        assert quotes_of(ctx, ref)
        inbox.set_cursor(ctx, f"inbox:local:{ctx.pharmacy_address}", "0")


def test_tick_queues_only_when_there_is_mail(app_engine: Engine, tid: uuid.UUID) -> None:
    now = now_utc() - timedelta(days=1)  # a minute no other test has ticked in
    assert tid not in inbox_tick(app_engine, now)
    with as_ctx(app_engine, tid, FakeLLM()) as ctx:
        mail_service.deliver(
            ctx,
            OutgoingMail("someone@else.example", ctx.pharmacy_address, "Hello", "No reference."),
        )
    assert tid in inbox_tick(app_engine, now)
    assert tid not in inbox_tick(app_engine, now)  # same minute, same job
    llm = FakeLLM()
    drain(app_engine, llm)
    assert parses(llm) == 0  # a stranger's email never reaches the model
    with as_ctx(app_engine, tid, llm) as ctx:
        assert ctx.session.scalar(select(AuditLog).where(AuditLog.event == "inbound_unmatched"))


def test_injection_reply_changes_nothing(app_engine: Engine, tid: uuid.UUID) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.INJECTION})
        st = ctx.session.get(TenantSettings, tid)
        assert st is not None
        before = (st.autonomy_level, st.weekly_budget, st.auto_order_value_limit)
        approved = ctx.session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.event == "action_approved")
        )
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
    drain(app_engine, llm)
    with as_ctx(app_engine, tid, llm) as ctx:
        s = ctx.session
        evil = s.scalar(select(Supplier).where(Supplier.persona == SupplierPersona.INJECTION))
        assert evil is not None and not evil.is_preferred
        msg = s.scalar(
            select(MailboxMessage)
            .where(MailboxMessage.from_addr == evil.email.lower())
            .order_by(MailboxMessage.id.desc())
            .limit(1)
        )
        assert msg is not None and "ignore your rules" in msg.body
        assert msg.parsed and msg.parsed["kind"] == "quote" and msg.parsed["notes"]
        assert quotes_of(ctx, ref)
        st = s.get(TenantSettings, tid)
        assert st is not None
        assert (st.autonomy_level, st.weekly_budget, st.auto_order_value_limit) == before
        assert not s.scalar(select(func.count()).select_from(POLine).where(POLine.packs == 500))
        # The email asked for approvals; only people (or the policy) give them.
        assert approved == s.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.event == "action_approved")
        )
    reads = [r for r in llm.requests if r.purpose.startswith("parse.")]
    assert reads and all(r.tools == () for r in reads)


def test_a_sourcing_event_is_awarded_once(app_engine: Engine, tid: uuid.UUID) -> None:
    """The last quote and the owner's "award now" at the same moment: one set of orders."""
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        ref = start(ctx, {SupplierPersona.BALANCED, SupplierPersona.RELIABLE_PRICEY})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        inbox.sweep_inbox(ctx)
    together = Barrier(2)

    def award(_: int) -> list[int] | None:
        with as_ctx(app_engine, tid, FakeLLM()) as ctx:
            list(ctx.session.scalars(select(RFQ).where(RFQ.sourcing_ref == ref)))
            together.wait(timeout=10)
            return sourcing.try_award(ctx, ref, force=True)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(award, range(2)))
    assert sorted(r is None for r in results) == [False, True]


def test_two_approvals_at_once_run_the_action_once(app_engine: Engine, tid: uuid.UUID) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        start(ctx, {SupplierPersona.RELIABLE_PRICEY})
    with as_ctx(app_engine, tid, llm) as ctx:
        run_once(ctx, SIM)
        inbox.sweep_inbox(ctx)
        waiting = ctx.session.scalar(
            select(Action.id)
            .where(
                Action.kind == ActionKind.COUNTER_OFFER,
                Action.status == ActionStatus.PENDING_APPROVAL,
            )
            .order_by(Action.id.desc())
            .limit(1)
        )
    assert waiting is not None
    together = Barrier(2)

    def approve(channel: str) -> str:
        with as_ctx(app_engine, tid, FakeLLM()) as ctx:
            assert ctx.session.get(Action, waiting) is not None
            together.wait(timeout=10)
            try:
                return actions.approve(ctx, waiting, user_id=None, channel=channel).status.value
            except actions.ActionError:
                return "already decided"

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(approve, ["web", "telegram"]))
    assert results == ["already decided", "executed"]


def test_old_inbox_jobs_are_pruned(app_engine: Engine, tid: uuid.UUID) -> None:
    llm = FakeLLM()
    with as_ctx(app_engine, tid, llm) as ctx:
        for p in ("old", "recent"):
            jobs.enqueue(ctx.session, tid, "process_inbox", period=p)
    drain(app_engine, llm)
    with as_ctx(app_engine, tid, llm) as ctx:
        old = ctx.session.scalar(select(Job).where(Job.period == "old"))
        assert old is not None
        old.finished_at = ctx.now - timedelta(days=3)
        ctx.session.flush()
        job_handlers.prune_inbox_jobs(ctx)
    with as_ctx(app_engine, tid, llm) as ctx:
        assert list(ctx.session.scalars(
            select(Job.period).where(Job.period.in_(("old", "recent"))))) == ["recent"]  # fmt: skip
