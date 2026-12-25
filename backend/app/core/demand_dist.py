"""Demand over a period as a probability distribution.

Pharmacy demand is mostly small counts (a slow line sells two strips a week), where a
normal approximation puts real probability on negative demand and gets the tails
wrong. `DemandDistribution` therefore uses:

- a **negative binomial** with the given mean and variance when the mean is small
  (< 30) and the variance exceeds the mean (over-dispersed counts);
- a **Poisson** when the mean is small and the variance is not above the mean;
- a **normal** for larger means, where the approximation is good.

The quantities the inventory maths needs:

- `expected_shortage(L) = E[(D - L)+]`: units of demand not served from `L` units of
  stock (the "loss function"; for the normal it is `σ·(φ(z) − z·(1 − Φ(z)))`).
- `expected_leftover(L) = E[(L - D)+] = L − μ + E[(D − L)+]`.
- `prob_at_least(k) = P(D ≥ k)`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from statistics import NormalDist

_STD_NORMAL = NormalDist()
DISCRETE_MEAN_LIMIT = 30.0


def normal_loss(z: float) -> float:
    """Standard normal loss function `E[(Z − z)+] = φ(z) − z·(1 − Φ(z))`."""
    return _STD_NORMAL.pdf(z) - z * (1.0 - _STD_NORMAL.cdf(z))


def z_for_service_level(service_level: float) -> float:
    """The z-score for a cycle service level (probability of no stockout)."""
    if not 0.0 < service_level < 1.0:
        raise ValueError(f"service level must be in (0, 1), got {service_level}")
    return _STD_NORMAL.inv_cdf(service_level)


@dataclass(frozen=True)
class DemandDistribution:
    """Distribution of demand over one period with mean `mean` and std `std`."""

    mean: float
    std: float
    _pmf: tuple[float, ...] | None = field(default=None, repr=False, compare=False)

    @staticmethod
    def of(mean: float, std: float) -> DemandDistribution:
        mean = max(0.0, float(mean))
        std = max(0.0, float(std))
        if mean <= 0.0 or mean >= DISCRETE_MEAN_LIMIT:
            return DemandDistribution(mean, std)
        return DemandDistribution(mean, std, _discrete_pmf(mean, std))

    @property
    def is_discrete(self) -> bool:
        return self._pmf is not None

    def expected_shortage(self, level: float) -> float:
        """E[(D − level)+]."""
        if self.mean <= 0.0:
            return 0.0
        if self._pmf is not None:
            # Linear between whole units, because demand only takes whole values.
            loss = _loss_table(self._pmf, self.mean)
            if level <= 0.0:
                return loss[0] - level
            k = math.floor(level)
            if k + 1 >= len(loss):
                return loss[-1]
            return loss[k] + (level - k) * (loss[k + 1] - loss[k])
        if self.std <= 1e-9:
            return max(0.0, self.mean - level)
        z = (level - self.mean) / self.std
        return self.std * normal_loss(z)

    def expected_leftover(self, level: float) -> float:
        """E[(level − D)+]."""
        return max(0.0, level - self.mean + self.expected_shortage(level))

    def expected_sales(self, level: float) -> float:
        """E[min(D, level)]: demand served from `level` units."""
        return self.mean - self.expected_shortage(level)

    def prob_at_least(self, k: float) -> float:
        """P(D ≥ k)."""
        if k <= 0:
            return 1.0
        if self.mean <= 0.0:
            return 0.0
        if self._pmf is not None:
            kk = math.ceil(k)
            return max(0.0, min(1.0, sum(self._pmf[kk:])))
        if self.std <= 1e-9:
            return 1.0 if self.mean >= k else 0.0
        # continuity correction: P(D ≥ k) ≈ P(N > k − 0.5)
        return 1.0 - NormalDist(self.mean, self.std).cdf(k - 0.5)

    def quantile(self, q: float) -> float:
        if self.mean <= 0.0:
            return 0.0
        if self._pmf is not None:
            acc = 0.0
            for k, p in enumerate(self._pmf):
                acc += p
                if acc >= q:
                    return float(k)
            return float(len(self._pmf) - 1)
        if self.std <= 1e-9:
            return self.mean
        return max(0.0, NormalDist(self.mean, self.std).inv_cdf(q))


@lru_cache(maxsize=4096)
def _loss_table(pmf: tuple[float, ...], mean: float) -> tuple[float, ...]:
    """E[(D − k)+] for k = 0, 1, ..., from E[(D − k)+] = E[(D − k − 1)+] + P(D ≥ k + 1).
    Starts from what the cut-off tail of a very dispersed distribution leaves of its mean."""
    out = [max(0.0, mean - sum(k * p for k, p in enumerate(pmf)))]
    tail = 0.0
    for p in reversed(pmf[1:]):
        tail += p
        out.append(out[-1] + tail)
    return tuple(reversed(out))


# The optimiser asks for the same few distributions of a line again at every stock level.
@lru_cache(maxsize=4096)
def _discrete_pmf(mean: float, std: float) -> tuple[float, ...]:
    var = std * std
    kmax = math.ceil(mean + 12.0 * max(std, math.sqrt(mean)) + 10.0)
    pmf: list[float] = []
    if var > mean * 1.0001:
        # Negative binomial: p = μ/σ², r = μ²/(σ² − μ)
        p = mean / var
        r = mean * mean / (var - mean)
        log_p, log_q = math.log(p), math.log1p(-p)
        lg_r = math.lgamma(r)
        for k in range(kmax + 1):
            log_pmf = math.lgamma(k + r) - lg_r - math.lgamma(k + 1) + r * log_p + k * log_q
            pmf.append(math.exp(log_pmf))
    else:
        log_mean = math.log(mean)
        for k in range(kmax + 1):
            pmf.append(math.exp(k * log_mean - mean - math.lgamma(k + 1)))
    total = sum(pmf)
    return tuple(x / total for x in pmf)
