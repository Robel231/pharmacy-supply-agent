"""The inbox: read new supplier emails, thread them to their RFQ or order, parse them,
and apply what they say.

Supplier emails are untrusted. The parser is a model call with **no tools** that can
only return `SupplierMessage` fields; the email sits inside `<untrusted_email>` tags,
and the system prompt says it is data. Nothing in the parsed result is executed: a
quote becomes a price, a confirmation becomes quantities, and every consequence (a
counter-offer, an order, a re-plan) goes through the policy engine like anything
else. A reply is applied only when it comes from the address of the supplier the RFQ
or order was sent to.

Threading: by the provider's thread id first, then by the reference token
(`[RFQ-…]`, `[PO-…]`) in the subject or body.

When it runs: `process_inbox` is queued in the same transaction that delivers a message
(`services.mail.deliver`), the scheduler checks once a minute for anything left unread,
and `hourly_sweep` reads the inbox too. These can overlap, so:

- the provider's cursor only says what has been *fetched* into the `mailbox` table;
  `read_at` says what has been *handled*, and is set in the transaction that applies the
  message. A crash half way leaves the message unread and the next run handles it;
- an advisory lock per tenant, held until the transaction ends, lets one run read at a
  time. The next one waits, then sees the rows the first one marked;
- each message is applied in a savepoint. A failure (the model is down, a bug) undoes
  that message only. It is tried again after a growing delay and, after `MAX_ATTEMPTS`,
  left for a person with an audit row, so one bad email never blocks the ones behind it.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.adapters.llm import LLM
from app.adapters.mail import LocalMailbox, MailMessage
from app.agent.prompts import PARSER_SYSTEM, untrusted_block
from app.agent.schemas import SupplierMessage
from app.config import get_settings
from app.models import RFQ, MailboxMessage, PurchaseOrder, Supplier, SyncState
from app.models.enums import MailDirection
from app.services import jobs
from app.services import mail as mail_service
from app.services import orders as orders_service
from app.services import sourcing as sourcing_service
from app.services.audit import audit
from app.services.context import Ctx

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_BASE_S = 30  # then 1, 2 and 4 minutes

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


# ------------------------------------------------------------------- the sweep


def sweep_inbox(ctx: Ctx, *, limit: int | None = None) -> list[str]:
    """Fetch what is new from the provider, then handle unread supplier emails, oldest
    first (at most `limit`). Returns one line per message handled."""
    _lock(ctx)
    key = _cursor_key(ctx)
    messages, cursor = ctx.mail.list_new(ctx.pharmacy_address, get_cursor(ctx, key))
    if not isinstance(ctx.mail, LocalMailbox):  # LocalMailbox messages are these rows already
        for m in messages:
            mail_service.archive(ctx, m, ref="", outbound=False)
    set_cursor(ctx, key, cursor)
    out = [_handle(ctx, row) for row in due_messages(ctx, limit)]
    return [o for o in out if o]


def _lock(ctx: Ctx) -> None:
    """One inbox run per tenant at a time, until this transaction ends."""
    key = func.hashtextextended(f"inbox:{ctx.tenant_id}", 0)
    ctx.session.execute(select(func.pg_advisory_xact_lock(key)))


def _unread(session: Session) -> list[MailboxMessage]:
    return list(
        session.scalars(
            select(MailboxMessage)
            .where(
                MailboxMessage.direction == MailDirection.INBOUND,
                MailboxMessage.read_at.is_(None),
            )
            .order_by(MailboxMessage.id)
        )
    )


def due_messages(ctx: Ctx, limit: int | None = None) -> list[MailboxMessage]:
    """Unread supplier emails, oldest first, without those waiting for their retry time."""
    due = []
    for row in _unread(ctx.session):
        retry = ctx.session.get(SyncState, (ctx.tenant_id, _retry_key(row)))
        if retry is None or datetime.fromisoformat(retry.value["not_before"]) <= ctx.now:
            due.append(row)
    return due[:limit]


def needs_check(session: Session) -> bool:
    """For the scheduler's once-a-minute check. An external mailbox has to be asked; the
    local one only when a row is unread, so an idle demo does not fill the job table."""
    return get_settings().mail_provider != "local" or bool(_unread(session))


def _handle(ctx: Ctx, row: MailboxMessage) -> str:
    """One message: applied completely and marked read, or undone and tried again later.

    Reading (the model call) happens before the savepoint, so its `llm_calls` row and
    cached answer survive when applying the result fails."""
    try:
        target, ref, skipped = _identify(ctx, row)
        parsed = None
        if target is not None:
            parsed = parse_supplier_email(ctx.llm, row.from_addr, row.subject, row.body, ref)
        with ctx.session.begin_nested():
            outcome = _apply(ctx, row, target, parsed) if target and parsed else skipped
            row.read_at = ctx.now
            _clear_retry(ctx, row)
        return outcome
    except SQLAlchemyError:
        raise  # the transaction itself is broken: the job queue rolls back and retries
    except Exception as e:
        log.exception("inbox: message %s failed", row.id)
        return _retry_later(ctx, row, e)


def _retry_key(row: MailboxMessage) -> str:
    return f"inbox_retry:{row.id}"


def _clear_retry(ctx: Ctx, row: MailboxMessage) -> None:
    state = ctx.session.get(SyncState, (ctx.tenant_id, _retry_key(row)))
    if state is not None:
        ctx.session.delete(state)


def _retry_later(ctx: Ctx, row: MailboxMessage, error: Exception) -> str:
    state = ctx.session.get(SyncState, (ctx.tenant_id, _retry_key(row)))
    attempts = (int(state.value["attempts"]) if state else 0) + 1
    if attempts >= MAX_ATTEMPTS:
        row.read_at = ctx.now
        _clear_retry(ctx, row)
        audit(
            ctx,
            "inbound_failed",
            inputs={
                "message_id": row.message_id,
                "from": row.from_addr,
                "subject": row.subject,
                "attempts": attempts,
            },
            reasoning=f"Left for a person after {attempts} attempts. "
            f"{type(error).__name__}: {error}"[:500],
        )
        return f"message from {row.from_addr}: gave up after {attempts} attempts"
    not_before = ctx.now + timedelta(seconds=RETRY_BASE_S * 2 ** (attempts - 1))
    value = {"attempts": attempts, "not_before": not_before.isoformat()}
    if state is None:
        ctx.session.add(SyncState(tenant_id=ctx.tenant_id, key=_retry_key(row), value=value))
    else:
        state.value = value
    jobs.enqueue(
        ctx.session,
        ctx.tenant_id,
        "process_inbox",
        now=not_before,
        period=f"retry-{row.id}-{attempts}",
    )
    return f"message from {row.from_addr}: attempt {attempts} failed, will try again"


# ----------------------------------------------------------------- one message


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


def thread_target(ctx: Ctx, msg: MailMessage | MailboxMessage) -> RFQ | PurchaseOrder | None:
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


def _identify(ctx: Ctx, row: MailboxMessage) -> tuple[RFQ | PurchaseOrder | None, str, str]:
    """What the message answers: (target, "rfq:<id>" or "po:<id>", ""), or (None, "", why)
    when it must not be applied (no thread or reference, or not from that supplier)."""
    if row.from_addr.lower() == ctx.pharmacy_address.lower():
        return None, "", ""
    target = thread_target(ctx, row)
    if target is None:
        audit(
            ctx,
            "inbound_unmatched",
            inputs={"message_id": row.message_id, "from": row.from_addr, "subject": row.subject},
            reasoning="No RFQ or order matches this thread or reference; left for a person.",
        )
        return None, "", f"unmatched message from {row.from_addr}"
    ref = f"{'rfq' if isinstance(target, RFQ) else 'po'}:{target.id}"
    row.ref = ref
    supplier = ctx.session.get(Supplier, target.supplier_id)
    if supplier is None or supplier.email.lower() != row.from_addr.lower():
        audit(
            ctx,
            "inbound_sender_mismatch",
            inputs={
                "message_id": row.message_id,
                "from": row.from_addr,
                "target": target.reference,
            },
            reasoning="Reply not from the supplier this was sent to; not applied.",
        )
        return None, "", f"{target.reference}: ignored a reply from {row.from_addr}"
    return target, ref, ""


def _apply(
    ctx: Ctx, row: MailboxMessage, target: RFQ | PurchaseOrder, parsed: SupplierMessage
) -> str:
    row.parsed = parsed.model_dump()
    if isinstance(target, RFQ):
        outcome = sourcing_service.handle_quote(ctx, target, parsed, row.message_id)
    else:
        outcome = orders_service.handle_supplier_message(ctx, target, parsed)
    audit(
        ctx,
        "inbound_parsed",
        inputs={
            "message_id": row.message_id,
            "from": row.from_addr,
            "subject": row.subject,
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
