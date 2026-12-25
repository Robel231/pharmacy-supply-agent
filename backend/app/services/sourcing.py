"""The sourcing agent: requests for quotes, reading quotes, counter-offers, the award.

1. `start_sourcing`: for products the plan buys for at least `rfq_value_limit` (all
   branches together) or whose price is older than `price_stale_days`, one RFQ goes
   to every active supplier that carries any of them. Emails are written by the agent
   model from the facts and sent through the policy (`send_rfq` actions).
2. `handle_quote`: a parsed reply (the inbox parser has no tools and returns schema
   fields only) becomes `quotes` rows, matched to the RFQ's own lines; any other
   product named in the email is ignored. A quote more than the threshold above the
   best recent price per unit gets a counter-offer (`core.sourcing.counter_offer`),
   at most `counter_offer_max_rounds`, written without naming any other supplier.
3. `try_award`: once every supplier has answered (or the reply deadline passed), each
   product goes to the lowest risk-adjusted landed cost (`core.sourcing.award`), split
   into whole packs per branch, and becomes one purchase order per supplier and branch
   (`send_po` actions; the policy decides auto or approval). Products nobody quoted
   fall back to the plan's own price-list line, unless a newer plan has withdrawn part
   of the event (`planner.withdraw_superseded`): then only what was quoted is ordered.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from app.agent.schemas import SupplierMessage, etb, parse_day, parse_etb
from app.core.policy import ActionFacts
from app.core.sourcing import (
    AwardLine,
    Need,
    QuoteOption,
    SupplierRisk,
    award,
    counter_offer,
    split_by_branch,
)
from app.core.text_match import match_names
from app.models import (
    RFQ,
    Action,
    Branch,
    PlanRun,
    Product,
    ProductAlias,
    Quote,
    RFQLine,
    Supplier,
    SupplierProduct,
)
from app.models.enums import ActionKind, ActionStatus, QuoteStatus, RFQStatus
from app.services import actions as actions_service
from app.services import mail as mail_service
from app.services import orders as orders_service
from app.services.actions import ExecResult
from app.services.audit import audit
from app.services.context import Ctx
from app.services.orders import NewLine
from app.services.supplier_data import all_supplier_stats, best_recent_unit_prices
from app.timeutil import EAT

PENDING_RFQ = (RFQStatus.DRAFT, RFQStatus.SENT, RFQStatus.COUNTERED)


def next_sourcing_ref(ctx: Ctx) -> str:
    day = ctx.now.astimezone(EAT).strftime("%y%m%d")
    stem = f"SRC-{day}-"
    n = ctx.session.scalar(
        select(func.count(func.distinct(RFQ.sourcing_ref))).where(RFQ.sourcing_ref.like(f"{stem}%"))
    )
    return f"{stem}{(n or 0) + 1:03d}"


def start_sourcing(
    ctx: Ctx, run: PlanRun, lines: list[dict[str, Any]], reasons: dict[int, str]
) -> list[RFQ]:
    """One RFQ per carrying supplier for the products in `lines` (plan line dicts)."""
    by_product: dict[int, dict[int, int]] = defaultdict(dict)
    for ln in lines:
        by_product[ln["product_id"]][ln["branch_id"]] = (
            by_product[ln["product_id"]].get(ln["branch_id"], 0) + ln["units"]
        )
    pids = list(by_product)
    if not pids:
        return []
    sref = next_sourcing_ref(ctx)
    refs = best_recent_unit_prices(ctx.session, pids, ctx.now - timedelta(days=90))
    products = {p.id: p for p in ctx.session.scalars(select(Product).where(Product.id.in_(pids)))}
    branch_names = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    carriers: dict[int, list[SupplierProduct]] = defaultdict(list)
    for sp in ctx.session.scalars(
        select(SupplierProduct)
        .join(Supplier, Supplier.id == SupplierProduct.supplier_id)
        .where(
            SupplierProduct.product_id.in_(pids), SupplierProduct.is_available, Supplier.is_active
        )
        .order_by(SupplierProduct.supplier_id, SupplierProduct.product_id)
    ):
        carriers[sp.supplier_id].append(sp)
    rfqs: list[RFQ] = []
    reply_by = ctx.now + timedelta(hours=ctx.settings.rfq_response_hours)
    for sid, items in sorted(carriers.items()):
        supplier = ctx.session.get(Supplier, sid)
        assert supplier is not None
        rfq = RFQ(
            tenant_id=ctx.tenant_id,
            reference=f"{sref.replace('SRC', 'RFQ')}-{sid}",
            supplier_id=sid,
            status=RFQStatus.DRAFT,
            round=1,
            sourcing_ref=sref,
            plan_run_id=run.id,
            created_at=ctx.now,
        )
        ctx.session.add(rfq)
        ctx.session.flush()
        facts_lines = []
        for sp in items:
            units = sum(by_product[sp.product_id].values())
            qty_packs = max(1, math.ceil(units / sp.pack_size))
            ctx.session.add(
                RFQLine(
                    tenant_id=ctx.tenant_id,
                    rfq_id=rfq.id,
                    product_id=sp.product_id,
                    qty_packs=qty_packs,
                    pack_size=sp.pack_size,
                    branch_units={str(b): u for b, u in by_product[sp.product_id].items()},
                    reference_unit_price=round(
                        refs.get(sp.product_id, sp.price_per_pack / sp.pack_size)
                    ),
                )
            )
            facts_lines.append(
                {
                    "product": products[sp.product_id].name,
                    "qty_packs": qty_packs,
                    "pack_size": sp.pack_size,
                }
            )
        ctx.session.flush()
        facts = {
            "kind": "rfq",
            "reference": rfq.reference,
            "supplier_name": supplier.name,
            "lines": facts_lines,
            "branches": sorted({branch_names[b] for p in by_product.values() for b in p}),
            "reply_by": reply_by.astimezone(EAT).strftime("%Y-%m-%d %H:%M"),
        }
        draft, usage = mail_service.write_email(ctx, "email.rfq", facts, ref=f"rfq:{rfq.id}")
        value = sum(
            sp.price_per_pack
            * max(1, math.ceil(sum(by_product[sp.product_id].values()) / sp.pack_size))
            for sp in items
        )
        actions_service.propose(
            ctx,
            ActionKind.SEND_RFQ,
            key=f"send_rfq:{rfq.id}",
            payload={
                "rfq_id": rfq.id,
                "reference": rfq.reference,
                "to": supplier.email,
                "subject": draft.subject,
                "body": draft.body,
            },
            summary=f"Ask {supplier.name} to quote {len(items)} products ({rfq.reference})",
            value=value,
            reasoning="; ".join(
                f"{products[sp.product_id].name}: "
                + reasons.get(sp.product_id, "sourcing").replace("_", " ")
                for sp in items
            ),
            inputs={"sourcing_ref": sref},
            usage=usage,
        )
        rfqs.append(rfq)
    return rfqs


# ------------------------------------------------------------------ quotes


def _rfq_lines(ctx: Ctx, rfq: RFQ) -> list[RFQLine]:
    return list(
        ctx.session.scalars(select(RFQLine).where(RFQLine.rfq_id == rfq.id).order_by(RFQLine.id))
    )


def _names(ctx: Ctx, pids: list[int]) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for p in ctx.session.scalars(select(Product).where(Product.id.in_(pids))):
        out[p.id] = [p.name, p.generic_name]
    for a in ctx.session.scalars(select(ProductAlias).where(ProductAlias.product_id.in_(pids))):
        out.setdefault(a.product_id, []).append(a.alias)
    return out


def _lock(ctx: Ctx, sourcing_ref: str) -> None:
    """One writer per sourcing event until the transaction ends. The last reply (worker)
    and a rejected counter-offer (web app) can both complete an event at the same moment;
    without this each would award it and the orders would go out twice."""
    key = func.hashtextextended(f"sourcing:{ctx.tenant_id}:{sourcing_ref}", 0)
    ctx.session.execute(select(func.pg_advisory_xact_lock(key)))


def handle_quote(ctx: Ctx, rfq: RFQ, parsed: SupplierMessage, message_id: str) -> str:
    """Record a supplier's quote (or decline) on its RFQ; counter if overpriced."""
    _lock(ctx, rfq.sourcing_ref)
    ctx.session.refresh(rfq)
    rfq.last_contact_at = ctx.now
    if rfq.status in (RFQStatus.AWARDED, RFQStatus.EXPIRED):
        return f"{rfq.reference}: reply after the award, kept for the record only"
    if parsed.kind == "decline":
        rfq.status = RFQStatus.DECLINED
        try_award(ctx, rfq.sourcing_ref)
        return f"{rfq.reference}: supplier declined"
    if parsed.kind != "quote":
        return f"{rfq.reference}: {parsed.kind} noted, no quote in it"
    lines = _rfq_lines(ctx, rfq)
    names = _names(ctx, [ln.product_id for ln in lines])
    matched = match_names(
        [p.product_text for p in parsed.lines], [(ln.id, names[ln.product_id]) for ln in lines]
    )
    by_id = {ln.id: ln for ln in lines}
    valid_until = parse_day(parsed.valid_until)
    new: list[tuple[RFQLine, Quote]] = []
    for i, line_id in sorted(matched.items()):
        pl = parsed.lines[i]
        price = parse_etb(pl.price_per_pack)
        ln = by_id[line_id]
        if price is None:
            continue
        pack = pl.pack_size if pl.pack_size and pl.pack_size > 0 else ln.pack_size
        for old in ctx.session.scalars(
            select(Quote).where(
                Quote.rfq_id == rfq.id,
                Quote.product_id == ln.product_id,
                Quote.status == QuoteStatus.RECEIVED,
            )
        ):
            old.status = QuoteStatus.COUNTERED
        q = Quote(
            tenant_id=ctx.tenant_id,
            rfq_id=rfq.id,
            supplier_id=rfq.supplier_id,
            product_id=ln.product_id,
            price_per_pack=price,
            pack_size=pack,
            qty_available_packs=pl.qty_available_packs
            if pl.qty_available_packs is None or pl.qty_available_packs >= 0
            else None,
            lead_time_days=pl.lead_time_days
            if pl.lead_time_days is None or 0 <= pl.lead_time_days <= 120
            else None,
            batch_expiry=parse_day(pl.batch_expiry),
            valid_until=valid_until,
            round=rfq.round,
            status=QuoteStatus.RECEIVED,
            source_message_id=message_id,
            created_at=ctx.now,
        )
        ctx.session.add(q)
        new.append((ln, q))
    ctx.session.flush()
    ignored = len(parsed.lines) - len(new)
    if not new:
        return f"{rfq.reference}: reply had no usable prices for our lines ({ignored} ignored)"
    rfq.status = RFQStatus.QUOTED
    _maybe_counter(ctx, rfq, new)
    try_award(ctx, rfq.sourcing_ref)
    return (
        f"{rfq.reference}: {len(new)} prices recorded (round {rfq.round}); {ignored} lines ignored"
    )


