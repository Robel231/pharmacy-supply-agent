"""Purchase orders (with their event timeline and email thread), transfer orders
(dispatch and receive), RFQs with their quotes, supplier scorecards and the mailbox.
Branch staff see their own branch's orders and transfers."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import CtxDep, DbDep, OwnerDep, UserDep
from app.api.schemas import (
    AwardOut,
    MailOut,
    OrderDetail,
    OrderEventOut,
    OrderLineOut,
    OrderOut,
    QuoteOut,
    ReceiveOut,
    RFQLineOut,
    RFQOut,
    SupplierOut,
    TransferLineOut,
    TransferOrderDetail,
    TransferOrderOut,
)
from app.models import (
    RFQ,
    Branch,
    MailboxMessage,
    POEvent,
    POLine,
    Product,
    PurchaseOrder,
    Quote,
    RFQLine,
    Supplier,
    Transfer,
    TransferOrder,
)
from app.models.enums import POStatus, TransferStatus, UserRole
from app.services import sourcing
from app.services import transfers as transfers_service
from app.services.auth import AuthUser
from app.services.scorecards import scorecards

router = APIRouter(tags=["procurement"])


def _names(session: Session, model: Any) -> dict[int, str]:
    return {r.id: r.name for r in session.scalars(select(model))}


def _thread(session: Session, thread_id: str | None) -> list[MailboxMessage]:
    if not thread_id:
        return []
    return list(
        session.scalars(
            select(MailboxMessage)
            .where(MailboxMessage.thread_id == thread_id)
            .order_by(MailboxMessage.id)
        )
    )


def _staff_branch(user: AuthUser) -> int | None:
    return user.branch_id if user.role != UserRole.OWNER else None


# ----------------------------------------------------------------- orders


def order_out(po: PurchaseOrder, sup: dict[int, str], br: dict[int, str]) -> dict[str, Any]:
    return {
        **{c: getattr(po, c) for c in OrderOut.model_fields if hasattr(po, c)},
        "supplier": sup.get(po.supplier_id, ""),
        "branch": br.get(po.branch_id, ""),
    }


@router.get("/orders", response_model=list[OrderOut])
def list_orders(
    user: UserDep,
    session: DbDep,
    status_: Annotated[POStatus | None, Query(alias="status")] = None,
    origin: str | None = Query(default=None, pattern="^(plan|award|replan|manual)$"),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[OrderOut]:
    q = select(PurchaseOrder).order_by(PurchaseOrder.id.desc()).limit(limit)
    if status_ is not None:
        q = q.where(PurchaseOrder.status == status_)
    if origin is not None:
        q = q.where(PurchaseOrder.origin == origin)
    if (b := _staff_branch(user)) is not None:
        q = q.where(PurchaseOrder.branch_id == b)
    sup, br = _names(session, Supplier), _names(session, Branch)
    return [OrderOut.model_validate(order_out(po, sup, br)) for po in session.scalars(q)]


@router.get("/orders/{po_id}", response_model=OrderDetail)
def get_order(po_id: int, user: UserDep, session: DbDep) -> OrderDetail:
    po = session.get(PurchaseOrder, po_id)
    b = _staff_branch(user)
    if po is None or (b is not None and po.branch_id != b):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such order")
    sup, br, prod = _names(session, Supplier), _names(session, Branch), _names(session, Product)
    lines = session.scalars(select(POLine).where(POLine.po_id == po.id).order_by(POLine.id))
    events = session.scalars(select(POEvent).where(POEvent.po_id == po.id).order_by(POEvent.id))
    return OrderDetail.model_validate(
        {
            **order_out(po, sup, br),
            "lines": [
                OrderLineOut.model_validate(
                    {
                        **{c: getattr(ln, c) for c in OrderLineOut.model_fields if hasattr(ln, c)},
                        "product": prod.get(ln.product_id, ""),
                    }
                )
                for ln in lines
            ],
            "events": [OrderEventOut.model_validate(e) for e in events],
            "mail": [MailOut.model_validate(m) for m in _thread(session, po.thread_id)],
        }
    )


# -------------------------------------------------------------- transfers


def to_out(t: TransferOrder, br: dict[int, str]) -> dict[str, Any]:
    return {
        **{c: getattr(t, c) for c in TransferOrderOut.model_fields if hasattr(t, c)},
        "from_branch": br.get(t.from_branch_id, ""),
        "to_branch": br.get(t.to_branch_id, ""),
    }


@router.get("/transfer-orders", response_model=list[TransferOrderOut])
def list_transfer_orders(
    user: UserDep,
    session: DbDep,
    status_: Annotated[TransferStatus | None, Query(alias="status")] = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[TransferOrderOut]:
    q = select(TransferOrder).order_by(TransferOrder.id.desc()).limit(limit)
    if status_ is not None:
        q = q.where(TransferOrder.status == status_)
    if (b := _staff_branch(user)) is not None:
        q = q.where(or_(TransferOrder.from_branch_id == b, TransferOrder.to_branch_id == b))
    br = _names(session, Branch)
    return [TransferOrderOut.model_validate(to_out(t, br)) for t in session.scalars(q)]


def _visible_to(user: UserDep, session: Session, to_id: int) -> TransferOrder:
    t = session.get(TransferOrder, to_id)
    b = _staff_branch(user)
    if t is None or (b is not None and b not in (t.from_branch_id, t.to_branch_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such transfer order")
    return t


@router.get("/transfer-orders/{to_id}", response_model=TransferOrderDetail)
def get_transfer_order(to_id: int, user: UserDep, session: DbDep) -> TransferOrderDetail:
    t = _visible_to(user, session, to_id)
    br, prod = _names(session, Branch), _names(session, Product)
    items = session.scalars(
        select(Transfer).where(Transfer.transfer_order_id == t.id).order_by(Transfer.id)
    )
    return TransferOrderDetail.model_validate(
        {
            **to_out(t, br),
            "items": [
                TransferLineOut(
                    id=x.id,
                    product_id=x.product_id,
                    product=prod.get(x.product_id, ""),
                    qty=x.qty,
                    protected_sales=x.protected_sales,
                    protected_margin=x.protected_margin,
                )
                for x in items
            ],
        }
    )


@router.post("/transfer-orders/{to_id}/dispatch", response_model=TransferOrderOut)
def dispatch(to_id: int, user: UserDep, ctx: CtxDep) -> TransferOrderOut:
    """The sending branch (or the owner) marks the transfer packed and on its way."""
    t = _visible_to(user, ctx.session, to_id)
    if (b := _staff_branch(user)) is not None and b != t.from_branch_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the sending branch dispatches")
    try:
        t = transfers_service.dispatch(ctx, to_id, user_id=user.user_id)
    except transfers_service.TransferError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    ctx.session.flush()
    return TransferOrderOut.model_validate(to_out(t, _names(ctx.session, Branch)))


@router.post("/transfer-orders/{to_id}/receive", response_model=ReceiveOut)
def receive(to_id: int, user: UserDep, ctx: CtxDep) -> ReceiveOut:
    """The receiving branch (or the owner) confirms arrival; the stock moves."""
    t = _visible_to(user, ctx.session, to_id)
    if (b := _staff_branch(user)) is not None and b != t.to_branch_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the receiving branch receives")
    try:
        res = transfers_service.receive(ctx, to_id, user_id=user.user_id)
    except transfers_service.TransferError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    ctx.session.flush()
    moved = sum(int(m.get("units", 0)) for m in res["moved"])
    short = sum(int(m.get("short", 0)) for m in res["moved"])
    return ReceiveOut(
        transfer_order=TransferOrderOut.model_validate(to_out(t, _names(ctx.session, Branch))),
        moved_units=moved,
        short_units=short,
    )


# --------------------------------------------------------------- sourcing


@router.get("/rfqs", response_model=list[RFQOut])
def list_rfqs(
    session: DbDep,
    sourcing_ref: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[RFQOut]:
    q = select(RFQ).order_by(RFQ.id.desc()).limit(limit)
    if sourcing_ref:
        q = q.where(RFQ.sourcing_ref == sourcing_ref)
    rfqs = list(session.scalars(q))
    sup, prod = _names(session, Supplier), _names(session, Product)
    ids = [r.id for r in rfqs]
    lines: dict[int, list[RFQLineOut]] = {i: [] for i in ids}
    for ln in session.scalars(select(RFQLine).where(RFQLine.rfq_id.in_(ids)).order_by(RFQLine.id)):
        lines[ln.rfq_id].append(
            RFQLineOut(
                product_id=ln.product_id,
                product=prod.get(ln.product_id, ""),
                qty_packs=ln.qty_packs,
                pack_size=ln.pack_size,
                reference_unit_price=ln.reference_unit_price,
            )
        )
    quotes: dict[int, list[QuoteOut]] = {i: [] for i in ids}
    for q_ in session.scalars(select(Quote).where(Quote.rfq_id.in_(ids)).order_by(Quote.id)):
        if q_.rfq_id is not None:
            quotes[q_.rfq_id].append(
                QuoteOut.model_validate(
                    {
                        **{c: getattr(q_, c) for c in QuoteOut.model_fields if hasattr(q_, c)},
                        "product": prod.get(q_.product_id, ""),
                    }
                )
            )
    return [
        RFQOut(
            id=r.id,
            reference=r.reference,
            sourcing_ref=r.sourcing_ref,
            supplier_id=r.supplier_id,
            supplier=sup.get(r.supplier_id, ""),
            status=r.status,
            round=r.round,
            sent_at=r.sent_at,
            due_at=r.due_at,
            plan_run_id=r.plan_run_id,
            lines=lines[r.id],
            quotes=quotes[r.id],
        )
        for r in rfqs
    ]


@router.post("/sourcing/{sourcing_ref}/award", response_model=AwardOut)
def award_now(sourcing_ref: str, user: OwnerDep, ctx: CtxDep) -> AwardOut:
    """Award now with the quotes in hand, without waiting for the reply deadline."""
    ids = sourcing.try_award(ctx, sourcing_ref, force=True)
    if ids is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing to award (unknown or awarded)")
    ctx.session.flush()
    return AwardOut(sourcing_ref=sourcing_ref, purchase_order_ids=ids)


# -------------------------------------------------------------- suppliers


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(ctx: CtxDep) -> list[SupplierOut]:
    cards = {c["supplier_id"]: c for c in scorecards(ctx)}
    out = []
    for s in ctx.session.scalars(select(Supplier).order_by(Supplier.name)):
        c = cards[s.id]
        out.append(
            SupplierOut.model_validate(
                {
                    **c,
                    "email": s.email,
                    "persona": s.persona.value,
                    "min_order_value": s.min_order_value,
                }
            )
        )
    return sorted(out, key=lambda x: -x.score)


# ------------------------------------------------------------------- mail


@router.get("/mail", response_model=list[MailOut])
def list_mail(
    user: OwnerDep,
    ctx: CtxDep,
    thread_id: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[MailboxMessage]:
    """The pharmacy's mailbox (both directions), newest first, or one thread."""
    if thread_id:
        return _thread(ctx.session, thread_id)
    addr = ctx.pharmacy_address.lower()
    q = (
        select(MailboxMessage)
        .where(or_(MailboxMessage.from_addr == addr, MailboxMessage.to_addr == addr))
        .order_by(MailboxMessage.id.desc())
        .limit(limit)
    )
    return list(ctx.session.scalars(q))
