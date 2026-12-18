"""Business days are Africa/Addis_Ababa days; timestamps are stored in UTC."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

EAT = ZoneInfo("Africa/Addis_Ababa")


def now_utc() -> datetime:
    return datetime.now(UTC)


def today_eat() -> date:
    return datetime.now(EAT).date()


def eat_date(ts: datetime) -> date:
    """The Addis Ababa calendar day of a timestamp."""
    return ts.astimezone(EAT).date()


def at_eat(d: date, hour: int = 9) -> datetime:
    """A local (EAT) time on day `d`, as an aware UTC datetime."""
    return datetime.combine(d, time(hour), tzinfo=EAT).astimezone(UTC)