def _maybe_counter(ctx: Ctx, rfq: RFQ, new: list[tuple[RFQLine, Quote]]) -> Action | None:
    s = ctx.settings
    asks = []
    for ln, q in new:
        c = counter_offer(
            quoted_price_per_pack=q.price_per_pack,
            pack_size=q.pack_size,
            reference_unit_price=float(ln.reference_unit_price),
            rounds_done=rfq.round - 1,
            threshold_pct=s.counter_offer_threshold_pct,
            max_rounds=s.counter_offer_max_rounds,
        )
        if c is not None:
            asks.append((ln, q, c))
    if not asks:
        return None
    supplier = ctx.session.get(Supplier, rfq.supplier_id)
    assert supplier is not None
    products = {
        p.id: p
        for p in ctx.session.scalars(
            select(Product).where(Product.id.in_([ln.product_id for ln, _, _ in asks]))
        )
    }
    facts = {
        "kind": "counter",
        "reference": rfq.reference,
        "supplier_name": supplier.name,
        "round": rfq.round,
        "lines": [
            {
                "product": products[ln.product_id].name,
                "pack_size": q.pack_size,
                "quoted_price_per_pack": etb(q.price_per_pack),
                "target_price_per_pack": etb(c.target_price_per_pack),
                "qty_packs": ln.qty_packs,
            }
            for ln, q, c in asks
        ],
    }
    draft, usage = mail_service.write_email(ctx, "email.counter", facts, ref=f"rfq:{rfq.id}")
    named = mail_service.names_another_supplier(
        f"{draft.subject}\n{draft.body}", mail_service.other_supplier_names(ctx, rfq.supplier_id)
    )
    return actions_service.propose(
        ctx,
        ActionKind.COUNTER_OFFER,
        key=f"counter:{rfq.id}:{rfq.round}",
        payload={
            "rfq_id": rfq.id,
            "reference": rfq.reference,
            "round": rfq.round,
            "to": supplier.email,
            "subject": draft.subject,
            "body": draft.body,
            "names": named,
            "lines": [
                {
                    "product_id": ln.product_id,
                    "quote_id": q.id,
                    "quoted_price_per_pack": q.price_per_pack,
                    "target_price_per_pack": c.target_price_per_pack,
                    "pct_above_reference": round(c.pct_above_reference, 1),
                }
                for ln, q, c in asks
            ],
        },
        summary=(
            f"Counter {supplier.name} on {len(asks)} lines of {rfq.reference} "
            f"(round {rfq.round}): up to {max(c.pct_above_reference for _, _, c in asks):.0f}% "
            f"above the best recent price"
        ),
        value=sum(q.price_per_pack * ln.qty_packs for ln, q, _ in asks),
        reasoning=(
            f"Quotes more than {ctx.settings.counter_offer_threshold_pct:g}% above the best "
            f"recent price per unit; asking for that price without naming anyone."
        ),
        usage=usage,
    )


