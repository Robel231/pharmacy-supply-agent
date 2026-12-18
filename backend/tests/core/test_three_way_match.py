"""Three-way match: invoice vs purchase order vs supplier confirmation."""

from __future__ import annotations

from datetime import date, timedelta

from app.core.product_match import CatalogItem
from app.core.three_way_match import (
    InvoiceLine,
    MatchResult,
    MatchSettings,
    OrderLine,
    normalise_lot,
    three_way_match,
)

ETB = 100
TODAY = date(2026, 12, 18)
GOOD_EXPIRY = TODAY + timedelta(days=700)

CATALOG = [
    CatalogItem(1, "Amoxicillin 500 mg capsule", "Amoxicillin", "500 mg", "capsule", 10, 10,
                ("Amoxil 500 mg",)),
    CatalogItem(2, "Amoxicillin 250 mg capsule", "Amoxicillin", "250 mg", "capsule", 10, 10,
                ("Amoxil 250 mg",)),
    CatalogItem(3, "Paracetamol 500 mg tablet", "Paracetamol", "500 mg", "tablet", 10, 10,
                ("Panadol 500 mg", "PCM 500 mg")),
    CatalogItem(4, "Metformin 500 mg tablet", "Metformin", "500 mg", "tablet", 10, 10),
    CatalogItem(5, "Ceftriaxone 1 g injection", "Ceftriaxone", "1 g", "injection", 10, 1),
]  # fmt: skip

# 10 packs of 10 strips of amoxicillin 500 at 450 birr a pack; 20 packs of paracetamol
# at 120 birr; 5 packs of metformin at 300 birr.
AMOX = OrderLine(101, 1, qty_ordered=100, pack_size=10, price_per_pack=450 * ETB)
PCM = OrderLine(102, 3, qty_ordered=200, pack_size=10, price_per_pack=120 * ETB)
MET = OrderLine(103, 4, qty_ordered=50, pack_size=10, price_per_pack=300 * ETB)
SETTINGS = MatchSettings(receive_date=TODAY, min_shelf_life_days=365)


def line(no: int, text: str, qty: int, price_etb: float, **kw: object) -> InvoiceLine:
    base: dict[str, object] = dict(lot=f"LOT{no:04d}", expiry=GOOD_EXPIRY, qty_basis="pack")
    base.update(kw)
    return InvoiceLine(no, text, qty, round(price_etb * ETB), **base)  # type: ignore[arg-type]


def run(
    lines: list[InvoiceLine], order: list[OrderLine] | None = None, **kw: object
) -> MatchResult:
    s = MatchSettings(**{**SETTINGS.__dict__, **kw})  # type: ignore[arg-type]
    return three_way_match(lines, order if order is not None else [AMOX, PCM, MET], CATALOG, s)


def kinds(r: MatchResult) -> set[str]:
    return set(r.issue_counts)


CLEAN = [
    line(1, "Amoxil 500mg caps 10x10", 10, 450),
    line(2, "PARACETAMOL 500MG TAB", 20, 120),
    line(3, "Metformin HCl 500 mg tablets", 5, 300),
]


# ----------------------------------------------------------------------- clean


def test_clean_invoice_has_no_differences() -> None:
    r = run(CLEAN)
    assert r.status == "clean"
    assert r.claims == ()
    assert r.issue_counts == {}
    assert [x.product_id for x in r.lines] == [1, 3, 4]
    assert all(x.relation == "exact" and x.status == "ok" for x in r.lines)
    assert [x.suggested_units_to_book for x in r.lines] == [100, 200, 50]
    assert r.invoice_total == (4_500 + 2_400 + 1_500) * ETB
    assert r.payable_after_claims == r.invoice_total
    assert all(o.status == "ok" for o in r.order_lines)


# ----------------------------------------------------------------- quantities


def test_short_shipment_claims_the_balance_at_the_agreed_price() -> None:
    r = run([line(1, "Amoxil 500mg caps", 7, 450), *CLEAN[1:]])
    amox = r.order_lines[0]
    assert amox.status == "short"
    assert amox.units_received == 70
    short = next(i for i in amox.issues if i.kind == "short")
    assert short.units == 30
    assert short.money_impact == 3 * 450 * ETB
    (claim,) = r.claims
    assert claim.remedy == "deliver_balance"
    assert claim.units == 30 and claim.amount == 3 * 450 * ETB
    assert r.credit_claimed == 0  # nothing was billed for the missing goods
    assert r.goods_claimed_value == 3 * 450 * ETB
    assert r.status == "differences"


