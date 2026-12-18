"""Transfer orders: the optimiser's moves grouped into one order per route
(`core.transfer_orders`), approved as one action, packed at the source branch and
confirmed on arrival by the destination branch.

Stock moves when the destination confirms receipt: units are taken from the source's
available batches first-expiry-first-out, and arrive as batches with the same lot and
expiry. Quarantined batches are never picked, so a recalled lot cannot travel.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.core.policy import ActionFacts
from app.core.transfer_orders import RouteOrder, TransferLineIn, group_transfers
from app.models import Action, Batch, Branch, PlanRun, Transfer, TransferOrder
from app.models.enums import ActionKind, BatchStatus, TransferStatus
from app.services import actions as actions_service
from app.services.actions import ExecResult
from app.services.audit import audit
from app.services.context import Ctx
from app.services.orders import next_reference


class TransferError(RuntimeError):
    pass


def create_from_plan(ctx: Ctx, run: PlanRun) -> list[TransferOrder]:
    lines = [
        TransferLineIn(
            product_id=t["product_id"],
            from_branch=t["from_branch_id"],
            to_branch=t["to_branch_id"],
            units=t["units"],
            kind=t["kind"],
            protected_sales=t["protected_sales"],
            protected_margin=t["protected_margin"],
            unit_cost=t["unit_cost"],
            rescued_value=t.get("rescued_value", 0),
        )
        for t in run.transfers
    ]
    routes = group_transfers(
        lines,
        min_protected=ctx.settings.transfer_min_protected,
        max_lines=ctx.settings.transfer_max_lines_per_route,
    )
    names = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    out: list[TransferOrder] = []
    for r in routes:
        to = _create_order(ctx, run, r)
        out.append(to)
        dropped = len(r.dropped_below_minimum) + len(r.dropped_over_cap)
        actions_service.propose(
            ctx,
            ActionKind.TRANSFER,
            key=f"transfer:{run.plan_date}:{r.from_branch}:{r.to_branch}:{to.id}",
            payload={"transfer_order_id": to.id, "reference": to.reference},
            summary=(
                f"Move {r.units} units in {len(r.lines)} lines from {names[r.from_branch]} to "
                f"{names[r.to_branch]} ({to.reference}); protects "
                f"{r.protected_sales / 100:,.0f} ETB of sales "
                f"({r.protected_margin / 100:,.0f} ETB margin)"
            ),
            value=r.value,
            reasoning=(
                f"Stock above {names[r.from_branch]}'s own target, or expiring there, sells at "
                f"{names[r.to_branch]}. {dropped} smaller lines left out (under the minimum or "
                f"over {ctx.settings.transfer_max_lines_per_route} lines)."
            ),
        )
    return out


def _create_order(ctx: Ctx, run: PlanRun, r: RouteOrder) -> TransferOrder:
    to = TransferOrder(
        tenant_id=ctx.tenant_id,
        reference=next_reference(ctx, "TO", TransferOrder),
        plan_run_id=run.id,
        from_branch_id=r.from_branch,
        to_branch_id=r.to_branch,
        status=TransferStatus.PROPOSED,
        lines=len(r.lines),
        units=r.units,
        value=r.value,
        protected_sales=r.protected_sales,
        protected_margin=r.protected_margin,
        dropped_lines=len(r.dropped_below_minimum) + len(r.dropped_over_cap),
        created_at=ctx.now,
    )
    ctx.session.add(to)
    ctx.session.flush()
    for ln in r.lines:
        ctx.session.add(
            Transfer(
                tenant_id=ctx.tenant_id,
                transfer_order_id=to.id,
                product_id=ln.product_id,
                from_branch_id=ln.from_branch,
                to_branch_id=ln.to_branch,
                qty=ln.units,
                status=TransferStatus.PROPOSED,
                reason=ln.kind,
                protected_sales=ln.protected_sales,
                protected_margin=ln.protected_margin,
                created_at=ctx.now,
            )
        )
    ctx.session.flush()
    return to


def _lines(ctx: Ctx, to: TransferOrder) -> list[Transfer]:
    return list(ctx.session.scalars(select(Transfer).where(Transfer.transfer_order_id == to.id)))


def _set_status(ctx: Ctx, to: TransferOrder, status: TransferStatus) -> None:
    to.status = status
    for t in _lines(ctx, to):
        t.status = status


def dispatch(ctx: Ctx, to_id: int, *, user_id: int | None) -> TransferOrder:
    to = _get(ctx, to_id)
    if to.status != TransferStatus.APPROVED:
        raise TransferError(f"{to.reference} is {to.status.value}; only approved orders are packed")
    _set_status(ctx, to, TransferStatus.IN_TRANSIT)
    to.dispatched_at = ctx.now
    audit(ctx, "transfer_dispatched", inputs={"transfer_order": to.reference}, approver_id=user_id)
    return to


def receive(ctx: Ctx, to_id: int, *, user_id: int | None) -> dict[str, Any]:
    """Confirm arrival: move the stock (FEFO from available batches) and close."""
    to = _get(ctx, to_id)
    if to.status not in (TransferStatus.APPROVED, TransferStatus.IN_TRANSIT):
        raise TransferError(f"{to.reference} is {to.status.value}; it cannot be received")
    moved: list[dict[str, Any]] = []
    for t in _lines(ctx, to):
        left = t.qty
        batches = ctx.session.scalars(
            select(Batch)
            .where(
                Batch.product_id == t.product_id,
                Batch.branch_id == t.from_branch_id,
                Batch.status == BatchStatus.AVAILABLE,
                Batch.qty > 0,
            )
            .order_by(Batch.expiry_date, Batch.id)
            .with_for_update()
        )
        for b in batches:
            if left <= 0:
                break
            take = min(left, b.qty)
            b.qty -= take
            if b.qty == 0:
                b.status = BatchStatus.DEPLETED
            ctx.session.add(
                Batch(
                    tenant_id=ctx.tenant_id,
                    product_id=b.product_id,
                    branch_id=t.to_branch_id,
                    supplier_id=b.supplier_id,
                    lot_number=b.lot_number,
                    expiry_date=b.expiry_date,
                    qty=take,
                    unit_cost=b.unit_cost,
                    received_at=ctx.now,
                    status=BatchStatus.AVAILABLE,
                )
            )
            moved.append({"product_id": t.product_id, "lot": b.lot_number, "units": take})
            left -= take
        if left > 0:
            moved.append({"product_id": t.product_id, "short": left})
    _set_status(ctx, to, TransferStatus.RECEIVED)
    to.received_at = ctx.now
    to.received_by = user_id
    audit(
        ctx,
        "transfer_received",
        inputs={"transfer_order": to.reference, "moved": moved},
        approver_id=user_id,
    )
    return {"reference": to.reference, "moved": moved}


def _get(ctx: Ctx, to_id: int) -> TransferOrder:
    to = ctx.session.get(TransferOrder, to_id)
    if to is None:
        raise TransferError(f"no transfer order {to_id}")
    return to


class TransferHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        to = _get(ctx, action.payload["transfer_order_id"])
        batch_ids = [t.batch_id for t in _lines(ctx, to) if t.batch_id is not None]
        lots = (
            tuple(
                b.lot_number
                for b in ctx.session.scalars(select(Batch).where(Batch.id.in_(batch_ids)))
                if b.status == BatchStatus.QUARANTINED
            )
            if batch_ids
            else ()
        )
        return ActionFacts(kind="transfer", value=to.value, quarantined_lots=lots)

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        to = _get(ctx, action.payload["transfer_order_id"])
        _set_status(ctx, to, TransferStatus.APPROVED)
        return ExecResult(f"{to.reference} approved: the source branch can pack it")

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        to = ctx.session.get(TransferOrder, action.payload["transfer_order_id"])
        if to is not None and to.status == TransferStatus.PROPOSED:
            _set_status(ctx, to, TransferStatus.CANCELLED)


actions_service.register(ActionKind.TRANSFER, TransferHandler())