# ------------------------------------------------------------------ award


def try_award(ctx: Ctx, sourcing_ref: str, *, force: bool = False) -> list[int] | None:
    """Award when every supplier has answered or the deadline passed. Returns the new
    purchase order ids, or None if it is not time yet (or already awarded)."""
    _lock(ctx, sourcing_ref)
    rfqs = list(
        ctx.session.scalars(
            select(RFQ)
            .where(RFQ.sourcing_ref == sourcing_ref)
            .order_by(RFQ.id)
            .execution_options(populate_existing=True)  # as they are now that we hold the lock
        )
    )
    if not rfqs or any(r.status == RFQStatus.AWARDED for r in rfqs):
        return None
    closed = (RFQStatus.WITHDRAWN, RFQStatus.EXPIRED, RFQStatus.DECLINED)
    if _superseded(rfqs) and all(r.status in closed for r in rfqs):
        return None  # nobody is left to answer, and the newer plan buys what is needed
    rfq_ids = [r.id for r in rfqs]
    pending_counter = ctx.session.scalar(
        select(func.count())
        .select_from(Action)
        .where(
            Action.kind == ActionKind.COUNTER_OFFER,
            Action.status.in_((ActionStatus.PENDING_APPROVAL, ActionStatus.APPROVED)),
            Action.payload["rfq_id"].as_integer().in_(rfq_ids),
        )
    )
    pending_send = ctx.session.scalar(
        select(func.count())
        .select_from(Action)
        .where(
            Action.kind == ActionKind.SEND_RFQ,
            Action.status == ActionStatus.PENDING_APPROVAL,
            Action.payload["rfq_id"].as_integer().in_(rfq_ids),
        )
    )
    waiting = (
        any(r.status in PENDING_RFQ for r in rfqs) or bool(pending_counter) or bool(pending_send)
    )
    deadlines = [r.due_at for r in rfqs if r.due_at is not None]
    overdue = bool(deadlines) and ctx.now >= max(deadlines)
    if waiting and not (force or overdue):
        return None
    return _award(ctx, rfqs)


