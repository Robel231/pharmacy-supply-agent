"""Recalls: poll openFDA, match notices to the catalogue and the batches on the shelf,
quarantine what matches and draft the supplier return.

    nightly job → poll_recalls → Recall rows (one per openFDA recall number)
                → core.recall_match against available batches
                → RecallMatch rows; a `quarantine` action per matched batch
                  (policy: runs at once) and, per supplier, a `return_to_supplier`
                  action (policy: always waits for approval)

Matches the core rates `review` (ingredient only, lot unknown) are stored as open
matches for a person to look at; they never block stock on their own.
"""

from __future__ import annotations

import contextlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select

from app.adapters.fda import EnforcementRecord, RecallSource
from app.adapters.rxnorm import RxNormSource, resolve_ingredients
from app.core.policy import ActionFacts
from app.core.product_match import CatalogItem
from app.core.recall_match import BatchRecallMatch, BatchRef, match_recall
from app.models import Action, Batch, Product, ProductAlias, Recall, RecallMatch, Supplier
from app.models.enums import (
    ActionKind,
    BatchStatus,
    RecallMatchStatus,
    RecallMatchType,
)
from app.services import actions as actions_service
from app.services.actions import ExecResult
from app.services.audit import audit
from app.services.context import Ctx


@dataclass
class PollReport:
    fetched: int = 0
    new_recalls: int = 0
    matched_batches: int = 0
    quarantined: int = 0
    to_review: int = 0
    returns_drafted: int = 0
    errors: list[str] = field(default_factory=list)


def catalog_items(ctx: Ctx, rx: RxNormSource | None = None) -> list[CatalogItem]:
    aliases: dict[int, list[str]] = defaultdict(list)
    for a in ctx.session.scalars(select(ProductAlias)):
        aliases[a.product_id].append(a.alias)
    out: list[CatalogItem] = []
    for p in ctx.session.scalars(select(Product).where(Product.is_active.is_(True))):
        ingredients: frozenset[str] = frozenset()
        if rx is not None:
            try:
                ingredients = resolve_ingredients(rx, f"{p.generic_name} {p.strength}")
            except Exception:  # a lookup failure only loses the RxNorm signal
                ingredients = frozenset()
        out.append(
            CatalogItem(
                product_id=p.id,
                name=p.name,
                generic=p.generic_name,
                strength=p.strength,
                form=p.form,
                doses_per_unit=p.pack_size,
                aliases=tuple(aliases[p.id]),
                rxcui=p.rxcui,
                ingredient_rxcuis=ingredients,
            )
        )
    return out


def _batch_refs(ctx: Ctx) -> list[BatchRef]:
    rows = ctx.session.scalars(
        select(Batch).where(Batch.status == BatchStatus.AVAILABLE, Batch.qty > 0)
    )
    return [
        BatchRef(b.id, b.product_id, b.branch_id, b.lot_number, b.expiry_date, b.qty, "available")
        for b in rows
    ]


def _store_recall(ctx: Ctx, rec: EnforcementRecord) -> tuple[Recall, bool]:
    row = ctx.session.scalar(
        select(Recall).where(Recall.source == "openfda", Recall.external_id == rec.external_id)
    )
    if row is not None:
        return row, False
    row = Recall(
        tenant_id=ctx.tenant_id,
        source="openfda",
        external_id=rec.external_id,
        ingredient=", ".join(rec.ingredient_names)[:200],
        product_description=rec.product_description,
        lot_numbers=[],
        classification=rec.classification,
        reason=rec.reason_for_recall,
        published_on=rec.report_date,
        raw=rec.model_dump(mode="json", exclude={"raw"}),
        created_at=ctx.now,
    )
    ctx.session.add(row)
    ctx.session.flush()
    return row, True


