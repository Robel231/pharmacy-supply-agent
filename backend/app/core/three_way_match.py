"""Three-way match: the supplier's invoice against the purchase order and the
supplier's confirmation, after staff have counted what arrived.

Inputs are the PO lines (ordered units and price, plus the supplier's confirmed
quantity and price when it confirmed), the invoice lines as read from the photo (free
product text, quantity, unit price, lot, expiry) with the staff count where it differs,
and the supplier's terms (promised minimum shelf life).

**1. Product.** Each invoice line's text is matched to the catalogue
(`core.product_match`), preferring products on this PO. A line staff already resolved
carries its `product_id` and skips the matcher.

**2. Relation to the PO.**
- *exact*: the product is on the PO, and the text does not contradict it (no
  disagreeing strength or form, a pack pattern that fits the supplier's pack);
- *substitute*: a different strength, form or pack of an ordered product, or a
  different product with the same ingredients as an ordered line (by RxNorm
  ingredient ids when both sides have them, else by normalised generic names);
- *not_ordered*: neither; *unmatched*: the text matched nothing well enough.

**3. Quantities and prices.** Invoices bill per pack or per unit. When the extraction
did not say which, the basis whose implied pack price is closer (in ratio) to the
agreed pack price wins. Money is integer santim; a per-unit amount is
`round(units · price_per_pack / pack_size)`.

**4. Differences per invoice line:** duplicate line (same product, lot, quantity and
price as an earlier line: excluded from the counts), missing lot or expiry (blocks
receiving: recalls and FEFO need both), expired on arrival, shelf life below the
supplier's promised minimum, price above the confirmed price (beyond a tolerance for
rounding), line total that does not equal quantity × price, low-confidence match.

**5. Differences per PO line** over all its exact, non-duplicate invoice lines (a
product may arrive in several lots):

    expected = confirmed units (else ordered units)
    billed_not_received = max(0, billed − received)          → credit note
    short   = expected − received, if positive               → credit note for the
              billed part, "deliver the balance" for the rest
    over    = received − ordered, if positive                → return for credit
              (the billed part beyond the order)
    received above the confirmation but within the order is accepted (info).

A PO line with nothing on the invoice is `not_delivered`.

**Money impact** of each difference is what is at stake in santim: the value of
missing goods at the agreed price, the overcharge on a price difference, the billed
value of a short-dated, expired, duplicate, substituted or unordered line. **Claim
lines** carry the remedy the supplier email asks for: `credit_note` and
`return_for_credit` are money owed to us, `replacement` and `deliver_balance` goods
owed to us.

**Suggested units to book** per line (staff confirm before any batch is created):
everything received on clean lines and on lines with only a price or arithmetic
difference (book the goods, claim the money); nothing on lines that are blocked,
duplicated, expired, short-dated (returned for replacement), substituted, unordered or
unmatched, until staff decide otherwise.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Literal

from app.core.product_match import (
    CatalogItem,
    Confidence,
    ProductMatch,
    match_product,
    pack_consistent,
    parse_pack,
    prepare_catalog,
    split_ingredients,
)

QtyBasis = Literal["pack", "unit"]
Relation = Literal["exact", "substitute", "not_ordered", "unmatched"]
IssueKind = Literal[
    "unmatched",
    "low_confidence_match",
    "not_ordered",
    "substitute",
    "duplicate_line",
    "missing_lot",
    "missing_expiry",
    "expired",
    "short_shelf_life",
    "price_above_confirmed",
    "line_total_mismatch",
    "short",
    "not_delivered",
    "over",
    "billed_not_received",
    "above_confirmation",
]
Severity = Literal["block", "review", "claim", "info"]
Remedy = Literal["credit_note", "return_for_credit", "replacement", "deliver_balance"]
LineStatus = Literal["ok", "difference", "needs_review"]
MatchStatus = Literal["clean", "differences", "needs_review"]

MONEY_REMEDIES: frozenset[str] = frozenset({"credit_note", "return_for_credit"})
_CONFIDENCE_RANK = {"high": 2, "medium": 1, "low": 0}


# ------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class OrderLine:
    """One PO line with the supplier's confirmation (if it confirmed)."""

    po_line_id: int
    product_id: int
    qty_ordered: int  # units
    pack_size: int
    price_per_pack: int  # santim, as on the PO
    qty_confirmed: int | None = None  # units
    confirmed_price_per_pack: int | None = None

    @property
    def expected_units(self) -> int:
        return self.qty_ordered if self.qty_confirmed is None else self.qty_confirmed

    @property
    def agreed_price_per_pack(self) -> int:
        if self.confirmed_price_per_pack is None:
            return self.price_per_pack
        return self.confirmed_price_per_pack


