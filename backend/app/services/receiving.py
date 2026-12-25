"""Receiving: invoice photo → extraction (vision model, no tools) → three-way match
against the purchase order → on confirmation, batches (sold FEFO) and a claim.

    extract(ctx, po, image)   the model reads the photo into `ExtractedInvoice`
                              (schema fields only: the photo is untrusted), then
                              `core.three_way_match` compares it with the PO and the
                              supplier's confirmation. Nothing is written.
    confirm(ctx, po, ext)     re-runs the match on the (possibly corrected)
                              extraction, books one batch per invoice line that
                              matched an ordered product (`suggested_units_to_book`
                              units, the printed lot and expiry), records received
                              quantities, moves the order to `received`, and drafts
                              a `claim_email` action (always needs approval) when
                              the match found differences.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from app.adapters.llm import Attachment
from app.core.policy import ActionFacts
from app.core.receiving_schema import RECEIVING_EXTRACTION_PROMPT, ExtractedInvoice
from app.core.three_way_match import MatchResult, MatchSettings, OrderLine, three_way_match
from app.models import Action, Batch, POLine, PurchaseOrder, Supplier
from app.models.enums import ActionKind, BatchStatus, POStatus
from app.services import actions as actions_service
from app.services import mail as mail_service
from app.services.actions import ExecResult
from app.services.audit import audit
from app.services.context import Ctx
from app.services.recalls import catalog_items

# The order state machine receives confirmed (fully or partly) and shipped orders.
RECEIVABLE = (POStatus.CONFIRMED, POStatus.PARTLY_CONFIRMED, POStatus.SHIPPED)


class ReceivingError(RuntimeError):
    pass


def extract(ctx: Ctx, po: PurchaseOrder, image: bytes, mime_type: str) -> ExtractedInvoice:
    out = ctx.llm.structured(
        purpose="receive_invoice",
        tier="agent",
        system=RECEIVING_EXTRACTION_PROMPT,
        prompt=(
            f"Read this supplier invoice. It should answer purchase order {po.reference}. "
            "Return only the schema fields."
        ),
        schema=ExtractedInvoice,
        attachments=(Attachment(mime_type, image),),
        ref=f"po:{po.id}",
    )
    audit(
        ctx,
        "invoice_extracted",
        inputs={"po": po.reference, "bytes": len(image), "lines": len(out.value.lines)},
        reasoning=f"invoice {out.value.invoice_number} from {out.value.supplier_name}",
        usage=out.usage,
    )
    return out.value


def match(ctx: Ctx, po: PurchaseOrder, ext: ExtractedInvoice) -> MatchResult:
    supplier = ctx.session.get(Supplier, po.supplier_id)
    assert supplier is not None
    lines = list(ctx.session.scalars(select(POLine).where(POLine.po_id == po.id)))
    order = [
        OrderLine(
            po_line_id=ln.id,
            product_id=ln.product_id,
            qty_ordered=ln.packs * ln.pack_size,
            pack_size=ln.pack_size,
            price_per_pack=ln.price_per_pack,
            qty_confirmed=ln.qty_confirmed,
        )
        for ln in lines
    ]
    settings = MatchSettings(
        receive_date=ctx.now.date(), min_shelf_life_days=supplier.min_shelf_life_days
    )
    return three_way_match(ext.to_invoice_lines(), order, catalog_items(ctx), settings)


def get_po(ctx: Ctx, po_id: int) -> PurchaseOrder:
    po = ctx.session.get(PurchaseOrder, po_id)
    if po is None:
        raise ReceivingError(f"order {po_id} not found")
    return po


Confirmed = tuple[MatchResult, list[int], Action | None]


def confirm(ctx: Ctx, po: PurchaseOrder, ext: ExtractedInvoice) -> Confirmed:
    # Locked, with the status as it is now: a delivery confirmed on the web and in Telegram
    # at the same moment is booked once.
    ctx.session.refresh(po, with_for_update=True)
    if po.status not in RECEIVABLE:
        raise ReceivingError(f"{po.reference} is {po.status.value}: it cannot be received")
    result = match(ctx, po, ext)
    po_lines = {
        ln.id: ln for ln in ctx.session.scalars(select(POLine).where(POLine.po_id == po.id))
    }
    received: dict[int, int] = defaultdict(int)
    batch_ids: list[int] = []
    for ln in result.lines:
        if ln.product_id is None or ln.suggested_units_to_book <= 0 or ln.expiry is None:
            continue
        pl = po_lines.get(ln.po_line_id) if ln.po_line_id is not None else None
        unit_cost = round((pl.price_per_pack if pl else ln.price_per_pack) / max(1, ln.pack_size))
        b = Batch(
            tenant_id=ctx.tenant_id,
            product_id=ln.product_id,
            branch_id=po.branch_id,
            supplier_id=po.supplier_id,
            lot_number=(ln.lot or f"{po.reference}-{ln.line_no}")[:64],
            expiry_date=ln.expiry,
            qty=ln.suggested_units_to_book,
            unit_cost=unit_cost,
            received_at=ctx.now,
            status=BatchStatus.AVAILABLE,
            created_at=ctx.now,
        )
        ctx.session.add(b)
        ctx.session.flush()
        batch_ids.append(b.id)
        if pl is not None:
            received[pl.id] += ln.suggested_units_to_book
    for pid, units in received.items():
        po_lines[pid].qty_received = (po_lines[pid].qty_received or 0) + units
    from app.services.orders import transition  # noqa: PLC0415 - orders imports the action registry

    transition(ctx, po, "receive")
    audit(
        ctx,
        "invoice_received",
        inputs={"po": po.reference, "invoice": ext.invoice_number, "batches": batch_ids},
        reasoning=f"match {result.status}: {result.issue_counts}",
    )
    claim = None
    if result.claims:
        claim = propose_claim(ctx, po, ext, result)
    return result, batch_ids, claim


def propose_claim(
    ctx: Ctx, po: PurchaseOrder, ext: ExtractedInvoice, result: MatchResult
) -> Action:
    supplier = ctx.session.get(Supplier, po.supplier_id)
    assert supplier is not None
    rows = "\n".join(
        f"- {c.description} ({c.remedy.replace('_', ' ')}, {c.amount / 100:,.2f} ETB)"
        for c in result.claims
    )
    body = (
        f"Dear {supplier.name},\n\nWe received your invoice {ext.invoice_number} for our order "
        f"{po.reference}. Checking it against the order and your confirmation we found:\n\n"
        f"{rows}\n\nPlease send a credit note of {result.credit_claimed / 100:,.2f} ETB and "
        "arrange the items listed for replacement or delivery.\n\nKind regards,\n"
        f"{ctx.tenant_name} procurement"
    )
    return actions_service.propose(
        ctx,
        ActionKind.CLAIM_EMAIL,
        key=f"claim:{po.id}:{ext.invoice_number}",
        payload={
            "po_id": po.id,
            "to": supplier.email,
            "subject": f"[{po.reference}] Invoice {ext.invoice_number}: differences",
            "body": body,
            "claims": [
                {
                    "remedy": c.remedy,
                    "amount": c.amount,
                    "units": c.units,
                    "description": c.description,
                }
                for c in result.claims
            ],
        },
        summary=f"Claim {result.credit_claimed / 100:,.0f} ETB from {supplier.name} "
        f"for {po.reference} ({len(result.claims)} line(s))",
        value=result.credit_claimed + result.goods_claimed_value,
        reasoning=f"three-way match {result.status}: {result.issue_counts}",
    )


class ClaimHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(kind="claim_email", value=action.value)

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        p: dict[str, Any] = action.payload
        po = ctx.session.get(PurchaseOrder, p["po_id"])
        msg = mail_service.send(
            ctx,
            to=p["to"],
            subject=p["subject"],
            body=p["body"],
            ref=f"po:{p['po_id']}",
            key=f"claim:{action.id}",
            thread_id=po.thread_id if po else None,
        )
        return ExecResult(f"claim sent to {p['to']}", details={"message_id": msg.message_id})

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        return None


actions_service.register(ActionKind.CLAIM_EMAIL, ClaimHandler())
