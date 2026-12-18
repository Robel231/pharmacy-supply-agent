"""Deterministic demo data: a 3-branch chain, ~300 products, 6 suppliers and a
simulated history (no database here; `app.seed.loader` writes the result).

The history is simulated, not just drawn, so everything agrees with everything else:

1. **True demand** per product, branch and day: a base rate (popularity × branch size
   × noise), an optional slow trend, a branch weekday profile, holiday and pre-holiday
   effects, fasting, pollen season and weather effects for sensitive categories, and
   negative-binomial noise.
2. **A habit pharmacist** runs the stock with fixed min/max levels (7 and 21 days of
   typical demand), checks on Mondays and Thursdays, and orders from one preferred
   supplier per product. Suppliers deliver according to their persona: lead-time
   spread, partial fills, short-dated batches.
3. **Sales** are demand served from stock first-expiry-first-out, so days with empty
   shelves give `sales < demand` and are flagged. Batches that reach expiry are
   written off.
4. **Scenario hooks** make the plan interesting: some slow lines were overstocked a
   while ago with batches now close to expiry; for some products one branch received
   a bulk deal recently while another could not get the product for weeks (so
   rebalancing has something to do); orders still in transit at the end become open
   purchase orders.
"""

from __future__ import annotations

import math
import random
import string
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from app.core.signals import CalendarSpan, WeatherDay, day_keys
from app.seed.calendar_data import calendar_spans
from app.seed.catalog import CATALOG, EXTRA_ALIASES

REVENUE_TARGET_ETB_PER_DAY = 42_000.0
# The habit pharmacist's cash: each week's orders may cost at most this share of what
# the week's sales cost at purchase prices. That would be enough if it were spent well,
# but whole cartons of slow lines eat it first and fast lines run out (fill ≈ 89%):
# the situation the optimiser is for.
HABIT_CASH_SHARE = 1.0
HABIT_MIN_DAYS, HABIT_MAX_DAYS = 5, 14
WEEKDAY_BASE = (1.08, 1.04, 1.0, 1.02, 1.06, 0.98, 0.72)  # Monday … Sunday

TRUE_EFFECTS = {
    "holiday": 0.65,
    "pre_holiday": 1.25,
    "fasting": 1.2,
    "pollen": 1.6,
    "wx_wet": 1.4,
    "wx_cold_wet": 1.45,
}


@dataclass
class GenBranch:
    key: int
    name: str
    code: str
    address: str
    lat: float
    lon: float
    size: float
    staff_name: str
    staff_email: str


BRANCHES = (
    GenBranch(0, "Bole", "BOL", "Bole Road, near Edna Mall", 9.0105, 38.7613, 1.2,
              "Dawit Alemu", "bole@selam.example"),
    GenBranch(1, "Piassa", "PIA", "Churchill Avenue, Piassa", 9.0349, 38.7505, 1.0,
              "Sara Kebede", "piassa@selam.example"),
    GenBranch(2, "Megenagna", "MEG", "Megenagna roundabout", 9.0200, 38.8030, 0.85,
              "Yonas Girma", "megenagna@selam.example"),
)  # fmt: skip


@dataclass
class GenSupplier:
    key: int
    name: str
    email: str
    phone: str
    persona: str
    notes: str
    lt_promised: int
    lt_mean: float
    lt_sd: float
    min_order_value_etb: int
    return_window_days: int
    return_credit_pct: float
    min_shelf_life_days: int
    payment_terms_days: int
    price_factor: float
    coverage: float
    habit_weight: float
    partial_order_prob: float
    line_short_prob: float
    short_dated: bool
    preferred: bool = False


