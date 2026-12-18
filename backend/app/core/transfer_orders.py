"""Group the optimiser's transfer lines into transfer orders branch staff can pack.

The optimiser may propose dozens of small moves. Staff handle one box per route, so:

1. lines are grouped by route (from branch → to branch): at most n·(n−1) orders, six
   for three branches;
2. a line protecting less than `min_protected` (santim of expected sales) is dropped,
   unless it rescues stock that would otherwise expire at the source: that value is
   a write-off avoided, which the protected-sales figure does not show;
3. each route keeps at most `max_lines` lines, the most valuable first (protected
   sales plus the write-off a rescue avoids).

Dropped lines are reported, not hidden, so the plan can say what it left out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class TransferLineIn:
    product_id: int
    from_branch: int
    to_branch: int
    units: int
    kind: str  # excess | expiry_rescue
    protected_sales: int  # santim
    protected_margin: int  # santim
    unit_cost: int  # santim
    rescued_value: int = 0  # santim of stock that would expire unsold at the source

    @property
    def rank_value(self) -> int:
        return self.protected_sales + self.rescued_value


@dataclass(frozen=True)
class RouteOrder:
    from_branch: int
    to_branch: int
    lines: tuple[TransferLineIn, ...]
    dropped_below_minimum: tuple[TransferLineIn, ...]
    dropped_over_cap: tuple[TransferLineIn, ...]

    @property
    def units(self) -> int:
        return sum(ln.units for ln in self.lines)

    @property
    def value(self) -> int:
        """Stock moved, at cost."""
        return sum(ln.units * ln.unit_cost for ln in self.lines)

    @property
    def protected_sales(self) -> int:
        return sum(ln.protected_sales for ln in self.lines)

    @property
    def protected_margin(self) -> int:
        return sum(ln.protected_margin for ln in self.lines)

    @property
    def rescued_value(self) -> int:
        return sum(ln.rescued_value for ln in self.lines)


def group_transfers(
    lines: Sequence[TransferLineIn], *, min_protected: int, max_lines: int
) -> list[RouteOrder]:
    """One order per route with at least one line kept, most valuable route first."""
    by_route: dict[tuple[int, int], list[TransferLineIn]] = defaultdict(list)
    for ln in lines:
        if ln.units > 0 and ln.from_branch != ln.to_branch:
            by_route[(ln.from_branch, ln.to_branch)].append(ln)
    orders: list[RouteOrder] = []
    for (src, dst), route_lines in by_route.items():
        ranked = sorted(route_lines, key=lambda x: (-x.rank_value, x.product_id))
        keep_ok = [
            x for x in ranked if x.kind == "expiry_rescue" or x.protected_sales >= min_protected
        ]
        low = tuple(x for x in ranked if x not in keep_ok)
        kept, over = keep_ok[: max(0, max_lines)], tuple(keep_ok[max(0, max_lines) :])
        if kept:
            orders.append(RouteOrder(src, dst, tuple(kept), low, over))
    orders.sort(key=lambda o: (-(o.protected_sales + o.rescued_value), o.from_branch, o.to_branch))
    return orders