def _superseded(rfqs: list[RFQ]) -> bool:
    """A newer morning plan withdrew what this event had not sent yet."""
    return any(r.status == RFQStatus.WITHDRAWN for r in rfqs)


def _award(ctx: Ctx, rfqs: list[RFQ]) -> list[int]:
    superseded = _superseded(rfqs)
    run = ctx.session.get(PlanRun, rfqs[0].plan_run_id) if rfqs[0].plan_run_id else None
    plan_lines = list(run.lines) if run else []
    lines = [ln for r in rfqs for ln in _rfq_lines(ctx, r)]
    branch_units: dict[int, dict[int, int]] = {}
    for ln in lines:
        branch_units.setdefault(ln.product_id, {int(b): int(u) for b, u in ln.branch_units.items()})
    stats = all_supplier_stats(ctx.session, ctx.now)
    risks = {
        sid: SupplierRisk(sid, st.p_late, st.mean_delay_when_late, st.lead_time_mean)
        for sid, st in stats.items()
    }
    today = ctx.now.astimezone(EAT).date()
    # The latest quote per supplier and product; a countered price stands if the
    # supplier never answered the counter-offer.
    latest: dict[tuple[int, int], Quote] = {}
    for q in ctx.session.scalars(
        select(Quote)
        .where(
            Quote.rfq_id.in_([r.id for r in rfqs]),
            Quote.status.in_((QuoteStatus.RECEIVED, QuoteStatus.COUNTERED)),
        )
        .order_by(Quote.id)
    ):
        latest[(q.supplier_id, q.product_id)] = q
    quotes = list(latest.values())
    by_product: dict[int, list[Quote]] = defaultdict(list)
    for q in quotes:
        if q.valid_until is None or q.valid_until >= today:
            by_product[q.product_id].append(q)
    products = {
        p.id: p
        for p in ctx.session.scalars(select(Product).where(Product.id.in_(list(branch_units))))
    }
    sup_names = {s.id: s.name for s in ctx.session.scalars(select(Supplier))}

    # (supplier, branch) → lines for the new orders
    orders: dict[tuple[int, int], list[NewLine]] = defaultdict(list)
    origin_of: dict[tuple[int, int], str] = {}
    reasoning: list[str] = []
    won: set[int] = set()
    for pid, per_branch in sorted(branch_units.items()):
        pls = [p for p in plan_lines if p["product_id"] == pid]
        daily = sum(p.get("daily_mean", 0.0) for p in pls) or 0.1
        margin = max((p.get("unit_margin_weighted", 0.0) for p in pls), default=0.0)
        protected = {
            p["branch_id"]: (p["protected_sales"], p["protected_margin"], p["units"]) for p in pls
        }
        need = Need(pid, sum(per_branch.values()), daily, margin)
        options = [
            QuoteOption(
                q.id,
                q.supplier_id,
                q.price_per_pack,
                q.pack_size,
                q.qty_available_packs,
                q.lead_time_days,
                q.batch_expiry,
            )
            for q in by_product.get(pid, [])
        ]
        a = award(
            need,
            options,
            risks,
            as_of=today,
            min_sell_margin_days=ctx.settings.min_sell_margin_days,
        )
        name = products[pid].name
        if not a.lines:
            # Nobody quoted anything usable: fall back to the plan's own price-list line,
            # unless a newer plan has decided about this product since.
            for p in [] if superseded else pls:
                key = (p["supplier_id"], p["branch_id"])
                orders[key].append(
                    NewLine(
                        pid,
                        p["packs"],
                        p["pack_size"],
                        p["price_per_pack"],
                        p["protected_sales"],
                        p["protected_margin"],
                    )
                )
                origin_of.setdefault(key, "plan")
            rej = ", ".join(f"{sup_names.get(r.supplier_id)}: {r.reason}" for r in a.rejected)
            reasoning.append(
                f"{name}: no usable quote ({rej or 'none received'}); "
                + ("left to the newer plan" if superseded else "price-list order kept")
            )
            continue
        for al in a.lines:
            won.add(al.quote_id)
            _assign(orders, origin_of, pid, al, per_branch, protected)
        best = a.lines[0]
        losers = (
            ", ".join(f"{sup_names.get(r.supplier_id)} {r.reason}" for r in a.rejected)
            or "no other quotes"
        )
        reasoning.append(
            f"{name}: {sup_names.get(best.supplier_id)} at {etb(best.price_per_pack)} ETB/pack "
            f"(landed {best.landed_unit_cost / 100:.2f} ETB/unit "
            f"incl. {etb(best.risk_cost)} ETB risk); "
            f"{losers}" + (f"; {a.units_short} units not covered" if a.units_short else "")
        )
    # Price-list lines the morning plan held back because, without the sourced
    # products, their order was below the supplier's minimum: they join the awarded
    # order to the same supplier and branch, or go on their own.
    held = (run.summary.get("held_lines") or []) if run and not superseded else []
    for p in held:
        key = (p["supplier_id"], p["branch_id"])
        orders[key].append(
            NewLine(
                p["product_id"],
                p["packs"],
                p["pack_size"],
                p["price_per_pack"],
                p["protected_sales"],
                p["protected_margin"],
            )
        )
        origin_of.setdefault(key, "plan")
    if held:
        reasoning.append(f"{len(held)} price-list lines held for this award added to the orders.")
    for q in quotes:
        q.status = QuoteStatus.ACCEPTED if q.id in won else QuoteStatus.REJECTED
    winners = {q.supplier_id for q in quotes if q.id in won}
    for r in rfqs:
        if r.status not in (RFQStatus.DECLINED, RFQStatus.WITHDRAWN):
            r.status = RFQStatus.AWARDED if r.supplier_id in winners else RFQStatus.EXPIRED
    audit(
        ctx,
        "sourcing_awarded",
        inputs={"sourcing_ref": rfqs[0].sourcing_ref, "quotes": len(quotes)},
        reasoning="\n".join(reasoning),
    )
    po_ids: list[int] = []
    for (sid, bid), new_lines in sorted(orders.items()):
        po = orders_service.create_po(
            ctx,
            supplier_id=sid,
            branch_id=bid,
            lines=new_lines,
            origin="award" if origin_of.get((sid, bid)) != "plan" else "plan",
            plan_run_id=run.id if run else None,
            notes=f"Sourcing {rfqs[0].sourcing_ref}",
        )
        orders_service.propose_send(
            ctx, po, reasoning="\n".join(reasoning), inputs={"sourcing_ref": rfqs[0].sourcing_ref}
        )
        po_ids.append(po.id)
    return po_ids


