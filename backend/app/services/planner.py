"""The planner agent's morning job and the owner's what-if.

`morning_plan` runs once per tenant and day (a second call returns the same run):

1. cash: the weekly budget minus what approved orders already committed this week;
2. forecast and solve the buying plan with that cash (`services.planning`), with the
   marginal value curve and a probe at ten times the budget, whose spend is what the
   plan *needs* ("needs X, budget Y");
3. store the run (lines with their "why", transfers, unfunded lines, the curve);
4. transfer orders, one per route (`services.transfers`);
5. purchases: products worth at least the RFQ value limit, or whose newest price is
   stale, go out for quotes (`services.sourcing`); the rest become draft purchase
   orders per supplier and branch, each proposed as a `send_po` action;
6. the policy decides each action (auto or approval);
7. what older plans still had waiting and unsent is withdrawn (`withdraw_superseded`);
8. briefings for the owner and each branch (`services.briefing`).

The model writes emails and briefings from facts; every quantity and price above
comes from the optimiser.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from sqlalchemy import and_, func, or_, select

from app.core.sourcing import ProductBuy, needs_rfq
from app.models import RFQ, Action, PlanRun, POLine, PurchaseOrder, Supplier, SupplierProduct
from app.models.enums import ActionKind, ActionStatus, POStatus, RFQStatus
from app.services import actions as actions_service
from app.services import inventory
from app.services import orders as orders_service
from app.services import sourcing as sourcing_service
from app.services import transfers as transfers_service
from app.services.audit import audit
from app.services.briefing import write_briefings
from app.services.context import Ctx
from app.services.orders import NewLine, committed_this_week
from app.services.plan_store import store_plan
from app.services.planning import default_curve_budgets, run_plan
from app.timeutil import EAT

NEEDS_PROBE_FACTOR = 10
NEEDS_PROBE_MIN = 500_000_00  # santim


def needs_probe(budget: int) -> int:
    return max(budget * NEEDS_PROBE_FACTOR, NEEDS_PROBE_MIN)


def existing_morning(ctx: Ctx, plan_date: date) -> PlanRun | None:
    return ctx.session.scalar(
        select(PlanRun)
        .where(PlanRun.kind == "morning", PlanRun.plan_date == plan_date)
        .order_by(PlanRun.id.desc())
        .limit(1)
    )


def price_ages(ctx: Ctx, pids: list[int], today: date) -> dict[int, int]:
    """Days since the newest catalogue price any supplier gave for each product."""
    rows = ctx.session.execute(
        select(SupplierProduct.product_id, func.max(SupplierProduct.price_updated_at))
        .where(SupplierProduct.product_id.in_(pids))
        .group_by(SupplierProduct.product_id)
    ).all()
    return {pid: (today - ts.astimezone(EAT).date()).days for pid, ts in rows if ts is not None}


def split_buys(
    ctx: Ctx, run: PlanRun, today: date
) -> tuple[list[dict[str, Any]], dict[int, str], list[dict[str, Any]]]:
    """(lines to source by RFQ, reason per product, lines to order from the price list)."""
    value: dict[int, int] = defaultdict(int)
    for ln in run.lines:
        value[ln["product_id"]] += ln["cost"]
    ages = price_ages(ctx, list(value), today)
    reasons: dict[int, str] = {}
    for pid, v in value.items():
        why = needs_rfq(
            ProductBuy(pid, v, ages.get(pid)),
            value_limit=ctx.settings.rfq_value_limit,
            stale_days=ctx.settings.price_stale_days,
        )
        if why:
            reasons[pid] = why
    rfq_lines = [ln for ln in run.lines if ln["product_id"] in reasons]
    direct = [ln for ln in run.lines if ln["product_id"] not in reasons]
    return rfq_lines, reasons, direct


def hold_short_orders(
    ctx: Ctx, direct: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(lines to order now, lines held for the award).

    The optimiser met each supplier's minimum order per branch with all its lines.
    Taking products out for quotes can leave an order below that minimum; such an
    order waits for the award and joins the awarded order to the same supplier and
    branch (or goes alone, flagged below minimum, if that supplier wins nothing)."""
    rows = ctx.session.execute(select(Supplier.id, Supplier.min_order_value)).all()
    minimum: dict[int, int] = {r[0]: r[1] for r in rows}
    totals: dict[tuple[int, int], int] = defaultdict(int)
    for ln in direct:
        totals[(ln["supplier_id"], ln["branch_id"])] += ln["cost"]
    short = {k for k, v in totals.items() if v < minimum.get(k[0], 0)}
    now = [ln for ln in direct if (ln["supplier_id"], ln["branch_id"]) not in short]
    held = [ln for ln in direct if (ln["supplier_id"], ln["branch_id"]) in short]
    return now, held


