"""Stock and demand per product and branch: what the inventory page shows.

Two sources, joined per line:

- **What the morning plan computed**: the forecast, ABC/XYZ class and stock policy of
  every line. Fitting them takes many seconds for a full catalogue, so the plan saves
  them once a day (`save_snapshot`) and a page load reads them back. If there is no
  usable snapshot (no plan has run since this was deployed, or a product was added),
  the first reader computes one with the plan's own `load_inputs` and saves it.
- **Stock now**: batches, open orders and transfers are read live through the functions
  the plan uses (`services.stock`), so a delivery or a quarantine shows at once.

Nothing is re-derived here: policy figures come from `core.inventory_policy`, units
expected to expire from `core.expiry`, and status and risk from `core.stock_status`.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.demand_dist import DemandDistribution
from app.core.expiry import BatchInfo, DailyDemand, assess_batches
from app.core.forecast import Forecast
from app.core.inventory_policy import StockPolicy
from app.core.stock_status import (
    StockStatus,
    daily_demand,
    days_of_cover,
    stock_status,
    stockout_risk,
)
from app.models import (
    Batch,
    Branch,
    PlanRun,
    POLine,
    Product,
    PurchaseOrder,
    Sale,
    Supplier,
    SyncState,
    Transfer,
    TransferOrder,
)
from app.models.enums import BatchStatus, POStatus, TransferStatus
from app.services.context import Ctx
from app.services.demand_signals import DemandSignals
from app.services.demand_words import DemandEvent, count, describe_demand, plural, signal_name
from app.services.planning import PlanningInputs, load_inputs
from app.services.stock import (
    OPEN_PO_STATUSES,
    LineKey,
    batch_info,
    outstanding_units,
    recorded_days,
    units_on_order,
    usable_batches,
)

LINES_KEY = "inventory:lines"
FORECASTS_KEY = "inventory:forecasts"
MAX_SNAPSHOT_AGE_DAYS = 7
HISTORY_DAYS = 60
RECENT_DAYS = 28
RANGE = (0.10, 0.90)  # the shaded band of the chart: an 80% range
OPEN_TRANSFERS = (TransferStatus.PROPOSED, TransferStatus.APPROVED, TransferStatus.IN_TRANSIT)


# --------------------------------------------------------------- the plan's figures


@dataclass(frozen=True)
class PlannedLine:
    """One line as the plan saw it. `position` is the stock position at plan time."""

    abc: str
    xyz: str
    policy: StockPolicy
    demand: DailyDemand  # mean and std of a forecast day
    position: int


@dataclass(frozen=True)
class Snapshot:
    as_of: date
    lines: dict[LineKey, PlannedLine]


def _key(pid: int, bid: int) -> str:
    return f"{pid}:{bid}"


def save_snapshot(ctx: Ctx, inputs: PlanningInputs) -> None:
    """Keep every line's policy and forecast from a full planning run (not a re-plan of
    a few products), replacing the previous one."""
    as_of = inputs.as_of.isoformat()
    lines = {
        _key(*key): {
            "abc": li.abc,
            "xyz": li.xyz,
            "policy": asdict(li.policy),
            "demand": asdict(DailyDemand(li.forecast.daily_mean, li.forecast.daily_std)),
            "position": li.position,
        }
        for key, li in inputs.lines.items()
    }
    forecasts = {
        _key(*key): {**asdict(li.forecast), "start": li.forecast.start.isoformat()}
        for key, li in inputs.lines.items()
    }
    for name, payload in ((LINES_KEY, lines), (FORECASTS_KEY, forecasts)):
        value = {"as_of": as_of, "lines": payload}
        ctx.session.execute(
            pg_insert(SyncState)
            .values(tenant_id=ctx.tenant_id, key=name, value=value)
            .on_conflict_do_update(
                index_elements=["tenant_id", "key"],
                set_={"value": value, "updated_at": func.now()},
            )
        )


def _read_snapshot(ctx: Ctx) -> Snapshot | None:
    value = ctx.session.scalar(select(SyncState.value).where(SyncState.key == LINES_KEY))
    if value is None:
        return None
    lines: dict[LineKey, PlannedLine] = {}
    for key, x in value["lines"].items():
        pid, bid = key.split(":")
        lines[(int(pid), int(bid))] = PlannedLine(
            x["abc"], x["xyz"], StockPolicy(**x["policy"]), DailyDemand(**x["demand"]),
            x["position"],
        )  # fmt: skip
    return Snapshot(date.fromisoformat(value["as_of"]), lines)


def load_snapshot(ctx: Ctx, today: date, lines: set[LineKey]) -> Snapshot:
    """The saved figures, if they cover every line in `lines` and are at most a week old;
    otherwise compute and save them now. A lock per tenant makes concurrent readers wait
    for one computation instead of each running their own."""

    def usable(s: Snapshot | None) -> bool:
        return (
            s is not None
            and 0 <= (today - s.as_of).days <= MAX_SNAPSHOT_AGE_DAYS
            and lines <= s.lines.keys()
        )

    snap = _read_snapshot(ctx)
    if not usable(snap):
        lock = func.hashtextextended(f"inventory:{ctx.tenant_id}", 0)
        ctx.session.execute(select(func.pg_advisory_xact_lock(lock)))
        snap = _read_snapshot(ctx)
    if not usable(snap):
        save_snapshot(ctx, load_inputs(ctx.session, today))
        snap = _read_snapshot(ctx)
    assert snap is not None
    return snap


def _read_forecast(ctx: Ctx, pid: int, bid: int) -> Forecast:
    x: dict[str, Any] | None = ctx.session.scalar(
        select(SyncState.value[("lines", _key(pid, bid))]).where(SyncState.key == FORECASTS_KEY)
    )
    if x is None:
        raise LookupError(f"no stored forecast for product {pid} at branch {bid}")
    return Forecast(
        **{
            **x,
            "start": date.fromisoformat(x["start"]),
            "mean": tuple(x["mean"]),
            "std": tuple(x["std"]),
            "weekday_profile": tuple(x["weekday_profile"]),
        }
    )


# ------------------------------------------------------------------------ the list


@dataclass(frozen=True)
class InventoryLine:
    product_id: int
    product: str
    generic: str
    sku: str
    category: str
    unit: str
    is_essential: bool
    is_controlled: bool
    branch_id: int
    branch: str
    abc: str
    xyz: str
    status: StockStatus
    stockout_risk: float
    on_hand: int
    on_order: int
    quarantined: int
    expected_to_expire: int
    position: int
    daily_mean: float
    days_of_cover: float | None
    reorder_point: float
    target_stock: float
    nearest_expiry: date | None
    stock_value: int  # usable stock at cost, santim
    daily_sales_value: int  # forecast units a day at the selling price, santim


@dataclass(frozen=True)
class InventoryPage:
    rows: list[InventoryLine]
    total: int
    counts: dict[StockStatus, int]
    stock_value: int
    forecast_as_of: date
    sales_through: date | None


def _order(x: InventoryLine) -> tuple[float, int, str, int]:
    """Highest stockout risk first; among equal risks, the most daily sales at stake."""
    return (-round(x.stockout_risk, 2), -x.daily_sales_value, x.product, x.branch_id)


@lru_cache(maxsize=4096)
def _expected_unsold(batches: tuple[BatchInfo, ...], demand: DailyDemand, today: date) -> float:
    """Units of one line's batches not expected to sell before they expire. Cached: it
    only changes when a batch, the forecast or the day does."""
    key = (batches[0].product_id, batches[0].branch_id)
    return sum(a.expected_unsold for a in assess_batches(batches, {key: demand}, today))


def build_lines(
    ctx: Ctx, today: date, product_id: int | None = None
) -> tuple[list[InventoryLine], Snapshot]:
    """Every active product (or just one) at every branch, most at risk of a stockout
    first."""
    s = ctx.session
    active = select(Product).where(Product.is_active)
    if product_id is not None:
        active = active.where(Product.id == product_id)
    products = {p.id: p for p in s.scalars(active)}
    branches = {b.id: b for b in s.scalars(select(Branch))}
    suppliers = {x.id: x for x in s.scalars(select(Supplier).where(Supplier.is_active))}
    snap = load_snapshot(ctx, today, {(p, b) for p in products for b in branches})

    batches: dict[LineKey, list[Batch]] = defaultdict(list)
    for b in usable_batches(s, today):
        if b.product_id in products:
            batches[(b.product_id, b.branch_id)].append(b)
    quarantined: dict[LineKey, int] = {
        (pid, bid): int(n)
        for pid, bid, n in s.execute(
            select(Batch.product_id, Batch.branch_id, func.sum(Batch.qty))
            .where(Batch.status == BatchStatus.QUARANTINED, Batch.qty > 0)
            .group_by(Batch.product_id, Batch.branch_id)
        )
    }
    on_order = units_on_order(s)

    out: list[InventoryLine] = []
    for pid, p in products.items():
        for bid, branch in branches.items():
            key = (pid, bid)
            planned = snap.lines[key]
            pol = planned.policy
            stock = batches.get(key, [])
            on_hand = sum(b.qty for b in stock)
            coming = on_order.get(key, 0)
            infos = tuple(batch_info(b, p, suppliers.get(b.supplier_id or 0)) for b in stock)
            expiring = round(_expected_unsold(infos, planned.demand, today)) if infos else 0
            position = max(0, on_hand - expiring) + coming
            daily = daily_demand(pol)
            out.append(
                InventoryLine(
                    product_id=pid,
                    product=p.name,
                    generic=p.generic_name,
                    sku=p.sku,
                    category=p.category,
                    unit=p.unit,
                    is_essential=p.is_essential,
                    is_controlled=p.is_controlled,
                    branch_id=bid,
                    branch=branch.name,
                    abc=planned.abc,
                    xyz=planned.xyz,
                    status=stock_status(on_hand, coming, position, pol),
                    stockout_risk=stockout_risk(on_hand, position, pol),
                    on_hand=on_hand,
                    on_order=coming,
                    quarantined=quarantined.get(key, 0),
                    expected_to_expire=expiring,
                    position=position,
                    daily_mean=daily,
                    days_of_cover=days_of_cover(on_hand, pol),
                    reorder_point=pol.reorder_point,
                    target_stock=pol.target_stock,
                    nearest_expiry=min((b.expiry_date for b in stock), default=None),
                    stock_value=sum(b.qty * b.unit_cost for b in stock),
                    daily_sales_value=round(daily * p.unit_price),
                )
            )
    out.sort(key=_order)
    return out, snap


def sales_through(ctx: Ctx) -> date | None:
    """The last day any branch recorded sales."""
    last: date | None = ctx.session.scalar(select(func.max(Sale.day)))
    return last


def list_inventory(
    ctx: Ctx,
    today: date,
    *,
    branch_id: int | None = None,
    q: str = "",
    abc: str = "",
    status: StockStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> InventoryPage:
    """One page of lines. `counts` (and `stock_value`) cover every line the branch, text
    and class filters leave, whatever `status` is chosen, so the page can show what each
    status would list. `abc` is a class ("A") or a class pair ("AX")."""
    lines, snap = build_lines(ctx, today)
    words = q.lower().split()

    def wanted(x: InventoryLine) -> bool:
        text = f"{x.product} {x.generic} {x.sku} {x.category.replace('_', ' ')}".lower()
        return (
            (branch_id is None or x.branch_id == branch_id)
            and (x.abc + x.xyz).startswith(abc)
            and all(w in text for w in words)
        )

    lines = [x for x in lines if wanted(x)]
    counts: dict[StockStatus, int] = {"out": 0, "below_reorder": 0, "ok": 0, "overstocked": 0}
    for x in lines:
        counts[x.status] += 1
    value = sum(x.stock_value for x in lines)
    if status is not None:
        lines = [x for x in lines if x.status == status]
    return InventoryPage(
        rows=lines[offset : offset + limit],
        total=len(lines),
        counts=counts,
        stock_value=value,
        forecast_as_of=snap.as_of,
        sales_through=sales_through(ctx),
    )


# ------------------------------------------------------------------------ one line


@dataclass(frozen=True)
class BatchLine:
    batch_id: int
    lot_number: str
    expiry_date: date
    days_left: int
    qty: int
    status: str  # available | quarantined | expired
    supplier: str | None
    received_at: datetime
    value: int
    expected_unsold: float | None  # None when the batch cannot be sold


@dataclass(frozen=True)
class OpenOrderLine:
    po_id: int
    reference: str
    supplier: str
    status: POStatus
    units: int
    expected_at: datetime | None
    counted: bool  # in "on order"; a draft is not, until it is approved


@dataclass(frozen=True)
class OpenTransferLine:
    transfer_order_id: int
    reference: str
    direction: str  # in | out
    other_branch: str
    status: TransferStatus
    units: int


@dataclass(frozen=True)
class SalesDay:
    day: date
    units: int | None  # None: the branch recorded no sales at all that day
    stocked_out: bool


@dataclass(frozen=True)
class ForecastDay:
    day: date
    mean: float
    low: float
    high: float


@dataclass(frozen=True)
class LineForecast:
    made_on: date
    method: str
    history: list[SalesDay]
    days: list[ForecastDay]
    weekday_profile: list[float]
    events: list[DemandEvent]
    drivers: list[DemandEvent]  # the events ahead, strongest effect first
    recent_daily_mean: float | None
    wape: float | None
    wape_weekly: float | None
    summary: str


@dataclass(frozen=True)
class PlanPart:
    plan_run_id: int
    plan_date: date
    is_today: bool
    outcome: str  # buy | transfer | deferred | none
    reason: str
    buy: dict[str, Any] | None
    deferred: dict[str, Any] | None
    transfers: list[dict[str, Any]]


@dataclass(frozen=True)
class InventoryDetail:
    line: InventoryLine
    strength: str
    form: str
    unit_cost: int
    unit_price: int
    service_level: float
    safety_stock: float
    cover_period_days: float
    batches: list[BatchLine]
    orders: list[OpenOrderLine]
    transfers: list[OpenTransferLine]
    forecast: LineForecast
    plan: PlanPart | None
    sales_through: date | None


def inventory_detail(
    ctx: Ctx, today: date, product_id: int, branch_id: int
) -> InventoryDetail | None:
    """One product at one branch, or None when either does not exist (or is inactive)."""
    lines, snap = build_lines(ctx, today, product_id)
    line = next((x for x in lines if x.branch_id == branch_id), None)
    if line is None:
        return None
    product = ctx.session.get(Product, product_id)
    assert product is not None
    planned = snap.lines[(product_id, branch_id)]
    return InventoryDetail(
        line=line,
        strength=product.strength,
        form=product.form,
        unit_cost=product.unit_cost,
        unit_price=product.unit_price,
        service_level=planned.policy.service_level,
        safety_stock=planned.policy.safety_stock,
        cover_period_days=planned.policy.cover_days,
        batches=_batches(ctx, today, product, branch_id, planned.demand),
        orders=_open_orders(ctx, product_id, branch_id),
        transfers=_open_transfers(ctx, product_id, branch_id),
        forecast=_forecast(ctx, today, product, branch_id),
        plan=_plan_part(ctx, today, line, snap),
        sales_through=sales_through(ctx),
    )


def _batches(
    ctx: Ctx, today: date, product: Product, branch_id: int, demand: DailyDemand
) -> list[BatchLine]:
    rows = list(
        ctx.session.scalars(
            select(Batch)
            .where(
                Batch.product_id == product.id,
                Batch.branch_id == branch_id,
                Batch.qty > 0,
                Batch.status.in_((BatchStatus.AVAILABLE, BatchStatus.QUARANTINED)),
            )
            .order_by(Batch.expiry_date, Batch.id)
        )
    )
    suppliers = {x.id: x for x in ctx.session.scalars(select(Supplier))}
    sellable = [b for b in rows if b.status == BatchStatus.AVAILABLE and b.expiry_date > today]
    unsold = {
        a.batch_id: a.expected_unsold
        for a in assess_batches(
            [batch_info(b, product, suppliers.get(b.supplier_id or 0)) for b in sellable],
            {(product.id, branch_id): demand},
            today,
        )
    }

    def state(b: Batch) -> str:
        if b.status == BatchStatus.QUARANTINED:
            return "quarantined"
        return "available" if b.expiry_date > today else "expired"

    return [
        BatchLine(
            batch_id=b.id,
            lot_number=b.lot_number,
            expiry_date=b.expiry_date,
            days_left=(b.expiry_date - today).days,
            qty=b.qty,
            status=state(b),
            supplier=suppliers[b.supplier_id].name if b.supplier_id in suppliers else None,
            received_at=b.received_at,
            value=b.qty * b.unit_cost,
            expected_unsold=unsold.get(b.id),
        )
        for b in rows
    ]


def _open_orders(ctx: Ctx, product_id: int, branch_id: int) -> list[OpenOrderLine]:
    rows = ctx.session.execute(
        select(PurchaseOrder, POLine, Supplier.name)
        .join(POLine, POLine.po_id == PurchaseOrder.id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(
            POLine.product_id == product_id,
            PurchaseOrder.branch_id == branch_id,
            PurchaseOrder.status.in_((*OPEN_PO_STATUSES, POStatus.DRAFT)),
        )
        .order_by(PurchaseOrder.expected_at.asc().nulls_last(), PurchaseOrder.id)
    )
    return [
        OpenOrderLine(
            po_id=po.id,
            reference=po.reference,
            supplier=supplier,
            status=po.status,
            units=outstanding_units(ln),
            expected_at=po.expected_at,
            counted=po.status in OPEN_PO_STATUSES,
        )
        for po, ln, supplier in rows
        if outstanding_units(ln) > 0
    ]


def _open_transfers(ctx: Ctx, product_id: int, branch_id: int) -> list[OpenTransferLine]:
    names = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    rows = ctx.session.execute(
        select(Transfer, TransferOrder)
        .join(TransferOrder, TransferOrder.id == Transfer.transfer_order_id)
        .where(
            Transfer.product_id == product_id,
            or_(Transfer.from_branch_id == branch_id, Transfer.to_branch_id == branch_id),
            TransferOrder.status.in_(OPEN_TRANSFERS),
        )
        .order_by(TransferOrder.id)
    )
    out = []
    for t, order in rows:
        incoming = t.to_branch_id == branch_id
        out.append(
            OpenTransferLine(
                transfer_order_id=order.id,
                reference=order.reference,
                direction="in" if incoming else "out",
                other_branch=names[t.from_branch_id if incoming else t.to_branch_id],
                status=order.status,
                units=t.qty,
            )
        )
    return out


# ---------------------------------------------------------------- forecast and events


def _history(ctx: Ctx, today: date, product_id: int, branch_id: int) -> list[SalesDay]:
    start = today - timedelta(days=HISTORY_DAYS)
    sold = {
        day: (units, stocked_out)
        for day, units, stocked_out in ctx.session.execute(
            select(Sale.day, Sale.units, Sale.stocked_out).where(
                Sale.product_id == product_id,
                Sale.branch_id == branch_id,
                Sale.day >= start,
                Sale.day < today,
            )
        )
    }
    recorded = recorded_days(ctx.session, start, today)
    out = []
    for i in range(HISTORY_DAYS):
        day = start + timedelta(days=i)
        # A recorded day without a row for this product sold none of it.
        units, stocked_out = sold.get(day, (0 if (branch_id, day) in recorded else None, False))
        out.append(SalesDay(day, units, stocked_out))
    return out


def _events(
    signals: DemandSignals, product: Product, branch_id: int, days: list[date], fc: Forecast
) -> list[DemandEvent]:
    """The signals active on `days`, as runs of consecutive days per signal and name."""
    runs: dict[tuple[str, str], list[list[date]]] = defaultdict(list)
    for day in days:
        keys = signals.keys(branch_id, day, product.category, product.weather_sensitivity.value)
        for key in keys:
            blocks = runs[(key, signal_name(key, day, signals.spans)[1])]
            if blocks and blocks[-1][1] == day - timedelta(days=1):
                blocks[-1][1] = day
            else:
                blocks.append([day, day])
    out = [
        DemandEvent(
            key=key,
            kind=signal_name(key, start, signals.spans)[0],
            name=name,
            start=start,
            end=end,
            # a signal never seen in this line's history has no learned effect
            multiplier=fc.event_multipliers.get(key, 1.0),
        )
        for (key, name), blocks in runs.items()
        for start, end in blocks
    ]
    return sorted(out, key=lambda e: (e.start, e.key))


def _forecast(ctx: Ctx, today: date, product: Product, branch_id: int) -> LineForecast:
    fc = _read_forecast(ctx, product.id, branch_id)
    history = _history(ctx, today, product.id, branch_id)
    days = []
    for i, (mean, std) in enumerate(zip(fc.mean, fc.std, strict=True)):
        day = fc.start + timedelta(days=i)
        if day < today:  # a snapshot from an earlier day
            continue
        dist = DemandDistribution.of(mean, std)
        days.append(ForecastDay(day, mean, dist.quantile(RANGE[0]), dist.quantile(RANGE[1])))

    first, last = history[0].day, days[-1].day
    signals = DemandSignals(ctx.session, first, last + timedelta(days=1))
    window = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    events = _events(signals, product, branch_id, window, fc)
    drivers = [replace(e, start=max(e.start, today)) for e in events if e.end >= today]
    drivers.sort(key=lambda d: (-abs(math.log(d.multiplier)), d.start))
    # Stocked-out days understate demand, so the recent average leaves them out.
    recent = [h.units for h in history[-RECENT_DAYS:] if h.units is not None and not h.stocked_out]
    recent_mean = sum(recent) / len(recent) if recent else None
    return LineForecast(
        made_on=fc.start,
        method=fc.method,
        history=history,
        days=days,
        weekday_profile=list(fc.weekday_profile),
        events=events,
        drivers=drivers,
        recent_daily_mean=recent_mean,
        wape=fc.wape,
        wape_weekly=fc.wape_weekly,
        summary=describe_demand(
            method=fc.method,
            history_days=fc.history_days,
            daily_mean=sum(d.mean for d in days) / len(days),
            recent_mean=recent_mean,
            weekday_profile=fc.weekday_profile,
            drivers=drivers,
            horizon_end=last,
        ),
    )


# ------------------------------------------------------------------------ the plan


def latest_morning_plan(ctx: Ctx) -> PlanRun | None:
    return ctx.session.scalar(
        select(PlanRun).where(PlanRun.kind == "morning").order_by(PlanRun.id.desc()).limit(1)
    )


def _plan_part(ctx: Ctx, today: date, line: InventoryLine, snap: Snapshot) -> PlanPart | None:
    run = latest_morning_plan(ctx)
    if run is None:
        return None
    pid, bid = line.product_id, line.branch_id

    def mine(rows: list[Any]) -> dict[str, Any] | None:
        return next((r for r in rows if (r["product_id"], r["branch_id"]) == (pid, bid)), None)

    buy, deferred = mine(run.lines), mine(run.deferred)
    moves = [
        t
        for t in run.transfers
        if t["product_id"] == pid and bid in (t["from_branch_id"], t["to_branch_id"])
    ]
    parts: list[str] = []
    if buy:
        why = buy["why"]
        parts.append(
            f"Buy {buy['packs']} × {buy['pack_size']} from {buy['supplier']}: the stock position "
            f"was {plural(why['position'])}, against a reorder point of "
            f"{count(why['reorder_point'])} and a target of {count(why['target_stock'])}."
        )
        if str(pid) in run.summary.get("rfq_products", {}):
            parts.append("Suppliers are asked for quotes first, so the supplier may change.")
    for t in moves:
        if t["to_branch_id"] == bid:
            parts.append(f"Bring in {plural(t['units'])} from {t['from_branch']}.")
        elif t["kind"] == "expiry_rescue":
            parts.append(f"Send {plural(t['units'])} to {t['to_branch']}, to sell before expiry.")
        else:
            parts.append(f"Send {plural(t['units'])} to {t['to_branch']} from the surplus here.")
    if deferred and not buy:
        parts.append(f"Short by {plural(deferred['need_units'])}, but not bought in this plan.")
    if not parts:
        parts.append(_nothing_planned(run, line, snap))
    return PlanPart(
        plan_run_id=run.id,
        plan_date=run.plan_date,
        is_today=run.plan_date == today,
        outcome="buy" if buy else "transfer" if moves else "deferred" if deferred else "none",
        reason=" ".join(parts),
        buy=buy,
        deferred=deferred,
        transfers=moves,
    )


def _nothing_planned(run: PlanRun, line: InventoryLine, snap: Snapshot) -> str:
    planned = snap.lines[(line.product_id, line.branch_id)]
    rop = planned.policy.reorder_point
    if line.daily_mean <= 0:
        return "Nothing to buy or move: no demand is forecast."
    if snap.as_of == run.plan_date and planned.position >= rop:
        return (
            f"Nothing to buy or move: the stock position was {plural(planned.position)}, "
            f"above the reorder point of {count(rop)}."
        )
    return "Nothing to buy or move in this plan."
