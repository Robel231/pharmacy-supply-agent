"""The morning planning pipeline: database → forecasts → stock policy → expiry risk →
transfer candidates → buying plan and marginal value curve.

This module only wires data to `app.core`; every number comes from the core functions.
It runs inside a tenant-scoped session (row-level security), so it sees one tenant.
"""

from __future__ import annotations

import math
import statistics
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.expiry import BatchInfo, DailyDemand, ExpiryAssessment, ExpiryConfig, assess_batches
from app.core.forecast import Forecast, ForecastConfig, SeriesInput, forecast_many
from app.core.inventory_policy import (
    StockPolicy,
    abc_classify,
    coefficient_of_variation,
    service_level_for,
    stock_policy,
    xyz_classify,
)
from app.core.optimizer import (
    CurvePoint,
    LineDemand,
    Plan,
    PlanConfig,
    PriceTier,
    SupplierOffer,
    SupplierTerms,
    TransferCandidate,
    marginal_value_curve,
    solve_plan,
)
from app.core.rebalance import AtRiskStock, BranchStock, transfer_candidates
from app.core.signals import CalendarSpan, WeatherDay, day_keys
from app.core.supplier_stats import SupplierStats, supplier_stats
from app.models import (
    Batch,
    Branch,
    CalendarEvent,
    POLine,
    Product,
    PurchaseOrder,
    Sale,
    Supplier,
    SupplierProduct,
    Tenant,
    TenantSettings,
    WeatherDaily,
)
from app.models.enums import BatchStatus, POStatus
from app.services.supplier_data import delivery_records
from app.timeutil import at_eat

OPEN_PO_STATUSES = (
    POStatus.APPROVED,
    POStatus.SENT,
    POStatus.CONFIRMED,
    POStatus.PARTLY_CONFIRMED,
    POStatus.SHIPPED,
)
LineKey = tuple[int, int]


@dataclass(frozen=True)
class LineInfo:
    product_id: int
    branch_id: int
    abc: str
    xyz: str
    policy: StockPolicy
    on_hand: int
    on_order: int
    expected_to_expire: int
    position: int
    forecast: Forecast


@dataclass
class PlanningInputs:
    tenant_name: str
    as_of: date
    history_start: date
    budget: int
    config: PlanConfig
    products: dict[int, Product]
    branches: dict[int, Branch]
    suppliers: dict[int, Supplier]
    supplier_stats: dict[int, SupplierStats]
    forecasts: dict[LineKey, Forecast]
    lines: dict[LineKey, LineInfo]
    demands: list[LineDemand]
    offers: list[SupplierOffer]
    terms: list[SupplierTerms]
    transfers: list[TransferCandidate]
    expiry: list[ExpiryAssessment]
    timings: dict[str, float] = field(default_factory=dict)


@dataclass
class PlanReport:
    inputs: PlanningInputs
    plan: Plan
    curve: list[CurvePoint]
    timings: dict[str, float]


def _series_key(pid: int, bid: int) -> str:
    return f"{pid}:{bid}"


