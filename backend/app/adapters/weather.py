"""Open-Meteo daily forecast (no key): up to 16 days of max/min temperature and
precipitation for a branch's coordinates, in Addis Ababa days."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.adapters.http_cache import CachedJSON

URL = "https://api.open-meteo.com/v1/forecast"


@dataclass(frozen=True)
class WeatherForecastDay:
    day: date
    temp_max_c: float
    temp_min_c: float
    precip_mm: float


class OpenMeteo:
    def __init__(self, http: CachedJSON | None = None) -> None:
        self.http = http or CachedJSON()

    def forecast(self, lat: float, lon: float, days: int = 14) -> list[WeatherForecastDay]:
        data = self.http.get(
            URL,
            {
                "latitude": round(lat, 4),
                "longitude": round(lon, 4),
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "Africa/Addis_Ababa",
                "forecast_days": days,
            },
            ttl_s=6 * 3600,
        )
        daily = data.get("daily", {})
        out: list[WeatherForecastDay] = []
        for d, tmax, tmin, p in zip(
            daily.get("time", []),
            daily.get("temperature_2m_max", []),
            daily.get("temperature_2m_min", []),
            daily.get("precipitation_sum", []),
            strict=False,
        ):
            if tmax is None or tmin is None:
                continue
            out.append(
                WeatherForecastDay(date.fromisoformat(d), float(tmax), float(tmin), float(p or 0.0))
            )
        return out