def draft_orders(ctx: Ctx, run: PlanRun, lines: list[dict[str, Any]]) -> list[int]:
    """Draft purchase orders per (supplier, branch) and propose sending each."""
    groups: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for ln in lines:
        groups[(ln["supplier_id"], ln["branch_id"])].append(ln)
    po_ids: list[int] = []
    for (sid, bid), group in sorted(groups.items()):
        po = orders_service.create_po(
            ctx,
            supplier_id=sid,
            branch_id=bid,
            origin="plan",
            plan_run_id=run.id,
            lines=[
                NewLine(
                    ln["product_id"],
                    ln["packs"],
                    ln["pack_size"],
                    ln["price_per_pack"],
                    ln["protected_sales"],
                    ln["protected_margin"],
                )
                for ln in group
            ],
            notes=f"Morning plan {run.plan_date.isoformat()}",
        )
        sales = sum(ln["protected_sales"] for ln in group)
        margin = sum(ln["protected_margin"] for ln in group)
        orders_service.propose_send(
            ctx,
            po,
            reasoning=(
                f"Morning plan: {len(group)} lines from the price list; they protect "
                f"{sales / 100:,.0f} ETB of sales ({margin / 100:,.0f} ETB margin)."
            ),
            inputs={"plan_run_id": run.id},
        )
        po_ids.append(po.id)
    return po_ids


