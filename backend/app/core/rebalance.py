"""Transfer candidates between branches: which moves are allowed, how many units, at what
cost. Which of them happen is the optimiser's choice, against the purchase it could make
for the same line (`core.optimizer`, "What a transfer is worth").

Two kinds:

- **excess** (balancing): a branch may give only what is on its shelf above its *own*
  target stock (order-up-to level), so a transfer never pushes the source below the level
  its service target needs, and never promises units that are still on order. A candidate
  exists only when the move would pay if nothing else could fill the receiving branch:
  with D its demand over its cover period (lead time + review) and m = price − cost,

      A(u) = m · (E[min(D, P + u)] − E[min(D, P)])    (P: its usable position)

  must exceed fixed + handling·u. A is concave, so the units where it does form one
  range [u_lo, u_hi]; the candidate carries it as `min_units` and `max_units`. This is
  necessary, not sufficient: a purchase may do the same job. Its `value_per_unit` is 0:
  nothing is saved at the source, which would have sold the stock later.
- **expiry_rescue**: units of a batch that a branch is expected *not* to sell before it
  expires (from `core.expiry`) can go to a branch that will sell them in time. They are
  already excluded from the source's usable stock, so moving them costs the source nothing;
  `value_per_unit` is the unit cost that would otherwise be written off, scaled by the
  probability the destination sells them first. Under FEFO the destination sells
  what it already holds first, *including its own units at risk of expiring*, so the
  room for the moved units is what its demand before their expiry leaves after all
  of that: E[min(D, S + r)] − E[min(D, S)], S = usable position + own at-risk units,
  D its demand over the moved batch's remaining days. (Counting all of S ahead is
  conservative: a later-dated delivery would in fact sell after the moved batch.)
  Without the at-risk units in S, a branch whose own batch is about to expire looked
  like an empty shelf and received stock it could never sell.
  Only batches within `RESCUE_HORIZON_DAYS` of expiry are rescued: a write-off predicted
  further ahead often does not happen, and then moving the units saves nothing.

Quarantined stock never appears here because the service never counts it as stock.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.demand_dist import DemandDistribution
from app.core.optimizer import TransferCandidate

# How far ahead a forecast of unsold stock is good enough to move goods on. In year-long
# replays 99%, 94% and 89% of the value predicted to expire within 30, 60 and 90 days did;
# of what was predicted 90 to 180 days ahead only about half did.
RESCUE_HORIZON_DAYS = 90


@dataclass(frozen=True)
class BranchStock:
    product_id: int
    branch_id: int
    position: int  # usable units (on hand + on order, minus units expected to expire)
    target_stock: float
    daily_mean: float
    daily_std: float
    unit_cost: int  # santim
    unit_price: int  # santim
    cover_days: float  # lead time + review period: the horizon a transfer protects
    on_order: int = 0  # the part of `position` still on its way: it cannot be given away


@dataclass(frozen=True)
class AtRiskStock:
    """One batch (or part of it) a branch is not expected to sell before it expires."""

    product_id: int
    branch_id: int
    units: int  # expected unsold before expiry at this branch
    days_left: int
    unit_cost: int


def excess_units(s: BranchStock) -> int:
    """What a branch can spare: the stock on its shelf above its own target."""
    return max(0, math.floor(s.position - s.on_order - s.target_stock))


def need_units(s: BranchStock) -> int:
    return max(0, math.ceil(s.target_stock - s.position))


def avoided_margin(dst: BranchStock, units: int) -> float:
    """A(u): expected lost margin the destination avoids over its cover period."""
    margin = max(0, dst.unit_price - dst.unit_cost)
    if margin == 0 or units <= 0 or dst.daily_mean <= 0 or dst.cover_days <= 0:
        return 0.0
    dist = DemandDistribution.of(
        dst.daily_mean * dst.cover_days, dst.daily_std * math.sqrt(dst.cover_days)
    )
    return margin * (dist.expected_sales(dst.position + units) - dist.expected_sales(dst.position))


def worthwhile_range(
    dst: BranchStock, cap: int, handling_cost_per_unit: int, fixed_cost: int
) -> tuple[int, int] | None:
    """[u_lo, u_hi]: the transfer sizes (1..cap) whose avoided lost margin exceeds
    fixed + handling·u, or None. The net value is concave in u, so a ternary search
    finds its peak and two binary searches the break-even points on each side."""

    def net(u: int) -> float:
        return avoided_margin(dst, u) - fixed_cost - handling_cost_per_unit * u

    if cap < 1:
        return None
    lo, hi = 1, cap
    while hi - lo > 2:
        a, b = lo + (hi - lo) // 3, hi - (hi - lo) // 3
        if net(a) < net(b):
            lo = a + 1
        else:
            hi = b
    peak = max(range(lo, hi + 1), key=net)
    if net(peak) <= 0:
        return None
    a, b = 1, peak  # smallest u with net > 0
    while a < b:
        mid = (a + b) // 2
        if net(mid) > 0:
            b = mid
        else:
            a = mid + 1
    u_lo = a
    a, b = peak, cap  # largest u with net > 0
    while a < b:
        mid = (a + b + 1) // 2
        if net(mid) > 0:
            a = mid
        else:
            b = mid - 1
    return u_lo, a


def transfer_candidates(
    stock: Sequence[BranchStock],
    at_risk: Sequence[AtRiskStock] = (),
    handling_cost_per_unit: int = 50,
    fixed_cost_per_transfer: int = 0,
    transit_days: int = 1,
    min_units: int = 1,
    min_protected_sales: int = 0,
) -> list[TransferCandidate]:
    """All admissible (product, from, to) transfers with their caps and values. A balancing
    move must protect `min_protected_sales` (santim); a rescue is worth its write-off."""
    by_product: dict[int, list[BranchStock]] = defaultdict(list)
    for s in stock:
        by_product[s.product_id].append(s)

    out: list[TransferCandidate] = []
    for pid, rows in by_product.items():
        for src in rows:
            excess = excess_units(src)
            if excess < min_units:
                continue
            for dst in rows:
                need = need_units(dst)
                if dst.branch_id == src.branch_id or need < min_units:
                    continue
                span = worthwhile_range(
                    dst, min(need, excess), handling_cost_per_unit, fixed_cost_per_transfer
                )
                if span is None or span[1] < min_units:
                    continue
                out.append(
                    TransferCandidate(
                        product_id=pid,
                        from_branch=src.branch_id,
                        to_branch=dst.branch_id,
                        max_units=span[1],
                        source_available=excess,
                        handling_cost_per_unit=handling_cost_per_unit,
                        kind="excess",
                        value_per_unit=0,
                        fixed_cost=fixed_cost_per_transfer,
                        min_units=max(min_units, span[0]),
                        transit_days=transit_days,
                        min_protected_sales=min_protected_sales,
                    )
                )

    own_risk: dict[tuple[int, int], int] = defaultdict(int)
    for r in at_risk:
        own_risk[(r.product_id, r.branch_id)] += max(0, r.units)
    for risk in at_risk:
        if risk.units < min_units:
            continue
        sell_days = risk.days_left - transit_days
        if sell_days <= 0 or risk.days_left > RESCUE_HORIZON_DAYS:
            continue
        for dst in by_product.get(risk.product_id, []):
            if dst.branch_id == risk.branch_id or dst.daily_mean <= 0:
                continue
            # Units the destination would sell before the moved batch expires, after
            # everything it already holds (FEFO), its own expiring units included.
            ahead = dst.position + own_risk.get((risk.product_id, dst.branch_id), 0)
            dist = DemandDistribution.of(
                dst.daily_mean * sell_days, dst.daily_std * math.sqrt(sell_days)
            )
            room = dist.expected_sales(ahead + risk.units) - dist.expected_sales(ahead)
            cap = min(risk.units, math.floor(room))
            if cap < min_units:
                continue
            p_sold = room / risk.units
            out.append(
                TransferCandidate(
                    product_id=risk.product_id,
                    from_branch=risk.branch_id,
                    to_branch=dst.branch_id,
                    max_units=cap,
                    source_available=risk.units,
                    handling_cost_per_unit=handling_cost_per_unit,
                    kind="expiry_rescue",
                    value_per_unit=round(risk.unit_cost * min(1.0, p_sold)),
                    fixed_cost=fixed_cost_per_transfer,
                    transit_days=transit_days,
                )
            )
    return out
