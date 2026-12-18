"""Seed generator output → `core.backtest.BacktestData`, with no database.

The window is the last `window_days` of the generated history. Its starting state is
what the simulated pharmacy really held that morning, rebuilt by replaying the
recorded history: every batch received before the window, with the recorded sales
taken first-expiry-first-out and expired batches removed, day by day (the replay must
reproduce every recorded sale; `ReplayCheck` reports any day it cannot). Orders placed
before the window but delivered inside it are in transit for both arms.

For the interactive (slider) mode, `select_products` picks a spread of products by
revenue rank; supplier minimum order values are then scaled by the subset's share of
the chain's purchases, so a handful of lines can still reach a supplier's minimum, as
the whole catalogue does.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from app.core.backtest import (
    BacktestData,
    BtArrival,
    BtBatch,
    BtOffer,
    BtProduct,
    BtSupplier,
    Key,
)
from app.core.optimizer import PriceTier
from app.core.signals import day_keys
from app.core.supplier_stats import DeliveryRecord
from app.seed.generator import HABIT_CASH_SHARE, GenBatch, SeedData, weather_lookup


@dataclass(frozen=True)
class ReplayCheck:
    days_checked: int
    series: int
    mismatched_units: int  # recorded sales the rebuilt stock could not serve


def select_products(data: SeedData, n: int, window_days: int = 90) -> list[int]:
    """`n` products spread evenly over the revenue ranking before the window (so the
    subset has fast A lines, middling B lines and slow C lines)."""
    ws = len(next(iter(data.sales.values()))[0]) - window_days
    revenue: dict[int, int] = defaultdict(int)
    for (pid, _), (units, _, _) in data.sales.items():
        revenue[pid] += sum(units[max(0, ws - 91) : ws]) * data.products[pid].unit_price
    ranked = sorted(revenue, key=lambda p: (-revenue[p], p))
    if n >= len(ranked):
        return sorted(ranked)
    step = len(ranked) / n
    return sorted(ranked[int(i * step)] for i in range(n))


@dataclass
class _Row:
    expiry: date
    qty: int
    cost: int


def _replay(
    data: SeedData, key: Key, batches: list[GenBatch], ws: int
) -> tuple[list[BtBatch], int]:
    """Stock of one line on the window's first morning, and the recorded units the
    rebuilt stock could not serve (zero when the replay is faithful)."""
    start = data.start
    units = data.sales[key][0]
    rows: list[_Row] = []
    by_day: dict[int, list[GenBatch]] = defaultdict(list)
    for b in batches:
        i = (b.received - start).days
        if i < 0:
            rows.append(_Row(b.expiry, b.received_qty, b.unit_cost))
        elif i < ws:
            by_day[i].append(b)
    rows.sort(key=lambda r: r.expiry)
    missing = 0
    for i in range(ws):
        d = start + timedelta(days=i)
        if i in by_day:
            rows += [_Row(b.expiry, b.received_qty, b.unit_cost) for b in by_day[i]]
            rows.sort(key=lambda r: r.expiry)
        while rows and rows[0].expiry <= d:
            rows.pop(0)
        left = units[i]
        while rows and left > 0:
            take = min(rows[0].qty, left)
            rows[0].qty -= take
            left -= take
            if rows[0].qty == 0:
                rows.pop(0)
        missing += left
    return [BtBatch(key[0], key[1], r.qty, r.expiry, r.cost) for r in rows if r.qty > 0], missing


def to_backtest_data(
    data: SeedData,
    window_days: int = 90,
    products: list[int] | None = None,
    horizon_days: int = 28,
) -> tuple[BacktestData, ReplayCheck]:
    n = len(next(iter(data.sales.values()))[0])
    if window_days >= n - 28:
        raise ValueError(f"window of {window_days} days leaves too little history in {n}")
    ws = n - window_days
    ws_date = data.start + timedelta(days=ws)
    keep = set(products) if products is not None else {p.key for p in data.products}
    keys = sorted(k for k in data.sales if k[0] in keep)

    # Typical demand before the window, for the habit levels and its weekly cash.
    def pre_rate(k: Key) -> float:
        dm = data.sales[k][1][max(0, ws - 90) : ws]
        return sum(dm) / len(dm) if dm else 0.0

    weekly_cogs = {k: pre_rate(k) * data.products[k[0]].unit_cost * 7 for k in data.sales}
    subset_cogs = sum(v for k, v in weekly_cogs.items() if k[0] in keep)
    share = subset_cogs / sum(weekly_cogs.values()) if weekly_cogs else 1.0

    bt_products = {
        p.key: BtProduct(p.key, p.name, p.unit_cost, p.unit_price, p.essential, p.shelf_life_days)
        for p in data.products
        if p.key in keep
    }
    suppliers = {
        s.key: BtSupplier(
            supplier_id=s.key,
            name=s.name,
            min_order_value=round(s.min_order_value_etb * 100 * share),
            lead_time_promised=s.lt_promised,
            min_shelf_life_days=s.min_shelf_life_days,
            partial_order_prob=s.partial_order_prob,
            line_short_prob=s.line_short_prob,
            short_dated=s.short_dated,
        )
        for s in data.suppliers
    }
    offers = [
        BtOffer(
            o.product,
            o.supplier,
            o.pack_size,
            o.moq_packs,
            o.price_per_pack,
            tuple(PriceTier(int(t["min_packs"]), int(t["price_per_pack"])) for t in o.price_breaks),
        )
        for o in data.offers
        if o.product in keep
    ]

    # Demand signals per line for history, window and the forecast horizon.
    wx = weather_lookup(data.weather)
    cache: dict[tuple[int, date, str, str], frozenset[str]] = {}
    total_days = n + horizon_days
    events: dict[Key, list[frozenset[str]]] = {}
    for pid, bid in keys:
        p = data.products[pid]
        row = []
        for i in range(total_days):
            d = data.start + timedelta(days=i)
            ck = (bid, d, p.category, p.weather)
            if ck not in cache:
                cache[ck] = day_keys(d, data.spans, wx.get((bid, d)), p.category, p.weather)
            row.append(cache[ck])
        events[(pid, bid)] = row

    # Starting stock: replay the recorded history up to the window.
    by_key: dict[Key, list[GenBatch]] = defaultdict(list)
    for b in data.batches:
        if b.product in keep:
            by_key[(b.product, b.branch)].append(b)
    initial: list[BtBatch] = []
    missing = 0
    for k in keys:
        rows, miss = _replay(data, k, by_key.get(k, []), ws)
        initial += rows
        missing += miss

    # Orders in transit, and supplier history before the window.
    batch_index = {(b.product, b.branch, b.supplier, b.received, b.received_qty): b
                   for b in data.batches}  # fmt: skip
    in_transit: list[BtArrival] = []
    records: list[tuple[int, DeliveryRecord]] = []
    samples: dict[int, list[int]] = defaultdict(list)
    habit: dict[int, Counter[int]] = defaultdict(Counter)
    for dv in data.deliveries:
        habit[dv.product][dv.supplier] += 1
        if dv.ordered >= ws_date:
            continue
        promised = (dv.promised - dv.ordered).days
        if dv.delivered is not None and dv.delivered < ws_date:
            lt = (dv.delivered - dv.ordered).days
            samples[dv.supplier].append(lt)
            rec = DeliveryRecord(lt, promised, dv.qty_ordered, dv.qty_delivered, dv.short_dated)
            records.append((dv.supplier, rec))
        elif dv.product in keep and dv.qty_delivered > 0 and dv.delivered is not None:
            found = batch_index.get(
                (dv.product, dv.branch, dv.supplier, dv.delivered, dv.qty_delivered)
            )
            p = data.products[dv.product]
            shelf = timedelta(days=round(p.shelf_life_days * 0.75))
            expiry = found.expiry if found else dv.delivered + shelf
            in_transit.append(BtArrival((dv.delivered - ws_date).days, dv.product, dv.branch,
                                        dv.qty_delivered, expiry, dv.unit_cost))  # fmt: skip

    weight = {s.key: s.habit_weight for s in data.suppliers}
    preferred: dict[int, int] = {}
    for pid in keep:
        if habit.get(pid):
            preferred[pid] = max(habit[pid], key=lambda s: (habit[pid][s], -s))
        else:
            carriers = [o.supplier for o in data.offers if o.product == pid]
            if carriers:
                preferred[pid] = max(carriers, key=lambda s: (weight[s], -s))

    bt = BacktestData(
        history_start=data.start,
        window_start=ws,
        window_days=window_days,
        branches=tuple(b.key for b in data.branches),
        products=bt_products,
        suppliers=suppliers,
        offers=offers,
        recorded_sales={k: data.sales[k][0] for k in keys},
        recorded_censored={k: data.sales[k][2] for k in keys},
        true_demand={k: data.sales[k][1] for k in keys},
        events=events,
        initial_batches=initial,
        in_transit=in_transit,
        deliveries=records,
        lead_time_samples={s: tuple(v) for s, v in samples.items()},
        preferred_supplier=preferred,
        habit_weekly_cash=round(subset_cogs * HABIT_CASH_SHARE),
    )
    return bt, ReplayCheck(ws, len(keys), missing)
