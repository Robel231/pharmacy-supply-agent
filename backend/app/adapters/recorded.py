"""Record real API exchanges once, replay them in tests (and offline demos).

A fixture file holds the exchanges one recording session made:

    {"source": "openFDA drug enforcement", "recorded_at": "2026-12-18T…",
     "exchanges": [{"method": "GET", "url": "https://…?a=1&b=2", "status": 200,
                    "body": {…}}]}

URLs are stored with their query parameters sorted, so replay does not depend on the
order a client builds them in. `replay_transport` answers only recorded URLs and
raises on anything else: a test can never reach the network by accident."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx


def canonical_url(url: httpx.URL) -> str:
    params = sorted(url.params.multi_items())
    return str(url.copy_with(params=params))


class UnrecordedRequestError(LookupError):
    pass


def load_exchanges(path: Path) -> dict[tuple[str, str], tuple[int, Any]]:
    data = json.loads(path.read_text())
    return {
        (x["method"], canonical_url(httpx.URL(x["url"]))): (int(x["status"]), x["body"])
        for x in data["exchanges"]
    }


def replay_transport(*paths: Path) -> httpx.MockTransport:
    table: dict[tuple[str, str], tuple[int, Any]] = {}
    for p in paths:
        table.update(load_exchanges(p))

    def handler(request: httpx.Request) -> httpx.Response:
        key = (request.method, canonical_url(request.url))
        if key not in table:
            raise UnrecordedRequestError(f"no recorded response for {key[0]} {key[1]}")
        status, body = table[key]
        return httpx.Response(status, json=body, request=request)

    return httpx.MockTransport(handler)


class RecordingTransport(httpx.BaseTransport):
    """Wraps a real transport and keeps every JSON exchange for `save`."""

    def __init__(self, inner: httpx.BaseTransport | None = None) -> None:
        self.inner = inner or httpx.HTTPTransport(retries=1)
        self.exchanges: list[dict[str, Any]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        try:
            body = response.json()
        except ValueError:
            body = None
        self.exchanges.append(
            {
                "method": request.method,
                "url": canonical_url(request.url),
                "status": response.status_code,
                "body": body,
            }
        )
        return response

    def save(self, path: Path, source: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for x in self.exchanges:
            unique[(x["method"], x["url"])] = x
        payload = {
            "source": source,
            "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "exchanges": list(unique.values()),
        }
        path.write_text(json.dumps(payload, indent=1, sort_keys=False) + "\n")
