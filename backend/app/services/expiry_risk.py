"""The expiry-risk list: batches expected not to sell before they expire, with what
can still be done (transfer, return to the supplier before its return window closes,
discount, write off) and the deadlines.

Demand per line is the mean and standard deviation of the last 56 days, leaving out days
on which the branch recorded no sales at all (unknown, not zero, as in the plan): cheap
enough to answer a page load. The morning plan uses the full forecast
(`services/planning.py`) for the same assessment.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from app.core.expiry import BatchInfo, DailyDemand, ExpiryConfig, assess_batches
from app.models import Batch, Branch, Product, Sale, Supplier
from app.models.enums import BatchStatus
from app.services.context import Ctx
from app.services.stock import recorded_days

LOOKBACK_DAYS = 56


def expiry_risk(ctx: Ctx, today: date, horizon_days: int = 365) -> list[dict[str, Any]]:
    batches = list(
        ctx.session.scalars(
            select(Batch).where(
                Batch.status == BatchStatus.AVAILABLE,
                Batch.qty > 0,
                Batch.expiry_date <= today + timedelta(days=horizon_days),
            )
        )
    )
    if not batches:
        return []
    products = {p.id: p for p in ctx.session.scalars(select(Product))}
    suppliers = {s.id: s for s in ctx.session.scalars(select(Supplier))}
    branches = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    pids = {b.product_id for b in batches}
    start = today - timedelta(days=LOOKBACK_DAYS)
    series: dict[tuple[int, int], dict[date, int]] = defaultdict(dict)
    for s in ctx.session.scalars(
        select(Sale).where(Sale.product_id.in_(pids), Sale.day >= start, Sale.day < today)
    ):
        series[(s.product_id, s.branch_id)][s.day] = s.units
    known: dict[int, list[date]] = defaultdict(list)
    for bid, day in recorded_days(ctx.session, start, today):
        known[bid].append(day)
    demand: dict[tuple[int, int], DailyDemand] = {}
    for key, by_day in series.items():
        xs = [float(by_day.get(day, 0)) for day in known[key[1]]]
        demand[key] = DailyDemand(statistics.fmean(xs), statistics.pstdev(xs))
    # Usable stock per line, of every batch (not only those near expiry).
    stock: dict[tuple[int, int], int] = defaultdict(int)
    for b in ctx.session.scalars(
        select(Batch).where(
            Batch.status == BatchStatus.AVAILABLE, Batch.qty > 0, Batch.product_id.in_(pids)
        )
    ):
        stock[(b.product_id, b.branch_id)] += b.qty
    infos = []
    for b in batches:
        sup = suppliers.get(b.supplier_id) if b.supplier_id else None
        infos.append(
            BatchInfo(
                batch_id=b.id,
                product_id=b.product_id,
                branch_id=b.branch_id,
                qty=b.qty,
                expiry_date=b.expiry_date,
                unit_cost=b.unit_cost,
                unit_price=products[b.product_id].unit_price,
                supplier_id=b.supplier_id,
                return_deadline=(
                    b.expiry_date - timedelta(days=sup.return_window_days) if sup else None
                ),
                return_credit_pct=sup.return_credit_pct if sup else 0.0,
            )
        )
    lots = {b.id: b.lot_number for b in batches}
    info_of = {i.batch_id: i for i in infos}
    assessed = assess_batches(
        infos,
        demand,
        today,
        stock_by_branch=dict(stock),
        config=ExpiryConfig(handling_cost_per_unit=ctx.settings.transfer_handling_cost),
    )
    out: list[dict[str, Any]] = []
    for a in assessed:  # by value at risk, not in the order of `infos`
        if not a.at_risk:
            continue
        info = info_of[a.batch_id]
        p = products[a.product_id]
        sup = suppliers.get(info.supplier_id) if info.supplier_id else None
        out.append(
            {
                "batch_id": a.batch_id,
                "product_id": a.product_id,
                "product_name": p.name,
                "branch_id": a.branch_id,
                "branch_name": branches.get(a.branch_id, ""),
                "lot_number": lots[a.batch_id],
                "qty": a.qty,
                "expiry_date": a.expiry_date,
                "days_left": a.days_left,
                "p_sell_all": round(a.p_sell_all, 3),
                "expected_unsold": round(a.expected_unsold, 1),
                "value_at_risk": a.value_at_risk,
                "supplier_id": info.supplier_id,
                "supplier_name": sup.name if sup else None,
                "return_deadline": info.return_deadline,
                "return_days_left": (
                    (info.return_deadline - today).days if info.return_deadline else None
                ),
                "actions": [
                    {
                        "kind": x.kind,
                        "value": x.value,
                        "units": x.units,
                        "deadline": x.deadline,
                        "not_before": x.not_before,
                    }
                    for x in a.actions
                ],
            }
        )
    out.sort(key=lambda r: (-r["value_at_risk"], r["days_left"]))
    return out