def _assign(
    orders: dict[tuple[int, int], list[NewLine]],
    origin_of: dict[tuple[int, int], str],
    pid: int,
    al: AwardLine,
    per_branch: dict[int, int],
    protected: dict[int, tuple[int, int, int]],
) -> None:
    units = al.packs * al.pack_size
    for bid, u in split_by_branch(units, per_branch, al.pack_size).items():
        ps, pm, planned = protected.get(bid, (0, 0, 0))
        share = min(1.0, u / planned) if planned else 0.0
        key = (al.supplier_id, bid)
        orders[key].append(
            NewLine(
                pid,
                u // al.pack_size,
                al.pack_size,
                al.price_per_pack,
                round(ps * share),
                round(pm * share),
                al.quote_id,
            )
        )
        origin_of.setdefault(key, "award")


def award_overdue(ctx: Ctx) -> list[str]:
    """Award every sourcing event whose reply deadline has passed (hourly sweep)."""
    refs = ctx.session.scalars(
        select(RFQ.sourcing_ref)
        .where(RFQ.status.in_((*PENDING_RFQ, RFQStatus.QUOTED)), RFQ.due_at <= ctx.now)
        .distinct()
    )
    done = []
    for ref in list(refs):
        ids = try_award(ctx, ref)
        if ids is not None:
            done.append(f"{ref}: awarded, {len(ids)} orders")
    return done


