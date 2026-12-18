"""Re-plan the missing lines of a short, declined, silent or late order.

The optimiser runs again for just those products, with the supplier that fell short
excluded for them, with today's drafts counted as on order (so other branches'
needs the morning plan covered are not bought twice), and with the remaining weekly
budget. The late order's own outstanding units stop counting as on order. The result
for the order's branch becomes new purchase orders (origin `replan`) and transfers
into that branch; both go through the policy like any other action.
"""

from __future__ import annotations

from sqlalchemy import select

from app.models import POLine, PurchaseOrder
from app.models.enums import POStatus
from app.services import orders as orders_service
from app.services import transfers as transfers_service
from app.services.audit import audit
from app.services.context import Ctx
from app.services.orders import NewLine, committed_this_week
from app.services.plan_store import store_plan
from app.services.planning import run_plan
from app.timeutil import EAT


def replan_missing(
    ctx: Ctx, po: PurchaseOrder, units_by_line: dict[int, int], *, reason: str
) -> list[int]:
    lines = {
        ln.id: ln
        for ln in ctx.session.scalars(select(POLine).where(POLine.id.in_(list(units_by_line))))
    }
    for ln in lines.values():
        ln.replanned = True
    pids = {ln.product_id for ln in lines.values()}
    if not pids:
        return []
    weekly = ctx.settings.weekly_budget
    committed = committed_this_week(ctx)
    available = max(0, weekly - committed)
    still_open = po.status not in (POStatus.CANCELLED, POStatus.CLOSED)
    report = run_plan(
        ctx.session,
        ctx.now.astimezone(EAT).date(),
        available,
        curve_budgets=[],
        time_limit_s=5.0,
        product_ids=pids,
        exclude_offers=frozenset((pid, po.supplier_id) for pid in pids),
        exclude_po_ids=frozenset({po.id}) if still_open else frozenset(),
        drafts_on_order=True,
    )
    run = store_plan(
        ctx,
        report,
        kind="replan",
        weekly_budget=weekly,
        committed=committed,
        needs=None,
        parent_po_id=po.id,
        notes=f"{po.reference}: {reason}",
    )
    # Keep only what serves this order's branch.
    run.lines = [ln for ln in run.lines if ln["branch_id"] == po.branch_id]
    run.transfers = [t for t in run.transfers if t["to_branch_id"] == po.branch_id]
    run.spend = sum(ln["cost"] for ln in run.lines)
    run.protected_sales = sum(ln["protected_sales"] for ln in run.lines) + sum(
        t["protected_sales"] for t in run.transfers
    )
    run.protected_margin = sum(ln["protected_margin"] for ln in run.lines) + sum(
        t["protected_margin"] for t in run.transfers
    )
    by_supplier: dict[int, list[NewLine]] = {}
    for ln in run.lines:
        by_supplier.setdefault(ln["supplier_id"], []).append(
            NewLine(
                ln["product_id"],
                ln["packs"],
                ln["pack_size"],
                ln["price_per_pack"],
                ln["protected_sales"],
                ln["protected_margin"],
            )
        )
    po_ids: list[int] = []
    for sid, new_lines in sorted(by_supplier.items()):
        new = orders_service.create_po(
            ctx,
            supplier_id=sid,
            branch_id=po.branch_id,
            lines=new_lines,
            origin="replan",
            plan_run_id=run.id,
            parent_po_id=po.id,
            notes=f"Re-plan of {po.reference}: {reason}",
        )
        orders_service.propose_send(
            ctx,
            new,
            reasoning=f"{po.reference}: {reason}. The optimiser re-ran for the missing lines "
            f"without that supplier and chose this one.",
            inputs={"parent": po.reference},
        )
        po_ids.append(new.id)
    tos = transfers_service.create_from_plan(ctx, run) if run.transfers else []
    missing = sum(units_by_line.values())
    audit(
        ctx,
        "replanned",
        inputs={
            "po": po.reference,
            "reason": reason,
            "missing_units": missing,
            "products": sorted(pids),
            "plan_run_id": run.id,
        },
        reasoning=(
            f"{po.reference}: {reason}, {missing} units missing. Re-plan: {len(po_ids)} new "
            f"orders, {len(tos)} transfer orders, spend {run.spend / 100:,.0f} ETB, protects "
            f"{run.protected_sales / 100:,.0f} ETB of sales "
            f"({run.protected_margin / 100:,.0f} ETB margin)."
        ),
    )
    return po_ids
