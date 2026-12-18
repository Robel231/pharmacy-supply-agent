"""Purchase orders: drafting them, sending them through the action executor, and moving
them through the state machine (`core.order_fsm`) as suppliers reply or time passes.

Every transition is a `po_events` row. Effects the state machine returns are carried
out here: a follow-up email becomes a `follow_up` action (policy applies), "re-plan"
runs the optimiser for the missing units (`services.replan`), "notify owner" is an
audit entry the briefing and (Phase 5) Telegram pick up.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.agent.schemas import SupplierMessage, etb
from app.core.order_fsm import (
    EventName,
    InvalidTransition,
    OrderLine,
    OrderState,
    TimeoutConfig,
    Transition,
    apply,
    due_timeouts,
)
from app.core.policy import ActionFacts
from app.core.sourcing import pct_above
from app.core.text_match import match_names
from app.models import (
    Action,
    Branch,
    POEvent,
    POLine,
    Product,
    ProductAlias,
    PurchaseOrder,
    Supplier,
)
from app.models.enums import ActionKind, POStatus
from app.services import actions as actions_service
from app.services import mail as mail_service
from app.services.actions import ExecResult
from app.services.audit import audit
from app.services.context import Ctx
from app.services.supplier_data import all_supplier_stats, last_paid_unit_price
from app.timeutil import EAT

# Orders that hold cash this week once approved.
COMMITTED = (
    POStatus.APPROVED,
    POStatus.SENT,
    POStatus.CONFIRMED,
    POStatus.PARTLY_CONFIRMED,
    POStatus.SHIPPED,
    POStatus.RECEIVED,
    POStatus.INVOICED,
    POStatus.MATCHED,
    POStatus.CLOSED,
)
OPEN = (POStatus.SENT, POStatus.CONFIRMED, POStatus.PARTLY_CONFIRMED, POStatus.SHIPPED)


@dataclass(frozen=True)
class NewLine:
    product_id: int
    packs: int
    pack_size: int
    price_per_pack: int
    protected_sales: int = 0
    protected_margin: int = 0
    quote_id: int | None = None


# ------------------------------------------------------------------- money and refs


def week_start(now: datetime) -> datetime:
    """Monday 00:00 in Addis Ababa of the week containing `now`."""
    local = now.astimezone(EAT)
    monday = (local - timedelta(days=local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return monday


def line_value(line: POLine) -> int:
    """Cash a line commits: what the supplier confirmed, else what we ordered."""
    if line.qty_confirmed is not None and line.pack_size > 0:
        return round(line.qty_confirmed / line.pack_size * line.price_per_pack)
    return line.packs * line.price_per_pack


def committed_this_week(ctx: Ctx, exclude_po_id: int | None = None) -> int:
    """Cash this week's approved orders hold. Only orders approved through the app
    count (they carry `approved_at`): orders placed before the agent was switched on
    are on order for the plan but are not drawn from its weekly budget."""
    start = week_start(ctx.now)
    stamp = PurchaseOrder.approved_at
    q = (
        select(POLine)
        .join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
        .where(
            PurchaseOrder.status.in_(COMMITTED), stamp >= start, stamp < start + timedelta(days=7)
        )
    )
    if exclude_po_id is not None:
        q = q.where(PurchaseOrder.id != exclude_po_id)
    return sum(line_value(ln) for ln in ctx.session.scalars(q))


def next_reference(ctx: Ctx, prefix: str, model: Any) -> str:
    day = ctx.now.astimezone(EAT).strftime("%y%m%d")
    stem = f"{prefix}-{day}-"
    n = ctx.session.scalar(
        select(func.count()).select_from(model).where(model.reference.like(f"{stem}%"))
    )
    return f"{stem}{(n or 0) + 1:03d}"


# ------------------------------------------------------------------------- drafts


def create_po(
    ctx: Ctx,
    *,
    supplier_id: int,
    branch_id: int,
    lines: list[NewLine],
    origin: str,
    plan_run_id: int | None = None,
    parent_po_id: int | None = None,
    notes: str = "",
) -> PurchaseOrder:
    po = PurchaseOrder(
        tenant_id=ctx.tenant_id,
        reference=next_reference(ctx, "PO", PurchaseOrder),
        supplier_id=supplier_id,
        branch_id=branch_id,
        status=POStatus.DRAFT,
        total_value=sum(ln.packs * ln.price_per_pack for ln in lines),
        origin=origin,
        plan_run_id=plan_run_id,
        parent_po_id=parent_po_id,
        notes=notes,
        created_at=ctx.now,
    )
    ctx.session.add(po)
    ctx.session.flush()
    for ln in lines:
        ctx.session.add(
            POLine(
                tenant_id=ctx.tenant_id,
                po_id=po.id,
                product_id=ln.product_id,
                packs=ln.packs,
                pack_size=ln.pack_size,
                price_per_pack=ln.price_per_pack,
                quote_id=ln.quote_id,
                protected_sales=ln.protected_sales,
                protected_margin=ln.protected_margin,
            )
        )
    ctx.session.add(
        POEvent(
            tenant_id=ctx.tenant_id,
            po_id=po.id,
            from_status=None,
            to_status="draft",
            event_type="created",
            actor=ctx.actor,
            created_at=ctx.now,
            payload={"origin": origin, "lines": len(lines), "value": po.total_value},
        )
    )
    ctx.session.flush()
    return po


def lines_of(ctx: Ctx, po: PurchaseOrder) -> list[POLine]:
    return list(
        ctx.session.scalars(select(POLine).where(POLine.po_id == po.id).order_by(POLine.id))
    )


def propose_send(
    ctx: Ctx, po: PurchaseOrder, *, reasoning: str, inputs: dict[str, Any] | None = None
) -> Action:
    """Draft the order email and propose sending it; the policy decides who sends it."""
    supplier = ctx.session.get(Supplier, po.supplier_id)
    branch = ctx.session.get(Branch, po.branch_id)
    assert supplier is not None and branch is not None
    lines = lines_of(ctx, po)
    products = {
        p.id: p
        for p in ctx.session.scalars(
            select(Product).where(Product.id.in_([ln.product_id for ln in lines]))
        )
    }
    facts = {
        "kind": "po",
        "reference": po.reference,
        "supplier_name": supplier.name,
        "branch_name": branch.name,
        "branch_address": branch.address,
        "lines": [
            {
                "product": products[ln.product_id].name,
                "packs": ln.packs,
                "pack_size": ln.pack_size,
                "price_per_pack": etb(ln.price_per_pack),
                "line_total": etb(ln.packs * ln.price_per_pack),
            }
            for ln in lines
        ],
        "total": etb(po.total_value),
    }
    draft, usage = mail_service.write_email(ctx, "email.po", facts, ref=f"po:{po.id}")
    protected = sum(ln.protected_sales for ln in lines)
    margin = sum(ln.protected_margin for ln in lines)
    summary = (
        f"Send {po.reference} to {supplier.name} for {branch.name}: {len(lines)} lines, "
        f"{etb(po.total_value)} ETB"
    )
    if protected:
        summary += f"; protects {etb(protected)} ETB of sales ({etb(margin)} ETB margin)"
    return actions_service.propose(
        ctx,
        ActionKind.SEND_PO,
        key=f"send_po:{po.id}",
        payload={
            "po_id": po.id,
            "reference": po.reference,
            "to": supplier.email,
            "subject": draft.subject,
            "body": draft.body,
        },
        summary=summary,
        value=po.total_value,
        reasoning=reasoning,
        inputs={"po": po.reference, "origin": po.origin, **(inputs or {})},
        usage=usage,
    )


# --------------------------------------------------------------- state machine


def state_of(ctx: Ctx, po: PurchaseOrder) -> OrderState:
    late = ctx.session.scalar(
        select(func.count())
        .select_from(POEvent)
        .where(POEvent.po_id == po.id, POEvent.event_type == "late")
    )
    return OrderState(
        status=po.status.value,
        lines=tuple(
            OrderLine(
                ln.id, ln.product_id, ln.packs * ln.pack_size, ln.qty_confirmed, ln.qty_received
            )
            for ln in lines_of(ctx, po)
        ),
        sent_at=po.sent_at,
        last_contact_at=po.last_contact_at,
        expected_at=po.expected_at,
        follow_ups=po.follow_up_count,
        late_flagged=bool(late),
    )


def record(
    ctx: Ctx, po: PurchaseOrder, t: Transition, *, payload: dict[str, Any] | None = None
) -> POEvent:
    """Write a transition to the order and its lines, and log it as a `po_events` row."""
    po.status = POStatus(t.to_status)
    po.sent_at = t.order.sent_at
    po.last_contact_at = t.order.last_contact_at
    po.follow_up_count = t.order.follow_ups
    if t.event == "approve":
        po.approved_at = ctx.now
    if t.event == "confirm":
        po.confirmed_at = ctx.now
        by_id = {ln.line_id: ln for ln in t.order.lines}
        for row in lines_of(ctx, po):
            row.qty_confirmed = by_id[row.id].confirmed_units
        po.total_value = sum(line_value(ln) for ln in lines_of(ctx, po))
    ev = POEvent(
        tenant_id=ctx.tenant_id,
        po_id=po.id,
        from_status=t.from_status,
        to_status=t.to_status,
        event_type=t.event,
        actor=ctx.actor,
        created_at=ctx.now,
        payload={**t.payload, **(payload or {}), "effects": [e.kind for e in t.effects]},
    )
    ctx.session.add(ev)
    ctx.session.flush()
    return ev


def transition(
    ctx: Ctx, po: PurchaseOrder, event: EventName, *, confirmed_units: dict[int, int] | None = None
) -> Transition:
    t = apply(state_of(ctx, po), event, at=ctx.now, confirmed_units=confirmed_units)
    record(ctx, po, t)
    run_effects(ctx, po, t)
    return t


def run_effects(ctx: Ctx, po: PurchaseOrder, t: Transition) -> None:
    from app.services import replan  # noqa: PLC0415 - late import: replan builds new orders through this module

    for eff in t.effects:
        if eff.kind == "replan" and eff.units:
            replan.replan_missing(ctx, po, eff.units, reason=eff.reason)
        elif eff.kind == "notify_owner":
            audit(
                ctx,
                "owner_notified",
                inputs={"po": po.reference, "reason": eff.reason},
                reasoning=f"{po.reference}: {eff.reason}",
            )
        elif eff.kind == "send_follow_up":
            propose_follow_up(ctx, po)


# ---------------------------------------------------------------- supplier replies


def handle_supplier_message(ctx: Ctx, po: PurchaseOrder, parsed: SupplierMessage) -> str:
    """Apply a parsed supplier email to an order. Returns what happened, for the log.
    Only the fields matter: notes are never read as instructions."""
    try:
        if parsed.kind == "confirmation":
            lines = lines_of(ctx, po)
            names = _line_names(ctx, lines)
            matched = match_names(
                [p.product_text for p in parsed.lines], [(ln.id, names[ln.id]) for ln in lines]
            )
            confirmed: dict[int, int] = {}
            by_id = {ln.id: ln for ln in lines}
            for i, line_id in matched.items():
                packs = parsed.lines[i].qty_confirmed_packs
                if packs is not None:
                    confirmed[line_id] = max(0, packs) * by_id[line_id].pack_size
            t = transition(ctx, po, "confirm", confirmed_units=confirmed)
            if po.expected_at is None:
                po.expected_at = _expected_at(ctx, po)
            return f"{po.reference} {t.to_status}"
        if parsed.kind == "decline":
            t = transition(ctx, po, "decline")
            return f"{po.reference} declined by supplier"
        if parsed.kind == "shipped":
            t = transition(ctx, po, "ship")
            return f"{po.reference} {t.to_status}"
    except InvalidTransition as e:
        return f"{po.reference}: ignored {parsed.kind} ({e})"
    po.last_contact_at = ctx.now
    return f"{po.reference}: {parsed.kind} noted, no state change"


def _line_names(ctx: Ctx, lines: list[POLine]) -> dict[int, list[str]]:
    pids = [ln.product_id for ln in lines]
    products = {p.id: p for p in ctx.session.scalars(select(Product).where(Product.id.in_(pids)))}
    aliases: dict[int, list[str]] = {}
    for a in ctx.session.scalars(select(ProductAlias).where(ProductAlias.product_id.in_(pids))):
        aliases.setdefault(a.product_id, []).append(a.alias)
    return {
        ln.id: [
            products[ln.product_id].name,
            products[ln.product_id].generic_name,
            *aliases.get(ln.product_id, []),
        ]
        for ln in lines
    }


def _expected_at(ctx: Ctx, po: PurchaseOrder) -> datetime:
    stats = all_supplier_stats(ctx.session, ctx.now).get(po.supplier_id)
    days = stats.lead_time_mean if stats else 7.0
    return (po.sent_at or ctx.now) + timedelta(days=math.ceil(days))


# ------------------------------------------------------------------- timeouts


def sweep_timeouts(ctx: Ctx) -> list[str]:
    s = ctx.settings
    cfg = TimeoutConfig(float(s.follow_up_after_hours), s.max_follow_ups, float(s.late_grace_days))
    done: list[str] = []
    for po in list(
        ctx.session.scalars(select(PurchaseOrder).where(PurchaseOrder.status.in_(OPEN)))
    ):
        for t in due_timeouts(state_of(ctx, po), ctx.now, cfg):
            if t.event == "follow_up":
                n = po.follow_up_count + 1
                propose_follow_up(ctx, po)
                done.append(f"{po.reference}: follow-up {n} proposed")
            else:
                record(ctx, po, t)
                run_effects(ctx, po, t)
                done.append(f"{po.reference}: {t.event}")
    return done


def propose_follow_up(ctx: Ctx, po: PurchaseOrder) -> Action:
    n = po.follow_up_count + 1
    supplier = ctx.session.get(Supplier, po.supplier_id)
    assert supplier is not None
    facts = {
        "kind": "follow_up",
        "reference": po.reference,
        "supplier_name": supplier.name,
        "original_subject": f"Purchase order [{po.reference}]",
        "sent_on": po.sent_at.astimezone(EAT).date().isoformat() if po.sent_at else "",
        "follow_up_number": n,
    }
    draft, usage = mail_service.write_email(ctx, "email.follow_up", facts, ref=f"po:{po.id}")
    return actions_service.propose(
        ctx,
        ActionKind.FOLLOW_UP,
        key=f"follow_up:po:{po.id}:{n}",
        payload={
            "po_id": po.id,
            "n": n,
            "to": supplier.email,
            "subject": draft.subject,
            "body": draft.body,
        },
        summary=f"Chase {supplier.name} about {po.reference} (no reply, reminder {n})",
        value=0,
        reasoning=f"No reply {ctx.settings.follow_up_after_hours} h after the last contact.",
        usage=usage,
    )


# ------------------------------------------------------------------- handlers


class SendPOHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        po = ctx.session.get(PurchaseOrder, action.payload["po_id"])
        assert po is not None
        supplier = ctx.session.get(Supplier, po.supplier_id)
        assert supplier is not None
        lines = lines_of(ctx, po)
        products = {
            p.id: p
            for p in ctx.session.scalars(
                select(Product).where(Product.id.in_([ln.product_id for ln in lines]))
            )
        }
        paid = last_paid_unit_price(ctx.session, po.supplier_id, products)
        rises: list[tuple[str, float]] = []
        drops: list[tuple[str, float]] = []
        for ln in lines:
            ref = paid.get(ln.product_id)
            unit = ln.price_per_pack / ln.pack_size
            if ref and unit > ref:
                rises.append((products[ln.product_id].name, round(pct_above(unit, ref), 1)))
            elif ref and unit < ref:
                drops.append((products[ln.product_id].name, round((ref - unit) / ref * 100, 1)))
        return ActionFacts(
            kind="send_po",
            value=po.total_value,
            committed_this_week=committed_this_week(ctx, exclude_po_id=po.id),
            supplier_preferred=supplier.is_preferred,
            origin=po.origin,
            controlled_products=tuple(
                products[ln.product_id].name
                for ln in lines
                if products[ln.product_id].is_controlled
            ),
            price_rises=tuple(rises),
            price_drops=tuple(drops),
            below_supplier_minimum=po.total_value < supplier.min_order_value,
        )

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        po = ctx.session.get(PurchaseOrder, action.payload["po_id"])
        assert po is not None
        if po.status == POStatus.DRAFT:
            transition(ctx, po, "approve")
        msg = mail_service.send(
            ctx,
            to=action.payload["to"],
            subject=action.payload["subject"],
            body=action.payload["body"],
            ref=f"po:{po.id}",
            key=f"po:{po.id}:send",
        )
        po.thread_id = msg.thread_id
        transition(ctx, po, "send")
        po.expected_at = _expected_at(ctx, po)
        return ExecResult(
            f"{po.reference} sent to {action.payload['to']}",
            details={"message_id": msg.message_id, "thread_id": msg.thread_id},
        )

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        po = ctx.session.get(PurchaseOrder, action.payload["po_id"])
        if po is not None and po.status in (POStatus.DRAFT, POStatus.APPROVED):
            transition(ctx, po, "cancel")


class FollowUpHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(kind="follow_up")

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        po = ctx.session.get(PurchaseOrder, action.payload["po_id"])
        assert po is not None
        if po.status != POStatus.SENT:
            return ExecResult(f"{po.reference} is {po.status.value}: no follow-up needed")
        msg = mail_service.send(
            ctx,
            to=action.payload["to"],
            subject=action.payload["subject"],
            body=action.payload["body"],
            ref=f"po:{po.id}",
            key=f"po:{po.id}:follow_up:{action.payload['n']}",
            thread_id=po.thread_id,
        )
        # Record the transition but do not run its effect: the reminder email that
        # effect asks for is the one just sent (running it would propose another).
        record(ctx, po, apply(state_of(ctx, po), "follow_up", at=ctx.now))
        return ExecResult(
            f"reminder {action.payload['n']} for {po.reference} sent",
            details={"message_id": msg.message_id},
        )

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        return None


actions_service.register(ActionKind.SEND_PO, SendPOHandler())
actions_service.register(ActionKind.FOLLOW_UP, FollowUpHandler())