def process_record(
    ctx: Ctx,
    rec: EnforcementRecord,
    catalog: list[CatalogItem],
    batches: list[BatchRef],
    rx: RxNormSource | None,
    report: PollReport,
) -> Recall:
    recall, new = _store_recall(ctx, rec)
    report.new_recalls += int(new)
    rxcuis: frozenset[str] = frozenset(rec.product_rxcuis)
    if rx is not None and not rxcuis:
        names: set[str] = set()
        for n in rec.ingredient_names:
            with contextlib.suppress(Exception):
                names |= resolve_ingredients(rx, n)
        rxcuis = frozenset(names)
    result = match_recall(rec.to_notice(rxcuis), catalog, batches)
    recall.lot_numbers = list(result.code.lots)
    by_supplier: dict[int | None, list[tuple[Batch, BatchRecallMatch]]] = defaultdict(list)
    for m in result.batches:
        if m.action == "none":
            continue
        existing = ctx.session.scalar(
            select(RecallMatch).where(
                RecallMatch.recall_id == recall.id, RecallMatch.batch_id == m.batch_id
            )
        )
        if existing is None:
            existing = RecallMatch(
                tenant_id=ctx.tenant_id,
                recall_id=recall.id,
                batch_id=m.batch_id,
                match_type=RecallMatchType(m.match_type),
                status=RecallMatchStatus.OPEN,
                created_at=ctx.now,
            )
            ctx.session.add(existing)
            ctx.session.flush()
            report.matched_batches += 1
        if m.action != "quarantine":
            report.to_review += 1
            continue
        batch = ctx.session.get(Batch, m.batch_id)
        assert batch is not None
        action = actions_service.propose(
            ctx,
            ActionKind.QUARANTINE,
            key=f"quarantine:{recall.id}:{batch.id}",
            payload={"recall_id": recall.id, "batch_id": batch.id, "recall_match_id": existing.id},
            summary=(
                f"Quarantine lot {batch.lot_number} ({batch.qty} units) at branch "
                f"{batch.branch_id}: recall {recall.external_id}"
            ),
            value=batch.qty * batch.unit_cost,
            reasoning="; ".join(m.reasons),
            inputs={"confidence": m.confidence, "lot_relation": m.lot_relation},
        )
        if action.status.value == "executed":
            report.quarantined += 1
        by_supplier[batch.supplier_id].append((batch, m))
    for supplier_id, rows in by_supplier.items():
        if supplier_id is None:
            continue
        value = sum(b.qty * b.unit_cost for b, _ in rows)
        actions_service.propose(
            ctx,
            ActionKind.RETURN_TO_SUPPLIER,
            key=f"recall-return:{recall.id}:{supplier_id}",
            payload={
                "recall_id": recall.id,
                "supplier_id": supplier_id,
                "batch_ids": [b.id for b, _ in rows],
            },
            summary=(
                f"Return {sum(b.qty for b, _ in rows)} recalled units "
                f"({len(rows)} lot(s)) to supplier {supplier_id} for credit: "
                f"recall {recall.external_id}"
            ),
            value=value,
            reasoning=f"recall {recall.external_id}: {recall.reason[:200]}",
        )
        report.returns_drafted += 1
    return recall


def poll_recalls(
    ctx: Ctx,
    source: RecallSource,
    rx: RxNormSource | None = None,
    *,
    since: date | None = None,
    terms: list[str] | None = None,
) -> PollReport:
    """Fetch recalls reported since `since` (default: 30 days back), all of them or
    only those mentioning `terms`, and act on every match."""
    report = PollReport()
    catalog = catalog_items(ctx, rx)
    batches = _batch_refs(ctx)
    start = since or (ctx.now.date() - timedelta(days=30))
    queries: list[str | None] = list(terms) if terms else [None]
    seen: set[str] = set()
    for term in queries:
        try:
            records = source.enforcement(start, ctx.now.date(), term=term)
        except Exception as e:  # one failing term must not stop the sweep
            report.errors.append(f"{term}: {e}")
            continue
        for rec in records:
            if rec.external_id in seen:
                continue
            seen.add(rec.external_id)
            report.fetched += 1
            process_record(ctx, rec, catalog, batches, rx, report)
    audit(ctx, "recall_poll", inputs={"since": str(start), "terms": terms or []},
          reasoning=str(report.__dict__))  # fmt: skip
    return report


def affected_stock(ctx: Ctx, recall_id: int) -> list[dict[str, Any]]:
    """Matched batches of one recall, with branch, lot, quantity, value and status."""
    rows = ctx.session.execute(
        select(RecallMatch, Batch)
        .join(Batch, Batch.id == RecallMatch.batch_id)
        .where(RecallMatch.recall_id == recall_id)
        .order_by(Batch.branch_id, Batch.lot_number)
    )
    return [
        {
            "match_id": m.id,
            "batch_id": b.id,
            "product_id": b.product_id,
            "branch_id": b.branch_id,
            "supplier_id": b.supplier_id,
            "lot_number": b.lot_number,
            "expiry_date": b.expiry_date,
            "qty": b.qty,
            "value": b.qty * b.unit_cost,
            "match_type": m.match_type.value,
            "match_status": m.status.value,
            "batch_status": b.status.value,
        }
        for m, b in rows
    ]


# ------------------------------------------------------------------ action handlers


class QuarantineHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(kind="quarantine", value=action.value)

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        batch = ctx.session.get(Batch, action.payload["batch_id"])
        assert batch is not None
        batch.status = BatchStatus.QUARANTINED
        match = ctx.session.get(RecallMatch, action.payload.get("recall_match_id", 0))
        if match is not None:
            match.status = RecallMatchStatus.QUARANTINED
        return ExecResult(f"lot {batch.lot_number} quarantined ({batch.qty} units)")

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        match = ctx.session.get(RecallMatch, action.payload.get("recall_match_id", 0))
        if match is not None:
            match.status = RecallMatchStatus.DISMISSED


class ReturnHandler:
    """Executing marks the batches returned; the claim email itself is drafted by the
    person approving it (no supplier email is sent by this handler yet)."""

    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(kind="return_to_supplier", value=action.value)

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        units = 0
        for bid in action.payload["batch_ids"]:
            batch = ctx.session.get(Batch, bid)
            if batch is not None and batch.status == BatchStatus.QUARANTINED:
                batch.status = BatchStatus.RETURNED
                units += batch.qty
        sup = ctx.session.get(Supplier, action.payload["supplier_id"])
        name = sup.name if sup else action.payload["supplier_id"]
        return ExecResult(f"{units} recalled units marked returned to {name}")

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        return None


actions_service.register(ActionKind.QUARANTINE, QuarantineHandler())
actions_service.register(ActionKind.RETURN_TO_SUPPLIER, ReturnHandler())