@dataclass(frozen=True)
class InvoiceLine:
    line_no: int
    product_text: str
    qty: int  # as billed, in `qty_basis`
    unit_price: int  # santim per billed unit (a pack or a sales unit)
    lot: str | None = None
    expiry: date | None = None
    qty_basis: QtyBasis | None = None  # None: infer from the agreed price
    received_qty: int | None = None  # staff count in the same basis; None = as billed
    product_id: int | None = None  # resolved by staff: skips text matching
    line_total: int | None = None  # as printed, santim


@dataclass(frozen=True)
class MatchSettings:
    receive_date: date
    min_shelf_life_days: int  # the supplier's promised minimum at delivery
    price_tolerance_pct: float = 0.5
    price_tolerance_abs: int = 50  # santim per pack: invoice rounding
    line_total_tolerance: int = 100  # santim
    min_confidence: Confidence = "medium"  # weaker matches need a person


# ------------------------------------------------------------------------ outputs


@dataclass(frozen=True)
class Issue:
    kind: IssueKind
    severity: Severity
    money_impact: int  # santim at stake
    units: int
    detail: str


@dataclass(frozen=True)
class ClaimLine:
    kind: IssueKind
    remedy: Remedy
    product_id: int | None
    po_line_id: int | None
    invoice_line_no: int | None
    units: int
    amount: int  # santim
    description: str


@dataclass(frozen=True)
class LineResult:
    line_no: int
    product_text: str
    product_id: int | None
    match: ProductMatch
    relation: Relation
    po_line_id: int | None  # the PO line it fills (exact) or stands in for (substitute)
    qty_basis: QtyBasis
    basis_inferred: bool
    pack_size: int
    units_billed: int
    units_received: int
    price_per_pack: int  # invoiced, santim
    agreed_price_per_pack: int | None
    billed_amount: int
    lot: str | None
    expiry: date | None
    shelf_life_days: int | None
    issues: tuple[Issue, ...]
    suggested_units_to_book: int
    status: LineStatus


@dataclass(frozen=True)
class OrderLineResult:
    po_line_id: int
    product_id: int
    qty_ordered: int
    qty_expected: int
    units_billed: int
    units_received: int
    invoice_lines: tuple[int, ...]
    issues: tuple[Issue, ...]
    status: Literal["ok", "short", "over", "not_delivered", "difference"]


@dataclass(frozen=True)
class MatchResult:
    status: MatchStatus
    lines: tuple[LineResult, ...]
    order_lines: tuple[OrderLineResult, ...]
    claims: tuple[ClaimLine, ...]
    invoice_total: int  # Σ billed, santim
    credit_claimed: int  # credit notes + returns for credit
    goods_claimed_value: int  # replacements + balances to deliver, at the agreed price
    payable_after_claims: int
    issue_counts: dict[str, int] = field(default_factory=dict)


# -------------------------------------------------------------------------- logic


def _money(units: int, price_per_pack: int, pack_size: int) -> int:
    """`round(units · price_per_pack / pack_size)` in integers (half up)."""
    size = max(1, pack_size)
    return (units * price_per_pack * 2 + size) // (2 * size)


def normalise_lot(lot: str | None) -> str | None:
    if lot is None:
        return None
    out = "".join(ch for ch in lot.upper() if ch.isalnum())
    for prefix in ("LOTNO", "LOT", "BATCHNO", "BATCH", "BN"):
        if out.startswith(prefix) and len(out) > len(prefix) + 2:
            out = out[len(prefix) :]
            break
    return out or None


