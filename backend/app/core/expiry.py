"""Expiry risk per batch and the ranked actions that recover the most value.

**Probability of selling before expiry.** Within one product at one branch, batches
are sold first-expiry-first-out. Order them by expiry; let `C_k` be the units in
batch k and every batch ahead of it, and `D_k` demand from today until batch k
expires (`T_k` days, from the forecast). Batch k is sold out in time if
`D_k ≥ C_k`, and its expected sales are the demand that reaches it:

    E[sold_k] = E[(D_k − C_{k−1})+] − E[(D_k − C_k)+]
    E[unsold_k] = q_k − E[sold_k]

(this assumes the batches ahead are cleared first, which is conservative when an
earlier batch itself expires unsold).

**Actions**, valued in cash recovered from the expected-unsold units relative to doing
nothing (which recovers nothing), then ranked:

- `transfer` to the branch that would sell the most of them before expiry (after a
  transit day), worth their expected sales there at full price less handling. The plan
  makes such a move only within `RESCUE_HORIZON_DAYS` of expiry, so an earlier one says
  from which day (`not_before`);
- `return` to the supplier while its return window is open (returns are accepted
  until `return_window_days` before expiry), worth cost × credit %;
- `discount` the whole remaining batch: a markdown lifts demand (default 30% off,
  1.6× demand); worth the extra units sold at the discounted price minus the
  markdown given away on units that would have sold anyway;
- `write_off`, worth nothing, always last; the only action once a batch has expired.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from app.core.demand_dist import DemandDistribution

ActionKind = Literal["transfer", "return", "discount", "write_off"]

# How far ahead a forecast of unsold stock is good enough to move goods on. In year-long
# replays 99%, 94% and 89% of the value predicted to expire within 30, 60 and 90 days did;
# of what was predicted 90 to 180 days ahead only about half did.
RESCUE_HORIZON_DAYS = 90


@dataclass(frozen=True)
class BatchInfo:
    batch_id: int
    product_id: int
    branch_id: int
    qty: int
    expiry_date: date
    unit_cost: int  # santim
    unit_price: int  # santim
    supplier_id: int | None = None
    return_deadline: date | None = None  # last day the supplier accepts a return
    return_credit_pct: float = 90.0


@dataclass(frozen=True)
class DailyDemand:
    mean: float
    std: float


@dataclass(frozen=True)
class ExpiryAction:
    kind: ActionKind
    value: int  # santim recovered vs doing nothing
    units: int
    deadline: date | None
    detail: dict[str, float | int | str] = field(default_factory=dict)
    not_before: date | None = None  # too early to act on the forecast until this day


@dataclass(frozen=True)
class ExpiryAssessment:
    batch_id: int
    product_id: int
    branch_id: int
    qty: int
    expiry_date: date
    days_left: int
    p_sell_all: float
    expected_sold: float
    expected_unsold: float
    value_at_risk: int  # santim: expected unsold × unit cost
    actions: tuple[ExpiryAction, ...]

    @property
    def at_risk(self) -> bool:
        return self.expected_unsold >= 1.0 or self.days_left <= 0


@dataclass(frozen=True)
class ExpiryConfig:
    transit_days: int = 1
    handling_cost_per_unit: int = 50
    discount_pct: float = 30.0
    discount_demand_lift: float = 1.6
    min_unsold_for_action: float = 1.0


def _period(d: DailyDemand, days: float) -> DemandDistribution:
    days = max(0.0, days)
    return DemandDistribution.of(d.mean * days, d.std * math.sqrt(days))


def _sold_through(dist: DemandDistribution, ahead: float, qty: float) -> float:
    """E[min(qty, (D − ahead)+)]."""
    return dist.expected_shortage(ahead) - dist.expected_shortage(ahead + qty)


def assess_batches(
    batches: Sequence[BatchInfo],
    demand: Mapping[tuple[int, int], DailyDemand],
    today: date,
    stock_by_branch: Mapping[tuple[int, int], int] | None = None,
    config: ExpiryConfig | None = None,
) -> list[ExpiryAssessment]:
    """Assess every batch; `demand[(product, branch)]` is the forecast daily demand and
    `stock_by_branch[(product, branch)]` the usable stock there (for transfers)."""
    cfg = config or ExpiryConfig()
    stock = stock_by_branch or {}
    groups: dict[tuple[int, int], list[BatchInfo]] = defaultdict(list)
    for b in batches:
        groups[(b.product_id, b.branch_id)].append(b)

    out: list[ExpiryAssessment] = []
    for (pid, bid), group in groups.items():
        dd = demand.get((pid, bid), DailyDemand(0.0, 0.0))
        ahead = 0
        for b in sorted(group, key=lambda x: (x.expiry_date, x.batch_id)):
            days_left = (b.expiry_date - today).days
            dist = _period(dd, days_left)
            if days_left <= 0:
                sold, p_all = 0.0, 0.0
            else:
                sold = _sold_through(dist, ahead, b.qty)
                p_all = dist.prob_at_least(ahead + b.qty)
            unsold = max(0.0, b.qty - sold)
            actions = _actions(b, dd, dist, ahead, unsold, days_left, demand, stock, today, cfg)
            out.append(
                ExpiryAssessment(
                    batch_id=b.batch_id,
                    product_id=pid,
                    branch_id=bid,
                    qty=b.qty,
                    expiry_date=b.expiry_date,
                    days_left=days_left,
                    p_sell_all=p_all,
                    expected_sold=sold,
                    expected_unsold=unsold,
                    value_at_risk=round(unsold * b.unit_cost),
                    actions=actions,
                )
            )
            ahead += b.qty
    out.sort(key=lambda a: (-a.value_at_risk, a.expiry_date))
    return out


def _actions(
    b: BatchInfo,
    dd: DailyDemand,
    dist: DemandDistribution,
    ahead: int,
    unsold: float,
    days_left: int,
    demand: Mapping[tuple[int, int], DailyDemand],
    stock: Mapping[tuple[int, int], int],
    today: date,
    cfg: ExpiryConfig,
) -> tuple[ExpiryAction, ...]:
    write_off = ExpiryAction("write_off", 0, b.qty if days_left <= 0 else round(unsold), None)
    if days_left <= 0:
        return (write_off,)
    if unsold < cfg.min_unsold_for_action:
        return ()
    units = max(1, round(unsold))
    options: list[ExpiryAction] = []

    # Transfer to the branch that sells the most of them in time.
    sell_days = days_left - cfg.transit_days
    best: tuple[float, int] | None = None
    if sell_days > 0:
        for (pid, other), od in demand.items():
            if pid != b.product_id or other == b.branch_id or od.mean <= 0:
                continue
            odist = _period(od, sell_days)
            sold_there = _sold_through(odist, stock.get((pid, other), 0), units)
            if best is None or sold_there > best[0]:
                best = (sold_there, other)
    if best is not None and best[0] >= 0.5:
        value = round(best[0] * b.unit_price - units * cfg.handling_cost_per_unit)
        if value > 0:
            options.append(
                ExpiryAction(
                    "transfer", value, units,
                    b.expiry_date - timedelta(days=cfg.transit_days + 7),
                    {"to_branch": best[1], "expected_sold": round(best[0], 1)},
                    not_before=b.expiry_date - timedelta(days=RESCUE_HORIZON_DAYS)
                    if days_left > RESCUE_HORIZON_DAYS else None,
                )
            )  # fmt: skip

    # Return to the supplier inside the return window.
    if b.supplier_id is not None and b.return_deadline is not None and b.return_deadline >= today:
        value = round(units * b.unit_cost * b.return_credit_pct / 100.0)
        options.append(
            ExpiryAction(
                "return", value, units, b.return_deadline,
                {"supplier_id": b.supplier_id, "credit_pct": b.return_credit_pct},
            )
        )  # fmt: skip

    # Discount the remaining batch.
    lifted = DailyDemand(dd.mean * cfg.discount_demand_lift, dd.std * cfg.discount_demand_lift)
    ldist = _period(lifted, days_left)
    base_sold = _sold_through(dist, ahead, b.qty)
    lift_sold = _sold_through(ldist, ahead, b.qty)
    pct = cfg.discount_pct / 100.0
    value = round(
        (lift_sold - base_sold) * b.unit_price * (1 - pct) - base_sold * b.unit_price * pct
    )
    if value > 0:
        options.append(
            ExpiryAction(
                "discount", value, b.qty, b.expiry_date,
                {"discount_pct": cfg.discount_pct, "extra_sold": round(lift_sold - base_sold, 1)},
            )
        )  # fmt: skip

    options.sort(key=lambda a: -a.value)
    return (*options, write_off)
