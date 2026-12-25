"""Backtest: replay the last N days (90 by default) day by day under the agent's
policy and under a habit baseline, on the same true demand, and compare the money.

**The world.** Both arms start from the same stock (what the pharmacy really held on
the first day of the window, batch by batch, plus orders already in transit) and face
the same true daily demand per product and branch (uncensored: what customers asked
for, not what was sold). Each day, in order:

1. deliveries due today arrive as batches (supplier orders and transfers);
2. batches at or past expiry are written off (expired value at batch cost);
3. demand is served first-expiry-first-out; what cannot be served is lost (lost sales
   at retail price, lost margin at price − cost);
4. the arm's ordering policy runs;
5. stock is valued at batch cost (average inventory, the cash tied up).

Suppliers behave the same for both arms through *common random numbers*: an order to
supplier s for branch b placed on day d gets its lead time from one draw seeded by
(seed, d, s, b), sampled from s's real lead times before the window; each line's fill
and the shelf life of what arrives come from draws seeded by (seed, d, s, b, product),
following the supplier's persona (partial orders, short lines, short-dated batches).
If both arms place the same order on the same day, they get the same delivery.

**Baseline: the habit pharmacist** (the same rules that produced the seed history).
Fixed min/max levels per line, `min = ⌈5·r⌉`, `max = ⌈14·r⌉` with r the line's mean
daily demand before the window (the *true* mean: generous, a real pharmacist only sees
sales); stock is checked on Mondays and Thursdays, lines are looked at in a random
order, and a line at or below its minimum is ordered up to its maximum in whole packs
(at least the MOQ) from its usual supplier while the week's cash lasts. No transfers,
no emergency orders, no minimum-order-value rule (the history shows none).

**Agent policy.** Every Monday (and on the first day) the morning plan, exactly as
the service runs it: forecasts (`core.forecast`, fitted only on sales recorded before
that day, stockout days censored), ABC/XYZ classes and service levels, safety stock
from each supplier's measured lead times (`core.inventory_policy`), expiry risk
(`core.expiry`), transfer candidates (`core.rebalance`) and the buying plan under the
week's remaining budget (`core.optimizer`, which respects MOQs, price breaks, pack
sizes and supplier minimum order values). Transfers arrive the next day. The policy runs
after the day's sales, so the plan is told that today is already sold (`sold_today`).
On other days an *emergency check* re-plans, with the cash left this week, only the
A-class or essential lines whose stock plus open orders has fallen below the reorder
point. With one solver worker the solves stop on work done, not on time, so a run gives
the same numbers on any machine.

**Metrics** per arm: stockout days (line-days with unmet demand), for A lines and all;
lost sales and lost margin; expired value; average and final inventory value;
purchase spend per week (never above the budget); supplier orders, order lines,
transfer lines and deliveries; estimated staff hours (`StaffTimeModel`, stated
assumptions). The forecasts see the pharmacy's recorded history, not each arm's own
sales: what the agent would have known had it been switched on at the start of the
window, and identical across parameter changes, so slider re-runs reuse them.
"""

from __future__ import annotations

import math
import random
import statistics
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.core.expiry import BatchInfo, DailyDemand, assess_batches
from app.core.forecast import Forecast, ForecastConfig, SeriesInput, forecast_many
from app.core.inventory_policy import (
    DEFAULT_SERVICE_LEVELS,
    StockPolicy,
    abc_classify,
    coefficient_of_variation,
    service_level_for,
    stock_policy,
    xyz_classify,
)
from app.core.optimizer import (
    LineDemand,
    PlanConfig,
    PriceTier,
    SupplierOffer,
    SupplierTerms,
    solve_plan,
)
from app.core.rebalance import AtRiskStock, BranchStock, transfer_candidates
from app.core.supplier_stats import DeliveryRecord, SupplierStats, supplier_stats

Key = tuple[int, int]  # (product_id, branch_id)


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class BtProduct:
    product_id: int
    name: str
    unit_cost: int  # santim
    unit_price: int  # santim
    essential: bool
    shelf_life_days: int


@dataclass(frozen=True)
class BtSupplier:
    supplier_id: int
    name: str
    min_order_value: int  # santim
    lead_time_promised: int
    min_shelf_life_days: int
    partial_order_prob: float  # whole order arrives 60–80% filled
    line_short_prob: float  # one line arrives 40–90% filled
    short_dated: bool  # 70% of batches arrive with 110–220 days left


@dataclass(frozen=True)
class BtOffer:
    product_id: int
    supplier_id: int
    pack_size: int
    moq_packs: int
    price_per_pack: int  # santim
    price_breaks: tuple[PriceTier, ...] = ()


