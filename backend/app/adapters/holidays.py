"""Nager.Date public holidays (no key), country ET: Genna, Timket, Adwa, Fasika,
Labour Day, Patriots' Day, Derg Downfall Day, Enkutatash, Meskel and the Islamic
holidays as the API publishes them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.adapters.http_cache import CachedJSON

URL = "https://date.nager.at/api/v3/PublicHolidays/{year}/{country}"


@dataclass(frozen=True)
class Holiday:
    day: date
    name: str
    local_name: str


class NagerDate:
    def __init__(self, http: CachedJSON | None = None) -> None:
        self.http = http or CachedJSON()

    def holidays(self, year: int, country: str = "ET") -> list[Holiday]:
        data = self.http.get(URL.format(year=year, country=country), ttl_s=30 * 86400)
        return [
            Holiday(
                date.fromisoformat(h["date"]), str(h.get("name", "")), str(h.get("localName", ""))
            )
            for h in data or []
            if h.get("date")
        ]
