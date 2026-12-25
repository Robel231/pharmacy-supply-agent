"""The calendar and weather behind the forecast, read from the database: which event keys
(`core.signals`) are active for a product at a branch on a day.

The morning plan feeds these keys to the forecaster, and the inventory page draws them
under the forecast it stored, so both see the same events."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.signals import CalendarSpan, WeatherDay, day_keys
from app.models import CalendarEvent, WeatherDaily

RAIN_DAYS = 3  # weather keys look at the rain of a day and the two before it


class DemandSignals:
    """Events of one tenant for the days from `start` up to and excluding `end`."""

    def __init__(self, session: Session, start: date, end: date) -> None:
        self.spans = [
            CalendarSpan(e.kind.value, e.name, e.start_date, e.end_date)
            for e in session.scalars(
                select(CalendarEvent).where(
                    CalendarEvent.end_date >= start - timedelta(days=1),
                    CalendarEvent.start_date <= end + timedelta(days=1),
                )
            )
        ]
        # (rain in mm, night minimum in °C) per branch and day
        self._weather: dict[int, dict[date, tuple[float, float]]] = defaultdict(dict)
        for w in session.scalars(
            select(WeatherDaily).where(
                WeatherDaily.day >= start - timedelta(days=RAIN_DAYS), WeatherDaily.day < end
            )
        ):
            self._weather[w.branch_id][w.day] = (w.precip_mm, w.temp_min_c)
        self._cache: dict[tuple[int, date, str, str], frozenset[str]] = {}

    def weather(self, branch_id: int, day: date) -> WeatherDay | None:
        by_day = self._weather[branch_id]
        today = by_day.get(day)
        if today is None:
            return None
        rain = sum(by_day.get(day - timedelta(days=k), (0.0, 0.0))[0] for k in range(RAIN_DAYS))
        return WeatherDay(rain, today[1])

    def keys(self, branch_id: int, day: date, category: str, sensitivity: str) -> frozenset[str]:
        """Event keys active for a product of this category and weather sensitivity."""
        ck = (branch_id, day, category, sensitivity)
        if ck not in self._cache:
            self._cache[ck] = day_keys(
                day, self.spans, self.weather(branch_id, day), category, sensitivity
            )
        return self._cache[ck]
