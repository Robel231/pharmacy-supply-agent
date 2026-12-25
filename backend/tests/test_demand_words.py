from __future__ import annotations

from datetime import date
from typing import Any

from app.core.signals import CalendarSpan
from app.services.demand_words import (
    DemandEvent,
    count,
    describe_demand,
    per_day,
    plural,
    signal_name,
)

END = date(2027, 1, 21)
FLAT = (1.0,) * 7
SPANS = [
    CalendarSpan("holiday", "Genna", date(2027, 1, 7), date(2027, 1, 7)),
    CalendarSpan("fasting", "Advent fast", date(2026, 11, 25), date(2027, 1, 6)),
]


def words(**kw: Any) -> str:
    base: dict[str, Any] = dict(
        method="holt", history_days=180, daily_mean=3.0, recent_mean=3.0, weekday_profile=FLAT,
        drivers=[], horizon_end=END,
    )  # fmt: skip
    return describe_demand(**{**base, **kw})


def event(name: str, multiplier: float, start: date, end: date) -> DemandEvent:
    return DemandEvent("k", "holiday", name, start, end, multiplier)


def test_a_steady_line_gets_one_sentence() -> None:
    assert words() == "Expected to sell about 3.0 units a day, in line with the last four weeks."


def test_weekdays_and_events_are_named_with_their_effect() -> None:
    text = words(
        daily_mean=2.4,
        weekday_profile=(1.2, 1.0, 1.0, 1.0, 1.1, 1.0, 0.7),
        drivers=[
            event("Genna", 0.65, date(2027, 1, 7), date(2027, 1, 7)),
            event("Advent fast", 1.22, date(2026, 12, 25), date(2027, 1, 6)),
            event("Third in line", 1.1, date(2027, 1, 8), END),
        ],
    )
    assert "20% less than the last four weeks" in text
    assert "Mondays are busiest (+20%) and Sundays quietest (−30%)." in text
    assert "Ahead: Genna −35% on 7 Jan; Advent fast +22% from 25 Dec to 6 Jan." in text
    assert "Third" not in text  # the two strongest are enough


def test_an_effect_too_small_to_matter_is_left_out() -> None:
    text = words(drivers=[event("Genna", 1.02, date(2027, 1, 7), date(2027, 1, 7))])
    assert "Genna" not in text


def test_no_or_little_history_says_so() -> None:
    assert words(method="zero", daily_mean=0.0) == ("No sales on record, so the forecast is zero.")
    assert "Only 9 days of history" in words(method="fallback", history_days=9)
    assert "last four weeks" not in words(recent_mean=None)
    assert "last four weeks" not in words(recent_mean=0.0)


def test_a_handful_of_sales_is_not_called_a_trend() -> None:
    # one sale in four weeks against a forecast of half a unit a month is chance
    assert "last four weeks" not in words(daily_mean=0.02, recent_mean=1 / 28)
    assert "50% less" in words(daily_mean=0.2, recent_mean=0.4)


def test_slow_lines_are_counted_per_week_or_month() -> None:
    assert per_day(12.4) == "about 12 units a day"
    assert per_day(0.3) == "about 2.1 units a week"
    assert per_day(0.05) == "about 1.5 units a month"


def test_quantities_read_naturally() -> None:
    assert [count(x) for x in (0.4, 3.0, 5.83, 11.1)] == ["0.4", "3", "5.8", "11"]
    assert [plural(n) for n in (0, 1, 2)] == ["0 units", "1 unit", "2 units"]


def test_signals_take_their_name_from_the_calendar() -> None:
    assert signal_name("holiday", date(2027, 1, 7), SPANS) == ("holiday", "Genna")
    assert signal_name("pre_holiday", date(2027, 1, 6), SPANS) == ("holiday", "Day before Genna")
    assert signal_name("fasting", date(2026, 12, 1), SPANS) == ("fasting", "Advent fast")
    assert signal_name("wx_wet", date(2026, 12, 1), SPANS) == ("weather", "Rainy spell")