def test_billed_but_not_received_is_a_credit_note() -> None:
    # Billed 10 packs, staff counted 8.
    r = run([line(1, "Amoxil 500mg caps", 10, 450, received_qty=8), *CLEAN[1:]])
    amox = r.order_lines[0]
    assert {i.kind for i in amox.issues} == {"billed_not_received", "short"}
    (claim,) = r.claims  # the balance is billed already, so the claim is money
    assert claim.remedy == "credit_note"
    assert claim.units == 20 and claim.amount == 2 * 450 * ETB
    assert r.payable_after_claims == r.invoice_total - 2 * 450 * ETB
    assert r.lines[0].suggested_units_to_book == 80


def test_over_delivery_returns_the_billed_excess() -> None:
    r = run([line(1, "Amoxil 500mg caps", 12, 450), *CLEAN[1:]])
    amox = r.order_lines[0]
    assert amox.status == "over"
    (claim,) = r.claims
    assert claim.kind == "over" and claim.remedy == "return_for_credit"
    assert claim.units == 20 and claim.amount == 2 * 450 * ETB


def test_partial_confirmation_delivered_in_full_is_not_short() -> None:
    amox = OrderLine(101, 1, 100, 10, 450 * ETB, qty_confirmed=60)
    r = run([line(1, "Amoxil 500mg caps", 6, 450), *CLEAN[1:]], [amox, PCM, MET])
    assert r.order_lines[0].status == "ok"
    assert r.status == "clean"


def test_above_confirmation_but_within_order_is_only_information() -> None:
    amox = OrderLine(101, 1, 100, 10, 450 * ETB, qty_confirmed=60)
    r = run([line(1, "Amoxil 500mg caps", 8, 450), *CLEAN[1:]], [amox, PCM, MET])
    assert [i.kind for i in r.order_lines[0].issues] == ["above_confirmation"]
    assert r.claims == ()
    assert r.status == "clean"


def test_order_line_missing_from_invoice_is_not_delivered() -> None:
    r = run(CLEAN[:2])
    met = r.order_lines[2]
    assert met.status == "not_delivered"
    (claim,) = r.claims
    assert claim.remedy == "deliver_balance" and claim.po_line_id == 103
    assert claim.amount == 5 * 300 * ETB


def test_two_lots_of_one_product_fill_one_order_line() -> None:
    r = run(
        [
            line(1, "Amoxil 500mg caps", 6, 450, lot="A1"),
            line(2, "Amoxil 500mg caps", 4, 450, lot="A2"),
            *CLEAN[1:],
        ]
    )
    assert r.order_lines[0].status == "ok"
    assert r.order_lines[0].invoice_lines == (1, 2)
    assert r.status == "clean"


# ----------------------------------------------------------------------- prices


def test_price_above_confirmed_price_is_claimed_as_credit() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 495), *CLEAN[1:]])
    issue = r.lines[0].issues[0]
    assert issue.kind == "price_above_confirmed"
    assert issue.money_impact == 10 * 45 * ETB
    (claim,) = r.claims
    assert claim.remedy == "credit_note" and claim.amount == 10 * 45 * ETB
    # the goods are fine: book them, claim the money
    assert r.lines[0].suggested_units_to_book == 100
    assert r.lines[0].status == "difference"


def test_confirmed_price_overrides_the_po_price() -> None:
    amox = OrderLine(101, 1, 100, 10, 450 * ETB, confirmed_price_per_pack=480 * ETB)
    r = run([line(1, "Amoxil 500mg caps", 10, 480), *CLEAN[1:]], [amox, PCM, MET])
    assert r.status == "clean"
    r2 = run([line(1, "Amoxil 500mg caps", 10, 500), *CLEAN[1:]], [amox, PCM, MET])
    assert r2.claims[0].amount == 10 * 20 * ETB


def test_rounding_within_tolerance_is_not_a_difference() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450.40), *CLEAN[1:]])
    assert r.status == "clean"


def test_lower_price_is_not_a_claim() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 400), *CLEAN[1:]])
    assert r.status == "clean"


