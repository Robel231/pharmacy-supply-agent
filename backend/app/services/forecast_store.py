"""The demand forecasts of the last full plan, kept so that a second plan on the same data
does not fit them again. Fitting takes most of the time of a what-if question, and a
what-if changes only the budget.

They are reused only when everything they were computed from is the same: the saved
fingerprint covers each line's sales, unknown days and events, the events ahead, the
settings, and the source of `core.forecast` itself. A new sale, a new weather reading, the
next day or a new release therefore means a new fit, never an old number.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import forecast as forecast_module
from app.core.forecast import Forecast, ForecastConfig, SeriesInput
from app.models import SyncState

FORECASTS_KEY = "inventory:forecasts"


@lru_cache(maxsize=1)
def _code() -> bytes:
    return Path(forecast_module.__file__).read_bytes()


def fingerprint(
    inputs: Sequence[SeriesInput],
    future: Mapping[str, Sequence[frozenset[str]]],
    config: ForecastConfig,
) -> str:
    """A digest of everything `forecast_many` reads."""
    words: dict[frozenset[str], str] = {}

    def events(days: Sequence[frozenset[str]] | None) -> list[str] | None:
        if days is None:
            return None
        for keys in days:
            if keys not in words:
                words[keys] = repr(sorted(keys))  # a set has no order of its own
        return [words[keys] for keys in days]

    h = hashlib.sha256(_code())
    h.update(repr(config).encode())
    for s in inputs:
        h.update(
            repr(
                (
                    s.key, s.start.isoformat(), list(s.sales),
                    None if s.censored is None else list(s.censored), events(s.events),
                    s.prior_daily_mean, s.group, events(future.get(s.key)),
                )
            ).encode()
        )  # fmt: skip
    return h.hexdigest()


def to_json(f: Forecast) -> dict[str, Any]:
    return {**asdict(f), "start": f.start.isoformat()}


def from_json(x: Mapping[str, Any]) -> Forecast:
    return Forecast(
        **{
            **x,
            "start": date.fromisoformat(x["start"]),
            "mean": tuple(x["mean"]),
            "std": tuple(x["std"]),
            "weekday_profile": tuple(x["weekday_profile"]),
        }
    )


def saved_forecasts(
    session: Session, inputs: Sequence[SeriesInput], digest: str
) -> dict[str, Forecast] | None:
    """The saved forecast of every line in `inputs`, in their order, if they were made from
    the same data (`digest`); otherwise None."""
    row = SyncState.key == FORECASTS_KEY
    if session.scalar(select(SyncState.value["fingerprint"].astext).where(row)) != digest:
        return None
    lines = (session.scalar(select(SyncState.value).where(row)) or {}).get("lines", {})
    if any(s.key not in lines for s in inputs):
        return None
    return {s.key: from_json(lines[s.key]) for s in inputs}
