"""Stock as the morning plan counts it: usable batches, units still to come on open orders,
batches as `core.expiry` sees them, and which days have recorded sales. The inventory
page reads the same functions, so its numbers are the plan's."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.expiry import BatchInfo
from app.models import Batch, POLine, Product, PurchaseOrder, Sale, Supplier
from app.models.enums import BatchStatus, POStatus

LineKey = tuple[int, int]  # (product_id, branch_id)

OPEN_PO_STATUSES = (
    POStatus.APPROVED,
    POStatus.SENT,
    POStatus.CONFIRMED,
    POStatus.PARTLY_CONFIRMED,
    POStatus.SHIPPED,
)


def recorded_days(session: Session, start: date, end: date) -> set[tuple[int, date]]:
    """(branch, day) pairs from `start` up to and excluding `end` on which the branch
    recorded at least one line of sales. The other days are unknown, not zero."""
    rows = session.execute(
        select(Sale.branch_id, Sale.day).where(Sale.day >= start, Sale.day < end).distinct()
    )
    return {(bid, day) for bid, day in rows}


def usable_batches(session: Session, as_of: date) -> list[Batch]:
    """Batches that can be sold on `as_of`: available, not empty, not expired. A
    quarantined batch is never stock."""
    return list(
        session.scalars(
            select(Batch).where(
                Batch.status == BatchStatus.AVAILABLE, Batch.qty > 0, Batch.expiry_date > as_of
            )
        )
    )


def outstanding_units(line: POLine) -> int:
    """Units of an order line still to arrive: confirmed (or ordered) less received."""
    qty = line.qty_confirmed if line.qty_confirmed is not None else line.packs * line.pack_size
    return max(0, qty - (line.qty_received or 0))


def units_on_order(
    session: Session,
    statuses: Collection[POStatus] = OPEN_PO_STATUSES,
    exclude_po_ids: Collection[int] = (),
) -> dict[LineKey, int]:
    """Outstanding units per product and branch over the orders in `statuses`."""
    out: dict[LineKey, int] = defaultdict(int)
    for po, line in session.execute(
        select(PurchaseOrder, POLine)
        .join(POLine, POLine.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.status.in_(statuses), PurchaseOrder.id.not_in(exclude_po_ids or {0}))
    ):
        out[(line.product_id, po.branch_id)] += outstanding_units(line)
    return out


def batch_info(b: Batch, product: Product, supplier: Supplier | None) -> BatchInfo:
    """A batch with its price and return terms, as `core.expiry` assesses it."""
    return BatchInfo(
        batch_id=b.id,
        product_id=b.product_id,
        branch_id=b.branch_id,
        qty=b.qty,
        expiry_date=b.expiry_date,
        unit_cost=b.unit_cost,
        unit_price=product.unit_price,
        supplier_id=b.supplier_id,
        return_deadline=(
            b.expiry_date - timedelta(days=supplier.return_window_days) if supplier else None
        ),
        return_credit_pct=supplier.return_credit_pct if supplier else 0.0,
    )