def test_per_unit_pricing_is_inferred_from_the_agreed_price() -> None:
    # 100 strips at 45 birr each is the same as 10 packs at 450.
    r = run([line(1, "Amoxil 500mg caps", 100, 45, qty_basis=None), *CLEAN[1:]])
    x = r.lines[0]
    assert x.qty_basis == "unit" and x.basis_inferred
    assert x.units_billed == 100
    assert x.price_per_pack == 450 * ETB
    assert r.status == "clean"


def test_per_pack_pricing_is_inferred_too() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, qty_basis=None), *CLEAN[1:]])
    assert r.lines[0].qty_basis == "pack"
    assert r.lines[0].units_billed == 100


def test_line_total_that_does_not_add_up_is_flagged() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, line_total=4_800 * ETB), *CLEAN[1:]])
    assert "line_total_mismatch" in kinds(r)
    claim = next(c for c in r.claims if c.kind == "line_total_mismatch")
    assert claim.amount == 300 * ETB


# ------------------------------------------------------------------ shelf life


def test_short_dated_batch_is_returned_for_replacement() -> None:
    short = TODAY + timedelta(days=120)
    r = run([line(1, "Amoxil 500mg caps", 10, 450, expiry=short), *CLEAN[1:]])
    x = r.lines[0]
    assert x.shelf_life_days == 120
    assert [i.kind for i in x.issues] == ["short_shelf_life"]
    assert x.issues[0].money_impact == 4_500 * ETB
    assert x.suggested_units_to_book == 0
    (claim,) = r.claims
    assert claim.remedy == "replacement" and claim.units == 100


def test_shelf_life_exactly_at_the_minimum_is_accepted() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, expiry=TODAY + timedelta(days=365)), *CLEAN[1:]])
    assert r.status == "clean"


def test_expired_on_arrival_blocks_the_line() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, expiry=TODAY), *CLEAN[1:]])
    x = r.lines[0]
    assert x.issues[0].kind == "expired" and x.issues[0].severity == "block"
    assert x.suggested_units_to_book == 0
    assert r.status == "needs_review"
    assert any(c.kind == "expired" and c.remedy == "return_for_credit" for c in r.claims)


def test_missing_lot_and_expiry_block_receiving() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, lot=None, expiry=None), *CLEAN[1:]])
    x = r.lines[0]
    assert {i.kind for i in x.issues} == {"missing_lot", "missing_expiry"}
    assert all(i.severity == "block" for i in x.issues)
    assert x.suggested_units_to_book == 0
    assert r.status == "needs_review"
    assert r.claims == ()  # nothing to claim from the supplier, staff read the pack


def test_blank_lot_counts_as_missing() -> None:
    r = run([line(1, "Amoxil 500mg caps", 10, 450, lot=" - "), *CLEAN[1:]])
    assert "missing_lot" in kinds(r)


# ------------------------------------------------------------- substitutes etc.


def test_other_strength_in_catalogue_is_a_substitute() -> None:
    r = run([line(1, "Amoxicillin 250mg capsules", 10, 300), *CLEAN[1:]])
    x = r.lines[0]
    assert x.product_id == 2
    assert x.relation == "substitute" and x.po_line_id == 101
    assert "Amoxicillin 250 mg capsule in place of ordered Amoxicillin 500 mg capsule" in (
        x.issues[0].detail
    )
    assert x.suggested_units_to_book == 0
    assert r.order_lines[0].status == "not_delivered"  # the substitute does not fill it
    remedies = {(c.kind, c.remedy) for c in r.claims}
    assert remedies == {("substitute", "return_for_credit"), ("not_delivered", "deliver_balance")}


def test_strength_not_in_catalogue_is_a_substitute_of_the_ordered_product() -> None:
    r = run([line(1, "Amoxicillin 1g capsules", 10, 450), *CLEAN[1:]])
    x = r.lines[0]
    assert x.relation == "substitute"
    assert "different strength" in x.issues[0].detail


def test_different_pack_is_a_substitute() -> None:
    r = run([line(1, "Amoxil 500mg caps 3x10", 10, 450), *CLEAN[1:]])
    x = r.lines[0]
    assert x.relation == "substitute"
    assert "pack" in x.issues[0].detail


def test_product_not_on_the_order() -> None:
    r = run([*CLEAN, line(4, "Ceftriaxone 1g inj", 5, 800)])
    x = r.lines[3]
    assert x.relation == "not_ordered" and x.product_id == 5
    assert x.suggested_units_to_book == 0
    claim = next(c for c in r.claims if c.kind == "not_ordered")
    assert claim.remedy == "return_for_credit" and claim.amount == 4_000 * ETB
    assert r.status == "needs_review"


