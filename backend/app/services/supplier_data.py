"""Supplier facts read from the database: delivery history (for reliability), what we
last paid, and the best recent price per unit (for counter-offers and price rises)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.sourcing import best_recent_unit_price
from app.core.supplier_stats import DeliveryRecord, SupplierStats, supplier_stats
from app.models import Quote, Supplier, SupplierDelivery, SupplierProduct


def delivery_records(session: Session, before: datetime) -> dict[int, list[DeliveryRecord]]:
    out: dict[int, list[DeliveryRecord]] = defaultdict(list)
    for d in session.scalars(select(SupplierDelivery).where(SupplierDelivery.ordered_at < before)):
        lt = (
            (d.delivered_at - d.ordered_at).total_seconds() / 86400.0
            if d.delivered_at is not None
            else None
        )
        promised = (d.promised_at - d.ordered_at).total_seconds() / 86400.0
        out[d.supplier_id].append(
            DeliveryRecord(
                None if lt is None else round(lt),
                round(promised),
                d.qty_ordered,
                d.qty_delivered,
                d.short_dated,
            )
        )
    return out


def all_supplier_stats(session: Session, before: datetime) -> dict[int, SupplierStats]:
    records = delivery_records(session, before)
    return {
        s.id: supplier_stats(records.get(s.id, []), s.lead_time_promised_days)
        for s in session.scalars(select(Supplier))
    }


def last_paid_unit_price(
    session: Session, supplier_id: int, product_ids: Iterable[int]
) -> dict[int, int]:
    """Santim per unit on this supplier's most recent delivery of each product."""
    pids = list(product_ids)
    out: dict[int, int] = {}
    rows = session.execute(
        select(SupplierDelivery.product_id, SupplierDelivery.unit_cost)
        .where(
            SupplierDelivery.supplier_id == supplier_id,
            SupplierDelivery.product_id.in_(pids),
            SupplierDelivery.unit_cost > 0,
        )
        .order_by(SupplierDelivery.ordered_at)
    )
    for pid, cost in rows:
        out[pid] = cost  # later rows overwrite: the last one wins
    return out


def best_recent_unit_prices(
    session: Session, product_ids: Iterable[int], since: datetime
) -> dict[int, float]:
    """The lowest price per unit (santim) for each product among the active suppliers'
    current price lists and the quotes received since `since`."""
    pids = list(product_ids)
    prices: dict[int, list[float]] = defaultdict(list)
    for sp in session.scalars(
        select(SupplierProduct)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .where(
            SupplierProduct.product_id.in_(pids), SupplierProduct.is_available, Supplier.is_active
        )
    ):
        prices[sp.product_id].append(sp.price_per_pack / sp.pack_size)
    for q in session.scalars(
        select(Quote).where(Quote.product_id.in_(pids), Quote.created_at >= since)
    ):
        if q.pack_size > 0:
            prices[q.product_id].append(q.price_per_pack / q.pack_size)
    return {
        pid: p for pid in pids if (p := best_recent_unit_price(prices.get(pid, []))) is not None
    }