def _infer_basis(unit_price: int, agreed_ppp: int | None, pack_size: int) -> tuple[QtyBasis, bool]:
    if pack_size <= 1 or agreed_ppp is None or agreed_ppp <= 0 or unit_price <= 0:
        return "pack", True
    as_pack = abs(math.log(unit_price / agreed_ppp))
    as_unit = abs(math.log(unit_price * pack_size / agreed_ppp))
    return ("pack" if as_pack <= as_unit else "unit"), True


def _same_ingredients(a: CatalogItem, b: CatalogItem) -> bool:
    if a.ingredient_rxcuis and b.ingredient_rxcuis:
        return a.ingredient_rxcuis == b.ingredient_rxcuis
    return split_ingredients(a.generic) == split_ingredients(b.generic)


def _status(issues: Sequence[Issue]) -> LineStatus:
    if any(i.severity in ("block", "review") for i in issues):
        return "needs_review"
    if any(i.severity == "claim" for i in issues):
        return "difference"
    return "ok"


@dataclass
class _Findings:
    """Issues and claims for one invoice line or one PO line."""

    product_id: int | None
    po_line_id: int | None
    line_no: int | None
    issues: list[Issue] = field(default_factory=list)
    claims: list[ClaimLine] = field(default_factory=list)

    def flag(
        self, kind: IssueKind, severity: Severity, money: int, units: int, detail: str
    ) -> None:
        self.issues.append(Issue(kind, severity, max(0, money), max(0, units), detail))

    def claim(self, kind: IssueKind, remedy: Remedy, units: int, amount: int, text: str) -> None:
        self.claims.append(
            ClaimLine(
                kind, remedy, self.product_id, self.po_line_id, self.line_no, units, amount, text
            )
        )


def _relation(
    inv: InvoiceLine,
    match: ProductMatch,
    items: Mapping[int, CatalogItem],
    by_product: Mapping[int, OrderLine],
    order: Sequence[OrderLine],
) -> tuple[Relation, OrderLine | None, str]:
    """How an invoice line relates to the PO, the PO line it concerns, and why."""
    pid = match.product_id
    if pid is None:
        return "unmatched", None, ""
    item = items[pid]
    if pid in by_product:
        po_line = by_product[pid]
        conflicts = []
        if inv.product_id is None and match.strength == "disagree":
            conflicts.append("strength")
        if inv.product_id is None and match.form == "disagree":
            conflicts.append("form")
        pack = parse_pack(inv.product_text)
        if pack and not pack_consistent(pack, replace(item, pack_size=po_line.pack_size)):
            conflicts.append("pack")
        if conflicts:
            return "substitute", po_line, f"different {' and '.join(conflicts)} from the order"
        return "exact", po_line, ""
    for ol in order:
        other = items.get(ol.product_id)
        if other is not None and _same_ingredients(item, other):
            diffs = [
                what
                for what, x, y in (
                    ("strength", item.strength, other.strength),
                    ("form", item.form, other.form),
                    ("pack", item.pack_size, other.pack_size),
                )
                if x != y
            ]
            why = f"{item.name} in place of ordered {other.name}"
            return "substitute", ol, why + (f" (different {', '.join(diffs)})" if diffs else "")
    return "not_ordered", None, ""


@dataclass(frozen=True)
class _Billing:
    """One invoice line in the supplier's pack."""

    pack_size: int
    agreed: int | None  # agreed price per pack, santim
    ppp: int  # invoiced price per pack, santim
    billed: int  # santim
    units_billed: int
    units_received: int
    shelf_days: int | None


