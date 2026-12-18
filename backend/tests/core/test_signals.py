from datetime import date

from app.core.signals import CalendarSpan, WeatherDay, calendar_keys, day_keys, weather_keys

SPANS = [
    CalendarSpan("holiday", "Genna", date(2027, 1, 7), date(2027, 1, 7)),
    CalendarSpan("fasting", "Abiy Tsom", date(2027, 3, 8), date(2027, 4, 24)),
    CalendarSpan("season", "pollen", date(2026, 9, 1), date(2026, 11, 10)),
]


def test_holiday_and_the_day_before() -> None:
    assert calendar_keys(date(2027, 1, 7), SPANS, "analgesic", "none") == {"holiday"}
    assert calendar_keys(date(2027, 1, 6), SPANS, "analgesic", "none") == {"pre_holiday"}
    assert calendar_keys(date(2027, 1, 8), SPANS, "analgesic", "none") == set()


def test_back_to_back_holidays_are_holidays_not_eves() -> None:
    spans = [
        CalendarSpan("holiday", "a", date(2027, 1, 19), date(2027, 1, 19)),
        CalendarSpan("holiday", "b", date(2027, 1, 20), date(2027, 1, 20)),
    ]
    assert calendar_keys(date(2027, 1, 19), spans, "x", "none") == {"holiday"}


def test_fasting_only_for_categories_that_move_with_it() -> None:
    day = date(2027, 3, 20)
    assert "fasting" in calendar_keys(day, SPANS, "gastrointestinal", "none")
    assert "fasting" in calendar_keys(day, SPANS, "vitamins_nutrition", "none")
    assert "fasting" not in calendar_keys(day, SPANS, "antibiotic", "none")


def test_pollen_only_for_allergy_products() -> None:
    day = date(2026, 10, 1)
    assert calendar_keys(day, SPANS, "antihistamine", "allergy") == {"pollen"}
    assert calendar_keys(day, SPANS, "antihistamine", "none") == set()


def test_weather_bands() -> None:
    wet_warm = WeatherDay(precip_3day_mm=25.0, temp_min_c=14.0)
    wet_cold = WeatherDay(precip_3day_mm=25.0, temp_min_c=8.0)
    dry_cold = WeatherDay(precip_3day_mm=2.0, temp_min_c=6.0)
    assert weather_keys(wet_warm, "diarrhoeal") == {"wx_wet"}
    assert weather_keys(wet_warm, "respiratory") == set()
    assert weather_keys(wet_cold, "respiratory") == {"wx_cold_wet"}
    assert weather_keys(dry_cold, "respiratory") == set()
    assert weather_keys(None, "diarrhoeal") == set()
    assert weather_keys(wet_cold, "none") == set()


def test_day_keys_combine_calendar_and_weather() -> None:
    keys = day_keys(
        date(2027, 1, 7), SPANS, WeatherDay(30.0, 12.0), "gastrointestinal", "diarrhoeal"
    )
    assert keys == frozenset({"holiday", "wx_wet"})