@dataclass(frozen=True)
class BtBatch:
    product_id: int
    branch_id: int
    qty: int
    expiry: date
    unit_cost: int


@dataclass(frozen=True)
class BtArrival:
    day: int  # window day it arrives (0 = first day)
    product_id: int
    branch_id: int
    qty: int
    expiry: date
    unit_cost: int


@dataclass(frozen=True)
class BacktestData:
    """Everything the replay needs, independent of where it came from (the seed
    generator today, a pharmacy's real history later)."""

    history_start: date
    window_start: int  # index of the first window day in the history arrays
    window_days: int
    branches: tuple[int, ...]
    products: Mapping[int, BtProduct]
    suppliers: Mapping[int, BtSupplier]
    offers: Sequence[BtOffer]
    recorded_sales: Mapping[Key, Sequence[int]]  # whole history, what was sold
    recorded_censored: Mapping[Key, Sequence[bool]]  # stocked-out days
    true_demand: Mapping[Key, Sequence[int]]  # whole history, what was asked for
    events: Mapping[Key, Sequence[frozenset[str]]]  # history + window + horizon days
    initial_batches: Sequence[BtBatch]
    in_transit: Sequence[BtArrival]
    deliveries: Sequence[tuple[int, DeliveryRecord]]  # (supplier, record) before the window
    lead_time_samples: Mapping[int, Sequence[int]]  # supplier → real lead times (days)
    preferred_supplier: Mapping[int, int]  # product → its usual supplier
    habit_weekly_cash: int  # santim: what the habit pharmacist may spend a week

    @property
    def keys(self) -> list[Key]:
        return sorted(self.true_demand)

    def day(self, i: int) -> date:
        """Date of window day `i`."""
        return self.history_start + timedelta(days=self.window_start + i)


@dataclass(frozen=True)
class StaffTimeModel:
    """Hours of staff time per task (estimates, stated so they can be challenged).

    Habit: a stock check is a person walking the shelves with a list, about 18 s a
    line (a 300-product branch: 1.5 h); an order is phoning or messaging the supplier,
    confirming and chasing; receiving is checking the delivery and typing every line
    into the stock system.
    Agent: the owner reads the weekly plan (about 4 s a line: most need no action);
    an order needs one approval tap and the occasional exception; receiving is a
    photo and a confirmation; a transfer line is picked and packed, a transfer route
    is one trip. Per-line times keep a reduced-product run comparable."""

    habit_check_per_line: float = 0.005
    habit_order: float = 0.5
    habit_order_line: float = 0.05
    habit_receive: float = 0.25
    habit_receive_line: float = 0.03
    agent_plan_review_per_line: float = 0.001
    agent_order: float = 0.1
    agent_order_line: float = 0.0
    agent_receive: float = 0.15
    agent_receive_line: float = 0.01
    agent_transfer_route: float = 0.25
    agent_transfer_line: float = 0.05


@dataclass(frozen=True)
class BacktestParams:
    weekly_budget: int | None = None  # santim; None: the habit pharmacist's weekly cash
    # Target for AX lines; every other class keeps its default gap to AX.
    service_level: float | None = None
    seed: int = 7
    emergency_checks: bool = True
    transfers: bool = True  # let the agent move stock between branches
    plan_time_limit_s: float = 10.0
    emergency_time_limit_s: float = 2.0
    review_period_days: float = 7.0
    holding_rate_annual: float = 0.25
    essential_weight: float = 1.5
    min_sell_margin_days: int = 30
    transfer_handling_cost: int = 50  # santim per unit
    transfer_fixed_cost: int = 40_00  # santim per transfer line
    transfer_min_protected: int = 150_00  # santim of sales: smaller moves are not made
    num_workers: int = 8
    staff: StaffTimeModel = field(default_factory=StaffTimeModel)


# -------------------------------------------------------------------------- outputs


@dataclass(frozen=True)
class ArmMetrics:
    stockout_days_a: int
    stockout_days: int
    lost_units: int
    lost_sales_value: int  # santim at retail price
    lost_margin: int  # santim
    sales_value: int
    fill_rate: float  # units served / units demanded
    expired_units: int
    expired_value: int  # santim at batch cost
    avg_inventory_value: int  # santim at batch cost
    end_inventory_value: int
    purchase_spend: int
    supplier_orders: int
    order_lines: int
    transfer_lines: int
    transfer_cost: int  # santim: handling per unit plus the fixed cost per transfer line
    deliveries: int
    staff_hours: float


