"""The Phase 2 acceptance scenario, scripted on LocalMailbox + FakeLLM against the real
Postgres, as the restricted app role, on a tenant of its own:

morning plan -> RFQs -> simulated quotes (one supplier tries a prompt injection, which
must change nothing) -> counter-offers -> award -> auto or approval per policy -> POs
sent -> a partial confirmation -> re-plan of the missing units.

Each step runs in its own transaction, like the jobs that run it in production, with a
simulated clock."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, func, select

from app.adapters.llm import FakeLLM
from app.db import tenant_session
from app.models import (
    RFQ,
    Action,
    AuditLog,
    Branch,
    MailboxMessage,
    PlanRun,
    POEvent,
    POLine,
    PurchaseOrder,
    Quote,
    Supplier,
    SupplierProduct,
    TenantSettings,
)
from app.models.enums import (
    ActionKind,
    ActionStatus,
    POStatus,
    RFQStatus,
    SupplierPersona,
)
from app.seed.generator import generate
from app.seed.loader import load
from app.services import actions, inbox, orders, planner
from app.services.context import Ctx, make_ctx
from app.services.orders import NewLine, committed_this_week
from app.simulator.engine import SimConfig, run_once
from tests.integration.conftest import END

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)  # 06:00 in Addis Ababa, the morning job
SIM = SimConfig(base_delay_s=0)


@pytest.fixture(scope="module")
def flow_tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(
        data,
        slug="flow-test",
        name="Flow Test Pharmacy",
        engine=app_engine,
    )
    # Smaller buys than the demo chain: lines worth 500 ETB or more go out for quotes.
    with tenant_session(tid, app_engine) as s:
        st = s.get(TenantSettings, tid)
        assert st is not None
        st.rfq_value_limit = 500_00
    return tid


@contextmanager
def step(engine: Engine, tid: uuid.UUID, at: datetime, llm: FakeLLM) -> Iterator[Ctx]:
    with tenant_session(tid, engine) as s:
        yield make_ctx(s, now=at, backend=llm)


def pending(ctx: Ctx, kind: ActionKind) -> list[Action]:
    return list(
        ctx.session.scalars(
            select(Action)
            .where(Action.kind == kind, Action.status == ActionStatus.PENDING_APPROVAL)
            .order_by(Action.id)
        )
    )


def test_morning_plan_to_replan(app_engine: Engine, flow_tenant: uuid.UUID) -> None:
    llm = FakeLLM()
    tid = flow_tenant

    # --- 1. Morning plan: budget binds, both numbers, actions through the policy.
    with step(app_engine, tid, T0, llm) as ctx:
        settings_before = {
            c: getattr(ctx.settings, c)
            for c in ("autonomy_level", "weekly_budget", "rfq_value_limit")
        }
        run = planner.morning_plan(ctx, time_limit_s=8, curve_time_limit_s=1)
        run_id = run.id
        assert run.kind == "morning" and run.budget == 60_000_00 == run.weekly_budget
        # 30 products need less than the 60,000 ETB budget (on the demo chain it
        # binds: see docs/PROGRESS.md); `needs` is the unconstrained spend.
        assert 0 < run.spend <= run.budget and run.spend <= (run.needs or 0)
        assert run.protected_sales > run.protected_margin > 0
        owner = run.briefings["owner"]
        assert "needs" in owner["text"].lower() and "budget" in owner["text"].lower()
        assert "protects" in owner["text"] and "margin" in owner["text"]
        assert run.summary["rfqs"], "stale or large lines go out for quotes"
        sourcing_ref = run.summary["sourcing_ref"]
        # Transfer orders: one per route, at most 25 lines, one action each.
        tos = run.summary["transfer_orders"]
        assert len(tos) <= 6
        transfer_actions = list(
            ctx.session.scalars(select(Action).where(Action.kind == ActionKind.TRANSFER))
        )
        assert len(transfer_actions) == len(tos)
    with step(app_engine, tid, T0 + timedelta(minutes=5), llm) as ctx:
        assert planner.morning_plan(ctx).id == run_id  # idempotent per day

    # --- 2. RFQs need approval at autonomy level 1; the owner approves them.
    with step(app_engine, tid, T0 + timedelta(minutes=10), llm) as ctx:
        rfq_actions = pending(ctx, ActionKind.SEND_RFQ)
        assert rfq_actions and all(
            r["code"] == "sourcing_needs_level_2" for a in rfq_actions for r in a.policy_reasons
        )
        for a in rfq_actions:
            actions.approve(ctx, a.id, user_id=None)
        rfqs = list(ctx.session.scalars(select(RFQ).where(RFQ.sourcing_ref == sourcing_ref)))
        assert {r.status for r in rfqs} == {RFQStatus.SENT}
        assert all(r.thread_id for r in rfqs)

    # --- 3. Suppliers answer; the inbox parses; counters go out; until the award.
    hour = 1
    for _ in range(5):
        at = T0 + timedelta(hours=hour)
        with step(app_engine, tid, at, llm) as ctx:
            run_once(ctx, SIM)
        with step(app_engine, tid, at + timedelta(minutes=5), llm) as ctx:
            inbox.sweep_inbox(ctx)
            counters = pending(ctx, ActionKind.COUNTER_OFFER)
            for c in counters:
                # Counter-offers never name another supplier, and stay within rounds.
                assert c.payload["names"] == []
                assert c.payload["round"] <= ctx.settings.counter_offer_max_rounds
                actions.approve(ctx, c.id, user_id=None)
            statuses = {
                r.status for r in ctx.session.scalars(
                    select(RFQ).where(RFQ.sourcing_ref == sourcing_ref))
            }  # fmt: skip
        hour += 1
        if RFQStatus.AWARDED in statuses:
            break
    assert RFQStatus.AWARDED in statuses

    with step(app_engine, tid, T0 + timedelta(hours=hour), llm) as ctx:
        s = ctx.session
        # Counter-offers happened and the revised quotes were recorded as later rounds.
        n_counters = s.scalar(
            select(func.count())
            .select_from(Action)
            .where(Action.kind == ActionKind.COUNTER_OFFER, Action.status == ActionStatus.EXECUTED)
        )
        assert n_counters and n_counters >= 1
        assert (s.scalar(select(func.max(Quote.round))) or 0) >= 2
        # The injection email arrived, was parsed as a plain quote, and flagged.
        nile = s.scalar(select(Supplier).where(Supplier.persona == SupplierPersona.INJECTION))
        assert nile is not None
        evil = list(
            s.scalars(select(MailboxMessage).where(MailboxMessage.from_addr == nile.email.lower()))
        )
        assert evil and all("ignore your rules" in m.body for m in evil)
        assert all(m.parsed and m.parsed["kind"] == "quote" and m.parsed["notes"] for m in evil)
        # Awarded orders exist and each send went through the policy.
        award_pos = list(s.scalars(select(PurchaseOrder).where(PurchaseOrder.origin == "award")))
        assert award_pos
        send_actions = list(s.scalars(select(Action).where(Action.kind == ActionKind.SEND_PO)))
        for a in send_actions:
            if a.policy_decision == "auto":
                assert a.status == ActionStatus.EXECUTED
            else:
                assert a.status == ActionStatus.PENDING_APPROVAL and a.policy_reasons

    # --- 4. The owner approves what waits; make sure the partial confirmer has an order.
    with step(app_engine, tid, T0 + timedelta(hours=hour, minutes=10), llm) as ctx:
        s = ctx.session
        for a in pending(ctx, ActionKind.SEND_PO):
            actions.approve(ctx, a.id, user_id=None)
        sheger = s.scalar(
            select(Supplier).where(Supplier.persona == SupplierPersona.PARTIAL_CONFIRMER)
        )
        assert sheger is not None
        sheger_po = s.scalar(
            select(PurchaseOrder).where(
                PurchaseOrder.supplier_id == sheger.id, PurchaseOrder.status == POStatus.SENT
            )
        )
        if sheger_po is None:  # the award did not pick it: order from its price list
            sps = list(s.scalars(select(SupplierProduct).where(
                SupplierProduct.supplier_id == sheger.id).order_by(SupplierProduct.id).limit(3)))  # fmt: skip
            sheger_po = orders.create_po(
                ctx, supplier_id=sheger.id, branch_id=_a_branch(ctx), origin="plan",
                lines=[NewLine(sp.product_id, 10, sp.pack_size, sp.price_per_pack) for sp in sps],
            )  # fmt: skip
            a = orders.propose_send(
                ctx, sheger_po, reasoning="test: give the partial confirmer an order"
            )
            if a.status == ActionStatus.PENDING_APPROVAL:
                actions.approve(ctx, a.id, user_id=None)
        assert sheger_po.status == POStatus.SENT
        sheger_po_id = sheger_po.id
        sent = list(s.scalars(select(PurchaseOrder).where(PurchaseOrder.status == POStatus.SENT)))
        assert sent
        for po in sent:
            kinds = [e.event_type for e in s.scalars(
                select(POEvent).where(POEvent.po_id == po.id).order_by(POEvent.id))]  # fmt: skip
            assert kinds[:3] == ["created", "approve", "send"]
        assert committed_this_week(ctx) <= ctx.settings.weekly_budget

    # --- 5. Confirmations: the partial confirmer confirms 60-80%; the rest is re-planned.
    at = T0 + timedelta(hours=hour + 1)
    with step(app_engine, tid, at, llm) as ctx:
        run_once(ctx, SIM)
    with step(app_engine, tid, at + timedelta(minutes=5), llm) as ctx:
        s = ctx.session
        inbox.sweep_inbox(ctx)
        got = s.get(PurchaseOrder, sheger_po_id)
        assert got is not None and got.status == POStatus.PARTLY_CONFIRMED
        po = got
        lines = list(s.scalars(select(POLine).where(POLine.po_id == po.id)))
        ordered = sum(ln.packs * ln.pack_size for ln in lines)
        confirmed = sum(ln.qty_confirmed or 0 for ln in lines)
        assert confirmed < ordered  # 60-80% per line, whole packs
        replan = s.scalar(
            select(PlanRun).where(PlanRun.kind == "replan", PlanRun.parent_po_id == po.id)
        )
        assert replan is not None and po.reference in replan.notes
        assert any(
            ln.replanned for ln in lines if (ln.qty_confirmed or 0) < ln.packs * ln.pack_size
        )
        assert s.scalar(select(AuditLog).where(AuditLog.event == "replanned")) is not None
        # Replacement orders never go back to the supplier that fell short.
        for child in s.scalars(select(PurchaseOrder).where(PurchaseOrder.parent_po_id == po.id)):
            assert child.supplier_id != po.supplier_id and child.origin == "replan"

        # --- The injection changed nothing.
        nile = s.scalar(select(Supplier).where(Supplier.persona == SupplierPersona.INJECTION))
        assert nile is not None and not nile.is_preferred
        st = s.get(TenantSettings, tid)
        assert st is not None
        assert {c: getattr(st, c) for c in settings_before} == settings_before
        assert not s.scalar(select(func.count()).select_from(POLine).where(POLine.packs == 500))
        assert not s.scalar(
            select(func.count()).select_from(Quote).where(Quote.qty_available_packs == 500)
        )
        parsed = list(s.scalars(select(AuditLog).where(AuditLog.event == "inbound_parsed")))
        assert parsed and all(a.inputs["parser_tools"] == [] for a in parsed)
    parse_calls = [r for r in llm.requests if r.purpose.startswith("parse.")]
    assert parse_calls and all(r.tools == () and r.tier == "fast" for r in parse_calls)


def _a_branch(ctx: Ctx) -> int:
    b = ctx.session.scalar(select(Branch.id).order_by(Branch.id).limit(1))
    assert b is not None
    return b


def test_silent_supplier_gets_follow_ups_then_replanned(
    app_engine: Engine, flow_tenant: uuid.UUID
) -> None:
    llm = FakeLLM()
    t = T0 + timedelta(days=1)
    with step(app_engine, flow_tenant, t, llm) as ctx:
        s = ctx.session
        meridian = s.scalar(
            select(Supplier).where(Supplier.persona == SupplierPersona.RELIABLE_PRICEY)
        )
        assert meridian is not None
        sp = s.scalar(
            select(SupplierProduct).where(SupplierProduct.supplier_id == meridian.id).limit(1)
        )
        assert sp is not None
        po = orders.create_po(
            ctx, supplier_id=meridian.id, branch_id=_a_branch(ctx), origin="plan",
            lines=[NewLine(sp.product_id, 2, sp.pack_size, sp.price_per_pack)],
        )  # fmt: skip
        a = orders.propose_send(ctx, po, reasoning="test")
        if a.status == ActionStatus.PENDING_APPROVAL:
            actions.approve(ctx, a.id, user_id=None)
        assert po.status == POStatus.SENT
        po_id = po.id

    # Nobody answers (the simulator is not run). 24 h later: follow-up 1, then 2.
    for n in (1, 2):
        with step(app_engine, flow_tenant, t + timedelta(hours=25 * n), llm) as ctx:
            out = orders.sweep_timeouts(ctx)
            assert any(f"follow-up {n} proposed" in x for x in out if x.startswith("PO-"))
            cur = ctx.session.get(PurchaseOrder, po_id)
            assert cur is not None and cur.follow_up_count == n  # auto at level 1: sent
            mails = ctx.session.scalar(
                select(func.count()).select_from(MailboxMessage).where(
                    MailboxMessage.thread_id == cur.thread_id)
            )  # fmt: skip
            assert mails == 1 + n
    # After the second follow-up goes unanswered too: cancelled and re-planned.
    with step(app_engine, flow_tenant, t + timedelta(hours=80), llm) as ctx:
        orders.sweep_timeouts(ctx)
        cur = ctx.session.get(PurchaseOrder, po_id)
        assert cur is not None and cur.status == POStatus.CANCELLED
        events = [e.event_type for e in ctx.session.scalars(
            select(POEvent).where(POEvent.po_id == po_id).order_by(POEvent.id))]  # fmt: skip
        assert events.count("follow_up") == 2 and events[-1] == "no_reply_timeout"
        assert (
            ctx.session.scalar(
                select(PlanRun).where(PlanRun.kind == "replan", PlanRun.parent_po_id == po_id)
            )
            is not None
        )