def _check_invoice_line(
    inv: InvoiceLine,
    f: _Findings,
    relation: Relation,
    sub_reason: str,
    match: ProductMatch,
    b: _Billing,
    duplicate_of: int | None,
    settings: MatchSettings,
) -> int:
    """Flag the differences of one invoice line; returns the units suggested to book."""
    book = b.units_received
    if relation == "unmatched":
        f.flag(
            "unmatched", "review", b.billed, b.units_billed,
            f"no catalogue product matches '{inv.product_text}'",
        )  # fmt: skip
        book = 0
    elif (
        match.confidence is not None
        and _CONFIDENCE_RANK[match.confidence] < _CONFIDENCE_RANK[settings.min_confidence]
    ):
        f.flag(
            "low_confidence_match", "review", 0, 0,
            f"matched with {match.confidence} confidence (score {match.score:.0f})",
        )  # fmt: skip

    if duplicate_of is not None:
        f.flag(
            "duplicate_line", "claim", b.billed, b.units_billed,
            f"same product, lot, quantity and price as line {duplicate_of}",
        )  # fmt: skip
        f.claim(
            "duplicate_line", "credit_note", b.units_billed, b.billed,
            f"Line {inv.line_no} bills line {duplicate_of} twice",
        )  # fmt: skip
        book = 0

    if relation == "not_ordered":
        f.flag("not_ordered", "review", b.billed, b.units_billed, "not on the purchase order")
        f.claim(
            "not_ordered", "return_for_credit", b.units_received, b.billed,
            "Delivered and billed without an order",
        )  # fmt: skip
        book = 0
    elif relation == "substitute":
        f.flag("substitute", "review", b.billed, b.units_billed, sub_reason)
        f.claim(
            "substitute", "return_for_credit", b.units_received, b.billed,
            f"Substituted without agreement: {sub_reason}",
        )  # fmt: skip
        book = 0

    if relation != "unmatched":
        if not normalise_lot(inv.lot):
            f.flag("missing_lot", "block", 0, 0, "no lot number: needed for recalls")
            book = 0
        if inv.expiry is None or b.shelf_days is None:
            f.flag("missing_expiry", "block", 0, 0, "no expiry date: needed for FEFO")
            book = 0
        elif b.shelf_days <= 0:
            f.flag(
                "expired", "block", b.billed, b.units_received,
                f"expired on {inv.expiry.isoformat()}",
            )  # fmt: skip
            f.claim(
                "expired", "return_for_credit", b.units_received, b.billed,
                "Delivered already expired",
            )  # fmt: skip
            book = 0
        elif b.shelf_days < settings.min_shelf_life_days:
            minimum = settings.min_shelf_life_days
            f.flag(
                "short_shelf_life", "claim", b.billed, b.units_received,
                f"{b.shelf_days} days of shelf life left, supplier promised at least {minimum}",
            )  # fmt: skip
            f.claim(
                "short_shelf_life", "replacement", b.units_received, b.billed,
                f"Replace with stock expiring after {minimum} days "
                f"(this lot: {b.shelf_days} days)",
            )  # fmt: skip
            book = 0

    if relation == "exact" and b.agreed is not None and duplicate_of is None:
        agreed = b.agreed
        tol = max(
            settings.price_tolerance_abs, math.ceil(agreed * settings.price_tolerance_pct / 100)
        )
        if b.ppp > agreed + tol:
            over = _money(b.units_billed, b.ppp - agreed, b.pack_size)
            pct = 100.0 * (b.ppp - agreed) / agreed
            prices = f"{b.ppp / 100:,.2f} per pack against {agreed / 100:,.2f} agreed"
            f.flag(
                "price_above_confirmed", "claim", over, b.units_billed, f"{prices} (+{pct:.1f}%)"
            )
            f.claim(
                "price_above_confirmed", "credit_note", b.units_billed, over, f"Billed {prices}"
            )

    total = inv.line_total
    if total is not None and abs(total - b.billed) > settings.line_total_tolerance:
        diff = total - b.billed
        f.flag(
            "line_total_mismatch", "review" if diff < 0 else "claim", diff, 0,
            f"line total {total / 100:,.2f} is not {inv.qty} × {inv.unit_price / 100:,.2f}",
        )  # fmt: skip
        if diff > 0:
            f.claim(
                "line_total_mismatch", "credit_note", 0, diff,
                "Line total above quantity × unit price",
            )  # fmt: skip
    return max(0, book)


OrderStatus = Literal["ok", "short", "over", "not_delivered", "difference"]


