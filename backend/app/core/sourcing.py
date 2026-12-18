"""Sourcing decisions: which lines go out for quotes, supplier scorecards, when and how
far to counter, and which quote wins on risk-adjusted landed cost.

Prices are compared **per product unit** (santim), because suppliers sell different
pack sizes. The model reads quotes and writes emails; every number here is computed.

Risk-adjusted landed cost of buying `n` units of a product from supplier s:

    c_s = p_s  +  w·m · d̄ · E[days the stock is short because of s] / n

    E[days short] = (LT_s − LT_min)  +  P(late_s) · E[delay_s | late]

p_s is the quoted price per unit; w·m the weighted unit margin of a lost sale
(essential medicines weigh more); d̄ the forecast daily demand at the branches the
order serves; LT_s the lead time the supplier quoted (or its measured mean), LT_min
the fastest lead time among the competing quotes; P(late) and the delay come from
the supplier's delivery history (`core.supplier_stats`). We only buy a line because
it is running low, so every day the order arrives later than the fastest option is
counted as a day of lost sales. The expected cost of being late is spread over the
units bought, so a large order dilutes it and a small urgent one feels it.

A quote whose batch would not sell before `expiry − sell margin` at the forecast
rate is rejected (short-dated). Quotes are taken cheapest first until the need is
covered, so a supplier that offers only part of the quantity gets that part.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from app.core.supplier_stats import DeliveryRecord, supplier_stats

# ------------------------------------------------------------------- which lines


@dataclass(frozen=True)
class ProductBuy:
    """The plan's purchase of one product, all branches together."""

    product_id: int
    value: int  # santim, at the plan's prices
    price_age_days: int | None  # age of the newest price we hold; None: no price


def needs_rfq(buy: ProductBuy, *, value_limit: int, stale_days: int) -> str | None:
    """Why a product should go out for quotes, or None: its planned buy is worth at
    least `value_limit`, or the newest price we hold is older than `stale_days`."""
    if buy.price_age_days is None:
        return "no_price"
    if buy.value >= value_limit:
        return "above_value_limit"
    if buy.price_age_days > stale_days:
        return "stale_price"
    return None


def best_recent_unit_price(unit_prices: Sequence[float]) -> float | None:
    """The reference a quote is judged against: the lowest recent price per unit,
    from current price lists and quotes of the last few months."""
    vals = [p for p in unit_prices if p > 0]
    return min(vals) if vals else None


def pct_above(price: float, reference: float) -> float:
    return 100.0 * (price - reference) / reference if reference > 0 else 0.0


# ------------------------------------------------------------------ counter-offers


@dataclass(frozen=True)
class CounterDecision:
    target_price_per_pack: int  # santim, rounded to whole birr
    target_unit_price: float
    pct_above_reference: float
    round: int


def counter_offer(
    *,
    quoted_price_per_pack: int,
    pack_size: int,
    reference_unit_price: float,
    rounds_done: int,
    threshold_pct: float,
    max_rounds: int,
) -> CounterDecision | None:
    """Counter when the quote is more than `threshold_pct` above the best recent
    price per unit, for at most `max_rounds` rounds.

    Round 1 asks for the best recent price itself; round 2 meets the supplier
    half-way between that and their latest price. The target is never above the
    quote, and is rounded down to whole birr per pack, which reads like a person
    wrote it."""
    if pack_size <= 0 or reference_unit_price <= 0:
        return None
    unit = quoted_price_per_pack / pack_size
    above = pct_above(unit, reference_unit_price)
    if above <= threshold_pct or rounds_done >= max_rounds:
        return None
    rnd = rounds_done + 1
    target_unit = reference_unit_price if rnd == 1 else (reference_unit_price + unit) / 2
    per_pack = math.floor(target_unit * pack_size / 100) * 100
    per_pack = max(100, min(per_pack, quoted_price_per_pack - 100))
    return CounterDecision(per_pack, per_pack / pack_size, above, rnd)


