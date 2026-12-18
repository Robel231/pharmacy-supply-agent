"""LocalMailbox: a mailbox in Postgres (`mailbox` table), so the whole demo, the
supplier simulator and the tests run without Google.

Each message is one row, filed under the recipient's address (`mailbox`). The cursor
for `list_new` is the last row id seen. Sending with an idempotency key uses a
deterministic Message-ID, and a second send returns the first message.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.mail.types import MailMessage, OutgoingMail, message_id_for
from app.models import MailboxMessage
from app.models.enums import MailDirection
from app.timeutil import now_utc


class LocalMailbox:
    name = "local"

    def __init__(self, session: Session, tenant_id: uuid.UUID, pharmacy_address: str) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.pharmacy_address = pharmacy_address.lower()

    def send(self, mail: OutgoingMail, *, at: datetime | None = None) -> MailMessage:
        mid = (
            message_id_for(f"{self.tenant_id}:{mail.idempotency_key}")
            if mail.idempotency_key
            else f"<{uuid.uuid4().hex}@pharmacy-agent.local>"
        )
        existing = self.session.scalar(
            select(MailboxMessage).where(MailboxMessage.message_id == mid)
        )
        if existing is not None:
            return to_message(existing)
        row = MailboxMessage(
            tenant_id=self.tenant_id,
            mailbox=mail.to_addr.lower(),
            direction=(
                MailDirection.OUTBOUND
                if mail.from_addr.lower() == self.pharmacy_address
                else MailDirection.INBOUND
            ),
            from_addr=mail.from_addr.lower(),
            to_addr=mail.to_addr.lower(),
            subject=mail.subject,
            body=mail.body,
            message_id=mid,
            thread_id=mail.thread_id or mid,
            in_reply_to=mail.in_reply_to,
            ref=mail.ref,
            created_at=at or now_utc(),
        )
        self.session.add(row)
        self.session.flush()
        return to_message(row)

    def list_new(self, address: str, cursor: str | None) -> tuple[list[MailMessage], str | None]:
        after = int(cursor) if cursor else 0
        rows = list(
            self.session.scalars(
                select(MailboxMessage)
                .where(MailboxMessage.mailbox == address.lower(), MailboxMessage.id > after)
                .order_by(MailboxMessage.id)
            )
        )
        new_cursor = str(rows[-1].id) if rows else cursor
        return [to_message(r) for r in rows], new_cursor


def to_message(row: MailboxMessage) -> MailMessage:
    return MailMessage(
        message_id=row.message_id,
        thread_id=row.thread_id,
        from_addr=row.from_addr,
        to_addr=row.to_addr,
        subject=row.subject,
        body=row.body,
        sent_at=row.created_at,
        in_reply_to=row.in_reply_to,
        provider_id=str(row.id),
    )
