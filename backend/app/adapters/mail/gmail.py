"""GmailProvider: the Gmail REST API over httpx, authorised with an OAuth refresh token.

- Access tokens come from `https://oauth2.googleapis.com/token` (refresh-token grant)
  and are reused until a minute before they expire.
- `send` builds a MIME message with a deterministic Message-ID when an idempotency key
  is given. Before sending it searches `rfc822msgid:` for that id, so a retry after a
  crash between "sent" and "recorded" does not send twice. Replies carry
  `In-Reply-To`/`References` and Gmail's `threadId`.
- `list_new` searches `to:<address> after:<epoch>` (the cursor is the internal date in
  milliseconds of the newest message seen) and reads each message's text/plain part.
"""

from __future__ import annotations

import base64
import time
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formatdate, parseaddr
from typing import Any

import httpx

from app.adapters.mail.types import MailMessage, OutgoingMail, message_id_for

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailError(RuntimeError):
    pass


class GmailProvider:
    name = "gmail"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        address: str,
        http: httpx.Client | None = None,
    ) -> None:
        if not (client_id and client_secret and refresh_token and address):
            raise GmailError("Gmail needs GMAIL_CLIENT_ID, _SECRET, _REFRESH_TOKEN and _ADDRESS")
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.address = address
        self.http = http or httpx.Client(timeout=30.0)
        self._token: str | None = None
        self._token_exp = 0.0

    # ----------------------------------------------------------------- plumbing
    def _access_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        r = self.http.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
            },
        )
        if r.status_code != 200:
            raise GmailError(f"token refresh failed: {r.status_code} {r.text[:200]}")
        body = r.json()
        self._token = str(body["access_token"])
        self._token_exp = time.time() + float(body.get("expires_in", 3600))
        return self._token

    def _req(self, method: str, path: str, **kw: Any) -> dict[str, Any]:
        r = self.http.request(
            method,
            f"{API}{path}",
            headers={"Authorization": f"Bearer {self._access_token()}"},
            **kw,
        )
        if r.status_code >= 400:
            raise GmailError(f"gmail {method} {path}: {r.status_code} {r.text[:200]}")
        data = r.json() if r.content else {}
        return data if isinstance(data, dict) else {}

    # ---------------------------------------------------------------------- API
    def send(self, mail: OutgoingMail) -> MailMessage:
        domain = self.address.split("@")[-1]
        mid = (
            message_id_for(mail.idempotency_key, domain)
            if mail.idempotency_key
            else message_id_for(f"{time.time_ns()}:{mail.to_addr}", domain)
        )
        if mail.idempotency_key:
            found = self._req("GET", "/messages", params={"q": f"rfc822msgid:{mid}"})
            for m in found.get("messages", []):
                return self._get(str(m["id"]))
        msg = EmailMessage()
        msg["From"] = mail.from_addr or self.address
        msg["To"] = mail.to_addr
        msg["Subject"] = mail.subject
        msg["Message-ID"] = mid
        msg["Date"] = formatdate(localtime=False)
        if mail.in_reply_to:
            msg["In-Reply-To"] = mail.in_reply_to
            msg["References"] = mail.in_reply_to
        msg.set_content(mail.body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        payload: dict[str, Any] = {"raw": raw}
        if mail.thread_id:
            payload["threadId"] = mail.thread_id
        sent = self._req("POST", "/messages/send", json=payload)
        return MailMessage(
            message_id=mid,
            thread_id=str(sent.get("threadId", "")),
            from_addr=(mail.from_addr or self.address).lower(),
            to_addr=mail.to_addr.lower(),
            subject=mail.subject,
            body=mail.body,
            sent_at=datetime.now(UTC),
            in_reply_to=mail.in_reply_to,
            provider_id=str(sent.get("id", "")),
        )

    def list_new(self, address: str, cursor: str | None) -> tuple[list[MailMessage], str | None]:
        after_ms = int(cursor) if cursor else 0
        q = f"to:{address}" + (f" after:{after_ms // 1000}" if after_ms else " newer_than:7d")
        listing = self._req("GET", "/messages", params={"q": q, "maxResults": 100})
        out: list[tuple[int, MailMessage]] = []
        for m in listing.get("messages", []):
            full = self._req("GET", f"/messages/{m['id']}", params={"format": "full"})
            internal = int(full.get("internalDate", 0))
            if internal <= after_ms:
                continue
            out.append((internal, _parse(full)))
        out.sort(key=lambda x: x[0])
        new_cursor = str(out[-1][0]) if out else cursor
        return [m for _, m in out], new_cursor

    def _get(self, gmail_id: str) -> MailMessage:
        return _parse(self._req("GET", f"/messages/{gmail_id}", params={"format": "full"}))


def _parse(full: dict[str, Any]) -> MailMessage:
    payload = full.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    internal = int(full.get("internalDate", 0))
    return MailMessage(
        message_id=headers.get("message-id", f"<{full.get('id')}@gmail>"),
        thread_id=str(full.get("threadId", "")),
        from_addr=parseaddr(headers.get("from", ""))[1].lower(),
        to_addr=parseaddr(headers.get("to", ""))[1].lower(),
        subject=headers.get("subject", ""),
        body=_text_body(payload),
        sent_at=datetime.fromtimestamp(internal / 1000, UTC),
        in_reply_to=headers.get("in-reply-to"),
        provider_id=str(full.get("id", "")),
    )


def _text_body(part: dict[str, Any]) -> str:
    mime = part.get("mimeType", "")
    data = part.get("body", {}).get("data")
    if mime == "text/plain" and data:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    for sub in part.get("parts", []) or []:
        text = _text_body(sub)
        if text:
            return text
    return ""