# --------------------------------------------------------------------- scorecards


@dataclass(frozen=True)
class QuoteObservation:
    unit_price: float  # santim per unit
    median_unit_price: float  # median of all quotes for the same product and sourcing
    response_hours: float | None  # from the request to this quote
    short_dated: bool = False


@dataclass(frozen=True)
class Scorecard:
    deliveries: int
    on_time_rate: float
    fill_rate: float
    lead_time_mean: float
    lead_time_std: float
    short_dated_rate: float
    quotes: int
    price_index: float | None  # 1.00 = the median quote; 1.08 = 8% above it
    response_hours_median: float | None
    score: float  # 0–100, higher is better


def scorecard(
    deliveries: Sequence[DeliveryRecord],
    quotes: Sequence[QuoteObservation],
    promised_lead_time: float,
    list_price_index: float | None = None,
) -> Scorecard:
    """A supplier's record. Reliability comes from delivery history (shrunk toward
    the promise when there is little of it, see `supplier_stats`); price from its
    quotes against the median quote for the same lines, or, before any quotes, from
    its price list against the other suppliers' (`list_price_index`).

    The 0–100 score weighs on-time 30%, fill rate 30%, price 25% (each 1% above the
    median costs 2.5 points of that part) and short-dated deliveries 15%."""
    st = supplier_stats(deliveries, promised_lead_time)
    idx: float | None = None
    valid = [q for q in quotes if q.median_unit_price > 0]
    if valid:
        idx = statistics.fmean(q.unit_price / q.median_unit_price for q in valid)
    elif list_price_index is not None:
        idx = list_price_index
    hours = [q.response_hours for q in quotes if q.response_hours is not None]
    price_part = 1.0 if idx is None else max(0.0, min(1.0, 1.0 - (idx - 1.0) * 2.5))
    short_part = 1.0 - min(1.0, st.short_dated_rate * 5)
    score = 100 * (0.3 * st.on_time_rate + 0.3 * st.fill_rate + 0.25 * price_part
                   + 0.15 * short_part)  # fmt: skip
    return Scorecard(
        deliveries=st.deliveries,
        on_time_rate=st.on_time_rate,
        fill_rate=st.fill_rate,
        lead_time_mean=st.lead_time_mean,
        lead_time_std=st.lead_time_std,
        short_dated_rate=st.short_dated_rate,
        quotes=len(quotes),
        price_index=idx,
        response_hours_median=statistics.median(hours) if hours else None,
        score=round(score, 1),
    )


# ------------------------------------------------------------------------ award


@dataclass(frozen=True)
class SupplierRisk:
    supplier_id: int
    p_late: float
    mean_delay_when_late: float  # days
    lead_time_mean: float  # measured, used when the quote gives none


@dataclass(frozen=True)
class QuoteOption:
    quote_id: int
    supplier_id: int
    price_per_pack: int  # santim
    pack_size: int
    qty_available_packs: int | None  # None: no limit stated
    lead_time_days: float | None
    batch_expiry: date | None


@dataclass(frozen=True)
class Need:
    product_id: int
    units: int  # all branches together
    daily_mean: float  # forecast units/day over those branches
    unit_margin_weighted: float  # santim per unit: w · (price − cost)


@dataclass(frozen=True)
class AwardLine:
    quote_id: int
    supplier_id: int
    packs: int
    pack_size: int
    price_per_pack: int
    unit_price: float
    landed_unit_cost: float
    risk_cost: int  # santim over the whole line


@dataclass(frozen=True)
class Rejected:
    quote_id: int
    supplier_id: int
    reason: str  # short_dated | higher_landed_cost:+x% | nothing_left | no_stock
    landed_unit_cost: float | None


@dataclass(frozen=True)
class Award:
    product_id: int
    lines: tuple[AwardLine, ...]
    rejected: tuple[Rejected, ...]
    units_awarded: int
    units_short: int  # need not covered by any acceptable quote