@dataclass(frozen=True)
class ArmResult:
    name: str
    metrics: ArmMetrics
    weekly_spend: tuple[int, ...]
    daily_inventory_value: tuple[int, ...]
    daily_lost_sales: tuple[int, ...]
    daily_expired_value: tuple[int, ...]
    demand_units: int  # identical for both arms (checked by the tests)
    demand_checksum: int
    min_stock_seen: int  # never negative (checked by the tests)


@dataclass(frozen=True)
class Savings:
    lost_sales_avoided: int
    lost_margin_avoided: int
    expired_value_avoided: int
    inventory_freed: int  # average inventory value, baseline − agent
    holding_cost_saved: int  # inventory freed × holding rate over the window
    transfer_cost: int  # what the agent's transfers cost (the baseline makes none)
    staff_hours_saved: float
    total_money: int  # margin + expiry + holding − transfer cost


@dataclass(frozen=True)
class BacktestResult:
    window_start: date
    window_days: int
    lines: int
    weekly_budget: int
    service_levels: dict[str, float]
    agent: ArmResult
    baseline: ArmResult
    savings: Savings
    seconds: float
    timings: dict[str, float]


# -------------------------------------------------------------------- the context


@dataclass
class BacktestContext:
    """The parameter-independent part: forecasts per plan day, classes, supplier
    statistics, offers. Build once with `prepare_backtest`, run many times."""

    data: BacktestData
    plan_days: tuple[int, ...]
    forecasts: dict[int, dict[Key, Forecast]]
    abc: dict[Key, str]
    xyz: dict[Key, str]
    stats: dict[int, SupplierStats]
    offers: list[SupplierOffer]
    offers_by_product: dict[int, list[SupplierOffer]]
    bt_offers: dict[tuple[int, int], BtOffer]  # (product, supplier)
    terms: list[SupplierTerms]
    habit_levels: dict[Key, tuple[int, int]]
    keys: list[Key]
    seconds: float


def plan_days_for(data: BacktestData) -> tuple[int, ...]:
    """Window days on which the weekly plan runs: the first day and every Monday."""
    return tuple(i for i in range(data.window_days) if i == 0 or data.day(i).weekday() == 0)


def prepare_backtest(
    data: BacktestData, forecast_config: ForecastConfig | None = None
) -> BacktestContext:
    """Forecasts for every plan day (from recorded history only) and everything else
    that does not depend on the backtest parameters."""
    t0 = time.perf_counter()
    cfg = forecast_config or ForecastConfig()
    days = plan_days_for(data)
    keys = data.keys
    forecasts: dict[int, dict[Key, Forecast]] = {}
    for d in days:
        origin = data.window_start + d
        inputs = [
            SeriesInput(
                key=f"{p}:{b}",
                start=data.history_start,
                sales=data.recorded_sales[(p, b)][:origin],
                censored=data.recorded_censored[(p, b)][:origin],
                events=data.events[(p, b)][:origin],
                group=str(b),
            )
            for p, b in keys
        ]
        future = {
            f"{p}:{b}": data.events[(p, b)][origin : origin + cfg.horizon_days] for p, b in keys
        }
        fc = forecast_many(inputs, future, cfg)
        forecasts[d] = {(p, b): fc[f"{p}:{b}"] for p, b in keys}

    # Classes from the 13 weeks of recorded sales before the window.
    ws = data.window_start
    tail = {k: data.recorded_sales[k][max(0, ws - 91) : ws] for k in keys}
    abc = abc_classify({k: sum(s) * data.products[k[0]].unit_price for k, s in tail.items()})
    xyz = xyz_classify(
        {k: coefficient_of_variation([float(x) for x in s]) for k, s in tail.items()}
    )

    by_sup: dict[int, list[DeliveryRecord]] = defaultdict(list)
    for sid, rec in data.deliveries:
        by_sup[sid].append(rec)
    stats = {
        sid: supplier_stats(by_sup.get(sid, []), s.lead_time_promised)
        for sid, s in data.suppliers.items()
    }
    offers: list[SupplierOffer] = []
    by_product: dict[int, list[SupplierOffer]] = defaultdict(list)
    for o in data.offers:
        st = stats[o.supplier_id]
        so = SupplierOffer(
            product_id=o.product_id,
            supplier_id=o.supplier_id,
            pack_size=o.pack_size,
            moq_packs=o.moq_packs,
            tiers=(PriceTier(o.moq_packs, o.price_per_pack), *o.price_breaks),
            shelf_life_days=data.suppliers[o.supplier_id].min_shelf_life_days,
            lead_time_mean=st.lead_time_mean,
            lead_time_std=st.lead_time_std,
            p_late=st.p_late,
            mean_delay_when_late=st.mean_delay_when_late,
        )
        offers.append(so)
        by_product[o.product_id].append(so)
    terms = [
        SupplierTerms(s.supplier_id, s.name, s.min_order_value) for s in data.suppliers.values()
    ]

    levels: dict[Key, tuple[int, int]] = {}
    for k in keys:
        before = data.true_demand[k][max(0, ws - 90) : ws]
        r = sum(before) / len(before) if before else 0.0
        lo = max(1, math.ceil(r * 5))
        levels[k] = (lo, max(lo + 1, math.ceil(r * 14)))

    return BacktestContext(
        data=data,
        plan_days=days,
        forecasts=forecasts,
        abc=abc,
        xyz=xyz,
        stats=stats,
        offers=offers,
        offers_by_product=dict(by_product),
        bt_offers={(o.product_id, o.supplier_id): o for o in data.offers},
        terms=terms,
        habit_levels=levels,
        keys=keys,
        seconds=time.perf_counter() - t0,
    )


