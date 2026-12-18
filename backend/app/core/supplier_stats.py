"""Supplier reliability measured from delivery history.

Lead time is what the supplier actually took (delivered − ordered), not what they
promised. With few observations the estimate is shrunk toward the promised lead time
with a default spread, so a new supplier is neither trusted blindly nor ignored:

    mean = (n · x̄ + k · promised) / (n + k)
    var  = (n · s² + k · (cv₀ · promised)²) / (n + k)

with prior weight `k` (3 deliveries) and default coefficient of variation `cv₀` (0.3).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

PRIOR_WEIGHT = 3.0
DEFAULT_CV = 0.3


@dataclass(frozen=True)
class DeliveryRecord:
    lead_time_days: float | None  # None: not delivered (yet)
    promised_days: float
    qty_ordered: int
    qty_delivered: int
    short_dated: bool = False


@dataclass(frozen=True)
class SupplierStats:
    deliveries: int
    lead_time_mean: float
    lead_time_std: float
    on_time_rate: float  # 1 − p_late
    p_late: float  # smoothed: (late + 1) / (deliveries + 4)
    mean_delay_when_late: float  # days beyond the promise, given late
    fill_rate: float  # units delivered / units ordered
    short_dated_rate: float


def supplier_stats(
    history: Sequence[DeliveryRecord],
    promised_days: float,
    prior_weight: float = PRIOR_WEIGHT,
    default_cv: float = DEFAULT_CV,
) -> SupplierStats:
    """Reliability statistics for one supplier, shrunk toward its promise."""
    delivered = [h for h in history if h.lead_time_days is not None]
    n = float(len(delivered))
    lts = [float(h.lead_time_days) for h in delivered if h.lead_time_days is not None]
    xbar = sum(lts) / n if n else promised_days
    s2 = sum((x - xbar) ** 2 for x in lts) / (n - 1) if n > 1 else 0.0
    k = prior_weight
    mean = (n * xbar + k * promised_days) / (n + k)
    var = (n * s2 + k * (default_cv * promised_days) ** 2) / (n + k)

    late = [h for h in delivered if (h.lead_time_days or 0.0) > h.promised_days + 0.5]
    # Beta(1, 1)-style smoothing so a supplier with no history is 'unknown', not perfect.
    p_late = (len(late) + 1.0) / (n + 4.0)
    delays = [float(h.lead_time_days or 0.0) - h.promised_days for h in late]
    mean_delay = sum(delays) / len(delays) if delays else max(1.0, 0.5 * promised_days)

    ordered = sum(h.qty_ordered for h in history)
    filled = sum(h.qty_delivered for h in history)
    fill_rate = filled / ordered if ordered else 1.0
    short = sum(1 for h in delivered if h.short_dated)
    return SupplierStats(
        deliveries=int(n),
        lead_time_mean=mean,
        lead_time_std=math.sqrt(var),
        on_time_rate=1.0 - p_late,
        p_late=p_late,
        mean_delay_when_late=mean_delay,
        fill_rate=fill_rate,
        short_dated_rate=short / n if n else 0.0,
    )
