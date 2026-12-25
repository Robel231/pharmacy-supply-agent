"""A new morning plan withdraws what older plans left undecided and unsent, and only that:
approving both would buy the same goods twice."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, func, select

from app.adapters.llm import FakeLLM
from app.db import tenant_session
from app.models import RFQ, Action, AuditLog, PlanRun, POLine, PurchaseOrder, Quote, TenantSettings
from app.models.enums import ActionKind, ActionStatus, POStatus, RFQStatus
from app.seed.generator import generate
from app.seed.loader import load
from app.services import actions, inbox, orders, planner, sourcing
from app.services.context import Ctx, make_ctx
from app.services.orders import NewLine
from app.simulator.engine import SimConfig, run_once
from tests.integration.conftest import END

pytestmark = pytest.mark.db

DAY1 = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
DAY2 = DAY1 + timedelta(days=1)


@pytest.fixture
def tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    slug = f"superseded-{uuid.uuid4().hex[:6]}"
    tid, _ = load(data, slug=slug, name="Superseded Pharmacy", engine=app_engine)
    with tenant_session(tid, app_engine) as s:
        st = s.get(TenantSettings, tid)
        assert st is not None
        st.autonomy_level = 0  # everything waits for the owner
        st.rfq_value_limit = 500_00
    return tid


def plan(ctx: Ctx) -> PlanRun:
    return planner.morning_plan(ctx, curve=False, time_limit_s=5)


def waiting(ctx: Ctx, kind: ActionKind | None = None) -> list[Action]:
    q = select(Action).where(Action.status == ActionStatus.PENDING_APPROVAL).order_by(Action.id)
    return list(ctx.session.scalars(q if kind is None else q.where(Action.kind == kind)))


def order(ctx: Ctx, run_id: int, origin: str, quote_id: int | None = None) -> Action:
    rfq = ctx.session.scalars(select(RFQ).order_by(RFQ.id)).first()
    assert rfq is not None
    line = sourcing._rfq_lines(ctx, rfq)[0]
    branch = int(next(iter(line.branch_units)))
    po = orders.create_po(
        ctx, supplier_id=rfq.supplier_id, branch_id=branch, origin=origin, plan_run_id=run_id,
        lines=[NewLine(line.product_id, 1, line.pack_size, 100_00, 0, 0, quote_id)],
    )  # fmt: skip
    return orders.propose_send(ctx, po, reasoning="test")


def test_a_new_plan_withdraws_the_unsent_proposals_of_older_plans(
    app_engine: Engine, tenant: uuid.UUID
) -> None:
    llm = FakeLLM()

    def at(when: datetime) -> Ctx:
        return make_ctx(s, now=when, backend=llm)

    with tenant_session(tenant, app_engine) as s:
        ctx = at(DAY1)
        first = plan(ctx)
        old_ref = first.summary["sourcing_ref"]
        asks = waiting(ctx, ActionKind.SEND_RFQ)
        assert len(asks) >= 2
        sent, unsent = asks[0], asks[1:]
        actions.approve(ctx, sent.id, user_id=None)
        sent_rfq = s.get(RFQ, sent.payload["rfq_id"])
        assert sent_rfq is not None and sent_rfq.status == RFQStatus.SENT
        line = sourcing._rfq_lines(ctx, sent_rfq)[0]
        quote = Quote(
            tenant_id=tenant, rfq_id=None, supplier_id=sent_rfq.supplier_id,
            product_id=line.product_id, price_per_pack=100_00, pack_size=line.pack_size,
            created_at=DAY1,
        )  # fmt: skip
        s.add(quote)
        s.flush()
        listed = order(ctx, first.id, "plan")
        quoted = order(ctx, first.id, "plan", quote.id)
        replacement = order(ctx, first.id, "replan")
        before = {a.id for a in waiting(ctx)}

        # A what-if is only a question.
        planner.what_if(ctx, 40_000_00, time_limit_s=2)
        assert {a.id for a in waiting(ctx)} == before
        ids = {"unsent": [a.id for a in unsent], "listed": listed.id, "first": first.id}
        keep = {quoted.id, replacement.id}

    with tenant_session(tenant, app_engine) as s:
        ctx = at(DAY2)
        second = plan(ctx)
        withdrawn = set(second.summary["withdrawn_actions"])
        assert {*ids["unsent"], ids["listed"]} <= withdrawn and not keep & withdrawn
        assert keep <= {a.id for a in waiting(ctx)}
        # Nothing of the new plan went, and every ask still waiting belongs to it.
        asked = {a.payload["rfq_id"] for a in waiting(ctx, ActionKind.SEND_RFQ)}
        assert asked and asked == set(second.summary["rfqs"])
        for aid in withdrawn:
            act = s.get(Action, aid)
            assert act is not None and act.status == ActionStatus.WITHDRAWN
            with pytest.raises(actions.ActionError, match="is withdrawn"):
                actions.approve(ctx, aid, user_id=None)
        po = s.get(PurchaseOrder, listed.payload["po_id"])
        assert po is not None and po.status == POStatus.CANCELLED
        old = list(s.scalars(select(RFQ).where(RFQ.sourcing_ref == old_ref).order_by(RFQ.id)))
        assert [r.status for r in old].count(RFQStatus.WITHDRAWN) == len(old) - 1
        logged = s.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.event == "action_withdrawn")
        )
        assert logged == len(withdrawn)
        assert any("were withdrawn" in i for i in second.briefings["owner"]["facts"]["items"])

    # The supplier that was asked still answers, and only what it quoted can be ordered:
    # the rest is the newer plan's business, not a price-list order of the old one.
    with tenant_session(tenant, app_engine) as s:
        run_once(at(DAY2 + timedelta(minutes=5)), SimConfig(base_delay_s=0))
    with tenant_session(tenant, app_engine) as s:
        ctx = at(DAY2 + timedelta(minutes=10))
        inbox.sweep_inbox(ctx)
        for a in waiting(ctx, ActionKind.COUNTER_OFFER):
            actions.reject(ctx, a.id, user_id=None)
        sourcing.award_overdue(ctx)
        old = list(s.scalars(select(RFQ).where(RFQ.sourcing_ref == old_ref)))
        assert RFQStatus.AWARDED in {r.status for r in old}
        made = list(
            s.scalars(
                select(POLine)
                .join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
                .where(PurchaseOrder.notes == f"Sourcing {old_ref}")
            )
        )
        assert made and all(ln.quote_id is not None for ln in made)


def test_a_fully_withdrawn_round_orders_nothing(app_engine: Engine, tenant: uuid.UUID) -> None:
    llm = FakeLLM()
    with tenant_session(tenant, app_engine) as s:
        first = plan(make_ctx(s, now=DAY1, backend=llm))
        old_ref = first.summary["sourcing_ref"]
    with tenant_session(tenant, app_engine) as s:
        ctx = make_ctx(s, now=DAY2, backend=llm)
        second = plan(ctx)
        old = list(s.scalars(select(RFQ).where(RFQ.sourcing_ref == old_ref)))
        assert old and {r.status for r in old} == {RFQStatus.WITHDRAWN}
        n = s.scalar(select(func.count()).select_from(PurchaseOrder))
        assert sourcing.try_award(ctx, old_ref, force=True) is None
        assert s.scalar(select(func.count()).select_from(PurchaseOrder)) == n
        # The same plan asked for again the same day withdraws nothing more.
        assert planner.withdraw_superseded(ctx, second) == []
