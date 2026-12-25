"""Phase 3: recalls, the expiry-risk list, the backtest and receiving."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import func, select

from app.adapters.fda import OpenFDAClient
from app.api.deps import CtxDep, OwnerDep, UserDep
from app.api.schemas import (
    BacktestOut,
    ExpiryRiskOut,
    RecallHitOut,
    RecallOut,
    RecallPollIn,
    RecallPollOut,
    ReceivingClaimOut,
    ReceivingIssueOut,
    ReceivingLineOut,
    ReceivingOut,
)
from app.core.receiving_schema import ExtractedInvoice
from app.core.three_way_match import MatchResult
from app.models import Branch, Product, PurchaseOrder, Recall, RecallMatch
from app.models.enums import RecallMatchStatus, UserRole
from app.services import backtest, expiry_risk, recalls, receiving
from app.services.auth import AuthUser
from app.services.context import Ctx
from app.timeutil import today_eat

router = APIRouter(tags=["risk"])

MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp")
_LINE_FIELDS = (
    "line_no",
    "product_text",
    "product_id",
    "relation",
    "po_line_id",
    "units_billed",
    "units_received",
    "price_per_pack",
    "agreed_price_per_pack",
    "lot",
    "expiry",
    "shelf_life_days",
    "suggested_units_to_book",
    "status",
)
_CLAIM_FIELDS = (
    "kind",
    "remedy",
    "po_line_id",
    "invoice_line_no",
    "units",
    "amount",
    "description",
)


# --------------------------------------------------------------------------- recalls


@router.get("/recalls", response_model=list[RecallOut])
def list_recalls(
    user: UserDep, ctx: CtxDep, limit: int = Query(50, ge=1, le=500)
) -> list[RecallOut]:
    s = ctx.session
    counts: dict[int, tuple[int, int]] = {}
    for rid, st, n in s.execute(
        select(RecallMatch.recall_id, RecallMatch.status, func.count()).group_by(
            RecallMatch.recall_id, RecallMatch.status
        )
    ):
        total, q = counts.get(rid, (0, 0))
        counts[rid] = (total + n, q + (n if st == RecallMatchStatus.QUARANTINED else 0))
    rows = s.scalars(
        select(Recall)
        .order_by(Recall.published_on.desc().nulls_last(), Recall.id.desc())
        .limit(limit)
    )
    out = []
    for r in rows:
        o = RecallOut.model_validate(r)
        o.matched_batches, o.quarantined_batches = counts.get(r.id, (0, 0))
        out.append(o)
    return out


@router.get("/recalls/hits", response_model=list[RecallHitOut])
def recall_hits(user: UserDep, ctx: CtxDep, recall_id: int | None = None) -> list[RecallHitOut]:
    """Matched batches (affected stock per branch), for one recall or all of them."""
    ids = [recall_id] if recall_id is not None else list(ctx.session.scalars(select(Recall.id)))
    names = {p.id: p.name for p in ctx.session.scalars(select(Product))}
    branches = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    out = []
    for rid in ids:
        for h in recalls.affected_stock(ctx, rid):
            out.append(
                RecallHitOut(
                    **h,
                    product_name=names.get(h["product_id"], ""),
                    branch_name=branches.get(h["branch_id"], ""),
                )
            )
    return out


@router.post("/recalls/poll", response_model=RecallPollOut)
def poll_recalls(body: RecallPollIn, user: OwnerDep, ctx: CtxDep) -> RecallPollOut:
    """Check openFDA now (the nightly job does the same)."""
    r = recalls.poll_recalls(ctx, OpenFDAClient(), since=body.since, terms=body.terms)
    return RecallPollOut(**r.__dict__)


# ---------------------------------------------------------------------------- expiry


@router.get("/expiry/risk", response_model=list[ExpiryRiskOut])
def expiry(
    user: UserDep, ctx: CtxDep, horizon_days: int = Query(365, ge=7, le=1095)
) -> list[dict[str, Any]]:
    """Batches expected not to sell before expiry, with actions and the supplier's
    return deadline."""
    return expiry_risk.expiry_risk(ctx, today_eat(), horizon_days)


# -------------------------------------------------------------------------- backtest


@router.get("/backtest", response_model=BacktestOut)
def run_backtest(
    user: UserDep,
    ctx: CtxDep,
    service_level: float | None = Query(None, ge=0.5, le=0.995),
    weekly_budget: int | None = Query(None, ge=0, description="santim; default: habit cash"),
    products: int = Query(backtest.DEFAULT_PRODUCTS, ge=4, le=40),
    transfers: bool = True,
) -> dict[str, Any]:
    """Agent vs habit baseline over the last 90 days on a reduced product set. The
    first call for a product count prepares forecasts (seconds); results are cached."""
    try:
        return backtest.run(
            ctx,
            service_level=service_level,
            weekly_budget=weekly_budget,
            products=products,
            transfers=transfers,
        )
    except LookupError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e


# ------------------------------------------------------------------------- receiving


def _out(po: PurchaseOrder, ext: ExtractedInvoice, r: MatchResult) -> ReceivingOut:
    lines = [
        ReceivingLineOut(
            **{k: getattr(ln, k) for k in _LINE_FIELDS},
            match_confidence=ln.match.confidence,
            issues=[ReceivingIssueOut(**asdict(i)) for i in ln.issues],
        )
        for ln in r.lines
    ]
    claims = [ReceivingClaimOut(**{k: getattr(c, k) for k in _CLAIM_FIELDS}) for c in r.claims]
    return ReceivingOut(
        po_id=po.id,
        po_reference=po.reference,
        status=r.status,
        invoice_total=r.invoice_total,
        credit_claimed=r.credit_claimed,
        goods_claimed_value=r.goods_claimed_value,
        payable_after_claims=r.payable_after_claims,
        issue_counts=dict(r.issue_counts),
        lines=lines,
        claims=claims,
        arithmetic_issues=ext.arithmetic_issues(),
        extraction=ext.model_dump(mode="json"),
    )


def _po(ctx: Ctx, user: AuthUser, po_id: int) -> PurchaseOrder:
    """The order, for the owner or the branch it is delivered to."""
    try:
        po = receiving.get_po(ctx, po_id)
    except receiving.ReceivingError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    if user.role != UserRole.OWNER and po.branch_id != user.branch_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such order")
    return po


@router.post("/receiving/{po_id}/extract", response_model=ReceivingOut)
def receiving_extract(
    po_id: int, user: UserDep, ctx: CtxDep, image: Annotated[UploadFile, File()]
) -> ReceivingOut:
    """Read an invoice photo and compare it with the order. Nothing is booked."""
    if image.content_type not in IMAGE_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "PNG, JPEG or WebP only")
    data = image.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "image over 8 MB")
    po = _po(ctx, user, po_id)
    ext = receiving.extract(ctx, po, data, image.content_type or "image/png")
    return _out(po, ext, receiving.match(ctx, po, ext))


@router.post("/receiving/{po_id}/confirm", response_model=ReceivingOut)
def receiving_confirm(
    po_id: int, user: UserDep, ctx: CtxDep, extraction: Annotated[str, Form()]
) -> ReceivingOut:
    """Book the delivery from the (checked, possibly corrected) extraction: batches
    (sold FEFO), received quantities, the order moves to `received`, and a claim action
    is drafted when there are differences."""
    try:
        ext = ExtractedInvoice.model_validate_json(extraction)
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e)[:500]) from e
    po = _po(ctx, user, po_id)
    try:
        result, batch_ids, claim = receiving.confirm(ctx, po, ext)
    except receiving.ReceivingError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    out = _out(po, ext, result)
    out.batch_ids = batch_ids
    out.claim_action_id = claim.id if claim else None
    return out
