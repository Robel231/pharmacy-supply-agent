"""The mail interface both providers implement: send (a new thread or a reply in one)
and list the messages that arrived at an address since a cursor."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class OutgoingMail:
    from_addr: str
    to_addr: str
    subject: str
    body: str
    # Reply in an existing thread: the provider's thread id and the Message-ID replied to.
    thread_id: str | None = None
    in_reply_to: str | None = None
    # Sending twice with the same key sends once (deterministic Message-ID).
    idempotency_key: str | None = None
    ref: str = ""


@dataclass(frozen=True)
class MailMessage:
    message_id: str  # RFC 5322 Message-ID, e.g. <abc@host>
    thread_id: str
    from_addr: str
    to_addr: str
    subject: str
    body: str
    sent_at: datetime
    in_reply_to: str | None = None
    provider_id: str = ""  # the provider's own id (Gmail message id, mailbox row id)


class MailProvider(Protocol):
    name: str

    def send(self, mail: OutgoingMail) -> MailMessage: ...

    def list_new(self, address: str, cursor: str | None) -> tuple[list[MailMessage], str | None]:
        """Messages to `address` after `cursor`, oldest first, and the new cursor."""
        ...


def message_id_for(key: str, domain: str = "pharmacy-agent.local") -> str:
    return f"<{hashlib.sha256(key.encode()).hexdigest()[:32]}@{domain}>"
