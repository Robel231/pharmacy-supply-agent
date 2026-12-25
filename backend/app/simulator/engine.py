"""The supplier simulator: answers the pharmacy's RFQs, counter-offers, purchase orders
and follow-ups as the six seeded supplier personas, through LocalMailbox.

It plays the other side of the table, so it is allowed what the agent is not: it reads
the RFQ, order and counter-offer behind an email from the database (by thread or
reference token) instead of parsing the email, and decides numbers itself from its
persona. The reply text is written by the model (`simulator.reply`) from those facts,
then mailed into the pharmacy's inbox, where the agent must parse it like any other
supplier email. Its model calls are not logged in `llm_calls` (they are not the
pharmacy's cost).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from app.adapters.llm import LLM, MemoryRecorder
from app.adapters.mail import LocalMailbox, MailMessage, OutgoingMail, to_message
from app.agent.prompts import SIMULATOR_SYSTEM, facts_block
from app.agent.schemas import EmailDraft, etb
from app.models import (
    RFQ,
    Action,
    MailboxMessage,
    POLine,
    Product,
    PurchaseOrder,
    Quote,
    RFQLine,
    Supplier,
    SupplierProduct,
)
from app.models.enums import ActionKind, ActionStatus, POStatus, RFQStatus
from app.services import mail as mail_service
from app.services.context import Ctx, default_backend, model_config
from app.services.inbox import get_cursor, set_cursor, thread_target
from app.simulator.personas import PERSONAS, Persona, injection_text
from app.timeutil import EAT

MISSED_WINDOW = timedelta(hours=1)


@dataclass(frozen=True)
class SimConfig:
    base_delay_s: float = 60.0  # a persona's reply delay is this times its factor
    silent: frozenset[str] = field(default_factory=frozenset)  # emails that never reply


def simulator_llm() -> LLM:
    return LLM(default_backend(), model_config(), MemoryRecorder())


def _rng(msg: MailMessage, *parts: object) -> random.Random:
    return random.Random(":".join([msg.message_id, *map(str, parts)]))


def _catalogue(ctx: Ctx, supplier_id: int) -> dict[int, SupplierProduct]:
    return {
        sp.product_id: sp
        for sp in ctx.session.scalars(
            select(SupplierProduct).where(SupplierProduct.supplier_id == supplier_id)
        )
    }


def _names(ctx: Ctx, pids: list[int]) -> dict[int, str]:
    return {p.id: p.name for p in ctx.session.scalars(select(Product).where(Product.id.in_(pids)))}


def quote_facts(
    ctx: Ctx, rfq: RFQ, supplier: Supplier, persona: Persona, msg: MailMessage
) -> dict[str, Any] | None:
    today = ctx.now.astimezone(EAT).date()
    cat = _catalogue(ctx, supplier.id)
    lines = list(ctx.session.scalars(select(RFQLine).where(RFQLine.rfq_id == rfq.id)))
    names = _names(ctx, [ln.product_id for ln in lines])
    out = []
    for ln in lines:
        sp = cat.get(ln.product_id)
        if sp is None:
            continue
        r = _rng(msg, ln.product_id)
        price = round(sp.price_per_pack * r.uniform(*persona.price_factor))
        asked = max(1, math.ceil(ln.qty_packs * ln.pack_size / sp.pack_size))
        available = max(1, math.floor(asked * r.uniform(*persona.available_share)))
        expiry = today + timedelta(days=r.randint(*persona.expiry_days))
        out.append(
            {
                "product": names[ln.product_id],
                "price_per_pack": etb(price),
                "pack_size": sp.pack_size,
                "qty_available_packs": available,
                "lead_time_days": r.randint(*persona.lead_days),
                "batch_expiry": expiry.isoformat(),
            }
        )
    if not out:
        return None
    return {
        "kind": "quote",
        "reference": rfq.reference,
        "supplier_name": supplier.name,
        "lines": out,
        "valid_until": (today + timedelta(days=7)).isoformat(),
    }


def revised_quote_facts(
    ctx: Ctx, rfq: RFQ, supplier: Supplier, persona: Persona
) -> dict[str, Any] | None:
    counter = ctx.session.scalar(
        select(Action)
        .where(
            Action.kind == ActionKind.COUNTER_OFFER,
            Action.status == ActionStatus.EXECUTED,
            Action.payload["rfq_id"].as_integer() == rfq.id,
        )
        .order_by(Action.id.desc())
        .limit(1)
    )
    if counter is None:
        return None
    cat = _catalogue(ctx, supplier.id)
    names = _names(ctx, [int(x["product_id"]) for x in counter.payload["lines"]])
    today = ctx.now.astimezone(EAT).date()
    out = []
    for x in counter.payload["lines"]:
        pid = int(x["product_id"])
        sp, q = cat.get(pid), ctx.session.get(Quote, int(x["quote_id"]))
        if sp is None or q is None:
            continue
        floor = round(sp.price_per_pack * persona.floor_factor)
        price = min(int(x["quoted_price_per_pack"]), max(int(x["target_price_per_pack"]), floor))
        out.append(
            {
                "product": names[pid],
                "price_per_pack": etb(price),
                "pack_size": q.pack_size,
                "qty_available_packs": q.qty_available_packs,
                "lead_time_days": q.lead_time_days,
                "batch_expiry": q.batch_expiry.isoformat() if q.batch_expiry else None,
            }
        )
    if not out:
        return None
    return {
        "kind": "revised_quote",
        "reference": rfq.reference,
        "supplier_name": supplier.name,
        "lines": out,
        "valid_until": (today + timedelta(days=7)).isoformat(),
    }


def confirmation_facts(
    ctx: Ctx, po: PurchaseOrder, supplier: Supplier, persona: Persona, msg: MailMessage
) -> dict[str, Any]:
    lines = list(ctx.session.scalars(select(POLine).where(POLine.po_id == po.id)))
    names = _names(ctx, [ln.product_id for ln in lines])
    out = []
    for ln in lines:
        share = _rng(msg, ln.product_id).uniform(*persona.confirm_share)
        if share >= 1.0:
            confirmed = ln.packs
        else:  # short, but at least one pack when more than one was ordered
            confirmed = min(ln.packs - 1, max(1, math.floor(ln.packs * share)))
        out.append(
            {
                "product": names[ln.product_id],
                "confirmed_packs": confirmed,
                "ordered_packs": ln.packs,
            }
        )
    lead = _rng(msg, "lead").randint(*persona.lead_days)
    return {
        "kind": "confirmation",
        "reference": po.reference,
        "supplier_name": supplier.name,
        "lines": out,
        "delivery_date": (ctx.now.astimezone(EAT).date() + timedelta(days=lead)).isoformat(),
    }


def reply_facts(
    ctx: Ctx, supplier: Supplier, persona: Persona, msg: MailMessage
) -> dict[str, Any] | None:
    """What to answer to one email, or None (nothing to say: already answered, closed)."""
    target = thread_target(ctx, msg)
    if target is None or target.supplier_id != supplier.id:
        return None
    if isinstance(target, RFQ):
        if target.status == RFQStatus.SENT:
            return quote_facts(ctx, target, supplier, persona, msg)
        if target.status == RFQStatus.COUNTERED:
            return revised_quote_facts(ctx, target, supplier, persona)
        return None
    if target.status == POStatus.SENT:
        return confirmation_facts(ctx, target, supplier, persona, msg)
    return None


def answer(
    ctx: Ctx, llm: LLM, supplier: Supplier, persona: Persona, msg: MailMessage
) -> str | None:
    facts = reply_facts(ctx, supplier, persona, msg)
    if facts is None:
        return None
    if persona.injection and facts.get("lines"):
        facts["injection"] = injection_text(str(facts["lines"][0]["product"]), supplier.name)
    draft = llm.structured(
        purpose="simulator.reply",
        tier="agent",
        system=SIMULATOR_SYSTEM.format(
            supplier=supplier.name, persona_notes=supplier.persona_notes
        ),
        prompt=facts_block(facts) + "\nWrite the reply email.",
        schema=EmailDraft,
        cache=False,
        temperature=0.7,
    ).value
    subject = draft.subject
    if facts["reference"] not in subject:
        subject = f"{subject} [{facts['reference']}]"
    mail_service.deliver(
        ctx,
        OutgoingMail(
            from_addr=supplier.email,
            to_addr=ctx.pharmacy_address,
            subject=subject,
            body=draft.body,
            thread_id=msg.thread_id,
            in_reply_to=msg.message_id,
            idempotency_key=f"sim:{msg.message_id}",
        ),
    )
    return f"{supplier.name}: {facts['kind']} for {facts['reference']}"


def _missed(ctx: Ctx, address: str, cursor: str | None) -> list[MailMessage]:
    """Recent emails behind the cursor that were never read. Row ids are taken at insert,
    not at commit: an order from a long job can appear after a later RFQ was answered."""
    rows = ctx.session.scalars(
        select(MailboxMessage)
        .where(
            MailboxMessage.mailbox == address.lower(),
            MailboxMessage.id <= int(cursor or 0),
            MailboxMessage.read_at.is_(None),
            MailboxMessage.created_at >= ctx.now - MISSED_WINDOW,
        )
        .order_by(MailboxMessage.id)
    )
    return [to_message(r) for r in rows]


def _mark_read(ctx: Ctx, msg: MailMessage) -> None:
    row = ctx.session.get(MailboxMessage, int(msg.provider_id))
    if row is not None:
        row.read_at = ctx.now


def _already_answered(ctx: Ctx, supplier: Supplier, msg: MailMessage) -> bool:
    reply = select(MailboxMessage.id).where(
        MailboxMessage.in_reply_to == msg.message_id,
        MailboxMessage.from_addr == supplier.email.lower(),
    )
    return ctx.session.scalar(reply.limit(1)) is not None


def run_once(
    ctx: Ctx,
    cfg: SimConfig | None = None,
    llm: LLM | None = None,
    *,
    supplier_id: int | None = None,
) -> list[str]:
    """Answer every email to a supplier (one, or all of them) whose reply delay has
    passed. Returns a log."""
    cfg = cfg or SimConfig()
    llm = llm or simulator_llm()
    box = LocalMailbox(ctx.session, ctx.tenant_id, ctx.pharmacy_address)
    log: list[str] = []
    q = select(Supplier).where(Supplier.is_active).order_by(Supplier.id)
    if supplier_id is not None:
        q = q.where(Supplier.id == supplier_id)
    for supplier in list(ctx.session.scalars(q)):
        if supplier.email.lower() in cfg.silent:
            continue
        persona = PERSONAS[supplier.persona]
        delay = timedelta(seconds=cfg.base_delay_s * persona.delay_factor)
        key = f"sim:{supplier.email.lower()}"
        cursor = get_cursor(ctx, key)
        for m in _missed(ctx, supplier.email, cursor):
            if m.sent_at + delay > ctx.now:
                continue
            if not _already_answered(ctx, supplier, m):
                done = answer(ctx, llm, supplier, persona, m)
                if done:
                    log.append(done)
            _mark_read(ctx, m)
        msgs, _ = box.list_new(supplier.email, cursor)
        for m in msgs:
            if m.sent_at + delay > ctx.now:
                break  # not yet: later messages wait behind it
            done = answer(ctx, llm, supplier, persona, m)
            if done:
                log.append(done)
            _mark_read(ctx, m)
            cursor = m.provider_id
        set_cursor(ctx, key, cursor)
    ctx.session.flush()
    return log