def service_levels_for(target_ax: float | None) -> dict[str, float]:
    """The class table with AX at `target_ax` and every class keeping its default gap
    to AX (clipped to 50–99.5%)."""
    if target_ax is None:
        return dict(DEFAULT_SERVICE_LEVELS)
    shift = target_ax - DEFAULT_SERVICE_LEVELS["AX"]
    return {k: min(0.995, max(0.5, v + shift)) for k, v in DEFAULT_SERVICE_LEVELS.items()}


# ------------------------------------------------------------------ the simulation


def _rng(*parts: int) -> random.Random:
    """A generator seeded by integers only (no string hashing, so stable across runs)."""
    h = 1469598103934665603
    for p in parts:
        h = ((h ^ (p & 0xFFFFFFFFFFFF)) * 1099511628211) % (1 << 64)
    return random.Random(h)


_LT, _PARTIAL, _LINE, _SHELF = 1, 2, 3, 4


@dataclass
class _Batch:
    expiry: date
    qty: int
    unit_cost: int


@dataclass
class _Arm:
    name: str
    data: BacktestData
    stock: dict[Key, list[_Batch]] = field(default_factory=dict)
    arrivals: dict[int, list[BtArrival]] = field(default_factory=lambda: defaultdict(list))
    on_order: dict[Key, int] = field(default_factory=lambda: defaultdict(int))
    week_spend: dict[int, int] = field(default_factory=lambda: defaultdict(int))
    lost_units: int = 0
    lost_value: int = 0
    lost_margin: int = 0
    sales_value: int = 0
    served: int = 0
    demanded: int = 0
    checksum: int = 0
    expired_units: int = 0
    expired_value: int = 0
    stockout_a: int = 0
    stockout_all: int = 0
    stockout_by_key: dict[Key, int] = field(default_factory=lambda: defaultdict(int))
    orders: int = 0
    order_lines: int = 0
    transfer_lines: int = 0
    transfer_routes: int = 0
    transfer_cost: int = 0
    deliveries: int = 0
    delivery_lines: int = 0
    plan_reviews: int = 0
    checks: int = 0
    min_stock: int = 0
    daily_inventory: list[int] = field(default_factory=list)
    daily_lost: list[int] = field(default_factory=list)
    daily_expired: list[int] = field(default_factory=list)

    def on_hand(self, k: Key) -> int:
        return sum(b.qty for b in self.stock.get(k, ()))

    def add_batch(self, k: Key, b: _Batch) -> None:
        rows = self.stock.setdefault(k, [])
        rows.append(b)
        rows.sort(key=lambda x: x.expiry)

    def take(self, k: Key, units: int) -> list[_Batch]:
        """Remove up to `units` first-expiry-first-out; returns what was taken."""
        rows = self.stock.get(k, [])
        out: list[_Batch] = []
        while rows and units > 0:
            b = rows[0]
            n = min(b.qty, units)
            out.append(_Batch(b.expiry, n, b.unit_cost))
            b.qty -= n
            units -= n
            if b.qty == 0:
                rows.pop(0)
        return out


def _week(data: BacktestData, d: int) -> int:
    """Index of the Monday-to-Sunday week window day `d` falls in."""
    first = data.day(0)
    return (d + first.weekday()) // 7


