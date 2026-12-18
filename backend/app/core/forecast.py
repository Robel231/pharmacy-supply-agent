"""Daily demand forecast per product and branch.

Model (multiplicative decomposition with a damped Holt level/trend):

    E[y_t] = (ℓ + φ_h·b) · w[dow(t)] · Π_{k ∈ events(t)} m_k

- `w` is a weekday profile (seven indices with mean 1).
- `m_k` is a multiplier per event key (a holiday, the day before a holiday, a fasting
  period, a weather band such as `wx_wet`, a season such as `pollen`). Keys are
  generic strings, so the calling service decides which signals apply to a product.
- `ℓ`, `b` are the level and trend of Holt's damped-trend exponential smoothing,
  run on the de-seasonalised series `z_t = y_t / (w · Π m)`:

      ℓ_t = α z_t + (1 − α)(ℓ_{t−1} + φ b_{t−1})
      b_t = β (ℓ_t − ℓ_{t−1}) + (1 − β) φ b_{t−1}
      forecast h days ahead: ℓ_T + (φ + φ² + … + φ^h) b_T

  α and β are chosen per series by grid search on one-step-ahead squared error.

**Estimating `w` and `m` with shrinkage.** A local baseline (mean of the adjusted
series over non-event days within ±14 days, widening when too few) gives an expected
value for each day without the factor being estimated. Each factor is then a ratio of
sums with a Gamma–Poisson style prior centred on 1:

    factor = (Σ actual + κ) / (Σ expected + κ)

κ is a prior weight in units of demand, so a factor estimated from a handful of units
stays near 1 and one estimated from thousands of units is driven by the data. The
weekday profile is renormalised to mean 1. Weekday and event factors are estimated
alternately for three rounds.

**Uncertainty.** Daily demand variance is modelled as `dispersion × mean` (Poisson has
dispersion 1). The dispersion is the variance-to-mean ratio of genuine out-of-sample
errors: from each of the last 56 forecast origins the filter state (which has only
seen data up to that origin) forecasts 1–7 days ahead, and
`dispersion = Σ error² / Σ forecast`, floored at 1. Products whose forecasts are poor
therefore get a wider distribution, and so more safety stock.

**Censored days.** Days flagged as stocked out show sales below demand. They are
excluded from every estimate and the smoother coasts through them.

**Accuracy.** WAPE (Σ|actual − forecast| / Σ actual) on a 28-day holdout, from a model
fitted only on the data before the holdout.

**Short or empty histories.** Below `min_history_days` the model falls back to a
shrunk mean rate (towards `prior_daily_mean` when the caller provides one, e.g. the
same product at other branches) with a flat profile; a series with no sales at all
forecasts zero.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]
BoolArray = npt.NDArray[np.bool_]
NO_EVENTS: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ForecastConfig:
    horizon_days: int = 28
    holdout_days: int = 28
    min_history_days: int = 28
    alphas: tuple[float, ...] = (0.05, 0.1, 0.2, 0.35)
    betas: tuple[float, ...] = (0.0, 0.03, 0.1)
    phi: float = 0.9
    weekday_prior_units: float = 20.0
    event_prior_units: float = 15.0
    fallback_prior_days: float = 14.0
    baseline_halfwindow: int = 14
    error_origins: int = 56
    error_horizon: int = 7
    max_dispersion: float = 50.0
    rounds: int = 3


@dataclass(frozen=True)
class SeriesInput:
    """One product at one branch. `sales[i]` is the units sold on `start + i days`."""

    key: str
    start: date
    sales: Sequence[float]
    censored: Sequence[bool] | None = None
    events: Sequence[frozenset[str]] | None = None
    prior_daily_mean: float | None = None


@dataclass(frozen=True)
class Forecast:
    key: str
    start: date  # first forecast day
    mean: tuple[float, ...]
    std: tuple[float, ...]
    wape: float | None
    method: str  # "holt" | "fallback" | "zero"
    level: float
    trend: float
    alpha: float
    beta: float
    dispersion: float
    weekday_profile: tuple[float, ...]
    event_multipliers: dict[str, float] = field(default_factory=dict)
    history_days: int = 0

    @property
    def daily_mean(self) -> float:
        """Average forecast demand per day over the horizon."""
        return sum(self.mean) / len(self.mean) if self.mean else 0.0

    @property
    def daily_std(self) -> float:
        """Typical one-day standard deviation (root of the mean daily variance)."""
        if not self.std:
            return 0.0
        return math.sqrt(sum(s * s for s in self.std) / len(self.std))

    def over(self, days: float, offset: int = 0) -> tuple[float, float]:
        """Mean and std of total demand over `days` days starting `offset` days in.

        Days beyond the horizon repeat the horizon's average day. Daily errors are
        treated as independent, so variances add."""
        whole = math.floor(days)
        frac = days - whole
        mean = 0.0
        var = 0.0
        avg_m, avg_v = self.daily_mean, self.daily_std**2
        for i in range(whole + (1 if frac > 0 else 0)):
            idx = offset + i
            m = self.mean[idx] if idx < len(self.mean) else avg_m
            v = self.std[idx] ** 2 if idx < len(self.std) else avg_v
            share = frac if i == whole else 1.0
            mean += m * share
            var += v * share
        return mean, math.sqrt(var)


@dataclass(frozen=True)
class _Model:
    weekday: FloatArray
    multipliers: dict[str, float]
    level: float
    trend: float
    alpha: float
    beta: float
    dispersion: float
    phi: float


def forecast_series(
    series: SeriesInput,
    future_events: Sequence[frozenset[str]] | None = None,
    config: ForecastConfig | None = None,
) -> Forecast:
    """Fit the model to one series and forecast `config.horizon_days` days.

    `future_events[i]` lists the event keys active on forecast day `i` (missing days
    have none). Returns daily means and standard deviations plus diagnostics."""
    cfg = config or ForecastConfig()
    y = np.asarray(series.sales, dtype=np.float64)
    n = len(y)
    censored = (
        np.asarray(series.censored, dtype=np.bool_)
        if series.censored is not None
        else np.zeros(n, dtype=np.bool_)
    )
    valid = ~censored
    hist_events = list(series.events) if series.events is not None else [NO_EVENTS] * n
    if len(hist_events) != n or len(censored) != n:
        raise ValueError(f"{series.key}: sales, censored and events must have equal length")
    start_fc = series.start + timedelta(days=n)
    fut_events = list(future_events or [])
    fut_events += [NO_EVENTS] * max(0, cfg.horizon_days - len(fut_events))
    fut_dow = np.array(
        [(start_fc + timedelta(days=i)).weekday() for i in range(cfg.horizon_days)], dtype=int
    )

    n_valid = int(valid.sum())
    total = float(y[valid].sum())
    if n_valid < cfg.min_history_days:
        return _fallback(series, y, valid, start_fc, cfg)
    if total <= 0.0:
        return _flat(series.key, start_fc, cfg, 0.0, 0.0, "zero", n)

    dow = np.array([(series.start + timedelta(days=i)).weekday() for i in range(n)], dtype=int)

    wape: float | None = None
    if n_valid - cfg.holdout_days >= cfg.min_history_days:
        cut = n - cfg.holdout_days
        model_h = _fit(y[:cut], valid[:cut], dow[:cut], hist_events[:cut], cfg)
        pred = _project(model_h, dow[cut:], hist_events[cut:])
        actual = y[cut:][valid[cut:]]
        denom = float(actual.sum())
        if denom > 0:
            wape = float(np.abs(actual - pred[valid[cut:]]).sum() / denom)

    model = _fit(y, valid, dow, hist_events, cfg)
    mean = _project(model, fut_dow, fut_events[: cfg.horizon_days])
    std = np.sqrt(model.dispersion * mean)
    return Forecast(
        key=series.key,
        start=start_fc,
        mean=tuple(float(v) for v in mean),
        std=tuple(float(v) for v in std),
        wape=wape,
        method="holt",
        level=model.level,
        trend=model.trend,
        alpha=model.alpha,
        beta=model.beta,
        dispersion=model.dispersion,
        weekday_profile=tuple(float(v) for v in model.weekday),
        event_multipliers=dict(model.multipliers),
        history_days=n,
    )


def forecast_many(
    inputs: Sequence[SeriesInput],
    future_events: dict[str, Sequence[frozenset[str]]] | None = None,
    config: ForecastConfig | None = None,
) -> dict[str, Forecast]:
    """Forecast every series; `future_events` is keyed by series key."""
    fe = future_events or {}
    return {s.key: forecast_series(s, fe.get(s.key), config) for s in inputs}


# --------------------------------------------------------------------------- fitting


def _fit(
    y: FloatArray,
    valid: BoolArray,
    dow: npt.NDArray[np.int_],
    events: Sequence[frozenset[str]],
    cfg: ForecastConfig,
) -> _Model:
    n = len(y)
    keys = sorted({k for ev in events for k in ev})
    has_event = np.array([bool(ev) for ev in events], dtype=np.bool_)
    key_masks = {k: np.array([k in ev for ev in events], dtype=np.bool_) & valid for k in keys}
    weekday = np.ones(7)
    mult = dict.fromkeys(keys, 1.0)

    for rnd in range(cfg.rounds):
        ev_factor = _event_factor(events, mult)
        adj = y / (weekday[dow] * ev_factor)
        # In the first round the event factors are still 1, so event days would bias the
        # baseline; afterwards the adjusted series has them divided out.
        base_mask = valid & ~has_event if rnd == 0 else valid
        baseline = _local_baseline(adj, base_mask, valid, cfg.baseline_halfwindow)

        # Weekday profile from non-event days.
        expected_no_wd = baseline * ev_factor
        raw = np.ones(7)
        for d in range(7):
            sel = valid & ~has_event & (dow == d)
            raw[d] = (y[sel].sum() + cfg.weekday_prior_units) / (
                expected_no_wd[sel].sum() + cfg.weekday_prior_units
            )
        weekday = raw / raw.mean()

        # Event multipliers, one key at a time with the others held fixed.
        for k in keys:
            sel = key_masks[k]
            others = _event_factor(events, mult, exclude=k)
            expected = baseline * weekday[dow] * others
            mult[k] = float(
                (y[sel].sum() + cfg.event_prior_units)
                / (expected[sel].sum() + cfg.event_prior_units)
            )

    ev_factor = _event_factor(events, mult)
    season = weekday[dow] * ev_factor
    z = np.where(valid, y / season, 0.0)
    zs = (z.tolist(), valid.tolist())

    best: tuple[float, float, float, float, float] | None = None  # sse, a, b, level, trend
    for a in cfg.alphas:
        for b in cfg.betas:
            sse, lvl, trd, _ = _holt(zs, a, b, cfg.phi, record=False)
            if best is None or sse < best[0]:
                best = (sse, a, b, lvl, trd)
    assert best is not None
    _, alpha, beta, level, trend = best

    # Dispersion from rolling-origin, out-of-sample errors of the chosen filter.
    _, _, _, states = _holt(zs, alpha, beta, cfg.phi, record=True)
    sq_err = 0.0
    fsum = 0.0
    h_max = cfg.error_horizon
    damps = [sum(cfg.phi**j for j in range(1, h + 1)) for h in range(h_max + 1)]
    y_l, s_l, v_l = y.tolist(), season.tolist(), valid.tolist()
    first_origin = max(14, n - cfg.error_origins - h_max)
    for t in range(first_origin, n - 1):
        lvl_t, trd_t = states[t]
        for h in range(1, min(h_max, n - 1 - t) + 1):
            idx = t + h
            if not v_l[idx]:
                continue
            f = lvl_t + damps[h] * trd_t
            f = (f if f > 0.0 else 0.0) * s_l[idx]
            d = y_l[idx] - f
            sq_err += d * d
            fsum += f
    dispersion = 1.0 if fsum <= 0 else min(cfg.max_dispersion, max(1.0, sq_err / fsum))

    return _Model(weekday, mult, max(0.0, level), trend, alpha, beta, dispersion, cfg.phi)


def _holt(
    zs: tuple[list[float], list[bool]], alpha: float, beta: float, phi: float, *, record: bool
) -> tuple[float, float, float, list[tuple[float, float]]]:
    """Damped Holt filter on `z` (`present[t]` False = missing). Returns one-step SSE,
    final level and trend, and (if `record`) the state after each day."""
    values, present = zs
    init = [v for v, ok in zip(values[:14], present[:14], strict=True) if ok]
    if not init:
        init = [v for v, ok in zip(values, present, strict=True) if ok] or [0.0]
    level = sum(init) / len(init)
    trend = 0.0
    sse = 0.0
    a1, b1 = 1.0 - alpha, (1.0 - beta) * phi
    states: list[tuple[float, float]] = []
    append = states.append
    for t, v in enumerate(values):
        pred = level + phi * trend
        if not present[t]:
            level, trend = pred, phi * trend
        else:
            if t >= 14:
                d = v - pred
                sse += d * d
            new_level = alpha * v + a1 * pred
            trend = beta * (new_level - level) + b1 * trend
            level = new_level
        if record:
            append((level, trend))
    return sse, level, trend, states


def _project(
    model: _Model, dow: npt.NDArray[np.int_], events: Sequence[frozenset[str]]
) -> FloatArray:
    h = np.arange(1, len(dow) + 1, dtype=np.float64)
    phi = model.phi
    damp = phi * (1 - phi**h) / (1 - phi)
    base = np.maximum(0.0, model.level + damp * model.trend)
    ev = _event_factor(events, model.multipliers)
    return np.asarray(base * model.weekday[dow] * ev, dtype=np.float64)


def _event_factor(
    events: Sequence[frozenset[str]], mult: dict[str, float], exclude: str | None = None
) -> FloatArray:
    out = np.ones(len(events))
    if not mult:
        return out
    for i, ev in enumerate(events):
        if not ev:
            continue
        f = 1.0
        for k in ev:
            if k != exclude:
                f *= mult.get(k, 1.0)
        out[i] = f
    return out


def _local_baseline(
    adj: FloatArray, base_mask: BoolArray, valid: BoolArray, halfwindow: int
) -> FloatArray:
    """Mean of `adj` over `base_mask` days within ±w days, widening w (then falling back
    to all valid days) where fewer than seven days qualify."""
    n = len(adj)
    vals = np.where(base_mask, adj, 0.0)
    cs_v = np.concatenate([[0.0], np.cumsum(vals)])
    cs_n = np.concatenate([[0.0], np.cumsum(base_mask.astype(np.float64))])
    all_vals = np.where(valid, adj, 0.0)
    cs_av = np.concatenate([[0.0], np.cumsum(all_vals)])
    cs_an = np.concatenate([[0.0], np.cumsum(valid.astype(np.float64))])
    out = np.full(n, np.nan)
    for w in (halfwindow, 2 * halfwindow, 4 * halfwindow, n):
        lo, hi = _window_bounds(n, w)
        cnt = cs_n[hi] - cs_n[lo]
        mean = np.divide(cs_v[hi] - cs_v[lo], cnt, out=np.zeros(n), where=cnt > 0)
        fill = np.isnan(out) & (cnt >= 7)
        out[fill] = mean[fill]
        if not np.isnan(out).any():
            break
    missing = np.isnan(out)
    if missing.any():
        lo, hi = _window_bounds(n, 2 * halfwindow)
        cnt = cs_an[hi] - cs_an[lo]
        mean = np.divide(cs_av[hi] - cs_av[lo], cnt, out=np.zeros(n), where=cnt > 0)
        out[missing] = mean[missing]
    return out


@lru_cache(maxsize=64)
def _window_bounds(n: int, w: int) -> tuple[npt.NDArray[np.int_], npt.NDArray[np.int_]]:
    idx = np.arange(n)
    return np.maximum(idx - w, 0), np.minimum(idx + w + 1, n)


def _fallback(
    series: SeriesInput, y: FloatArray, valid: BoolArray, start_fc: date, cfg: ForecastConfig
) -> Forecast:
    n_valid = float(valid.sum())
    observed = float(y[valid].sum())
    prior = series.prior_daily_mean
    if prior is None:
        rate = observed / n_valid if n_valid > 0 else 0.0
    else:
        k = cfg.fallback_prior_days
        rate = (observed + k * prior) / (n_valid + k)
    if rate <= 0.0:
        return _flat(series.key, start_fc, cfg, 0.0, 0.0, "zero", len(y))
    # Little data: be generous with uncertainty (twice Poisson variance).
    return _flat(series.key, start_fc, cfg, rate, math.sqrt(2.0 * rate), "fallback", len(y))


def _flat(
    key: str, start_fc: date, cfg: ForecastConfig, rate: float, std: float, method: str, n: int
) -> Forecast:
    return Forecast(
        key=key,
        start=start_fc,
        mean=(rate,) * cfg.horizon_days,
        std=(std,) * cfg.horizon_days,
        wape=None,
        method=method,
        level=rate,
        trend=0.0,
        alpha=0.0,
        beta=0.0,
        dispersion=2.0 if method == "fallback" else 1.0,
        weekday_profile=(1.0,) * 7,
        event_multipliers={},
        history_days=n,
    )
