"""Morning briefings by role, written by the agent model from facts computed here.

- **Owner**: the cash plan ("needs X, budget Y, here is what the next 10,000 birr
  buys"), protected sales and margin, what waits for approval (largest first),
  sourcing under way, transfer orders, and expiry risk.
- **Branch staff**: transfer orders to pack and to receive, and deliveries expected.

Telegram delivery arrives in Phase 5; the texts are stored on the plan run and served
by the API."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.agent.prompts import BRIEFING_SYSTEM, facts_block
from app.agent.schemas import Briefing
from app.models import RFQ, Action, Branch, PlanRun, PurchaseOrder, Supplier, TransferOrder
from app.models.enums import ActionStatus, POStatus, TransferStatus
from app.services.context import Ctx
from app.timeutil import EAT

NEXT_STEP = 10_000_00  # santim: "what the next 10,000 birr buys"


def birr(santim: float) -> str:
    return f"{santim / 100:,.0f}"


def next_money(run: PlanRun) -> dict[str, Any] | None:
    """What the next 10,000 birr would protect, from the stored curve."""
    pts = {c["budget"]: c for c in run.curve}
    base, nxt = pts.get(run.budget), pts.get(run.budget + NEXT_STEP)
    if not base or not nxt:
        return None
    return {
        "extra_sales": nxt["protected_sales"] - base["protected_sales"],
        "extra_margin": nxt["protected_margin"] - base["protected_margin"],
        "products": [p["product"] for p in nxt.get("top_products", [])[:5]],
    }


def owner_facts(ctx: Ctx, run: PlanRun) -> dict[str, Any]:
    pending = list(
        ctx.session.scalars(
            select(Action)
            .where(Action.status == ActionStatus.PENDING_APPROVAL)
            .order_by(Action.value.desc())
        )
    )
    rfqs = list(ctx.session.scalars(select(RFQ).where(RFQ.plan_run_id == run.id)))
    tos = list(
        ctx.session.scalars(select(TransferOrder).where(TransferOrder.plan_run_id == run.id))
    )
    items = [
        f"Cash: the plan needs {birr(run.needs or run.spend)} ETB this week; budget left "
        f"{birr(run.budget)} ETB of {birr(run.weekly_budget)} ETB; "
        f"planned spend {birr(run.spend)} ETB.",
        f"It protects {birr(run.protected_sales)} ETB of expected sales "
        f"({birr(run.protected_margin)} ETB of margin).",
    ]
    nm = next_money(run)
    if nm and nm["extra_sales"] > 0:
        items.append(
            f"The next 10,000 ETB would protect about {birr(nm['extra_sales'])} ETB more sales "
            f"({birr(nm['extra_margin'])} ETB margin), mostly {', '.join(nm['products'][:3])}."
        )
    elif nm is not None:
        items.append("More money would not protect more sales this week.")
    if pending:
        top = "; ".join(f"#{a.id} {a.summary}" for a in pending[:3])
        items.append(f"{len(pending)} actions wait for your approval: {top}.")
    withdrawn = run.summary.get("withdrawn_actions") or []
    if withdrawn:
        items.append(
            f"{len(withdrawn)} undecided proposals of older plans were withdrawn: today's plan "
            "replaces them."
        )
    if rfqs:
        items.append(f"Requests for quotes out to {len(rfqs)} suppliers ({rfqs[0].sourcing_ref}).")
    if tos:
        items.append(
            f"{len(tos)} transfer orders between branches ({sum(t.lines for t in tos)} lines)."
        )
    risk = run.summary.get("expiry_risk_value", 0)
    if risk:
        items.append(
            f"Expiry risk: {run.summary.get('expiry_risk_batches')} batches, "
            f"{birr(risk)} ETB at cost."
        )
    return {
        "role": "owner",
        "date": run.plan_date.isoformat(),
        "headline": f"Needs {birr(run.needs or run.spend)} ETB, budget {birr(run.budget)} ETB",
        "items": items,
    }


def staff_facts(ctx: Ctx, run: PlanRun, branch: Branch) -> dict[str, Any]:
    names = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    sup = {s.id: s.name for s in ctx.session.scalars(select(Supplier))}
    active = (TransferStatus.PROPOSED, TransferStatus.APPROVED, TransferStatus.IN_TRANSIT)
    out_tos = list(
        ctx.session.scalars(
            select(TransferOrder).where(
                TransferOrder.from_branch_id == branch.id, TransferOrder.status.in_(active)
            )
        )
    )
    in_tos = list(
        ctx.session.scalars(
            select(TransferOrder).where(
                TransferOrder.to_branch_id == branch.id, TransferOrder.status.in_(active)
            )
        )
    )
    pos = list(
        ctx.session.scalars(
            select(PurchaseOrder).where(
                PurchaseOrder.branch_id == branch.id,
                PurchaseOrder.status.in_(
                    (POStatus.SENT, POStatus.CONFIRMED, POStatus.PARTLY_CONFIRMED, POStatus.SHIPPED)
                ),
            )
        )
    )
    items = [
        f"Pack {t.reference} for {names[t.to_branch_id]}: {t.lines} lines, {t.units} units "
        f"({t.status.value})."
        for t in out_tos
    ]
    items += [
        f"Expect {t.reference} from {names[t.from_branch_id]}: {t.lines} lines." for t in in_tos
    ]
    for p in pos:
        when = p.expected_at.astimezone(EAT).date().isoformat() if p.expected_at else "soon"
        late = p.expected_at is not None and p.expected_at < ctx.now
        items.append(
            f"Delivery {p.reference} from {sup[p.supplier_id]} "
            + (f"overdue since {when}" if late else f"expected {when}")
            + f" ({p.status.value})."
        )
    if not items:
        items = ["Nothing to pack or receive today."]
    return {
        "role": "branch_staff",
        "branch": branch.name,
        "date": run.plan_date.isoformat(),
        "headline": f"{branch.name}: {len(out_tos)} to pack, {len(in_tos) + len(pos)} arriving",
        "items": items,
    }


def write_briefings(ctx: Ctx, run: PlanRun) -> dict[str, Any]:
    out: dict[str, Any] = {}
    audiences: list[tuple[str, dict[str, Any]]] = [("owner", owner_facts(ctx, run))]
    for b in ctx.session.scalars(select(Branch).order_by(Branch.id)):
        audiences.append((f"branch:{b.id}", staff_facts(ctx, run, b)))
    for key, facts in audiences:
        res = ctx.llm.structured(
            purpose=f"briefing.{facts['role']}",
            tier="agent",
            system=BRIEFING_SYSTEM,
            prompt=facts_block(facts) + "\nWrite the briefing.",
            schema=Briefing,
            ref=f"plan_run:{run.id}",
        )
        out[key] = {"headline": res.value.headline, "text": res.value.text, "facts": facts}
    run.briefings = out
    return out