def _start(data: BacktestData, name: str) -> _Arm:
    arm = _Arm(name, data)
    for b in data.initial_batches:
        if b.qty > 0:
            arm.add_batch((b.product_id, b.branch_id), _Batch(b.expiry, b.qty, b.unit_cost))
    for a in data.in_transit:
        arm.arrivals[a.day].append(a)
        arm.on_order[(a.product_id, a.branch_id)] += a.qty
    return arm


def _place_order(
    ctx: BacktestContext,
    arm: _Arm,
    d: int,
    supplier_id: int,
    branch_id: int,
    lines: Sequence[tuple[int, int, int]],  # (product, units, cost in santim)
    seed: int,
) -> None:
    """Send one supplier order; schedule what the supplier will really deliver."""
    data = ctx.data
    sup = data.suppliers[supplier_id]
    samples = data.lead_time_samples.get(supplier_id) or (sup.lead_time_promised,)
    lt = max(1, _rng(seed, _LT, d, supplier_id, branch_id).choice(list(samples)))
    partial = _rng(seed, _PARTIAL, d, supplier_id, branch_id).random() < sup.partial_order_prob
    arm.orders += 1
    arm.order_lines += len(lines)
    arm.week_spend[_week(data, d)] += sum(c for _, _, c in lines)
    delivered_any = False
    for pid, units, cost in lines:
        r = _rng(seed, _LINE, d, supplier_id, branch_id, pid)
        if partial:
            qty = math.floor(units * r.uniform(0.6, 0.8))
        elif r.random() < sup.line_short_prob:
            qty = math.floor(units * r.uniform(0.4, 0.9))
        else:
            qty = units
        rs = _rng(seed, _SHELF, d, supplier_id, branch_id, pid)
        if sup.short_dated and rs.random() < 0.7:
            shelf = rs.randint(110, 220)
        else:
            shelf = round(data.products[pid].shelf_life_days * rs.uniform(0.55, 0.95))
        arrive = d + lt
        key = (pid, branch_id)
        arm.on_order[key] += units
        # The short part is never coming: it leaves the pipeline when the rest arrives.
        arm.arrivals[arrive].append(
            BtArrival(arrive, pid, branch_id, qty, data.day(arrive) + timedelta(days=shelf),
                      round(cost / units) if units else 0)
        )  # fmt: skip
        if qty < units:
            arm.arrivals[arrive].append(BtArrival(arrive, pid, branch_id, qty - units, date.max, 0))
        delivered_any = delivered_any or qty > 0
    if delivered_any:
        arm.deliveries += 1
        arm.delivery_lines += len(lines)


def _day(ctx: BacktestContext, arm: _Arm, d: int) -> None:
    """Steps 1–3 and 5 of the day (the policy runs in between, see `run_backtest`)."""
    data = ctx.data
    today = data.day(d)
    for a in arm.arrivals.pop(d, []):
        key = (a.product_id, a.branch_id)
        if a.qty < 0:  # the unfilled part of a short delivery
            arm.on_order[key] += a.qty
            continue
        arm.on_order[key] -= a.qty
        if a.qty > 0:
            arm.add_batch(key, _Batch(a.expiry, a.qty, a.unit_cost))
    lost_today = 0
    expired_today = 0
    i = data.window_start + d
    for rows in arm.stock.values():
        while rows and rows[0].expiry <= today:
            b = rows.pop(0)
            arm.expired_units += b.qty
            arm.expired_value += b.qty * b.unit_cost
            expired_today += b.qty * b.unit_cost
    for key in ctx.keys:
        want = data.true_demand[key][i]
        p = data.products[key[0]]
        arm.demanded += want
        arm.checksum = (arm.checksum * 31 + want * 7 + key[0] * 3 + key[1]) % 1_000_000_007
        if want <= 0:
            continue
        taken = arm.take(key, want)
        sold = sum(b.qty for b in taken)
        arm.served += sold
        arm.sales_value += sold * p.unit_price
        lost = want - sold
        if lost > 0:
            arm.lost_units += lost
            arm.lost_value += lost * p.unit_price
            arm.lost_margin += lost * (p.unit_price - p.unit_cost)
            lost_today += lost * p.unit_price
            arm.stockout_all += 1
            arm.stockout_by_key[key] += 1
            if ctx.abc.get(key) == "A":
                arm.stockout_a += 1
    inventory = 0
    for rows in arm.stock.values():
        for b in rows:
            inventory += b.qty * b.unit_cost
            arm.min_stock = min(arm.min_stock, b.qty)
    arm.daily_inventory.append(inventory)
    arm.daily_lost.append(lost_today)
    arm.daily_expired.append(expired_today)


# ------------------------------------------------------------------ the baseline


