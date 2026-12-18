"""Demand signals as event keys, shared by the forecaster's callers and the seed.

The forecaster learns one multiplier per key from history; this module decides which
keys are active for a product on a day:

- `holiday` on a public holiday, `pre_holiday` on the day before one (all products);
- `fasting` during an Orthodox fasting period, only for categories whose demand
  plausibly moves with fasting (GI and nutrition);
- `pollen` during the post-rains flowering season, for allergy products;
- `wx_wet` when the last three days brought at least 10 mm of rain, for
  diarrhoeal-disease products (ORS, zinc, antidiarrhoeals);
- `wx_cold_wet` when it is also cold (night minimum ≤ 10 °C), for respiratory
  products (cough, cold and flu).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

FASTING_CATEGORIES = frozenset({"gastrointestinal", "vitamins_nutrition"})
WET_MM_3DAY = 10.0
COLD_MIN_C = 10.0


@dataclass(frozen=True)
class CalendarSpan:
    kind: str  # holiday | fasting | season | local_event
    name: str
    start: date
    end: date  # inclusive


@dataclass(frozen=True)
class WeatherDay:
    precip_3day_mm: float
    temp_min_c: float


def calendar_keys(
    day: date, spans: Sequence[CalendarSpan], category: str, sensitivity: str
) -> set[str]:
    keys: set[str] = set()
    tomorrow = day + timedelta(days=1)
    for s in spans:
        if s.kind == "holiday":
            if s.start <= day <= s.end:
                keys.add("holiday")
            elif s.start <= tomorrow <= s.end:
                keys.add("pre_holiday")
        elif s.kind == "fasting" and category in FASTING_CATEGORIES and s.start <= day <= s.end:
            keys.add("fasting")
        elif (
            s.kind == "season"
            and s.name == "pollen"
            and sensitivity == "allergy"
            and s.start <= day <= s.end
        ):
            keys.add("pollen")
    if "holiday" in keys:
        keys.discard("pre_holiday")
    return keys


def weather_keys(weather: WeatherDay | None, sensitivity: str) -> set[str]:
    if weather is None:
        return set()
    wet = weather.precip_3day_mm >= WET_MM_3DAY
    if sensitivity == "diarrhoeal" and wet:
        return {"wx_wet"}
    if sensitivity == "respiratory" and wet and weather.temp_min_c <= COLD_MIN_C:
        return {"wx_cold_wet"}
    return set()


def day_keys(
    day: date,
    spans: Sequence[CalendarSpan],
    weather: WeatherDay | None,
    category: str,
    sensitivity: str,
) -> frozenset[str]:
    return frozenset(
        calendar_keys(day, spans, category, sensitivity) | weather_keys(weather, sensitivity)
    )
