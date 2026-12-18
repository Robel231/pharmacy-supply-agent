from __future__ import annotations

import time
from datetime import date, timedelta

import numpy as np
import pytest

from app.core.forecast import NO_EVENTS, ForecastConfig, SeriesInput, forecast_many, forecast_series

START = date(2026, 6, 1)  # a Monday
WEEKDAY = np.array([1.3, 1.1, 1.0, 1.0, 1.05, 0.85, 0.7])
WEEKDAY = WEEKDAY / WEEKDAY.mean()


def synthetic(
    n: int = 180,
    base: float = 40.0,
    seed: int = 1,
    holidays: set[int] | None = None,
    uplift: float = 1.0,
    trend_per_day: float = 0.0,
) -> tuple[SeriesInput, np.ndarray]:
    rng = np.random.default_rng(seed)
    holidays = holidays or set()
    days = [START + timedelta(days=i) for i in range(n)]
    lam = np.array(
        [
            (base + trend_per_day * i) * WEEKDAY[d.weekday()] * (uplift if i in holidays else 1.0)
            for i, d in enumerate(days)
        ]
    )
    y = rng.poisson(lam).astype(float)
    events = [frozenset({"holiday"}) if i in holidays else NO_EVENTS for i in range(n)]
    return SeriesInput(key="s", start=START, sales=y.tolist(), events=events), lam


def test_recovers_weekday_profile() -> None:
    series, _ = synthetic(base=60.0)
    fc = forecast_series(series)
    assert fc.method == "holt"
    est = np.array(fc.weekday_profile)
    assert np.allclose(est, WEEKDAY, atol=0.06), (est, WEEKDAY)
    # Forecast days carry the weekday shape: Monday above Sunday.
    by_dow = {(fc.start + timedelta(days=i)).weekday(): m for i, m in enumerate(fc.mean)}
    assert by_dow[0] > by_dow[6] * 1.5


def test_recovers_holiday_uplift() -> None:
    holidays = {20, 41, 63, 85, 99, 120, 140, 161}
    series, _ = synthetic(base=50.0, holidays=holidays, uplift=1.8, seed=3)
    fc = forecast_series(series, future_events=[frozenset({"holiday"})] + [NO_EVENTS] * 27)
    m = fc.event_multipliers["holiday"]
    assert 1.6 < m < 2.0, m
    # The holiday day in the horizon is forecast higher than a normal same weekday.
    first = fc.mean[0]
    same_dow_normal = fc.mean[7]
    assert first > 1.5 * same_dow_normal


def test_event_multiplier_shrinks_toward_one_with_little_evidence() -> None:
    # One holiday on a very slow series: a single unit sold can't justify a big uplift.
    n = 120
    sales = [0.0] * n
    sales[50] = 1.0
    sales[10] = sales[30] = sales[70] = sales[90] = 1.0
    events = [frozenset({"holiday"}) if i == 50 else NO_EVENTS for i in range(n)]
    fc = forecast_series(SeriesInput("slow", START, sales, events=events))
    assert fc.event_multipliers["holiday"] < 1.5


def test_long_event_effect_is_estimated() -> None:
    # A 40-day fasting period lowers demand by 20%.
    n, base = 180, 40.0
    rng = np.random.default_rng(7)
    fasting = set(range(100, 140))
    lam = [base * WEEKDAY[(START + timedelta(days=i)).weekday()] * (0.8 if i in fasting else 1)
           for i in range(n)]  # fmt: skip
    y = rng.poisson(lam).astype(float).tolist()
    events = [frozenset({"fasting"}) if i in fasting else NO_EVENTS for i in range(n)]
    fc = forecast_series(SeriesInput("f", START, y, events=events))
    assert 0.72 < fc.event_multipliers["fasting"] < 0.9


def test_zero_sales_forecasts_zero() -> None:
    fc = forecast_series(SeriesInput("z", START, [0.0] * 180))
    assert fc.method == "zero"
    assert all(m == 0.0 for m in fc.mean)
    assert fc.wape is None
    assert fc.over(7) == (0.0, 0.0)