def _habit(ctx: BacktestContext, arm: _Arm, d: int, budget: int, seed: int) -> None:
    data = ctx.data
    if data.day(d).weekday() not in (0, 3):
        return
    arm.checks += len(ctx.keys)  # line checks
    cash = budget - arm.week_spend[_week(data, d)]
    review = list(ctx.keys)
    _rng(seed, 99, d).shuffle(review)
    orders: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    for key in review:
        pid, bid = key
        lo, hi = ctx.habit_levels[key]
        position = arm.on_hand(key) + arm.on_order[key]
        if position > lo:
            continue
        sid = data.preferred_supplier.get(pid)
        offer = ctx.bt_offers.get((pid, sid)) if sid is not None else None
        if offer is None:
            continue
        packs = max(offer.moq_packs, math.ceil((hi - position) / offer.pack_size))
        cost = packs * offer.price_per_pack
        if cost > cash:
            continue
        cash -= cost
        orders[(offer.supplier_id, bid)].append((pid, packs * offer.pack_size, cost))
    for (sid, bid), lines in sorted(orders.items()):
        _place_order(ctx, arm, d, sid, bid, lines, seed)


# ------------------------------------------------------------------ the agent


@dataclass
class _AgentMemory:
    policy: dict[Key, StockPolicy] = field(default_factory=dict)
    expiring: dict[Key, int] = field(default_factory=dict)
    origin: int = 0