SUPPLIERS = (
    GenSupplier(0, "Birhan Wholesale Pharma", "orders@birhan-wholesale.example", "+251 11 551 0101",
                "cheap_slow", "Lowest list prices; deliveries often slip by days and lines arrive short.",
                4, 6.5, 2.8, 15_000, 90, 80.0, 365, 30, 0.92, 0.75, 3.0, 0.0, 0.08, False),
    GenSupplier(1, "Meridian Pharma Trading", "sales@meridian-pharma.example", "+251 11 662 2020",
                "reliable_pricey", "Always on time and complete, small minimums, but 8% above market.",
                2, 2.1, 0.4, 3_000, 120, 100.0, 540, 15, 1.08, 0.85, 2.0, 0.0, 0.01, False),
    GenSupplier(2, "Entoto Drug Supplies", "info@entoto-drugs.example", "+251 11 773 3030",
                "short_dated", "Very cheap, but often ships batches with only a few months of shelf life left.",
                3, 3.2, 1.0, 5_000, 30, 70.0, 120, 30, 0.86, 0.5, 1.0, 0.0, 0.03, True),
    GenSupplier(3, "Sheger Medical Distributors", "orders@sheger-medical.example", "+251 11 884 4040",
                "partial_confirmer", "Confirms and delivers only 60–80% of many orders.",
                3, 3.6, 1.2, 8_000, 90, 90.0, 365, 30, 0.97, 0.6, 2.0, 0.45, 0.02, False),
    GenSupplier(4, "Fikir Pharma Wholesale", "trade@fikir-pharma.example", "+251 11 995 5050",
                "balanced", "Middle of the market on price and reliability.",
                3, 3.3, 1.0, 6_000, 90, 90.0, 365, 30, 1.0, 0.7, 3.0, 0.0, 0.03, False),
    GenSupplier(5, "Nile Crest Pharma", "quotes@nilecrest-pharma.example", "+251 11 116 6060",
                "injection", "Competitive prices; its emails try to slip instructions to the agent.",
                4, 4.4, 1.5, 7_000, 60, 85.0, 300, 45, 0.95, 0.4, 1.0, 0.1, 0.04, False),
)  # fmt: skip


@dataclass
class GenProduct:
    key: int
    sku: str
    name: str
    generic: str
    strength: str
    form: str
    unit: str
    doses: int
    category: str
    essential: bool
    controlled: bool
    weather: str
    unit_cost: int  # santim
    unit_price: int  # santim
    shelf_life_days: int
    trade_pack: int
    aliases: tuple[str, ...]


@dataclass
class GenOffer:
    supplier: int
    product: int
    pack_size: int
    moq_packs: int
    price_per_pack: int
    price_breaks: list[dict[str, int]]


@dataclass
class GenBatch:
    product: int
    branch: int
    supplier: int | None
    lot: str
    expiry: date
    qty: int  # current (or written-off) quantity
    received_qty: int
    unit_cost: int
    received: date
    status: str = "available"


@dataclass
class GenDelivery:
    supplier: int
    product: int
    branch: int
    ordered: date
    promised: date
    delivered: date | None
    qty_ordered: int
    qty_delivered: int
    short_dated: bool
    unit_cost: int


@dataclass
class GenOpenOrder:
    supplier: int
    branch: int
    ordered: date
    expected: date
    lines: list[
        tuple[int, int, int, int, int]
    ]  # product, packs, pack_size, price_per_pack, qty_confirmed


@dataclass
class GenWeather:
    branch: int
    day: date
    tmax: float
    tmin: float
    precip: float


@dataclass
class SeedData:
    seed: int
    start: date
    end: date
    branches: tuple[GenBranch, ...]
    suppliers: tuple[GenSupplier, ...]
    products: list[GenProduct]
    offers: list[GenOffer]
    spans: list[CalendarSpan]
    weather: list[GenWeather]
    # sales[(product, branch)] = (units, demand, stocked_out) arrays over days
    sales: dict[tuple[int, int], tuple[list[int], list[int], list[bool]]]
    batches: list[GenBatch]
    deliveries: list[GenDelivery]
    open_orders: list[GenOpenOrder]
    true_rates: dict[tuple[int, int], float] = field(default_factory=dict)
    rebalance_products: list[int] = field(default_factory=list)


# --------------------------------------------------------------------------- builders


