"""Ethiopian public holidays, Orthodox fasting periods and the pollen season, 2025–2027.

Static data for the seed. Islamic holidays follow the moon and the dates here are the
expected ones (±1 day). The live holidays adapter (Nager.Date, country ET) replaces
the holiday rows from Phase 2 on; fasting periods and seasons stay configurable."""

from __future__ import annotations

from datetime import date

from app.core.signals import CalendarSpan

_HOLIDAYS: dict[int, list[tuple[str, tuple[int, int]]]] = {
    2025: [
        ("Genna (Ethiopian Christmas)", (1, 7)), ("Timket (Epiphany)", (1, 19)),
        ("Adwa Victory Day", (3, 2)), ("Eid al-Fitr", (3, 30)), ("Siklet (Good Friday)", (4, 18)),
        ("Fasika (Easter)", (4, 20)), ("International Labour Day", (5, 1)),
        ("Patriots' Victory Day", (5, 5)), ("Derg Downfall Day", (5, 28)),
        ("Eid al-Adha", (6, 6)), ("Mawlid", (9, 4)), ("Enkutatash (New Year)", (9, 11)),
        ("Meskel", (9, 27)),
    ],
    2026: [
        ("Genna (Ethiopian Christmas)", (1, 7)), ("Timket (Epiphany)", (1, 19)),
        ("Adwa Victory Day", (3, 2)), ("Eid al-Fitr", (3, 20)), ("Siklet (Good Friday)", (4, 10)),
        ("Fasika (Easter)", (4, 12)), ("International Labour Day", (5, 1)),
        ("Patriots' Victory Day", (5, 5)), ("Eid al-Adha", (5, 27)),
        ("Derg Downfall Day", (5, 28)), ("Mawlid", (8, 26)),
        ("Enkutatash (New Year)", (9, 11)), ("Meskel", (9, 27)),
    ],
    2027: [
        ("Genna (Ethiopian Christmas)", (1, 7)), ("Timket (Epiphany)", (1, 19)),
        ("Adwa Victory Day", (3, 2)), ("Eid al-Fitr", (3, 10)), ("Siklet (Good Friday)", (4, 30)),
        ("International Labour Day", (5, 1)), ("Fasika (Easter)", (5, 2)),
        ("Patriots' Victory Day", (5, 5)), ("Eid al-Adha", (5, 16)),
        ("Derg Downfall Day", (5, 28)), ("Mawlid", (8, 15)),
        ("Enkutatash (New Year)", (9, 12)), ("Meskel", (9, 28)),
    ],
}  # fmt: skip

_FASTING: list[tuple[str, date, date]] = [
    ("Tsome Nebiyat (Advent fast)", date(2024, 11, 25), date(2025, 1, 6)),
    ("Abiy Tsom / Hudade (Great Lent)", date(2025, 2, 24), date(2025, 4, 19)),
    ("Filseta fast", date(2025, 8, 7), date(2025, 8, 21)),
    ("Tsome Nebiyat (Advent fast)", date(2025, 11, 25), date(2026, 1, 6)),
    ("Abiy Tsom / Hudade (Great Lent)", date(2026, 2, 16), date(2026, 4, 11)),
    ("Filseta fast", date(2026, 8, 7), date(2026, 8, 21)),
    ("Tsome Nebiyat (Advent fast)", date(2026, 11, 25), date(2027, 1, 6)),
    ("Abiy Tsom / Hudade (Great Lent)", date(2027, 3, 8), date(2027, 5, 1)),
    ("Filseta fast", date(2027, 8, 7), date(2027, 8, 21)),
]

# Flowering after the long rains (the Meskel-daisy season): allergy demand peaks.
_SEASONS: list[tuple[str, date, date]] = [
    ("pollen", date(y, 9, 1), date(y, 11, 10)) for y in (2025, 2026, 2027)
]


def calendar_spans() -> list[CalendarSpan]:
    spans = [
        CalendarSpan("holiday", name, date(year, m, d), date(year, m, d))
        for year, items in _HOLIDAYS.items()
        for name, (m, d) in items
    ]
    spans += [CalendarSpan("fasting", n, s, e) for n, s, e in _FASTING]
    spans += [CalendarSpan("season", n, s, e) for n, s, e in _SEASONS]
    return spans
