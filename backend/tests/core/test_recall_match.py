"""Recall notices matched to catalogue products and batches."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.product_match import CatalogItem
from app.core.recall_match import (
    BatchRef,
    RecallNotice,
    lot_relation,
    match_recall,
    notice_ingredients,
    parse_code_info,
    parse_dates,
)

CATALOG = [
    CatalogItem(1, "Metformin 500 mg tablet", "Metformin", "500 mg", "tablet",
                ingredient_rxcuis=frozenset({"6809"})),
    CatalogItem(2, "Metformin 850 mg tablet", "Metformin", "850 mg", "tablet",
                ingredient_rxcuis=frozenset({"6809"})),
    CatalogItem(3, "Pantoprazole 40 mg tablet", "Pantoprazole", "40 mg", "tablet"),
    CatalogItem(4, "Paracetamol 500 mg tablet", "Paracetamol", "500 mg", "tablet"),
    CatalogItem(5, "Amoxicillin + Clavulanic acid 625 mg tablet", "Amoxicillin + Clavulanic acid",
                "625 mg", "tablet"),
    CatalogItem(6, "Amoxicillin 500 mg capsule", "Amoxicillin", "500 mg", "capsule"),
    CatalogItem(7, "Salbutamol 100 mcg/dose inhaler", "Salbutamol", "100 mcg/dose", "inhaler"),
]  # fmt: skip


def batch(bid: int, pid: int, lot: str, **kw: object) -> BatchRef:
    base: dict[str, object] = dict(branch_id=1 + bid % 3, expiry=date(2028, 2, 29), qty=40)
    base.update(kw)
    return BatchRef(bid, pid, lot=lot, **base)  # type: ignore[arg-type]


PANTO = RecallNotice(
    "D-0197-2027",
    "Pantoprazole Sodium Delayed Release Tablets, USP, 40 mg, 1000-count bottle, Rx only",
    "Lot # 26020106, 26020107, 26030140, 26030141, Exp: 2/29/2028",
    ingredient_names=("PANTOPRAZOLE SODIUM",),
)


# ------------------------------------------------------------------ code info


@pytest.mark.parametrize(
    ("code", "lots", "dates", "all_lots"),
    [
        ("Lot# 4260340; Exp.12/31/2025.", ["4260340"], ["2025-12-31"], False),
        ("Lot #  17232088, exp. date Sep-25 17232093, exp. date Sep-25",
         ["17232088", "17232093"], ["2025-09-30"], False),
        ("Lot #: G2710017 and G2710018, Ex. Date November 2027",
         ["G2710017", "G2710018"], ["2027-11-30"], False),
        ("Lot: Lot DNG0559A, Expires: 5/31/2027", ["DNG0559A"], ["2027-05-31"], False),
        ("Lot # J5P180, Exp Date: 31OCT2028.", ["J5P180"], ["2028-10-31"], False),
        ("Lot #: EF10A, Exp. Date 2028.06.09", ["EF10A"], ["2028-06-09"], False),
        ("Lots 241209P3, 25112P3 & 260511P3, any Expiration Date between 9/26 and 8/28.",
         ["241209P3", "25112P3", "260511P3"], ["2026-09-30", "2028-08-31"], False),
        ("Lot#: AD97036; Exp. 06/30/2027  Lot#: AE05842; Exp. 09/30/2027",
         ["AD97036", "AE05842"], ["2027-06-30", "2027-09-30"], False),
        ("Lot #: SUCCI12020260727, BUD 10/25/2026", ["SUCCI12020260727"], ["2026-10-25"], False),
        ("All lots within expiry", [], [], True),
        ("NDC 50090-1494-3, Lot 3244413, 500 mg, 1000-count", ["3244413"], [], False),
        ("", [], [], False),
    ],
)  # fmt: skip
def test_code_info_from_real_openfda_formats(
    code: str, lots: list[str], dates: list[str], all_lots: bool
) -> None:
    c = parse_code_info(code)
    assert list(c.lots) == lots
    assert [d.isoformat() for d in c.expiry_dates] == dates
    assert c.all_lots is all_lots


def test_invalid_dates_are_ignored() -> None:
    dates, _ = parse_dates("Exp 13/2027 and 2/30/2027")
    assert dates == ()


# ------------------------------------------------------------------ lots


def test_lot_relations() -> None:
    listed = ("26020106", "G2710017", "DNG0559A")
    assert lot_relation("lot 2602-0106", listed) == "exact"
    assert lot_relation("G27IOO17", listed) == "near"  # I/1 and O/0 look-alikes
    assert lot_relation("26020108", listed) == "near"  # one edit, long lot
    assert lot_relation("DNG0559", listed) == "near"
    assert lot_relation("11111111", listed) == "none"
    assert lot_relation("", listed) == "none"


def test_short_lots_need_an_exact_match() -> None:
    assert lot_relation("1235", ("1234",)) == "none"


# ------------------------------------------------------------------ matching


def test_listed_lot_of_the_same_ingredient_is_quarantined() -> None:
    batches = [
        batch(1, 3, "26020107"),
        batch(2, 3, "OTHER123"),
        batch(3, 4, "26020107"),  # same digits on paracetamol: coincidence
    ]
    r = match_recall(PANTO, CATALOG, batches)
    assert r.ingredients == {"pantoprazole"}
    assert [p.product_id for p in r.products] == [3]
    q = r.to_quarantine
    assert [m.batch_id for m in q] == [1]
    assert q[0].match_type == "lot" and q[0].confidence == "high"
    assert q[0].expiry_listed is True
    # The paracetamol batch shares a long lot number: reported, low, no action.
    para = next(m for m in r.batches if m.batch_id == 3)
    assert para.confidence == "low" and para.action == "none"
    # The unlisted pantoprazole lot is not reported unless asked.
    assert 2 not in {m.batch_id for m in r.batches}
    full = match_recall(PANTO, CATALOG, batches, include_unaffected=True)
    other = next(m for m in full.batches if m.batch_id == 2)
    assert other.lot_relation == "not_listed" and other.action == "none"


def test_near_lot_is_reviewed_not_quarantined() -> None:
    r = match_recall(PANTO, CATALOG, [batch(1, 3, "2602O106")])
    (m,) = r.batches
    assert m.lot_relation == "near" and m.action == "review"


def test_notice_without_lots_flags_every_batch_for_review() -> None:
    n = RecallNotice("X-1", "Metformin Hydrochloride Tablets USP 500 mg", "",
                     ingredient_names=("METFORMIN HYDROCHLORIDE",))  # fmt: skip
    r = match_recall(n, CATALOG, [batch(1, 1, "A1"), batch(2, 2, "B2")])
    by = {m.batch_id: m for m in r.batches}
    assert by[1].action == "review" and by[1].lot_relation == "no_lots_listed"
    # 850 mg disagrees with the notice's 500 mg: checked, low, hidden by default
    assert 2 not in by
    r2 = match_recall(n, CATALOG, [batch(2, 2, "B2")], include_unaffected=True)
    assert r2.batches[0].confidence == "low"
    assert "different strength from the notice" in r2.batches[0].reasons


def test_all_lots_notice_is_reviewed() -> None:
    n = RecallNotice("X-2", "Paracetamol 500 mg tablets", "All lots within expiry",
                     ingredient_names=("ACETAMINOPHEN",))  # fmt: skip
    r = match_recall(n, CATALOG, [batch(1, 4, "P1")])
    assert r.batches[0].lot_relation == "all_lots"
    assert r.batches[0].action == "review"


def test_combination_recall_does_not_flag_single_ingredient_stock() -> None:
    n = RecallNotice(
        "D-0657-2026",
        "Synjardy XR Tablets (empagliflozin and metformin hydrochloride extended-release "
        "tablets), 12.5/1000 mg",
        "Lot 3244413; Exp. 12/31/2028",
        ingredient_names=("EMPAGLIFLOZIN", "METFORMIN HYDROCHLORIDE"),
    )
    r = match_recall(n, CATALOG, [batch(1, 1, "A1")])
    assert {p.product_id: p.ingredient for p in r.products} == {1: "overlap", 2: "overlap"}
    assert r.batches == ()
    # ...but a listed lot on a product sharing an ingredient is worth a look.
    r2 = match_recall(n, CATALOG, [batch(1, 1, "3244413")])
    assert r2.batches[0].confidence == "medium" and r2.batches[0].action == "review"


def test_rxnorm_ids_decide_when_both_sides_have_them() -> None:
    n = RecallNotice("X-3", "Glucophage 500 mg tablets", "Lot 4260340",
                     ingredient_rxcuis=frozenset({"6809"}))  # fmt: skip
    r = match_recall(n, CATALOG, [batch(1, 1, "4260340")])
    assert r.products[0].basis == "rxnorm"
    assert r.to_quarantine[0].batch_id == 1


def test_ingredients_from_the_description_when_the_notice_has_none() -> None:
    n = RecallNotice("X-4", "Albuterol Sulfate Inhalation Aerosol 90 mcg", "Lot AB12345")
    assert notice_ingredients(n, CATALOG) == {"salbutamol"}
    n2 = RecallNotice("X-5", "Amoxicillin and Clavulanate Potassium Tablets 875 mg/125 mg")
    assert notice_ingredients(n2, CATALOG) >= {"amoxicillin", "clavulanic acid"}


def test_inactive_and_empty_batches_are_skipped() -> None:
    batches = [
        batch(1, 3, "26020106", status="written_off"),
        batch(2, 3, "26020106", qty=0),
        batch(3, 3, "26020106", status="quarantined"),
    ]
    r = match_recall(PANTO, CATALOG, batches)
    assert [m.batch_id for m in r.batches] == [3]
    assert r.batches[0].status == "quarantined"


def test_explicit_lots_override_parsing() -> None:
    n = RecallNotice("X-6", PANTO.product_description, "garbled text",
                     ingredient_names=("PANTOPRAZOLE",), lot_numbers=("ab-12345",))  # fmt: skip
    r = match_recall(n, CATALOG, [batch(1, 3, "AB12345")])
    assert r.code.lots == ("ab-12345",)
    assert r.to_quarantine[0].batch_id == 1


def test_results_are_ordered_by_confidence() -> None:
    batches = [batch(1, 3, "2602O106"), batch(2, 3, "26020106"), batch(3, 4, "26020107")]
    r = match_recall(PANTO, CATALOG, batches)
    assert [m.confidence for m in r.batches] == ["high", "medium", "low"]


def test_unrelated_recall_matches_nothing() -> None:
    n = RecallNotice("X-7", "Dasatinib Tablets, 100 mg", "Lot #: 6267124, Exp. Date 11/2027",
                     ingredient_names=("DASATINIB",))  # fmt: skip
    r = match_recall(n, CATALOG, [batch(i, (i % 7) + 1, f"L{i:05d}") for i in range(20)])
    assert r.products == () and r.batches == ()
