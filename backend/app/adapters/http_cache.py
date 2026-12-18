"""A small on-disk cache for public JSON APIs (Open-Meteo, Nager.Date, later openFDA and
RxNav): one file per URL + query, reused until it is older than its TTL, and used as
a fallback when the API is down. Tests pass an `httpx.Client` with a MockTransport, so
they never reach the network."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import httpx

DEFAULT_DIR = Path(__file__).resolve().parents[2] / ".cache" / "http"


class CachedJSON:
    def __init__(
        self,
        http: httpx.Client | None = None,
        cache_dir: Path | None = DEFAULT_DIR,
        user_agent: str = "pharmacy-supply-agent/0.1",
    ) -> None:
        self.http = http or httpx.Client(timeout=20.0, headers={"User-Agent": user_agent})
        self.dir = cache_dir

    def _path(self, url: str, params: dict[str, Any]) -> Path | None:
        if self.dir is None:
            return None
        key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
        return self.dir / f"{key[:32]}.json"

    def get(self, url: str, params: dict[str, Any] | None = None, *, ttl_s: float) -> Any:
        params = params or {}
        path = self._path(url, params)
        cached: dict[str, Any] | None = None
        if path is not None and path.exists():
            cached = json.loads(path.read_text())
            if cached is not None and time.time() - float(cached["fetched_at"]) < ttl_s:
                return cached["data"]
        try:
            r = self.http.get(url, params=params)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError):
            if cached is not None:  # stale is better than nothing
                return cached["data"]
            raise
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"fetched_at": time.time(), "url": url, "data": data}))
        return data