def _check_order_line(
    ol: OrderLine, f: _Findings, billed_u: int, recv: int, delivered: bool, inv_ppp: int
) -> OrderStatus:
    """Flag the quantity differences of one PO line over all its exact invoice lines."""
    expected = ol.expected_units
    agreed = ol.agreed_price_per_pack
    size = ol.pack_size
    if not delivered:
        if expected <= 0:
            return "ok"
        value = _money(expected, agreed, size)
        f.flag("not_delivered", "claim", value, expected, "on the order but not on the invoice")
        f.claim(
            "not_delivered", "deliver_balance", expected, value,
            f"Deliver the {expected} units ordered",
        )  # fmt: skip
        return "not_delivered"
    status: OrderStatus = "ok"
    bnr = max(0, billed_u - recv)
    if bnr:
        amount = _money(bnr, inv_ppp, size)
        f.flag(
            "billed_not_received", "claim", amount, bnr, f"billed {billed_u} units, received {recv}"
        )
        f.claim(
            "billed_not_received", "credit_note", bnr, amount,
            f"Billed {billed_u} units, {recv} arrived",
        )  # fmt: skip
        status = "difference"
    if recv < expected:
        short = expected - recv
        f.flag(
            "short", "claim", _money(short, agreed, size), short,
            f"received {recv} of {expected} units",
        )  # fmt: skip
        balance = max(0, expected - max(recv, billed_u))
        if balance:
            f.claim(
                "short", "deliver_balance", balance, _money(balance, agreed, size),
                f"Deliver the remaining {balance} units",
            )  # fmt: skip
        return "short"
    if recv > ol.qty_ordered:
        over = recv - ol.qty_ordered
        billed_over = min(over, max(0, billed_u - ol.qty_ordered))
        f.flag(
            "over", "claim", _money(over, inv_ppp, size), over,
            f"received {recv} units, ordered {ol.qty_ordered}",
        )  # fmt: skip
        if billed_over:
            f.claim(
                "over", "return_for_credit", billed_over, _money(billed_over, inv_ppp, size),
                f"Collect the {billed_over} units not ordered",
            )  # fmt: skip
        return "over"
    if recv > expected:
        f.flag(
            "above_confirmation", "info", 0, recv - expected,
            f"received {recv}, confirmed {expected}, ordered {ol.qty_ordered}",
        )  # fmt: skip
    return status


def _billing(
    inv: InvoiceLine,
    po_line: OrderLine | None,
    item: CatalogItem | None,
    settings: MatchSettings,
) -> tuple[_Billing, QtyBasis, bool]:
    if po_line is not None:
        pack_size = po_line.pack_size
    else:
        pack_size = item.pack_size if item is not None else 1
    agreed = po_line.agreed_price_per_pack if po_line is not None else None
    if inv.qty_basis is not None:
        basis, inferred = inv.qty_basis, False
    else:
        basis, inferred = _infer_basis(inv.unit_price, agreed, pack_size)
    per = pack_size if basis == "pack" else 1
    received = inv.received_qty if inv.received_qty is not None else inv.qty
    b = _Billing(
        pack_size=pack_size,
        agreed=agreed,
        ppp=inv.unit_price if basis == "pack" else inv.unit_price * pack_size,
        billed=inv.qty * inv.unit_price,
        units_billed=inv.qty * per,
        units_received=received * per,
        shelf_days=(inv.expiry - settings.receive_date).days if inv.expiry else None,
    )
    return b, basis, inferred


