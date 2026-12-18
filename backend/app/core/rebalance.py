"""Transfer candidates between branches, fed to the optimiser as cheap "suppliers".

Two kinds:

- **excess**: a branch may give only what it holds above its *own* target stock
  (order-up-to level), so a transfer never pushes the source below the level its
  service target needs. The candidate's `value_per_unit` is the holding cost the
  source avoids: those units would otherwise sit there for `excess / daily demand`
  days (capped at a year), costing `unit_cost · annual rate · days / 365`.
- **expiry_rescue**: units a branch is expected *not* to sell before expiry (from
  `core.expiry`) can go to a branch that will sell them in time. They are already
  excluded from the source's usable stock, so moving them costs the source nothing;
  `value_per_unit` is the unit cost that would otherwise be written off, scaled by the
  probability the destination sells them first.

The optimiser decides how much of each candidate to use: a candidate is a permission
and a price, not a decision. Quarantined stock never appears here because the
service never counts it as stock.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.demand_dist import DemandDistribution
from app.core.optimizer import TransferCandidate


@dataclass(frozen=True)
class BranchStock:
    product_id: int
    branch_id: int
    position: int  # usable units (on hand + on order, minus units expected to expire)
    target_stock: float
    daily_mean: float
    daily_std: float
    unit_cost: int  # santim


@dataclass(frozen=True)
class AtRiskStock:
    product_id: int
    branch_id: int
    units: int  # expected unsold before expiry at this branch
    days_left: int
    unit_cost: int


def excess_units(s: BranchStock) -> int:
    return max(0, math.floor(s.position - s.target_stock))


def need_units(s: BranchStock) -> int:
    return max(0, math.ceil(s.target_stock - s.position))


def transfer_candidates(
    stock: Sequence[BranchStock],
    at_risk: Sequence[AtRiskStock] = (),
    handling_cost_per_unit: int = 50,
    holding_rate_annual: float = 0.25,
    transit_days: int = 1,
    min_units: int = 1,
) -> list[TransferCandidate]:
    """All admissible (product, from, to) transfers with their caps and values."""
    by_product: dict[int, list[BranchStock]] = defaultdict(list)
    for s in stock:
        by_product[s.product_id].append(s)

    out: list[TransferCandidate] = []
    for pid, rows in by_product.items():
        for src in rows:
            excess = excess_units(src)
            if excess < min_units:
                continue
            days_held = min(365.0, excess / src.daily_mean) if src.daily_mean > 0 else 365.0
            value = round(src.unit_cost * holding_rate_annual * days_held / 365.0)
            for dst in rows:
                need = need_units(dst)
                if dst.branch_id == src.branch_id or need < min_units:
                    continue
                out.append(
                    TransferCandidate(
                        product_id=pid,
                        from_branch=src.branch_id,
                        to_branch=dst.branch_id,
                        max_units=min(need, excess),
                        source_available=excess,
                        handling_cost_per_unit=handling_cost_per_unit,
                        kind="excess",
                        value_per_unit=value,
                    )
                )

    for risk in at_risk:
        if risk.units < min_units:
            continue
        sell_days = risk.days_left - transit_days
        if sell_days <= 0:
            continue
        for dst in by_product.get(risk.product_id, []):
            if dst.branch_id == risk.branch_id or dst.daily_mean <= 0:
                continue
            # Units the destination would sell before expiry on top of its own stock.
            dist = DemandDistribution.of(
                dst.daily_mean * sell_days, dst.daily_std * math.sqrt(sell_days)
            )
            room = dist.expected_sales(dst.position + risk.units) - dist.expected_sales(
                dst.position
            )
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
                )
            )
    return out
