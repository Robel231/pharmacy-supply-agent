"""Gmail, Open-Meteo and Nager.Date clients against recorded responses (MockTransport):
no test reaches the network."""

from __future__ import annotations

import base64
import json
from datetime import date
from email import message_from_bytes
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.holidays import NagerDate
from app.adapters.http_cache import CachedJSON
from app.adapters.mail import GmailProvider, OutgoingMail
from app.adapters.weather import OpenMeteo

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "http"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


# --------------------------------------------------------------------- Gmail


class GmailFake:
    """Just enough of Gmail: token refresh, search, send, get."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.token_calls = 0

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith("https://oauth2.googleapis.com/token"):
            self.token_calls += 1
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        assert req.headers["Authorization"] == "Bearer at"
        path = req.url.path.removeprefix("/gmail/v1/users/me")
        if path == "/messages/send":
            raw = json.loads(req.content)["raw"]
            mime = message_from_bytes(base64.urlsafe_b64decode(raw))
            gid = f"g{len(self.messages) + 1}"
            self.sent.append({"mime": mime, "threadId": json.loads(req.content).get("threadId")})
            self.messages[gid] = self._full(gid, mime, 1_700_000_000_000 + len(self.messages))
            return httpx.Response(200, json={"id": gid, "threadId": "t1"})
        if path == "/messages":
            q = req.url.params["q"]
            if q.startswith("rfc822msgid:"):
                mid = q.split(":", 1)[1]
                hits = [{"id": k} for k, v in self.messages.items() if _hdr(v, "Message-ID") == mid]
                return httpx.Response(200, json={"messages": hits})
            return httpx.Response(200, json={"messages": [{"id": k} for k in self.messages]})
        if path.startswith("/messages/"):
            return httpx.Response(200, json=self.messages[path.split("/")[-1]])
        return httpx.Response(404)

    @staticmethod
    def _full(gid: str, mime: Any, internal: int) -> dict[str, Any]:
        body = base64.urlsafe_b64encode(mime.get_payload(decode=True)).decode()
        return {
            "id": gid, "threadId": "t1", "internalDate": str(internal),
            "payload": {"mimeType": "multipart/alternative",
                        "headers": [{"name": k, "value": str(v)} for k, v in mime.items()],
                        "parts": [{"mimeType": "text/plain", "body": {"data": body}}]},
        }  # fmt: skip


def _hdr(full: dict[str, Any], name: str) -> str:
    return str(next(h["value"] for h in full["payload"]["headers"] if h["name"] == name))


@pytest.fixture
def gmail() -> tuple[GmailProvider, GmailFake]:
    fake = GmailFake()
    http = httpx.Client(transport=httpx.MockTransport(fake.handler))
    p = GmailProvider(client_id="c", client_secret="s", refresh_token="r",
                      address="procurement@selam.example", http=http)  # fmt: skip
    return p, fake


def test_gmail_send_reply_and_list(gmail: tuple[GmailProvider, GmailFake]) -> None:
    p, fake = gmail
    sent = p.send(OutgoingMail("procurement@selam.example", "orders@fikir.example",
                               "Purchase order [PO-1]", "Please supply", idempotency_key="po:1"))  # fmt: skip
    assert sent.thread_id == "t1" and sent.message_id.endswith("@selam.example>")
    mime = fake.sent[0]["mime"]
    assert mime["Subject"] == "Purchase order [PO-1]" and mime["Message-ID"] == sent.message_id
    p.send(OutgoingMail("procurement@selam.example", "orders@fikir.example", "Re: x", "more",
                        thread_id="t1", in_reply_to=sent.message_id))  # fmt: skip
    assert (
        fake.sent[1]["threadId"] == "t1" and fake.sent[1]["mime"]["In-Reply-To"] == sent.message_id
    )
    assert fake.token_calls == 1  # token reused

    msgs, cursor = p.list_new("orders@fikir.example", None)
    assert [m.subject for m in msgs] == ["Purchase order [PO-1]", "Re: x"]
    assert msgs[0].body.strip() == "Please supply" and cursor is not None
    again, cursor2 = p.list_new("orders@fikir.example", cursor)
    assert again == [] and cursor2 == cursor


def test_gmail_send_is_idempotent(gmail: tuple[GmailProvider, GmailFake]) -> None:
    p, fake = gmail
    mail = OutgoingMail("procurement@selam.example", "a@b.example", "S", "B", idempotency_key="k1")
    first = p.send(mail)
    second = p.send(mail)
    assert len(fake.sent) == 1 and second.message_id == first.message_id


# ---------------------------------------------------------- weather and holidays


def mock_json(routes: dict[str, Any], calls: list[str]) -> httpx.Client:
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        for prefix, body in routes.items():
            if str(req.url).startswith(prefix):
                return httpx.Response(200, json=body)
        return httpx.Response(503)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_open_meteo_forecast_and_cache(tmp_path: Path) -> None:
    calls: list[str] = []
    http = mock_json({"https://api.open-meteo.com": load("open_meteo_bole.json")}, calls)
    om = OpenMeteo(CachedJSON(http, tmp_path))
    days = om.forecast(9.0105, 38.7613)
    assert len(days) == 14 and days[0].day == date(2026, 12, 18)
    assert all(d.temp_max_c >= d.temp_min_c and d.precip_mm >= 0 for d in days)
    assert "latitude=9.0105" in calls[0] and "timezone=Africa%2FAddis_Ababa" in calls[0]
    om.forecast(9.0105, 38.7613)
    assert len(calls) == 1  # second call served from the disk cache


def test_stale_cache_is_used_when_the_api_is_down(tmp_path: Path) -> None:
    calls: list[str] = []
    good = CachedJSON(
        mock_json({"https://date.nager.at": load("nager_et_2027.json")}, calls), tmp_path
    )
    NagerDate(good).holidays(2027)
    down = CachedJSON(mock_json({}, calls), tmp_path)
    # ttl 0 forces a refresh, which fails: the stale copy is returned
    data = down.get("https://date.nager.at/api/v3/PublicHolidays/2027/ET", ttl_s=0)
    assert isinstance(data, list) and data
    with pytest.raises(httpx.HTTPError):
        CachedJSON(mock_json({}, calls), tmp_path / "empty").get("https://x.example/y", ttl_s=0)


def test_nager_holidays_for_ethiopia(tmp_path: Path) -> None:
    calls: list[str] = []
    http = mock_json({"https://date.nager.at": load("nager_et_2027.json")}, calls)
    hs = NagerDate(CachedJSON(http, tmp_path)).holidays(2027)
    names = {h.name for h in hs}
    assert {"Christmas Day (Orthodox)", "Meskel (Orthodox)", "Enkutatash"} <= names
    assert next(h for h in hs if h.name == "Enkutatash").day == date(2027, 9, 11)
    assert calls[0].endswith("/PublicHolidays/2027/ET")