# ------------------------------------------------------------------ handlers


class SendRFQHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(kind="send_rfq", value=action.value)

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        rfq = ctx.session.get(RFQ, action.payload["rfq_id"])
        assert rfq is not None
        msg = mail_service.send(
            ctx,
            to=action.payload["to"],
            subject=action.payload["subject"],
            body=action.payload["body"],
            ref=f"rfq:{rfq.id}",
            key=f"rfq:{rfq.id}:send",
        )
        rfq.thread_id = msg.thread_id
        rfq.status = RFQStatus.SENT
        rfq.sent_at = rfq.last_contact_at = ctx.now
        rfq.due_at = ctx.now + timedelta(hours=ctx.settings.rfq_response_hours)
        return ExecResult(f"{rfq.reference} sent", details={"message_id": msg.message_id})

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        rfq = ctx.session.get(RFQ, action.payload["rfq_id"])
        if rfq is not None and rfq.status == RFQStatus.DRAFT:
            rfq.status = RFQStatus.EXPIRED
            try_award(ctx, rfq.sourcing_ref)


class CounterHandler:
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts:
        return ActionFacts(
            kind="counter_offer",
            value=action.value,
            counter_round=int(action.payload["round"]),
            mentions_other_supplier=bool(action.payload.get("names")),
        )

    def execute(self, ctx: Ctx, action: Action) -> ExecResult:
        rfq = ctx.session.get(RFQ, action.payload["rfq_id"])
        assert rfq is not None
        msg = mail_service.send(
            ctx,
            to=action.payload["to"],
            subject=action.payload["subject"],
            body=action.payload["body"],
            ref=f"rfq:{rfq.id}",
            key=f"rfq:{rfq.id}:counter:{action.payload['round']}",
            thread_id=rfq.thread_id,
        )
        for line in action.payload["lines"]:
            q = ctx.session.get(Quote, line["quote_id"])
            if q is not None and q.status == QuoteStatus.RECEIVED:
                q.status = QuoteStatus.COUNTERED
        rfq.round += 1
        rfq.status = RFQStatus.COUNTERED
        rfq.last_contact_at = ctx.now
        rfq.due_at = ctx.now + timedelta(hours=ctx.settings.rfq_response_hours)
        return ExecResult(
            f"counter-offer round {action.payload['round']} sent on {rfq.reference}",
            details={"message_id": msg.message_id},
        )

    def on_reject(self, ctx: Ctx, action: Action) -> None:
        rfq = ctx.session.get(RFQ, action.payload["rfq_id"])
        if rfq is not None:
            try_award(ctx, rfq.sourcing_ref)


actions_service.register(ActionKind.SEND_RFQ, SendRFQHandler())
actions_service.register(ActionKind.COUNTER_OFFER, CounterHandler())