def load_inputs(
    session: Session,
    as_of: date,
    budget: int | None = None,
    history_days: int = 180,
    *,
    product_ids: set[int] | None = None,
    exclude_offers: frozenset[tuple[int, int]] = frozenset(),
    exclude_po_ids: frozenset[int] = frozenset(),
    drafts_on_order: bool = False,
) -> PlanningInputs:
    """Read everything the plan needs for the tenant the session is scoped to.

    For a re-plan of missing lines: `product_ids` limits the plan to those products,
    `exclude_offers` drops (product, supplier) offers (the supplier that just fell
    short), `exclude_po_ids` stops counting a late order's units as on order, and
    `drafts_on_order` counts today's not-yet-sent drafts, so other branches' needs the
    morning plan already covered are not bought twice."""
    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    tenant = session.execute(select(Tenant)).scalar_one()
    settings = session.get(TenantSettings, tenant.id)
    if settings is None:
        raise LookupError(f"tenant {tenant.slug} has no settings row")
    horizon = settings.forecast_horizon_days
    hist_start = as_of - timedelta(days=history_days)
    n_hist = history_days

    pq = select(Product).where(Product.is_active)
    if product_ids is not None:
        pq = pq.where(Product.id.in_(product_ids))
    products = {p.id: p for p in session.scalars(pq)}
    branches = {b.id: b for b in session.scalars(select(Branch).order_by(Branch.id))}
    suppliers = {s.id: s for s in session.scalars(select(Supplier).where(Supplier.is_active))}
    offers_rows = [
        o
        for o in session.scalars(
            select(SupplierProduct).where(
                SupplierProduct.is_available, SupplierProduct.supplier_id.in_(suppliers)
            )
        )
        if (o.product_id, o.supplier_id) not in exclude_offers
    ]

    # Sales history as dense arrays per line.
    units: dict[LineKey, list[float]] = {}
    censored: dict[LineKey, list[bool]] = {}
    for pid in products:
        for bid in branches:
            units[(pid, bid)] = [0.0] * n_hist
            censored[(pid, bid)] = [False] * n_hist
    sq = select(Sale.product_id, Sale.branch_id, Sale.day, Sale.units, Sale.stocked_out).where(
        Sale.day >= hist_start, Sale.day < as_of
    )
    if product_ids is not None:
        sq = sq.where(Sale.product_id.in_(product_ids))
    rows = session.execute(sq)
    for pid, bid, day, u, so in rows:
        key = (pid, bid)
        if key in units:
            i = (day - hist_start).days
            units[key][i] = float(u)
            censored[key][i] = bool(so)
    # Days before a line's first recorded sale are unknown history (new product), not zeros.
    first_day = dict(
        session.execute(select(Sale.product_id, func.min(Sale.day)).group_by(Sale.product_id)).all()
    )
    timings["load_sales"] = time.perf_counter() - t0

    # Demand signals: calendar and weather.
    spans = [
        CalendarSpan(e.kind.value, e.name, e.start_date, e.end_date)
        for e in session.scalars(
            select(CalendarEvent).where(
                CalendarEvent.end_date >= hist_start - timedelta(days=1),
                CalendarEvent.start_date <= as_of + timedelta(days=horizon + 1),
            )
        )
    ]
    weather: dict[int, dict[date, tuple[float, float]]] = defaultdict(dict)
    for w in session.scalars(
        select(WeatherDaily).where(
            WeatherDaily.day >= hist_start - timedelta(days=3),
            WeatherDaily.day < as_of + timedelta(days=horizon),
        )
    ):
        weather[w.branch_id][w.day] = (w.precip_mm, w.temp_min_c)

    def wx(bid: int, d: date) -> WeatherDay | None:
        today = weather[bid].get(d)
        if today is None:
            return None
        p3 = sum(weather[bid].get(d - timedelta(days=k), (0.0, 0.0))[0] for k in range(3))
        return WeatherDay(p3, today[1])

    key_cache: dict[tuple[int, date, str, str], frozenset[str]] = {}

    def keys_for(bid: int, d: date, category: str, sens: str) -> frozenset[str]:
        ck = (bid, d, category, sens)
        if ck not in key_cache:
            key_cache[ck] = day_keys(d, spans, wx(bid, d), category, sens)
        return key_cache[ck]

    hist_days = [hist_start + timedelta(days=i) for i in range(n_hist)]
    fut_days = [as_of + timedelta(days=i) for i in range(horizon)]
    inputs: list[SeriesInput] = []
    future: dict[str, list[frozenset[str]]] = {}
    for (pid, bid), series in units.items():
        p = products[pid]
        sens = p.weather_sensitivity.value
        start_i = 0
        fd = first_day.get(pid)
        if fd is None:
            start_i = n_hist  # never sold anywhere: no usable history
        elif fd > hist_start:
            start_i = (fd - hist_start).days
        sk = _series_key(pid, bid)
        inputs.append(
            SeriesInput(
                key=sk,
                start=hist_days[start_i] if start_i < n_hist else as_of,
                sales=series[start_i:],
                censored=censored[(pid, bid)][start_i:],
                events=[keys_for(bid, d, p.category, sens) for d in hist_days[start_i:]],
                group=str(bid),
            )
        )
        future[sk] = [keys_for(bid, d, p.category, sens) for d in fut_days]
    t1 = time.perf_counter()
    fc_by_key = forecast_many(inputs, future, ForecastConfig(horizon_days=horizon))
    forecasts = {(int(k.split(":")[0]), int(k.split(":")[1])): f for k, f in fc_by_key.items()}
    timings["forecast"] = time.perf_counter() - t1

    # Supplier reliability from delivery history.
    hist_by_supplier = delivery_records(session, at_eat(as_of, 0))
    sstats = {
        sid: supplier_stats(hist_by_supplier.get(sid, []), s.lead_time_promised_days)
        for sid, s in suppliers.items()
    }

    # Classes: ABC by revenue, XYZ by weekly CV, over the last 13 weeks of history.
    tail = 91
    revenue = {
        key: sum(series[-tail:]) * products[key[0]].unit_price for key, series in units.items()
    }
    abc = abc_classify(revenue)
    xyz = xyz_classify({key: coefficient_of_variation(s[-tail:]) for key, s in units.items()})

    # Stock on hand (usable batches), on order, and expiry risk.
    batch_rows = list(
        session.scalars(
            select(Batch).where(
                Batch.status == BatchStatus.AVAILABLE, Batch.qty > 0, Batch.expiry_date > as_of
            )
        )
    )
    on_hand: dict[LineKey, int] = defaultdict(int)
    for b in batch_rows:
        on_hand[(b.product_id, b.branch_id)] += b.qty
    on_order: dict[LineKey, int] = defaultdict(int)
    statuses = (*OPEN_PO_STATUSES, POStatus.DRAFT) if drafts_on_order else OPEN_PO_STATUSES
    for po, line in session.execute(
        select(PurchaseOrder, POLine)
        .join(POLine, POLine.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.status.in_(statuses), PurchaseOrder.id.not_in(exclude_po_ids or {0}))
    ):
        qty = line.qty_confirmed if line.qty_confirmed is not None else line.packs * line.pack_size
        on_order[(line.product_id, po.branch_id)] += max(0, qty - (line.qty_received or 0))

    daily = {key: DailyDemand(fc.daily_mean, fc.daily_std) for key, fc in forecasts.items()}
    batch_infos = [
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
                b.expiry_date - timedelta(days=suppliers[b.supplier_id].return_window_days)
                if b.supplier_id in suppliers
                else None
            ),
            return_credit_pct=(
                suppliers[b.supplier_id].return_credit_pct if b.supplier_id in suppliers else 0.0
            ),
        )
        for b in batch_rows
        if b.product_id in products
    ]
    expiry = assess_batches(
        batch_infos,
        daily,
        as_of,
        stock_by_branch=dict(on_hand),
        config=ExpiryConfig(handling_cost_per_unit=settings.transfer_handling_cost),
    )
    to_expire: dict[LineKey, float] = defaultdict(float)
    for a in expiry:
        to_expire[(a.product_id, a.branch_id)] += a.expected_unsold

    # Offers with measured lead times.
    offers: list[SupplierOffer] = []
    offers_by_product: dict[int, list[SupplierOffer]] = defaultdict(list)
    for o in offers_rows:
        if o.product_id not in products:
            continue
        sup = suppliers[o.supplier_id]
        st = sstats[o.supplier_id]
        tiers = [PriceTier(o.moq_packs, o.price_per_pack)] + [
            PriceTier(int(t["min_packs"]), int(t["price_per_pack"])) for t in o.price_breaks
        ]
        offer = SupplierOffer(
            product_id=o.product_id,
            supplier_id=o.supplier_id,
            pack_size=o.pack_size,
            moq_packs=o.moq_packs,
            tiers=tuple(tiers),
            shelf_life_days=sup.min_shelf_life_days,
            lead_time_mean=st.lead_time_mean,
            lead_time_std=st.lead_time_std,
            p_late=st.p_late,
            mean_delay_when_late=st.mean_delay_when_late,
        )
        offers.append(offer)
        offers_by_product[o.product_id].append(offer)

    # Stock policy and the optimiser's line inputs.
    lines: dict[LineKey, LineInfo] = {}
    demands: list[LineDemand] = []
    branch_stock: list[BranchStock] = []
    at_risk: list[AtRiskStock] = []
    risk_days: dict[LineKey, int] = {}
    for a in expiry:
        if a.expected_unsold >= 1 and a.days_left > 0:
            key = (a.product_id, a.branch_id)
            risk_days[key] = min(risk_days.get(key, a.days_left), a.days_left)
    for key, fc in forecasts.items():
        pid, bid = key
        p = products[pid]
        prod_offers = offers_by_product.get(pid, [])
        if prod_offers:
            lts = sorted(prod_offers, key=lambda o: o.lead_time_mean)
            mid = lts[len(lts) // 2]
            lt_mean, lt_std = mid.lead_time_mean, mid.lead_time_std
        else:
            lt_mean, lt_std = 7.0, 2.0
        sl = service_level_for(abc[key], xyz[key], settings.service_levels)
        cover = lt_mean + settings.review_period_days
        cover_mean, cover_fc_std = fc.over(cover)
        d_bar = cover_mean / cover if cover > 0 else 0.0
        pol = stock_policy(d_bar, fc.daily_std, lt_mean, lt_std, sl, settings.review_period_days)
        expiring = round(to_expire.get(key, 0.0))
        position = max(0, on_hand.get(key, 0) - expiring) + on_order.get(key, 0)
        cover_std = math.sqrt(cover_fc_std**2 + d_bar**2 * lt_std**2)
        lines[key] = LineInfo(
            pid, bid, abc[key], xyz[key], pol, on_hand.get(key, 0), on_order.get(key, 0),
            expiring, position, fc,
        )  # fmt: skip
        demands.append(
            LineDemand(
                product_id=pid,
                branch_id=bid,
                position=position,
                cover_mean=cover_mean,
                cover_std=cover_std,
                cover_days=cover,
                daily_mean=d_bar,
                daily_std=fc.daily_std,
                unit_price=p.unit_price,
                unit_cost=p.unit_cost,
                target_stock=pol.target_stock,
                reorder_point=pol.reorder_point,
                is_essential=p.is_essential,
                label=p.name,
            )
        )
        branch_stock.append(
            BranchStock(
                pid,
                bid,
                position,
                pol.target_stock,
                d_bar,
                fc.daily_std,
                p.unit_cost,
                p.unit_price,
                cover,
            )
        )
        if expiring >= 1 and key in risk_days:
            at_risk.append(AtRiskStock(pid, bid, expiring, risk_days[key], p.unit_cost))

    transfers = transfer_candidates(
        branch_stock,
        at_risk,
        handling_cost_per_unit=settings.transfer_handling_cost,
        fixed_cost_per_transfer=settings.transfer_fixed_cost,
    )
    budget_value = settings.weekly_budget if budget is None else budget
    config = PlanConfig(
        budget=budget_value,
        holding_rate_annual=settings.holding_cost_rate_annual,
        essential_weight=settings.essential_weight,
        min_sell_margin_days=settings.min_sell_margin_days,
    )
    terms = [SupplierTerms(s.id, s.name, s.min_order_value) for s in suppliers.values()]
    timings["inputs_total"] = time.perf_counter() - t0
    return PlanningInputs(
        tenant_name=tenant.name,
        as_of=as_of,
        history_start=hist_start,
        budget=budget_value,
        config=config,
        products=products,
        branches=branches,
        suppliers=suppliers,
        supplier_stats=sstats,
        forecasts=forecasts,
        lines=lines,
        demands=demands,
        offers=offers,
        terms=terms,
        transfers=transfers,
        expiry=expiry,
        timings=timings,
    )


def default_curve_budgets(budget: int) -> list[int]:
    """Budget steps for the marginal value curve: nothing (transfers only, which need no
    cash), then 25% to 200% of the budget, plus the budget + 10,000 birr point behind
    "what would the next 10,000 birr buy"."""
    steps = [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
    out = {round(budget * f) for f in steps}
    out.add(budget + 10_000_00)
    return sorted(out)


def run_plan(
    session: Session,
    as_of: date,
    budget: int | None = None,
    curve_budgets: Sequence[int] | None = None,
    time_limit_s: float = 20.0,
    curve_time_limit_s: float = 4.0,
    **load_kw: Any,
) -> PlanReport:
    inputs = load_inputs(session, as_of, budget, **load_kw)
    timings = dict(inputs.timings)
    t0 = time.perf_counter()
    cfg = PlanConfig(**{**inputs.config.__dict__, "time_limit_s": time_limit_s})
    plan = solve_plan(inputs.demands, inputs.offers, inputs.terms, inputs.transfers, cfg)
    timings["solve"] = time.perf_counter() - t0
    t1 = time.perf_counter()
    budgets = (
        list(curve_budgets) if curve_budgets is not None else default_curve_budgets(inputs.budget)
    )
    curve = marginal_value_curve(
        inputs.demands, inputs.offers, inputs.terms, inputs.transfers, cfg, budgets,
        time_limit_per_solve_s=curve_time_limit_s,
    )  # fmt: skip
    timings["curve"] = time.perf_counter() - t1
    return PlanReport(inputs=inputs, plan=plan, curve=curve, timings=timings)


def forecast_summary(
    forecasts: dict[LineKey, Forecast], lines: dict[LineKey, LineInfo]
) -> dict[str, object]:
    wapes = [f.wape for f in forecasts.values() if f.wape is not None]
    a_wapes = [f.wape for k, f in forecasts.items() if f.wape is not None and lines[k].abc == "A"]
    methods: dict[str, int] = defaultdict(int)
    for f in forecasts.values():
        methods[f.method] += 1
    weekly = [(f.wape_weekly, max(f.level, 0.0)) for f in forecasts.values()
              if f.wape_weekly is not None]  # fmt: skip
    volume = sum(w for _, w in weekly)
    return {
        "series": len(forecasts),
        "median_wape": statistics.median(wapes) if wapes else None,
        "median_wape_a": statistics.median(a_wapes) if a_wapes else None,
        "median_wape_weekly": statistics.median(x for x, _ in weekly) if weekly else None,
        # Weekly WAPE weighted by each series' level: the error on the units that sell.
        "weighted_wape_weekly": sum(x * w for x, w in weekly) / volume if volume else None,
        "methods": dict(methods),
    }