def withdraw_superseded(ctx: Ctx, run: PlanRun) -> list[int]:
    """Withdraw what older plans proposed and nobody has decided. Returns the action ids.

    A plan does not count drafts as stock on its way, so `run` has already planned for the
    same shelves: approving an older proposal as well would buy the goods twice. That holds
    for a quote request never sent and for an order drafted from the price list alone.
    Orders with a quoted price, re-plans of a failed delivery and counter-offers follow from
    something a supplier did, so they stay for the owner to decide."""
    older_rfq = select(RFQ.id).where(RFQ.plan_run_id < run.id)
    older_po = select(PurchaseOrder.id).where(
        PurchaseOrder.plan_run_id < run.id,
        PurchaseOrder.origin == "plan",
        PurchaseOrder.status == POStatus.DRAFT,
        ~select(POLine.id)
        .where(POLine.po_id == PurchaseOrder.id, POLine.quote_id.is_not(None))
        .exists(),
    )
    # An action somebody is deciding at this moment is locked, and that decision stands.
    q = (
        select(Action)
        .where(
            Action.status == ActionStatus.PENDING_APPROVAL,
            or_(
                and_(
                    Action.kind == ActionKind.SEND_RFQ,
                    Action.payload["rfq_id"].as_integer().in_(older_rfq),
                ),
                and_(
                    Action.kind == ActionKind.SEND_PO,
                    Action.payload["po_id"].as_integer().in_(older_po),
                ),
            ),
        )
        .order_by(Action.id)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    done: list[int] = []
    for action in list(ctx.session.scalars(q)):
        actions_service.withdraw(
            ctx,
            action,
            inputs={"plan_run_id": run.id},
            reasoning=(
                f"Not sent, and the plan of {run.plan_date.isoformat()} replaces the older plan "
                "it came from. Approving both would buy the same goods twice."
            ),
        )
        if action.kind == ActionKind.SEND_RFQ:
            rfq = ctx.session.get(RFQ, action.payload["rfq_id"])
            if rfq is not None and rfq.status == RFQStatus.DRAFT:
                rfq.status = RFQStatus.WITHDRAWN
        else:
            po = ctx.session.get(PurchaseOrder, action.payload["po_id"])
            assert po is not None
            orders_service.transition(ctx, po, "cancel")
        done.append(action.id)
    ctx.session.flush()
    return done


def morning_plan(
    ctx: Ctx,
    as_of: date | None = None,
    *,
    curve: bool = True,
    force: bool = False,
    time_limit_s: float = 20.0,
    curve_time_limit_s: float = 4.0,
) -> PlanRun:
    today = as_of or ctx.now.astimezone(EAT).date()
    if not force:
        prior = existing_morning(ctx, today)
        if prior is not None:
            return prior
    weekly = ctx.settings.weekly_budget
    committed = committed_this_week(ctx)
    available = max(0, weekly - committed)
    probe = needs_probe(weekly)
    budgets = sorted({*default_curve_budgets(available), probe}) if curve else [available, probe]
    report = run_plan(
        ctx.session,
        today,
        available,
        curve_budgets=budgets,
        time_limit_s=time_limit_s,
        curve_time_limit_s=curve_time_limit_s,
    )
    inventory.save_snapshot(ctx, report.inputs)
    probe_pt = next((c for c in report.curve if c.budget == probe), None)
    needs = max(probe_pt.spend if probe_pt else 0, report.plan.spend)
    run = store_plan(
        ctx, report, kind="morning", weekly_budget=weekly, committed=committed, needs=needs
    )
    # The probe point is for "needs"; the curve shown to people stops at twice the budget.
    run.curve = [c for c in run.curve if c["budget"] != probe]

    tos = transfers_service.create_from_plan(ctx, run)
    rfq_lines, reasons, direct = split_buys(ctx, run, today)
    rfqs = sourcing_service.start_sourcing(ctx, run, rfq_lines, reasons) if rfq_lines else []
    order_now, held = hold_short_orders(ctx, direct) if rfqs else (direct, [])
    po_ids = draft_orders(ctx, run, order_now)
    withdrawn = withdraw_superseded(ctx, run)
    run.summary = {
        **run.summary,
        "transfer_orders": [t.id for t in tos],
        "rfqs": [r.id for r in rfqs],
        "sourcing_ref": rfqs[0].sourcing_ref if rfqs else None,
        "rfq_products": {str(k): v for k, v in reasons.items()},
        "purchase_orders": po_ids,
        "held_lines": held,
        "withdrawn_actions": withdrawn,
    }
    write_briefings(ctx, run)
    audit(
        ctx,
        "morning_plan",
        inputs={
            "plan_run_id": run.id,
            "date": today.isoformat(),
            "weekly_budget": weekly,
            "committed": committed,
            "available": available,
        },
        reasoning=(
            f"Needs {needs / 100:,.0f} ETB, budget {available / 100:,.0f} ETB; spend "
            f"{run.spend / 100:,.0f} ETB protects {run.protected_sales / 100:,.0f} ETB of sales "
            f"({run.protected_margin / 100:,.0f} ETB margin). {len(tos)} transfer orders, "
            f"{len(rfqs)} RFQs, {len(po_ids)} purchase orders. "
            f"{len(withdrawn)} undecided proposals of older plans withdrawn."
        ),
    )
    ctx.session.flush()
    return run


def what_if(
    ctx: Ctx, budget: int, *, as_of: date | None = None, time_limit_s: float = 10.0
) -> PlanRun:
    """Solve the plan at a budget the owner names; stored as kind `what_if`, no actions."""
    today = as_of or ctx.now.astimezone(EAT).date()
    report = run_plan(ctx.session, today, budget, curve_budgets=[], time_limit_s=time_limit_s)
    run = store_plan(
        ctx,
        report,
        kind="what_if",
        weekly_budget=ctx.settings.weekly_budget,
        committed=committed_this_week(ctx),
        needs=None,
        notes=f"What if the budget were {budget / 100:,.0f} ETB",
    )
    return run
