"""Stock policy: ABC/XYZ classes, service levels, safety stock, reorder points.

**ABC** ranks lines by revenue: the lines making up the first 80% of revenue are A,
the next 15% B, the last 5% C (the line that crosses a boundary belongs to the upper
class). **XYZ** ranks demand steadiness by the coefficient of variation of *weekly*
demand (daily counts of slow lines are too noisy to separate steady from erratic):
X < 0.5 ≤ Y < 1.0 ≤ Z. Each of the nine classes has a target cycle service level
(probability of not running out in a replenishment cycle), set by the owner.

**Safety stock** covers demand and lead-time uncertainty together. With daily demand
mean `d` and std `σ_d`, and a lead time with mean `L` and std `σ_L` measured from the
supplier's actual deliveries, demand over the lead time has variance
`L·σ_d² + d²·σ_L²` (independent days; a random number of days), so

    SS  = z · sqrt(L·σ_d² + d²·σ_L²),     z = Φ⁻¹(service level)
    ROP = d·L + SS

For a periodic review every `R` days the order-up-to level must cover `L + R` days:

    S = d·(L + R) + z · sqrt((L + R)·σ_d² + d²·σ_L²)

`σ_d` comes from the forecaster's out-of-sample errors, so a badly forecast product
automatically carries more safety stock.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar

from app.core.demand_dist import z_for_service_level

K = TypeVar("K", bound=Hashable)

DEFAULT_SERVICE_LEVELS: dict[str, float] = {
    "AX": 0.98, "AY": 0.97, "AZ": 0.95,
    "BX": 0.96, "BY": 0.95, "BZ": 0.93,
    "CX": 0.94, "CY": 0.92, "CZ": 0.90,
}  # fmt: skip


def abc_classify[K: Hashable](
    revenue: Mapping[K, float], a_share: float = 0.80, b_share: float = 0.95
) -> dict[K, str]:
    """Class A/B/C per key by cumulative share of total revenue."""
    total = sum(max(0.0, v) for v in revenue.values())
    if total <= 0:
        return dict.fromkeys(revenue, "C")
    ordered = sorted(revenue.items(), key=lambda kv: (-kv[1], str(kv[0])))
    out: dict[K, str] = {}
    cum_before = 0.0
    for key, value in ordered:
        share_before = cum_before / total
        if value <= 0:
            out[key] = "C"
        elif share_before < a_share:
            out[key] = "A"
        elif share_before < b_share:
            out[key] = "B"
        else:
            out[key] = "C"
        cum_before += max(0.0, value)
    return out


def coefficient_of_variation(daily: Sequence[float], period_days: int = 7) -> float | None:
    """CV (std / mean) of demand summed over consecutive `period_days` blocks, using
    only whole blocks counted back from the latest day. None if the mean is zero or
    there are fewer than two blocks."""
    blocks = len(daily) // period_days
    if blocks < 2:
        return None
    tail = daily[len(daily) - blocks * period_days :]
    sums = [sum(tail[i * period_days : (i + 1) * period_days]) for i in range(blocks)]
    mean = sum(sums) / blocks
    if mean <= 0:
        return None
    var = sum((s - mean) ** 2 for s in sums) / (blocks - 1)
    return math.sqrt(var) / mean


def xyz_classify[K: Hashable](
    cv: Mapping[K, float | None], x_max: float = 0.5, y_max: float = 1.0
) -> dict[K, str]:
    """X/Y/Z per key from the coefficient of variation; unknown CV counts as Z."""
    out: dict[K, str] = {}
    for key, value in cv.items():
        if value is None or value >= y_max:
            out[key] = "Z"
        elif value >= x_max:
            out[key] = "Y"
        else:
            out[key] = "X"
    return out


def service_level_for(abc: str, xyz: str, levels: Mapping[str, float] | None = None) -> float:
    table = levels or DEFAULT_SERVICE_LEVELS
    return float(table.get(abc + xyz, DEFAULT_SERVICE_LEVELS[abc + xyz]))


def safety_stock(
    z: float,
    daily_mean: float,
    daily_std: float,
    lead_time_mean: float,
    lead_time_std: float,
) -> float:
    """`z · sqrt(L·σ_d² + d²·σ_L²)` (see module docstring)."""
    if lead_time_mean < 0 or lead_time_std < 0 or daily_std < 0 or daily_mean < 0:
        raise ValueError("demand and lead-time statistics must be non-negative")
    return max(
        0.0,
        z * math.sqrt(lead_time_mean * daily_std**2 + daily_mean**2 * lead_time_std**2),
    )


@dataclass(frozen=True)
class StockPolicy:
    service_level: float
    z: float
    safety_stock: float
    reorder_point: float
    target_stock: float  # order-up-to level for a review every R days
    cover_days: float  # L + R
    cover_mean: float  # expected demand over L + R
    cover_std: float  # std of demand over L + R (demand and lead-time uncertainty)
    lead_mean: float  # expected demand over the lead time L
    lead_std: float  # std of demand over L (demand and lead-time uncertainty)


def stock_policy(
    daily_mean: float,
    daily_std: float,
    lead_time_mean: float,
    lead_time_std: float,
    service_level: float,
    review_period_days: float = 7.0,
) -> StockPolicy:
    """Safety stock, reorder point and order-up-to level for one product at one branch."""
    z = z_for_service_level(service_level)
    ss = safety_stock(z, daily_mean, daily_std, lead_time_mean, lead_time_std)
    cover = lead_time_mean + review_period_days
    cover_std = math.sqrt(cover * daily_std**2 + daily_mean**2 * lead_time_std**2)
    return StockPolicy(
        service_level=service_level,
        z=z,
        safety_stock=ss,
        reorder_point=daily_mean * lead_time_mean + ss,
        target_stock=daily_mean * cover + max(0.0, z * cover_std),
        cover_days=cover,
        cover_mean=daily_mean * cover,
        cover_std=cover_std,
        lead_mean=daily_mean * lead_time_mean,
        lead_std=math.sqrt(lead_time_mean * daily_std**2 + daily_mean**2 * lead_time_std**2),
    )