def test_new_product_uses_prior_and_wide_uncertainty() -> None:
    fc = forecast_series(SeriesInput("new", START, [3.0, 1.0, 2.0], prior_daily_mean=4.0))
    assert fc.method == "fallback"
    # Shrunk between the observed 2/day and the prior 4/day.
    assert 2.0 < fc.daily_mean < 4.0
    assert fc.daily_std >= np.sqrt(fc.daily_mean)


def test_brand_new_product_without_history_or_prior() -> None:
    fc = forecast_series(SeriesInput("none", START, []))
    assert fc.method == "zero"
    assert fc.daily_mean == 0.0


def test_censored_days_do_not_drag_forecast_down() -> None:
    series, _ = synthetic(base=30.0, seed=11)
    sales = list(series.sales)
    censored = [False] * len(sales)
    for i in range(150, 180, 2):  # frequent stockouts at the end: sales of zero
        sales[i] = 0.0
        censored[i] = True
    naive = forecast_series(SeriesInput("n", START, sales))
    aware = forecast_series(SeriesInput("a", START, sales, censored=censored))
    assert aware.daily_mean > naive.daily_mean
    assert aware.daily_mean == pytest.approx(30.0, rel=0.15)


def test_trend_is_followed() -> None:
    series, lam = synthetic(base=20.0, trend_per_day=0.15, seed=5)
    fc = forecast_series(series)
    assert fc.trend > 0
    assert fc.daily_mean > float(np.mean(lam[-28:])) * 0.95


def test_wape_and_std_are_reported() -> None:
    series, _ = synthetic(base=10.0)
    fc = forecast_series(series)
    assert fc.wape is not None
    assert 0.1 < fc.wape < 0.6  # Poisson noise on ~10/day
    assert fc.dispersion >= 1.0
    assert all(s > 0 for s in fc.std)
    mean7, std7 = fc.over(7)
    assert mean7 == pytest.approx(sum(fc.mean[:7]))
    assert std7 == pytest.approx(float(np.sqrt(sum(s * s for s in fc.std[:7]))))


def test_noisier_series_gets_larger_dispersion() -> None:
    rng = np.random.default_rng(2)
    n = 180
    calm = rng.poisson(20, n).astype(float).tolist()
    lumpy = (rng.negative_binomial(2, 2 / (2 + 20), n)).astype(float).tolist()  # mean 20, var 220
    fc_calm = forecast_series(SeriesInput("c", START, calm))
    fc_lumpy = forecast_series(SeriesInput("l", START, lumpy))
    assert fc_lumpy.dispersion > 3 * fc_calm.dispersion


def test_mismatched_lengths_raise() -> None:
    with pytest.raises(ValueError):
        forecast_series(SeriesInput("x", START, [1.0, 2.0], censored=[False]))


def test_nine_hundred_series_fit_quickly() -> None:
    rng = np.random.default_rng(42)
    inputs = []
    for i in range(900):
        base = float(rng.gamma(1.0, 4.0))
        lam = [base * WEEKDAY[(START + timedelta(days=d)).weekday()] for d in range(180)]
        inputs.append(SeriesInput(f"s{i}", START, rng.poisson(lam).astype(float).tolist()))
    t0 = time.perf_counter()
    out = forecast_many(inputs, config=ForecastConfig())
    elapsed = time.perf_counter() - t0
    assert len(out) == 900
    assert elapsed < 20.0, elapsed


def test_pooled_weekday_with_no_sales_stays_finite() -> None:
    """Pooling few series (a re-plan of one product) can see a weekday with no sales at
    all; its factor is floored, so the fit never divides by zero."""
    n = 120
    sales = [0.0 if (START + timedelta(days=i)).weekday() == 6 else 4.0 for i in range(n)]
    out = forecast_many(
        [SeriesInput("a", START, sales, group="g"), SeriesInput("b", START, sales, group="g")]
    )
    for fc in out.values():
        assert all(np.isfinite(fc.mean)) and all(np.isfinite(fc.std))
        assert min(fc.weekday_profile) > 0
        by_day = {(fc.start + timedelta(days=i)).weekday(): m for i, m in enumerate(fc.mean[:7])}
        assert by_day[6] < 0.5 and min(v for d, v in by_day.items() if d != 6) > 2.5