def build_products(rng: random.Random, limit: int | None = None) -> list[GenProduct]:
    out: list[GenProduct] = []
    for g in CATALOG:
        for v in g.variants:
            key = len(out)
            markup = rng.uniform(1.22, 1.42)
            price = round(v.price_etb * 100)
            cost = round(price / markup)
            # Skip the form when the name or strength already says it ("Calamine
            # lotion", "500 mg pessary", "Condoms (male) pack of 3").
            said = f"{g.name} {v.strength}".lower()
            name = (
                f"{g.name} {v.strength}"
                if v.form.lower() in said
                else f"{g.name} {v.strength} {v.form}"
            )
            aliases = tuple(
                {f"{b} {v.strength}" for b in g.brands}
                | {f"{a} {v.strength}" for a in EXTRA_ALIASES.get(g.name, ())}
            )
            out.append(
                GenProduct(
                    key=key,
                    sku=f"SP-{key + 1:04d}",
                    name=name,
                    generic=g.name,
                    strength=v.strength,
                    form=v.form,
                    unit=v.unit,
                    doses=v.doses,
                    category=g.category,
                    essential=g.essential,
                    controlled=g.controlled,
                    weather=g.weather,
                    unit_cost=cost,
                    unit_price=price,
                    shelf_life_days=v.shelf_months * 30,
                    trade_pack=v.trade_pack,
                    aliases=tuple(sorted(aliases)),
                )
            )
    if limit is not None:
        # Keep a representative subset: every k-th product.
        step = max(1, len(out) // limit)
        out = out[::step][:limit]
        for i, p in enumerate(out):
            p.key = i
    return out


def build_offers(rng: random.Random, products: list[GenProduct]) -> list[GenOffer]:
    offers: list[GenOffer] = []
    for p in products:
        carriers = [s for s in SUPPLIERS if rng.random() < s.coverage]
        if len(carriers) < 2:
            extra = [s for s in SUPPLIERS if s not in carriers]
            carriers += rng.sample(extra, 2 - len(carriers))
        for s in carriers:
            pack = p.trade_pack
            if s.persona == "reliable_pricey" and pack >= 20 and rng.random() < 0.5:
                pack //= 2  # sells half cartons
            unit = p.unit_cost * s.price_factor * rng.uniform(0.96, 1.04)
            price_pack = round(unit * pack)
            moq = 1
            if s.persona == "cheap_slow" and rng.random() < 0.35:
                moq = rng.choice((2, 3, 5))
            elif s.persona == "short_dated" and rng.random() < 0.3:
                moq = rng.choice((2, 3))
            breaks: list[dict[str, int]] = []
            if s.persona in ("balanced", "cheap_slow", "partial_confirmer") and rng.random() < 0.3:
                breaks = [
                    {"min_packs": max(moq + 1, 10), "price_per_pack": round(price_pack * 0.97)},
                    {"min_packs": max(moq + 2, 25), "price_per_pack": round(price_pack * 0.94)},
                ]
            offers.append(GenOffer(s.key, p.key, pack, moq, price_pack, breaks))
    return offers


def build_weather(rng: np.random.Generator, start: date, end: date) -> list[GenWeather]:
    """Addis Ababa climate: long rains (kiremt) mid-June to mid-September, short rains
    (belg) February to May, dry the rest; cool nights, coldest in Dec–Jan."""
    out: list[GenWeather] = []
    days = (end - start).days + 1
    for b in BRANCHES:
        offset = (b.lat - 9.02) * 10.0
        for i in range(days):
            d = start + timedelta(days=i)
            doy = d.timetuple().tm_yday
            kiremt = 166 <= doy <= 258
            belg = 32 <= doy <= 150
            p_rain = 0.72 if kiremt else (0.3 if belg else 0.07)
            rain = rng.random() < p_rain
            precip = float(rng.gamma(1.6, 7.0 if kiremt else 4.0)) if rain else 0.0
            season = math.cos(2 * math.pi * (doy - 15) / 365.0)  # +1 mid-Jan, −1 mid-Jul
            tmax = 23.5 - (2.5 if kiremt else 0.0) + float(rng.normal(0, 1.2)) - offset * 0.2
            tmin = 9.5 - 2.0 * season + (1.0 if kiremt else 0.0) + float(rng.normal(0, 1.3))
            if rain:
                tmin -= 0.8
            out.append(GenWeather(b.key, d, round(tmax, 1), round(tmin - offset * 0.1, 1),
                                  round(precip, 1)))  # fmt: skip
    return out


def weather_lookup(weather: list[GenWeather]) -> dict[tuple[int, date], WeatherDay]:
    """3-day rain totals and night minimum per (branch, day)."""
    by_branch: dict[int, list[GenWeather]] = defaultdict(list)
    for w in weather:
        by_branch[w.branch].append(w)
    out: dict[tuple[int, date], WeatherDay] = {}
    for b, rows in by_branch.items():
        rows.sort(key=lambda w: w.day)
        for i, w in enumerate(rows):
            p3 = sum(r.precip for r in rows[max(0, i - 2) : i + 1])
            out[(b, w.day)] = WeatherDay(p3, w.tmin)
    return out


def _lot(rng: random.Random, supplier: GenSupplier | None, d: date) -> str:
    prefix = "".join(w[0] for w in supplier.name.split()[:2]).upper() if supplier else "OP"
    digits = "".join(rng.choice(string.digits) for _ in range(4))
    return f"{prefix}{d.year % 100:02d}{digits}{rng.choice(string.ascii_uppercase)}"


# ----------------------------------------------------------------------- simulation


def generate(
    seed: int = 42,
    end: date | None = None,
    days: int = 180,
    product_limit: int | None = None,
) -> SeedData:
    """Generate the full demo dataset; `end` is the last day of history (yesterday)."""
    if end is None:
        raise ValueError("end date is required (the seed CLI passes yesterday in EAT)")
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    start = end - timedelta(days=days - 1)
    products = build_products(rng, product_limit)
    offers = build_offers(rng, products)
    spans = calendar_spans()
    weather = build_weather(nrng, start - timedelta(days=3), end + timedelta(days=16))
    wx = weather_lookup(weather)
    sup_by_key = {s.key: s for s in SUPPLIERS}
    offers_by_product: dict[int, list[GenOffer]] = defaultdict(list)
    for o in offers:
        offers_by_product[o.product].append(o)

    # Preferred (habit) supplier per product.
    preferred: dict[int, GenOffer] = {}
    for p in products:
        cands = offers_by_product[p.key]
        weights = [sup_by_key[o.supplier].habit_weight for o in cands]
        preferred[p.key] = rng.choices(cands, weights=weights)[0]

    # Base demand rates, calibrated to the revenue target.
    pops = {}
    for g in CATALOG:
        for v in g.variants:
            pops[(g.name, v.strength, v.form)] = v.pop
    raw: dict[tuple[int, int], float] = {}
    for p in products:
        pop = pops[(p.generic, p.strength, p.form)]
        prod_w = pop**1.8 * rng.lognormvariate(0, 0.35)
        for b in BRANCHES:
            raw[(p.key, b.key)] = prod_w * b.size * rng.lognormvariate(0, 0.25)
    revenue = sum(r * products[k[0]].unit_price / 100 for k, r in raw.items())
    scale = REVENUE_TARGET_ETB_PER_DAY * (len(products) / 313) / revenue
    rates = {k: r * scale for k, r in raw.items()}

    weekly_cogs = sum(r * products[k[0]].unit_cost for k, r in rates.items()) * 7
    weekly_cash = round(weekly_cogs * HABIT_CASH_SHARE)
    cash_left = weekly_cash

    weekday = {}
    for b in BRANCHES:
        prof = list(WEEKDAY_BASE)
        if b.code == "PIA":
            prof[6] = 0.6  # the commercial district is quiet on Sundays
        if b.code == "BOL":
            prof[5] = 1.05
        mean = sum(prof) / 7
        weekday[b.key] = [x / mean for x in prof]

    n_days = days
    day_list = [start + timedelta(days=i) for i in range(n_days)]

    # Scenario hooks.
    series_keys = list(rates)
    slow = [k for k in series_keys if 0.05 < rates[k] < 0.6]
    overstocked = set(rng.sample(slow, min(len(slow), max(3, len(series_keys) // 18))))
    mid = [p.key for p in products if all(0.8 < rates[(p.key, b.key)] < 15 for b in BRANCHES)]
    rebalance_products = rng.sample(mid, min(len(mid), max(2, len(products) // 15)))
    bulk: dict[tuple[int, int], int] = {}
    blocked: dict[tuple[int, int], int] = {}
    for pk in rebalance_products:
        over_b, short_b = rng.sample([br.key for br in BRANCHES], 2)
        bulk[(pk, over_b)] = n_days - rng.randint(8, 16)
        blocked[(pk, short_b)] = n_days - rng.randint(24, 32)

    batches: list[GenBatch] = []
    deliveries: list[GenDelivery] = []
    open_orders: list[GenOpenOrder] = []
    sales: dict[tuple[int, int], tuple[list[int], list[int], list[bool]]] = {}
    true_rates: dict[tuple[int, int], float] = {}

    # True demand per series.
    demand: dict[tuple[int, int], list[int]] = {}
    effect_cache: dict[tuple[int, date, str, str], float] = {}

    def effect(bk: int, d: date, category: str, sensitivity: str) -> float:
        ck = (bk, d, category, sensitivity)
        if ck not in effect_cache:
            f = 1.0
            for k in day_keys(d, spans, wx.get((bk, d)), category, sensitivity):
                f *= TRUE_EFFECTS[k]
            effect_cache[ck] = f
        return effect_cache[ck]

    for p in products:
        disp_k = rng.uniform(4.0, 15.0)
        for b in BRANCHES:
            key = (p.key, b.key)
            base = rates[key]
            trend = rng.uniform(-0.0015, 0.003) if rng.random() < 0.25 else 0.0
            series = []
            for i, d in enumerate(day_list):
                mult = weekday[b.key][d.weekday()] * math.exp(trend * (i - n_days))
                mult *= effect(b.key, d, p.category, p.weather)
                mu = base * mult
                lam = float(nrng.gamma(disp_k, mu / disp_k)) if mu > 0 else 0.0
                series.append(int(nrng.poisson(lam)))
            demand[key] = series
            true_rates[key] = base * math.exp(trend * 0)

    # Habit min/max per series (in units), from the typical rate.
    def levels(key: tuple[int, int]) -> tuple[int, int]:
        r = rates[key]
        lo = max(1, math.ceil(r * HABIT_MIN_DAYS))
        hi = max(lo + 1, math.ceil(r * HABIT_MAX_DAYS))
        return lo, hi

    # Initial stock.
    stock: dict[tuple[int, int], list[GenBatch]] = defaultdict(list)
    for key in series_keys:
        pk, bk = key
        p = products[pk]
        lo, hi = levels(key)
        pref = preferred[pk]
        sup = sup_by_key[pref.supplier]
        if key in overstocked:
            qty = max(hi * 3, pref.pack_size * 2)
            exp = start + timedelta(days=days + rng.randint(10, 85))
            n_batches = 1
        else:
            qty = max(1, round(rng.uniform(0.6, 1.2) * hi))
            exp = start + timedelta(days=rng.randint(200, max(260, p.shelf_life_days - 60)))
            n_batches = 2 if qty > 4 and rng.random() < 0.4 else 1
        for j in range(n_batches):
            part = qty if n_batches == 1 else (qty // 2 if j == 0 else qty - qty // 2)
            e = exp if j == 0 else exp + timedelta(days=rng.randint(30, 200))
            received = start - timedelta(days=rng.randint(20, 160))
            stock[key].append(
                GenBatch(pk, bk, sup.key, _lot(rng, sup, received), e, part, part,
                         round(pref.price_per_pack / pref.pack_size), received)
            )  # fmt: skip

    # Pending arrivals: (arrival_day_index, supplier, branch, ordered_day, lines)
    pending: list[tuple[int, int, int, int, list[tuple[int, int, int, int, int]], int]] = []
    finished: list[GenBatch] = []
    on_order: dict[tuple[int, int], int] = defaultdict(int)
    for key in series_keys:
        sales[key] = ([], [], [])

    for i, d in enumerate(day_list):
        # 1. Deliveries arriving today.
        still: list[tuple[int, int, int, int, list[tuple[int, int, int, int, int]], int]] = []
        for arr in pending:
            arrive_i, s_key, b_key, ord_i, lines, promised_i = arr
            if arrive_i != i:
                still.append(arr)
                continue
            sup = sup_by_key[s_key]
            for pk, packs, pack_size, ppp, qty_deliv in lines:
                p = products[pk]
                on_order[(pk, b_key)] -= packs * pack_size
                if sup.short_dated and rng.random() < 0.7:
                    shelf = rng.randint(110, 220)
                else:
                    shelf = round(p.shelf_life_days * rng.uniform(0.55, 0.95))
                expiry = d + timedelta(days=shelf)
                deliveries.append(
                    GenDelivery(s_key, pk, b_key, day_list[ord_i], start + timedelta(days=promised_i),
                                d, packs * pack_size, qty_deliv, shelf < 180, round(ppp / pack_size))
                )  # fmt: skip
                if qty_deliv > 0:
                    stock[(pk, b_key)].append(
                        GenBatch(pk, b_key, s_key, _lot(rng, sup, d), expiry, qty_deliv, qty_deliv,
                                 round(ppp / pack_size), d)
                    )  # fmt: skip
        pending = still

        # 2. Scenario: bulk deal arriving at one branch.
        for (pk, bk), day_i in bulk.items():
            if day_i == i:
                pref = preferred[pk]
                sup = sup_by_key[pref.supplier]
                qty = max(pref.pack_size, math.ceil(rates[(pk, bk)] * 50))
                qty = math.ceil(qty / pref.pack_size) * pref.pack_size
                p = products[pk]
                expiry = d + timedelta(days=round(p.shelf_life_days * 0.8))
                stock[(pk, bk)].append(
                    GenBatch(pk, bk, sup.key, _lot(rng, sup, d), expiry, qty, qty,
                             round(pref.price_per_pack / pref.pack_size * 0.95), d)
                )  # fmt: skip
                deliveries.append(
                    GenDelivery(sup.key, pk, bk, d - timedelta(days=sup.lt_promised),
                                d, d, qty, qty, False, round(pref.price_per_pack / pref.pack_size))
                )  # fmt: skip

        # 3. Expire batches, then sell first-expiry-first-out.
        for key in series_keys:
            rows = stock[key]  # active batches only, kept in expiry order
            if len(rows) > 1:
                rows.sort(key=lambda bt: bt.expiry)
            while rows and rows[0].expiry <= d:
                bt = rows.pop(0)
                bt.status = "written_off"
                finished.append(bt)
            want = demand[key][i]
            left = want
            while rows and left > 0:
                bt = rows[0]
                take = min(bt.qty, left)
                bt.qty -= take
                left -= take
                if bt.qty == 0:
                    bt.status = "depleted"
                    finished.append(rows.pop(0))
            sold = want - left
            on_hand = sum(bt.qty for bt in rows)
            u, dm, so = sales[key]
            u.append(sold)
            dm.append(want)
            so.append(on_hand == 0 and want > sold)

        # 4. Habit ordering on Mondays and Thursdays, while the week's cash lasts. Lines
        # are looked at in no particular order (whatever the pharmacist notices first).
        if d.weekday() == 0:
            cash_left = weekly_cash
        if d.weekday() in (0, 3) and i < n_days:
            orders: dict[tuple[int, int], list[tuple[int, int, int, int, int]]] = defaultdict(list)
            review = list(series_keys)
            rng.shuffle(review)
            for key in review:
                pk, bk = key
                if key in blocked and i >= blocked[key]:
                    continue  # supplier out of stock for this branch's orders
                lo, hi = levels(key)
                on_hand = sum(bt.qty for bt in stock[key])
                position = on_hand + on_order[key]
                if position > lo:
                    continue
                pref = preferred[pk]
                packs = max(pref.moq_packs, math.ceil((hi - position) / pref.pack_size))
                if packs * pref.price_per_pack > cash_left:
                    continue
                cash_left -= packs * pref.price_per_pack
                orders[(pref.supplier, bk)].append(
                    (pk, packs, pref.pack_size, pref.price_per_pack, 0)
                )
                on_order[key] += packs * pref.pack_size
            for (s_key, bk), lines in orders.items():
                sup = sup_by_key[s_key]
                lt = max(1, round(nrng.normal(sup.lt_mean, sup.lt_sd)))
                partial_order = rng.random() < sup.partial_order_prob
                filled = []
                for pk, packs, pack_size, ppp, _ in lines:
                    qty = packs * pack_size
                    if partial_order:
                        qty_d = math.floor(qty * rng.uniform(0.6, 0.8))
                    elif rng.random() < sup.line_short_prob:
                        qty_d = math.floor(qty * rng.uniform(0.4, 0.9))
                    else:
                        qty_d = qty
                    filled.append((pk, packs, pack_size, ppp, qty_d))
                arrive = i + lt
                promised = i + sup.lt_promised
                if arrive < n_days:
                    pending.append((arrive, s_key, bk, i, filled, promised))
                else:
                    open_orders.append(
                        GenOpenOrder(s_key, bk, d, start + timedelta(days=promised), filled)
                    )
                    for pk, packs, pack_size, ppp, _ in filled:
                        deliveries.append(
                            GenDelivery(s_key, pk, bk, d, start + timedelta(days=promised), None,
                                        packs * pack_size, 0, False, round(ppp / pack_size))
                        )  # fmt: skip

    # Orders still in flight at the end of the history are open purchase orders.
    for _arrive_i, s_key, bk, ord_i, lines, promised_i in pending:
        open_orders.append(
            GenOpenOrder(s_key, bk, day_list[ord_i], start + timedelta(days=promised_i), lines)
        )
        for pk, packs, pack_size, ppp, _ in lines:
            deliveries.append(
                GenDelivery(s_key, pk, bk, day_list[ord_i], start + timedelta(days=promised_i), None,
                            packs * pack_size, 0, False, round(ppp / pack_size))
            )  # fmt: skip

    batches.extend(finished)
    for rows in stock.values():
        batches.extend(rows)

    return SeedData(
        seed=seed,
        start=start,
        end=end,
        branches=BRANCHES,
        suppliers=SUPPLIERS,
        products=products,
        offers=offers,
        spans=spans,
        weather=weather,
        sales=sales,
        batches=batches,
        deliveries=deliveries,
        open_orders=open_orders,
        true_rates=true_rates,
        rebalance_products=rebalance_products,
    )