def three_way_match(
    invoice: Sequence[InvoiceLine],
    order: Sequence[OrderLine],
    catalog: Sequence[CatalogItem],
    settings: MatchSettings,
    ingredient_hints: Mapping[int, frozenset[str]] | None = None,
) -> MatchResult:
    """Match an invoice to its PO and confirmation (see the module docstring).

    `ingredient_hints[line_no]` are RxNorm ingredient ids the caller resolved for that
    line's text, used by the product matcher."""
    prepared = prepare_catalog(catalog)
    items = {c.product_id: c for c in catalog}
    hints = ingredient_hints or {}
    by_product: dict[int, OrderLine] = {}
    for ol in order:
        by_product.setdefault(ol.product_id, ol)
    on_po = frozenset(by_product)

    results: list[LineResult] = []
    claims: list[ClaimLine] = []
    seen: dict[tuple[int | str, str | None, int, int], int] = {}
    agg_billed: dict[int, int] = defaultdict(int)
    agg_received: dict[int, int] = defaultdict(int)
    agg_lines: dict[int, list[int]] = defaultdict(list)
    agg_price: dict[int, int] = {}

    for inv in invoice:
        if inv.product_id is not None and inv.product_id in items:
            match = ProductMatch(
                inv.product_text, inv.product_id, 100.0, "high", 100.0, "agree", "agree", None,
                "given",
            )  # fmt: skip
        else:
            match = match_product(
                inv.product_text, prepared, prefer=on_po, ingredient_rxcuis=hints.get(inv.line_no)
            )
        pid = match.product_id
        relation, po_line, sub_reason = _relation(inv, match, items, by_product, order)
        b, basis, inferred = _billing(inv, po_line, items.get(pid) if pid else None, settings)

        key = (
            pid if pid is not None else inv.product_text.lower(),
            normalise_lot(inv.lot),
            inv.qty,
            inv.unit_price,
        )
        duplicate_of = seen.get(key)
        if duplicate_of is None:
            seen[key] = inv.line_no

        f = _Findings(pid, po_line.po_line_id if po_line else None, inv.line_no)
        book = _check_invoice_line(inv, f, relation, sub_reason, match, b, duplicate_of, settings)
        claims.extend(f.claims)
        if relation == "exact" and po_line is not None and duplicate_of is None:
            agg_billed[po_line.po_line_id] += b.units_billed
            agg_received[po_line.po_line_id] += b.units_received
            agg_lines[po_line.po_line_id].append(inv.line_no)
            agg_price[po_line.po_line_id] = b.ppp
        results.append(
            LineResult(
                line_no=inv.line_no,
                product_text=inv.product_text,
                product_id=pid,
                match=match,
                relation=relation,
                po_line_id=f.po_line_id,
                qty_basis=basis,
                basis_inferred=inferred,
                pack_size=b.pack_size,
                units_billed=b.units_billed,
                units_received=b.units_received,
                price_per_pack=b.ppp,
                agreed_price_per_pack=b.agreed,
                billed_amount=b.billed,
                lot=inv.lot,
                expiry=inv.expiry,
                shelf_life_days=b.shelf_days,
                issues=tuple(f.issues),
                suggested_units_to_book=book,
                status=_status(f.issues),
            )
        )

    order_results: list[OrderLineResult] = []
    for ol in order:
        lid = ol.po_line_id
        f = _Findings(ol.product_id, lid, None)
        o_status = _check_order_line(
            ol, f, agg_billed.get(lid, 0), agg_received.get(lid, 0), bool(agg_lines.get(lid)),
            agg_price.get(lid, ol.agreed_price_per_pack),
        )  # fmt: skip
        claims.extend(f.claims)
        order_results.append(
            OrderLineResult(
                po_line_id=lid,
                product_id=ol.product_id,
                qty_ordered=ol.qty_ordered,
                qty_expected=ol.expected_units,
                units_billed=agg_billed.get(lid, 0),
                units_received=agg_received.get(lid, 0),
                invoice_lines=tuple(agg_lines.get(lid, [])),
                issues=tuple(f.issues),
                status=o_status,
            )
        )

    invoice_total = sum(r.billed_amount for r in results)
    credit = sum(c.amount for c in claims if c.remedy in MONEY_REMEDIES)
    goods = sum(c.amount for c in claims if c.remedy not in MONEY_REMEDIES)
    all_issues = [i for r in results for i in r.issues] + [
        i for o in order_results for i in o.issues
    ]
    counts: dict[str, int] = defaultdict(int)
    for i in all_issues:
        counts[i.kind] += 1
    overall: MatchStatus
    if any(i.severity in ("block", "review") for i in all_issues):
        overall = "needs_review"
    elif claims:
        overall = "differences"
    else:
        overall = "clean"
    return MatchResult(
        status=overall,
        lines=tuple(results),
        order_lines=tuple(order_results),
        claims=tuple(claims),
        invoice_total=invoice_total,
        credit_claimed=credit,
        goods_claimed_value=goods,
        payable_after_claims=invoice_total - credit,
        issue_counts=dict(counts),
    )
