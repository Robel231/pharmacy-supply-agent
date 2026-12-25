"""Writing and sending the agent's emails.

The agent model writes each email from a facts block (it never chooses a number), and
code checks the draft before anyone sees it: the reference token must be in the
subject, and the text must not name another supplier. Every message, whatever the
provider, is also kept in the `mailbox` table so orders and RFQs show their thread.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from app.adapters.llm import Usage
from app.adapters.mail import LocalMailbox, MailMessage, OutgoingMail
from app.agent.prompts import WRITER_SYSTEM, facts_block
from app.agent.schemas import EmailDraft
from app.models import MailboxMessage, Supplier
from app.models.enums import MailDirection
from app.services import jobs
from app.services.context import Ctx


def write_email(
    ctx: Ctx, purpose: str, facts: dict[str, Any], ref: str
) -> tuple[EmailDraft, Usage]:
    facts = {"pharmacy_name": ctx.tenant_name, "sender_name": "Procurement office", **facts}
    out = ctx.llm.structured(
        purpose=purpose,
        tier="agent",
        system=WRITER_SYSTEM,
        prompt=facts_block(facts) + "\nWrite the email.",
        schema=EmailDraft,
        ref=ref,
    )
    draft = out.value
    token = f"[{facts.get('reference', '')}]"
    if facts.get("reference") and token not in draft.subject:
        draft = EmailDraft(subject=f"{draft.subject} {token}".strip(), body=draft.body)
    return draft, out.usage


def other_supplier_names(ctx: Ctx, supplier_id: int) -> list[str]:
    return list(ctx.session.scalars(select(Supplier.name).where(Supplier.id != supplier_id)))


def names_another_supplier(text: str, names: list[str]) -> list[str]:
    """Other suppliers named in a draft: the full name, or its first word when that is
    distinctive (e.g. "Birhan" for "Birhan Wholesale Pharma")."""
    low = text.lower()
    hits: list[str] = []
    for name in names:
        first = name.split()[0].lower()
        if name.lower() in low or (len(first) >= 4 and re.search(rf"\b{re.escape(first)}\b", low)):
            hits.append(name)
    return hits


def send(
    ctx: Ctx,
    *,
    to: str,
    subject: str,
    body: str,
    ref: str,
    key: str,
    thread_id: str | None = None,
    in_reply_to: str | None = None,
    from_addr: str | None = None,
) -> MailMessage:
    """Send through the tenant's provider (idempotent per `key`) and keep a copy."""
    mail = OutgoingMail(
        from_addr=from_addr or ctx.pharmacy_address,
        to_addr=to,
        subject=subject,
        body=body,
        thread_id=thread_id,
        in_reply_to=in_reply_to,
        idempotency_key=key,
        ref=ref,
    )
    if isinstance(ctx.mail, LocalMailbox):
        return ctx.mail.send(mail, at=ctx.now)
    msg = ctx.mail.send(mail)
    archive(ctx, msg, ref=ref, outbound=True)
    return msg


def deliver(ctx: Ctx, mail: OutgoingMail) -> MailMessage:
    """A message lands in the pharmacy's LocalMailbox: store it and, in the same
    transaction, queue the job that reads it, so a worker picks the reply up within
    seconds. The job key is the message, so delivering twice queues once."""
    msg = LocalMailbox(ctx.session, ctx.tenant_id, ctx.pharmacy_address).send(mail, at=ctx.now)
    jobs.enqueue(ctx.session, ctx.tenant_id, "process_inbox", period=f"mail-{msg.provider_id}")
    return msg


def archive(ctx: Ctx, msg: MailMessage, *, ref: str, outbound: bool) -> MailboxMessage:
    """Keep a provider message in the `mailbox` table (once per Message-ID)."""
    row = ctx.session.scalar(
        select(MailboxMessage).where(MailboxMessage.message_id == msg.message_id)
    )
    if row is not None:
        return row
    row = MailboxMessage(
        tenant_id=ctx.tenant_id,
        mailbox=msg.to_addr,
        direction=MailDirection.OUTBOUND if outbound else MailDirection.INBOUND,
        from_addr=msg.from_addr,
        to_addr=msg.to_addr,
        subject=msg.subject,
        body=msg.body,
        message_id=msg.message_id,
        thread_id=msg.thread_id,
        in_reply_to=msg.in_reply_to,
        ref=ref,
        created_at=msg.sent_at,
    )
    ctx.session.add(row)
    ctx.session.flush()
    return row