def _line_inputs(
    ctx: BacktestContext,
    arm: _Arm,
    d: int,
    params: BacktestParams,
    levels: Mapping[str, float],
    mem: _AgentMemory,
    keys: Sequence[Key],
) -> tuple[list[LineDemand], list[BranchStock], dict[Key, StockPolicy]]:
    fcs = ctx.forecasts[mem.origin]
    offset = d - mem.origin
    demands: list[LineDemand] = []
    stock: list[BranchStock] = []
    policies: dict[Key, StockPolicy] = {}
    for key in keys:
        pid, bid = key
        p = ctx.data.products[pid]
        fc = fcs[key]
        offers = ctx.offers_by_product.get(pid, [])
        if offers:
            mid = sorted(offers, key=lambda o: o.lead_time_mean)[len(offers) // 2]
            lt_mean, lt_std = mid.lead_time_mean, mid.lead_time_std
        else:
            lt_mean, lt_std = 7.0, 2.0
        sl = service_level_for(ctx.abc[key], ctx.xyz[key], levels)
        cover = lt_mean + params.review_period_days
        cover_mean, cover_fc_std = fc.over(cover, offset)
        d_bar = cover_mean / cover if cover > 0 else 0.0
        pol = stock_policy(d_bar, fc.daily_std, lt_mean, lt_std, sl, params.review_period_days)
        policies[key] = pol
        position = max(0, arm.on_hand(key) - mem.expiring.get(key, 0)) + arm.on_order[key]
        demands.append(
            LineDemand(
                product_id=pid,
                branch_id=bid,
                position=position,
                cover_mean=cover_mean,
                cover_std=math.sqrt(cover_fc_std**2 + d_bar**2 * lt_std**2),
                cover_days=cover,
                daily_mean=d_bar,
                daily_std=fc.daily_std,
                unit_price=p.unit_price,
                unit_cost=p.unit_cost,
                target_stock=pol.target_stock,
                reorder_point=pol.reorder_point,
                is_essential=p.essential,
            )
        )
        stock.append(BranchStock(pid, bid, position, pol.target_stock, d_bar, fc.daily_std,
                                 p.unit_cost, p.unit_price, cover,
                                 on_order=arm.on_order[key]))  # fmt: skip
    return demands, stock, policies


def _execute(
    ctx: BacktestContext,
    arm: _Arm,
    d: int,
    plan_lines: Sequence[tuple[int, int, int, int, int]],  # product, branch, supplier, units, cost
    transfers: Sequence[tuple[int, int, int, int]],  # product, from, to, units
    params: BacktestParams,
) -> None:
    seed = params.seed
    orders: dict[tuple[int, int], list[tuple[int, int, int]]] = defaultdict(list)
    for pid, bid, sid, units, cost in plan_lines:
        if units > 0:
            orders[(sid, bid)].append((pid, units, cost))
    for (sid, bid), lines in sorted(orders.items()):
        _place_order(ctx, arm, d, sid, bid, lines, seed)
    routes: set[tuple[int, int]] = set()
    for pid, src, dst, units in transfers:
        moved = arm.take((pid, src), units)
        if not moved:
            continue
        routes.add((src, dst))
        arm.transfer_lines += 1
        arm.transfer_cost += (
            sum(b.qty for b in moved) * params.transfer_handling_cost + params.transfer_fixed_cost
        )
        for b in moved:
            arm.arrivals[d + 1].append(BtArrival(d + 1, pid, dst, b.qty, b.expiry, b.unit_cost))
            arm.on_order[(pid, dst)] += b.qty
    arm.transfer_routes += len(routes)


def _plan_config(params: BacktestParams, budget: int, time_limit: float) -> PlanConfig:
    return PlanConfig(
        budget=max(0, budget),
        holding_rate_annual=params.holding_rate_annual,
        essential_weight=params.essential_weight,
        min_sell_margin_days=params.min_sell_margin_days,
        sold_today=1.0,  # the policy runs after the day's sales (step 4)
        time_limit_s=time_limit,
        num_workers=params.num_workers,
        reproducible=params.num_workers == 1,
        random_seed=params.seed,
    )


def _agent(
    ctx: BacktestContext,
    arm: _Arm,
    d: int,
    budget: int,
    params: BacktestParams,
    levels: Mapping[str, float],
    mem: _AgentMemory,
) -> None:
    data = ctx.data
    cash = budget - arm.week_spend[_week(data, d)]
    if d in ctx.forecasts:  # the weekly morning plan
        mem.origin = d
        arm.plan_reviews += 1
        fcs = ctx.forecasts[d]
        today = data.day(d)
        infos = []
        on_hand: dict[Key, int] = {}
        n = 0
        for key, rows in arm.stock.items():
            on_hand[key] = sum(b.qty for b in rows)
            for b in rows:
                n += 1
                infos.append(BatchInfo(n, key[0], key[1], b.qty, b.expiry, b.unit_cost,
                                       data.products[key[0]].unit_price))  # fmt: skip
        daily = {k: DailyDemand(f.daily_mean, f.daily_std) for k, f in fcs.items()}
        expiry = assess_batches(infos, daily, today, stock_by_branch=on_hand)
        expiring: dict[Key, float] = defaultdict(float)
        at_risk: list[AtRiskStock] = []
        for a in expiry:
            k = (a.product_id, a.branch_id)
            expiring[k] += a.expected_unsold
            if a.expected_unsold >= 1 and a.days_left > 0:
                at_risk.append(AtRiskStock(*k, round(a.expected_unsold), a.days_left,
                                           data.products[k[0]].unit_cost))  # fmt: skip
        mem.expiring = {k: round(v) for k, v in expiring.items()}
        demands, stock, mem.policy = _line_inputs(ctx, arm, d, params, levels, mem, ctx.keys)
        cands = transfer_candidates(
            stock, at_risk, handling_cost_per_unit=params.transfer_handling_cost,
            fixed_cost_per_transfer=params.transfer_fixed_cost,
            min_protected_sales=params.transfer_min_protected,
        ) if params.transfers else []  # fmt: skip
        plan = solve_plan(demands, ctx.offers, ctx.terms, cands,
                          _plan_config(params, cash, params.plan_time_limit_s))  # fmt: skip
        _execute(
            ctx, arm, d,
            [(ln.product_id, ln.branch_id, ln.supplier_id, ln.units, ln.cost) for ln in plan.lines],
            [(t.product_id, t.from_branch, t.to_branch, t.units) for t in plan.transfers],
            params,
        )  # fmt: skip
        return
    if not params.emergency_checks or cash <= 0:
        return
    urgent = [
        k
        for k, pol in mem.policy.items()
        if (ctx.abc.get(k) == "A" or data.products[k[0]].essential)
        and arm.on_hand(k) + arm.on_order[k] < pol.reorder_point
    ]
    if not urgent:
        return
    demands, _, _ = _line_inputs(ctx, arm, d, params, levels, mem, urgent)
    products = {k[0] for k in urgent}
    offers = [o for o in ctx.offers if o.product_id in products]
    plan = solve_plan(demands, offers, ctx.terms, [],
                      _plan_config(params, cash, params.emergency_time_limit_s))  # fmt: skip
    _execute(
        ctx, arm, d,
        [(ln.product_id, ln.branch_id, ln.supplier_id, ln.units, ln.cost) for ln in plan.lines],
        [], params,
    )  # fmt: skip


# ------------------------------------------------------------------ results


def _metrics(arm: _Arm, staff: StaffTimeModel, agent: bool, lines: int) -> ArmMetrics:
    if agent:
        hours = (
            arm.plan_reviews * lines * staff.agent_plan_review_per_line
            + arm.orders * staff.agent_order
            + arm.order_lines * staff.agent_order_line
            + arm.deliveries * staff.agent_receive
            + arm.delivery_lines * staff.agent_receive_line
            + arm.transfer_routes * staff.agent_transfer_route
            + arm.transfer_lines * staff.agent_transfer_line
        )
    else:
        hours = (
            arm.checks * staff.habit_check_per_line
            + arm.orders * staff.habit_order
            + arm.order_lines * staff.habit_order_line
            + arm.deliveries * staff.habit_receive
            + arm.delivery_lines * staff.habit_receive_line
        )
    inv = arm.daily_inventory
    return ArmMetrics(
        stockout_days_a=arm.stockout_a,
        stockout_days=arm.stockout_all,
        lost_units=arm.lost_units,
        lost_sales_value=arm.lost_value,
        lost_margin=arm.lost_margin,
        sales_value=arm.sales_value,
        fill_rate=arm.served / arm.demanded if arm.demanded else 1.0,
        expired_units=arm.expired_units,
        expired_value=arm.expired_value,
        avg_inventory_value=round(statistics.fmean(inv)) if inv else 0,
        end_inventory_value=inv[-1] if inv else 0,
        purchase_spend=sum(arm.week_spend.values()),
        supplier_orders=arm.orders,
        order_lines=arm.order_lines,
        transfer_lines=arm.transfer_lines,
        transfer_cost=arm.transfer_cost,
        deliveries=arm.deliveries,
        staff_hours=round(hours, 1),
    )


def _result(ctx: BacktestContext, arm: _Arm, metrics: ArmMetrics) -> ArmResult:
    weeks = _week(ctx.data, ctx.data.window_days - 1) + 1
    return ArmResult(
        name=arm.name,
        metrics=metrics,
        weekly_spend=tuple(arm.week_spend.get(w, 0) for w in range(weeks)),
        daily_inventory_value=tuple(arm.daily_inventory),
        daily_lost_sales=tuple(arm.daily_lost),
        daily_expired_value=tuple(arm.daily_expired),
        demand_units=arm.demanded,
        demand_checksum=arm.checksum,
        min_stock_seen=arm.min_stock,
    )


def run_backtest(ctx: BacktestContext, params: BacktestParams | None = None) -> BacktestResult:
    """Replay the window under both policies (see the module docstring)."""
    t0 = time.perf_counter()
    prm = params or BacktestParams()
    data = ctx.data
    budget = prm.weekly_budget if prm.weekly_budget is not None else data.habit_weekly_cash
    levels = service_levels_for(prm.service_level)
    agent, habit = _start(data, "agent"), _start(data, "baseline")
    mem = _AgentMemory()
    timings: dict[str, float] = defaultdict(float)
    for d in range(data.window_days):
        for arm in (agent, habit):
            _day_t = time.perf_counter()
            _day(ctx, arm, d)
            timings["simulate"] += time.perf_counter() - _day_t
        t = time.perf_counter()
        _agent(ctx, agent, d, budget, prm, levels, mem)
        timings["agent_policy"] += time.perf_counter() - t
        t = time.perf_counter()
        _habit(ctx, habit, d, budget, prm.seed)
        timings["baseline_policy"] += time.perf_counter() - t
    ma = _metrics(agent, prm.staff, agent=True, lines=len(ctx.keys))
    mb = _metrics(habit, prm.staff, agent=False, lines=len(ctx.keys))
    freed = mb.avg_inventory_value - ma.avg_inventory_value
    holding = round(freed * prm.holding_rate_annual * data.window_days / 365)
    margin = mb.lost_margin - ma.lost_margin
    expired = mb.expired_value - ma.expired_value
    moves = ma.transfer_cost - mb.transfer_cost
    savings = Savings(
        lost_sales_avoided=mb.lost_sales_value - ma.lost_sales_value,
        lost_margin_avoided=margin,
        expired_value_avoided=expired,
        inventory_freed=freed,
        holding_cost_saved=holding,
        transfer_cost=moves,
        staff_hours_saved=round(mb.staff_hours - ma.staff_hours, 1),
        total_money=margin + expired + holding - moves,
    )
    return BacktestResult(
        window_start=data.day(0),
        window_days=data.window_days,
        lines=len(ctx.keys),
        weekly_budget=budget,
        service_levels=levels,
        agent=_result(ctx, agent, ma),
        baseline=_result(ctx, habit, mb),
        savings=savings,
        seconds=time.perf_counter() - t0,
        timings=dict(timings),
    )
