"""The forecast's drivers in plain words. Every figure comes from the fitted forecast
(`core.forecast`); this module only names the signals and writes the sentence."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from app.core.signals import CalendarSpan

EventKind = Literal["holiday", "fasting", "season", "weather"]

WEEKDAYS = (
    "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays",
)  # fmt: skip
# Effects smaller than this are not worth a reader's attention.
MIN_EFFECT = 0.05
# Below this many units in four weeks, a comparison with them is mostly chance.
MIN_RECENT_UNITS = 10
MAX_DRIVERS = 2

_SIGNALS: dict[str, tuple[EventKind, str]] = {
    "holiday": ("holiday", "Public holiday"),
    "pre_holiday": ("holiday", "Day before a holiday"),
    "fasting": ("fasting", "Fasting period"),
    "pollen": ("season", "Pollen season"),
    "wx_wet": ("weather", "Rainy spell"),
    "wx_cold_wet": ("weather", "Cold, rainy spell"),
}


@dataclass(frozen=True)
class DemandEvent:
    """A run of days on which one signal multiplies this product's demand by `multiplier`."""

    key: str
    kind: EventKind
    name: str
    start: date
    end: date
    multiplier: float


def signal_name(key: str, day: date, spans: Sequence[CalendarSpan]) -> tuple[EventKind, str]:
    """Kind and display name of an event key on a day, using the calendar's own names
    ("Genna (Ethiopian Christmas)") where it has one."""
    kind, label = _SIGNALS.get(key, ("season", key.replace("_", " ").capitalize()))
    at = day + timedelta(days=1) if key == "pre_holiday" else day
    span_kind = {"holiday": "holiday", "pre_holiday": "holiday", "fasting": "fasting"}.get(key)
    name = next((s.name for s in spans if s.kind == span_kind and s.start <= at <= s.end), None)
    if name is None:
        return kind, label
    return kind, f"Day before {name}" if key == "pre_holiday" else name


def pct(multiplier: float) -> str:
    return f"{(multiplier - 1) * 100:+.0f}%".replace("-", "−")


def count(units: float) -> str:
    """A quantity for a sentence: one decimal below ten, whole above, no trailing zero."""
    return f"{units:.1f}".removesuffix(".0") if units < 10 else f"{units:.0f}"


def plural(n: int) -> str:
    return "1 unit" if n == 1 else f"{n} units"


def per_day(units: float) -> str:
    """Units a day, readable for slow lines too ("about 2 a week")."""
    if units >= 0.95:
        return f"about {units:.1f} units a day" if units < 10 else f"about {units:.0f} units a day"
    if units * 7 >= 0.95:
        return f"about {units * 7:.1f} units a week"
    return f"about {units * 30:.1f} units a month"


def _short(day: date) -> str:
    return f"{day.day} {day:%b}"


def _when(d: DemandEvent, horizon_end: date) -> str:
    if d.start == d.end:
        return f"on {_short(d.start)}"
    if d.end >= horizon_end:
        return f"from {_short(d.start)}"
    return f"from {_short(d.start)} to {_short(d.end)}"


def describe_demand(
    *,
    method: str,
    history_days: int,
    daily_mean: float,
    recent_mean: float | None,
    weekday_profile: Sequence[float],
    drivers: Sequence[DemandEvent],
    horizon_end: date,
) -> str:
    """What the forecast expects and what moves it, in two or three short sentences."""
    if method == "zero":
        return "No sales on record, so the forecast is zero."
    if method == "fallback":
        return (
            f"Only {history_days} days of history, so the forecast is a flat average "
            f"({per_day(daily_mean)}) with a wide range."
        )
    first = f"Expected to sell {per_day(daily_mean)}"
    if recent_mean is not None and recent_mean * 28 >= MIN_RECENT_UNITS:
        change = daily_mean / recent_mean
        if abs(change - 1) < 0.1:
            first += ", in line with the last four weeks"
        else:
            word = "more" if change > 1 else "less"
            first += f", {abs(change - 1) * 100:.0f}% {word} than the last four weeks"
    out = [first + "."]

    hi = max(range(7), key=lambda i: weekday_profile[i])
    lo = min(range(7), key=lambda i: weekday_profile[i])
    if weekday_profile[hi] - weekday_profile[lo] >= 2 * MIN_EFFECT:
        out.append(
            f"{WEEKDAYS[hi]} are busiest ({pct(weekday_profile[hi])}) and {WEEKDAYS[lo]} "
            f"quietest ({pct(weekday_profile[lo])})."
        )
    notable = [d for d in drivers if abs(d.multiplier - 1) >= MIN_EFFECT][:MAX_DRIVERS]
    if notable:
        out.append(
            "Ahead: "
            + "; ".join(f"{d.name} {pct(d.multiplier)} {_when(d, horizon_end)}" for d in notable)
            + "."
        )
    return " ".join(out)
