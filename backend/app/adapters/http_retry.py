"""Retries with exponential backoff around `CachedJSON` for the public APIs that rate
limit or have bad minutes (openFDA, RxNav).

Retried: timeouts and connection errors, 429 and 5xx (honouring `Retry-After` up to a
cap). Not retried: other 4xx. A 404 can mean "no results" (openFDA answers an empty
search with 404 NOT_FOUND), so callers may ask for `None` instead of an error."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from app.adapters.http_cache import CachedJSON

RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
USER_AGENT = "pharmacy-supply-agent/0.1"


class ExternalAPIError(RuntimeError):
    """A public API failed after every retry (and no cached copy could stand in)."""


def default_http(timeout_s: float = 15.0) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout_s, connect=5.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


def _retry_after(r: httpx.Response, cap_s: float) -> float | None:
    value = r.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return min(cap_s, max(0.0, float(value)))
    except ValueError:
        return None


def get_json(
    cache: CachedJSON,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    ttl_s: float,
    retries: int = 3,
    backoff_s: float = 1.0,
    max_wait_s: float = 30.0,
    not_found_ok: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """GET JSON through the cache, retrying transient failures `retries` times with
    waits of backoff, 2·backoff, 4·backoff… Returns None on 404 if `not_found_ok`."""
    attempt = 0
    while True:
        try:
            return cache.get(url, params, ttl_s=ttl_s)
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 404 and not_found_ok:
                return None
            if status not in RETRY_STATUS or attempt >= retries:
                raise ExternalAPIError(f"{url}: HTTP {status}") from e
            wait = _retry_after(e.response, max_wait_s)
        except httpx.TransportError as e:
            if attempt >= retries:
                raise ExternalAPIError(f"{url}: {type(e).__name__}") from e
            wait = None
        except ValueError as e:  # not JSON
            raise ExternalAPIError(f"{url}: response is not JSON") from e
        sleep(wait if wait is not None else min(max_wait_s, backoff_s * 2**attempt))
        attempt += 1
