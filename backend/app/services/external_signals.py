"""Nightly refresh of the outside signals the forecast reads: the Open-Meteo daily
forecast per branch (into `weather_daily`, source `open-meteo`) and Ethiopian public
holidays from Nager.Date (into `calendar_events`, source `nager`). Both clients cache
on disk and fall back to the last good answer; a failure here never stops the plan,
which then runs on the history it has."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.adapters.holidays import NagerDate
from app.adapters.weather import OpenMeteo
from app.models import Branch, CalendarEvent, WeatherDaily
from app.models.enums import CalendarKind
from app.services.context import Ctx
from app.timeutil import EAT


@dataclass
class SignalsResult:
    weather_days: int = 0
    holidays_added: int = 0
    errors: list[str] = field(default_factory=list)


def refresh_weather(ctx: Ctx, client: OpenMeteo, out: SignalsResult) -> None:
    for b in ctx.session.scalars(select(Branch).order_by(Branch.id)):
        try:
            days = client.forecast(b.lat, b.lon, days=14)
        except (httpx.HTTPError, ValueError) as e:
            out.errors.append(f"weather {b.name}: {e}")
            continue
        for d in days:
            values = {
                "temp_max_c": d.temp_max_c,
                "temp_min_c": d.temp_min_c,
                "precip_mm": d.precip_mm,
                "source": "open-meteo",
            }
            ctx.session.execute(
                pg_insert(WeatherDaily)
                .values(tenant_id=ctx.tenant_id, branch_id=b.id, day=d.day, **values)
                .on_conflict_do_update(index_elements=["branch_id", "day"], set_=values)
            )
            out.weather_days += 1


def refresh_holidays(ctx: Ctx, client: NagerDate, out: SignalsResult) -> None:
    year = ctx.now.astimezone(EAT).year
    known = set(
        ctx.session.scalars(
            select(CalendarEvent.start_date).where(CalendarEvent.kind == CalendarKind.HOLIDAY)
        )
    )
    for y in (year, year + 1):
        try:
            hols = client.holidays(y)
        except (httpx.HTTPError, ValueError) as e:
            out.errors.append(f"holidays {y}: {e}")
            continue
        for h in hols:
            if h.day in known:
                continue
            known.add(h.day)
            ctx.session.add(
                CalendarEvent(
                    tenant_id=ctx.tenant_id,
                    kind=CalendarKind.HOLIDAY,
                    name=h.name[:120],
                    start_date=h.day,
                    end_date=h.day,
                    source="nager",
                    notes=h.local_name,
                )
            )
            out.holidays_added += 1


def refresh_signals(
    ctx: Ctx, weather: OpenMeteo | None = None, holidays: NagerDate | None = None
) -> SignalsResult:
    out = SignalsResult()
    refresh_weather(ctx, weather or OpenMeteo(), out)
    refresh_holidays(ctx, holidays or NagerDate(), out)
    ctx.session.flush()
    return out
