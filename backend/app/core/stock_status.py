"""Where a line's stock stands against its policy: status and stockout risk.

**Stockout risk** is the chance the line runs dry before an order placed today would
arrive: `P(D_L > position)`, with `D_L` demand over the supplier's lead time (mean
`d·L`, variance `L·σ_d² + d²·σ_L²`) and the position the plan's own (usable stock plus
units on order, less units expected to expire). It is the same question the reorder
point answers: at `position = ROP` the risk is about one minus the service level. An
empty shelf that still has demand is a stockout already, so its risk is 1.

**Status**

- `out`: nothing usable on the shelf;
- `below_reorder`: the position is under the reorder point, where the plan looks for
  something to buy or move;
- `overstocked`: the stock held and coming would last more than `OVERSTOCK_DAYS` beyond
  the target stock (or the line has no demand at all), so cash is sitting on the shelf;
- `ok`: everything else.
"""

from __future__ import annotations

from typing import Literal

from app.core.demand_dist import DemandDistribution
from app.core.inventory_policy import StockPolicy

StockStatus = Literal["out", "below_reorder", "ok", "overstocked"]
OVERSTOCK_DAYS = 90.0


def daily_demand(policy: StockPolicy) -> float:
    """The average daily demand the policy was computed from."""
    return policy.cover_mean / policy.cover_days if policy.cover_days > 0 else 0.0


def days_of_cover(on_hand: int, policy: StockPolicy) -> float | None:
    """Days the usable stock lasts at forecast demand; None when nothing is selling."""
    d = daily_demand(policy)
    return on_hand / d if d > 0 else None


def stockout_risk(on_hand: int, position: int, policy: StockPolicy) -> float:
    """Chance of running out before an order placed today arrives (0 to 1)."""
    if policy.lead_mean <= 0:
        return 0.0
    if on_hand <= 0:
        return 1.0
    return DemandDistribution.of(policy.lead_mean, policy.lead_std).prob_at_least(position + 1)


def stock_status(on_hand: int, on_order: int, position: int, policy: StockPolicy) -> StockStatus:
    if on_hand <= 0:
        return "out"
    if position < policy.reorder_point:
        return "below_reorder"
    surplus = on_hand + on_order - policy.target_stock
    if surplus > OVERSTOCK_DAYS * daily_demand(policy):
        return "overstocked"
    return "ok"
