"""Supplier scorecards from the database: delivery history (on time, fill rate, lead
time, short-dated deliveries), quotes against the median quote for the same sourcing
line, and, before any quotes, the price list against the other suppliers'
(`core.sourcing.scorecard` does the maths)."""

from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import asdict
from typing import Any

from sqlalchemy import select

from app.core.sourcing import QuoteObservation, scorecard
from app.models import RFQ, Quote, Supplier, SupplierProduct
from app.services.context import Ctx
from app.services.supplier_data import delivery_records

SHORT_DATED_DAYS = 180


def list_price_indexes(ctx: Ctx) -> dict[int, float]:
    """Each supplier's catalogue price per unit over the median of all suppliers for
    the same products, averaged over its catalogue."""
    per_product: dict[int, list[tuple[int, float]]] = defaultdict(list)
    for sp in ctx.session.scalars(select(SupplierProduct).where(SupplierProduct.is_available)):
        per_product[sp.product_id].append((sp.supplier_id, sp.price_per_pack / sp.pack_size))
    ratios: dict[int, list[float]] = defaultdict(list)
    for offers in per_product.values():
        if len(offers) < 2:
            continue
        med = statistics.median(p for _, p in offers)
        for sid, p in offers:
            if med > 0:
                ratios[sid].append(p / med)
    return {sid: statistics.fmean(r) for sid, r in ratios.items()}


def quote_observations(ctx: Ctx) -> dict[int, list[QuoteObservation]]:
    rfqs = {r.id: r for r in ctx.session.scalars(select(RFQ))}
    quotes = list(ctx.session.scalars(select(Quote)))
    groups: dict[tuple[str, int], list[float]] = defaultdict(list)
    for q in quotes:
        ref = rfqs[q.rfq_id].sourcing_ref if q.rfq_id in rfqs and q.rfq_id else str(q.rfq_id)
        groups[(ref, q.product_id)].append(q.price_per_pack / max(1, q.pack_size))
    out: dict[int, list[QuoteObservation]] = defaultdict(list)
    for q in quotes:
        rfq = rfqs.get(q.rfq_id) if q.rfq_id is not None else None
        ref = rfq.sourcing_ref if rfq else str(q.rfq_id)
        hours = (
            (q.created_at - rfq.sent_at).total_seconds() / 3600
            if rfq is not None and rfq.sent_at is not None and q.created_at is not None
            else None
        )
        short = (
            q.batch_expiry is not None
            and q.created_at is not None
            and (q.batch_expiry - q.created_at.date()).days < SHORT_DATED_DAYS
        )
        out[q.supplier_id].append(
            QuoteObservation(
                unit_price=q.price_per_pack / max(1, q.pack_size),
                median_unit_price=statistics.median(groups[(ref, q.product_id)]),
                response_hours=hours,
                short_dated=short,
            )
        )
    return out


def scorecards(ctx: Ctx) -> list[dict[str, Any]]:
    records = delivery_records(ctx.session, ctx.now)
    quotes = quote_observations(ctx)
    lists = list_price_indexes(ctx)
    out = []
    for s in ctx.session.scalars(select(Supplier).order_by(Supplier.name)):
        card = scorecard(
            records.get(s.id, []), quotes.get(s.id, []), s.lead_time_promised_days, lists.get(s.id)
        )
        out.append(
            {
                "supplier_id": s.id,
                "supplier": s.name,
                "preferred": s.is_preferred,
                "promised_lead_time_days": s.lead_time_promised_days,
                **asdict(card),
            }
        )
    return sorted(out, key=lambda c: -c["score"])
