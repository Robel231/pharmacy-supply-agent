"""The inbox sweep: read new supplier emails, thread them to their RFQ or order, parse
them, and apply what they say.

Supplier emails are untrusted. The parser is a model call with **no tools** that can
only return `SupplierMessage` fields; the email sits inside `<untrusted_email>` tags,
and the system prompt says it is data. Nothing in the parsed result is executed: a
quote becomes a price, a confirmation becomes quantities, and every consequence (a
counter-offer, an order, a re-plan) goes through the policy engine like anything
else. A reply is applied only when it comes from the address of the supplier the RFQ
or order was sent to.

Threading: by the provider's thread id first, then by the reference token
(`[RFQ-…]`, `[PO-…]`) in the subject or body.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.adapters.llm import LLM, LLMError
from app.adapters.mail import LocalMailbox, MailMessage
from app.agent.prompts import PARSER_SYSTEM, untrusted_block
from app.agent.schemas import SupplierMessage
from app.models import RFQ, MailboxMessage, PurchaseOrder, Supplier, SyncState
from app.services import mail as mail_service
from app.services import orders as orders_service
from app.services import sourcing as sourcing_service
from app.services.audit import audit
from app.services.context import Ctx

REF = re.compile(r"\b((?:RFQ|PO)-\d{6}-\d{3}(?:-\d+)?)\b")


def _cursor_key(ctx: Ctx) -> str:
    return f"inbox:{ctx.mail.name}:{ctx.pharmacy_address}"


def get_cursor(ctx: Ctx, key: str) -> str | None:
    row = ctx.session.get(SyncState, (ctx.tenant_id, key))
    return str(row.value.get("cursor")) if row and row.value.get("cursor") is not None else None


def set_cursor(ctx: Ctx, key: str, cursor: str | None) -> None:
    ctx.session.execute(
        pg_insert(SyncState)
        .values(tenant_id=ctx.tenant_id, key=key, value={"cursor": cursor})
        .on_conflict_do_update(
            index_elements=["tenant_id", "key"], set_={"value": {"cursor": cursor}}
        )
    )


def sweep_inbox(ctx: Ctx) -> list[str]:
    key = _cursor_key(ctx)
    messages, cursor = ctx.mail.list_new(ctx.pharmacy_address, get_cursor(ctx, key))
    out = [process_message(ctx, m) for m in messages]
    set_cursor(ctx, key, cursor)
    return [o for o in out if o]


def parse_supplier_email(
    llm: LLM, from_addr: str, subject: str, body: str, ref: str = ""
) -> SupplierMessage:
    """The only model call that reads a supplier email: fast tier, no tools, output
    validated against `SupplierMessage`; the body sits in an untrusted block."""
    prompt = (
        f"From: {from_addr}\nSubject: {subject}\n\n"
        + untrusted_block(body)
        + "\nExtract the fields."
    )
    out = llm.structured(
        purpose="parse.supplier_message",
        tier="fast",
        system=PARSER_SYSTEM,
        prompt=prompt,
        schema=SupplierMessage,
        ref=ref,
        temperature=0.0,
    )
    return out.value


def parse_message(ctx: Ctx, msg: MailMessage, ref: str) -> SupplierMessage:
    return parse_supplier_email(ctx.llm, msg.from_addr, msg.subject, msg.body, ref)


def thread_target(ctx: Ctx, msg: MailMessage) -> RFQ | PurchaseOrder | None:
    if msg.thread_id:
        rfq = ctx.session.scalar(select(RFQ).where(RFQ.thread_id == msg.thread_id))
        if rfq is not None:
            return rfq
        po = ctx.session.scalar(
            select(PurchaseOrder).where(PurchaseOrder.thread_id == msg.thread_id)
        )
        if po is not None:
            return po
    m = REF.search(msg.subject) or REF.search(msg.body)
    if m:
        ref = m.group(1)
        if ref.startswith("RFQ"):
            return ctx.session.scalar(select(RFQ).where(RFQ.reference == ref))
        return ctx.session.scalar(select(PurchaseOrder).where(PurchaseOrder.reference == ref))
    return None


def process_message(ctx: Ctx, msg: MailMessage) -> str:
    row = ctx.session.scalar(
        select(MailboxMessage).where(MailboxMessage.message_id == msg.message_id)
    )
    if row is None and not isinstance(ctx.mail, LocalMailbox):
        row = mail_service.archive(ctx, msg, ref="", outbound=False)
    if row is None or row.read_at is not None:
        return ""
    row.read_at = ctx.now
    if msg.from_addr.lower() == ctx.pharmacy_address.lower():
        return ""
    target = thread_target(ctx, msg)
    if target is None:
        audit(
            ctx,
            "inbound_unmatched",
            inputs={"message_id": msg.message_id, "from": msg.from_addr, "subject": msg.subject},
            reasoning="No RFQ or order matches this thread or reference; left for a person.",
        )
        return f"unmatched message from {msg.from_addr}"
    kind = "rfq" if isinstance(target, RFQ) else "po"
    ref = f"{kind}:{target.id}"
    row.ref = ref
    supplier = ctx.session.get(Supplier, target.supplier_id)
    if supplier is None or supplier.email.lower() != msg.from_addr.lower():
        audit(
            ctx,
            "inbound_sender_mismatch",
            inputs={
                "message_id": msg.message_id,
                "from": msg.from_addr,
                "target": target.reference,
            },
            reasoning="Reply not from the supplier this was sent to; not applied.",
        )
        return f"{target.reference}: ignored a reply from {msg.from_addr}"
    try:
        parsed = parse_message(ctx, msg, ref)
    except LLMError as e:
        audit(
            ctx,
            "inbound_parse_failed",
            inputs={"message_id": msg.message_id, "target": target.reference},
            reasoning=str(e)[:500],
        )
        return f"{target.reference}: could not parse the reply"
    row.parsed = parsed.model_dump()
    if isinstance(target, RFQ):
        outcome = sourcing_service.handle_quote(ctx, target, parsed, msg.message_id)
    else:
        outcome = orders_service.handle_supplier_message(ctx, target, parsed)
    audit(
        ctx,
        "inbound_parsed",
        inputs={
            "message_id": msg.message_id,
            "from": msg.from_addr,
            "subject": msg.subject,
            "target": target.reference,
            "kind": parsed.kind,
            "lines": len(parsed.lines),
            "parser_notes": parsed.notes,
            "parser_tools": [],
        },
        reasoning=outcome,
        tool_calls=[],
    )
    return outcome