def award(
    need: Need,
    options: Sequence[QuoteOption],
    risks: dict[int, SupplierRisk],
    *,
    as_of: date,
    min_sell_margin_days: int,
) -> Award:
    """Pick suppliers for one product by risk-adjusted landed cost (see the module
    docstring), cheapest first, until the need is covered."""
    if need.units <= 0 or not options:
        return Award(need.product_id, (), (), 0, max(0, need.units))
    rejected: list[Rejected] = []
    usable: list[QuoteOption] = []
    for o in options:
        if o.pack_size <= 0 or o.price_per_pack <= 0:
            continue
        if o.qty_available_packs is not None and o.qty_available_packs <= 0:
            rejected.append(Rejected(o.quote_id, o.supplier_id, "no_stock", None))
            continue
        if o.batch_expiry is not None:
            sell_days = (o.batch_expiry - as_of).days - min_sell_margin_days
            units = need.units
            if sell_days <= 0 or need.daily_mean * sell_days < units:
                rejected.append(Rejected(o.quote_id, o.supplier_id, "short_dated", None))
                continue
        usable.append(o)
    if not usable:
        return Award(need.product_id, (), tuple(rejected), 0, need.units)

    def lead(o: QuoteOption) -> float:
        r = risks.get(o.supplier_id)
        if o.lead_time_days is not None:
            return float(o.lead_time_days)
        return r.lead_time_mean if r else 7.0

    lt_min = min(lead(o) for o in usable)

    def landed(o: QuoteOption) -> tuple[float, int]:
        r = risks.get(o.supplier_id)
        p_late = r.p_late if r else 0.25
        delay = r.mean_delay_when_late if r else 2.0
        days_short = (lead(o) - lt_min) + p_late * delay
        risk_total = need.unit_margin_weighted * need.daily_mean * days_short
        return o.price_per_pack / o.pack_size + risk_total / need.units, round(risk_total)

    ranked = sorted(usable, key=lambda o: (landed(o)[0], o.supplier_id, o.quote_id))
    best = landed(ranked[0])[0]
    left = need.units
    lines: list[AwardLine] = []
    for o in ranked:
        cost, risk = landed(o)
        if left <= 0:
            pct = 100 * (cost - best) / best if best > 0 else 0.0
            reason = f"higher_landed_cost:+{pct:.0f}%" if pct > 0.5 else "nothing_left"
            rejected.append(Rejected(o.quote_id, o.supplier_id, reason, cost))
            continue
        packs = math.ceil(left / o.pack_size)
        if o.qty_available_packs is not None:
            packs = min(packs, o.qty_available_packs)
        units = packs * o.pack_size
        lines.append(
            AwardLine(
                o.quote_id,
                o.supplier_id,
                packs,
                o.pack_size,
                o.price_per_pack,
                o.price_per_pack / o.pack_size,
                cost,
                risk,
            )
        )
        left -= units
    awarded = sum(ln.packs * ln.pack_size for ln in lines)
    return Award(need.product_id, tuple(lines), tuple(rejected), awarded, max(0, left))


def split_by_branch(units: int, branch_units: dict[int, int], pack_size: int) -> dict[int, int]:
    """Split awarded units into whole packs per branch, in proportion to each
    branch's need (largest remainder), so every branch order is in whole packs."""
    packs = units // pack_size if pack_size > 0 else 0
    total = sum(v for v in branch_units.values() if v > 0)
    if packs <= 0 or total <= 0:
        return {}
    shares = {b: packs * v / total for b, v in branch_units.items() if v > 0}
    out = {b: math.floor(x) for b, x in shares.items()}
    rest = packs - sum(out.values())
    for b in sorted(shares, key=lambda b: (-(shares[b] - out[b]), b))[:rest]:
        out[b] += 1
    return {b: p * pack_size for b, p in out.items() if p > 0}