def test_unreadable_product_needs_a_person() -> None:
    r = run([*CLEAN, line(4, "Xq zzv 12", 1, 50)])
    x = r.lines[3]
    assert x.relation == "unmatched" and x.product_id is None
    assert x.issues[0].kind == "unmatched"
    assert x.issues[0].money_impact == 50 * ETB
    assert r.status == "needs_review"


def test_staff_resolved_product_skips_the_matcher() -> None:
    r = run([line(1, "illegible scrawl", 10, 450, product_id=1), *CLEAN[1:]])
    assert r.lines[0].match.method == "given"
    assert r.status == "clean"


def test_match_below_the_required_confidence_is_reviewed() -> None:
    # "Metformin tablets" without a strength is a guess between two variants.
    order = [OrderLine(201, 4, 50, 10, 300 * ETB)]
    extra = CatalogItem(6, "Metformin 850 mg tablet", "Metformin", "850 mg", "tablet", 10, 10)
    text = [line(1, "Metformin tablets", 5, 300)]
    lenient = three_way_match(text, order, [*CATALOG, extra], SETTINGS)
    assert lenient.lines[0].match.confidence == "medium"
    assert lenient.status == "clean"
    strict = three_way_match(
        text, order, [*CATALOG, extra], MatchSettings(TODAY, 365, min_confidence="high")
    )
    assert strict.lines[0].issues[0].kind == "low_confidence_match"
    assert strict.status == "needs_review"
    assert strict.lines[0].suggested_units_to_book == 50  # a person confirms the product


# -------------------------------------------------------------------- duplicates


def test_duplicate_line_is_credited_and_not_counted_twice() -> None:
    dup = line(1, "Amoxil 500mg caps", 10, 450, lot="AB-1234")
    again = line(9, "AMOXIL 500MG CAPS", 10, 450, lot="ab 1234")
    r = run([dup, *CLEAN[1:], again])
    x = r.lines[3]
    assert x.issues[0].kind == "duplicate_line"
    assert "line 1" in x.issues[0].detail
    assert x.suggested_units_to_book == 0
    assert r.order_lines[0].status == "ok"  # not "over"
    (claim,) = r.claims
    assert claim.remedy == "credit_note" and claim.amount == 4_500 * ETB
    assert r.payable_after_claims == r.invoice_total - 4_500 * ETB


def test_same_product_different_lot_is_not_a_duplicate() -> None:
    r = run([line(1, "Amoxil 500mg caps", 5, 450, lot="A1"),
             line(2, "Amoxil 500mg caps", 5, 450, lot="A2"), *CLEAN[1:]])  # fmt: skip
    assert "duplicate_line" not in kinds(r)


def test_lot_normalisation() -> None:
    assert normalise_lot("Lot: AB-1234") == "AB1234"
    assert normalise_lot("ab 1234") == "AB1234"
    assert normalise_lot("LOT#4260340") == "4260340"
    assert normalise_lot(" - ") is None
    assert normalise_lot(None) is None


# ------------------------------------------------------------------- totals


def test_several_differences_add_up() -> None:
    r = run(
        [
            line(1, "Amoxil 500mg caps", 10, 495),  # +45 birr a pack → 450 credit
            line(2, "PARACETAMOL 500MG TAB", 20, 120, expiry=TODAY + timedelta(days=90)),
            line(3, "Metformin 500 mg tablets", 3, 300),  # 2 packs short → balance
        ]
    )
    assert r.credit_claimed == 450 * ETB
    assert r.goods_claimed_value == 2_400 * ETB + 2 * 300 * ETB
    assert r.invoice_total == (4_950 + 2_400 + 900) * ETB
    assert r.payable_after_claims == r.invoice_total - 450 * ETB
    assert r.status == "differences"
    assert r.issue_counts == {"price_above_confirmed": 1, "short_shelf_life": 1, "short": 1}


def test_empty_invoice_means_nothing_delivered() -> None:
    r = run([])
    assert all(o.status == "not_delivered" for o in r.order_lines)
    assert r.invoice_total == 0
    assert r.goods_claimed_value == (4_500 + 2_400 + 1_500) * ETB
