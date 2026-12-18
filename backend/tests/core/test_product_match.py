"""Product text parsing and fuzzy catalogue matching."""

from __future__ import annotations

import random

import pytest

from app.core.product_match import (
    CatalogItem,
    canonical_ingredient,
    form_agreement,
    match_product,
    name_similarity,
    normalise_name,
    pack_consistent,
    parse_form,
    parse_pack,
    parse_strengths,
    prepare_catalog,
    split_ingredients,
    strength_agreement,
)
from app.seed.generator import build_products

CATALOG = [
    CatalogItem(1, "Amoxicillin 500 mg capsule", "Amoxicillin", "500 mg", "capsule", 10, 10,
                ("Amoxil 500 mg",)),
    CatalogItem(2, "Amoxicillin 250 mg capsule", "Amoxicillin", "250 mg", "capsule", 10, 10,
                ("Amoxil 250 mg",)),
    CatalogItem(3, "Amoxicillin + Clavulanic acid 625 mg tablet", "Amoxicillin + Clavulanic acid",
                "625 mg", "tablet", 10, 10, ("Augmentin 625 mg",)),
    CatalogItem(4, "Paracetamol 500 mg tablet", "Paracetamol", "500 mg", "tablet", 10, 10,
                ("Panadol 500 mg", "Acetaminophen 500 mg", "PCM 500 mg")),
    CatalogItem(5, "Metformin 500 mg tablet", "Metformin", "500 mg", "tablet", 10, 10),
    CatalogItem(6, "Metformin 850 mg tablet", "Metformin", "850 mg", "tablet", 10, 10),
    CatalogItem(7, "Salbutamol 100 mcg/dose inhaler", "Salbutamol", "100 mcg/dose", "inhaler", 1, 1,
                ("Ventolin 100 mcg/dose", "Albuterol 100 mcg/dose")),
    CatalogItem(8, "Insulin regular (soluble) 100 IU/ml 10 ml injection",
                "Insulin regular (soluble)", "100 IU/ml 10 ml", "injection", 1, 1),
    CatalogItem(9, "Amoxicillin 250 mg/5 ml suspension", "Amoxicillin", "250 mg/5 ml", "suspension",
                12, 1),
    CatalogItem(10, "Ceftriaxone 1 g injection", "Ceftriaxone", "1 g", "injection", 10, 1),
]  # fmt: skip
PREP = prepare_catalog(CATALOG)


# --------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "tokens"),
    [
        ("Amoxicillin 500mg", {"500mg"}),
        ("Ceftriaxone 1 g", {"1000mg"}),
        ("Ceftriaxone 1gm vial", {"1000mg"}),
        ("Salbutamol 100 mcg", {"0.1mg"}),
        ("Vitamin B12 1,000 mcg/mL", {"1mg/ml"}),
        ("Amoxicillin 125 mg/5 ml", {"125mg/5ml"}),
        ("Coartem 20/120 mg", {"20/120mg"}),
        ("Insulin 100 IU/ml 10 ml", {"100iu/ml", "10ml"}),
        ("Nystatin 100,000 IU/ml", {"100000iu/ml"}),
        ("Clotrimazole 1%", {"1%"}),
        ("Sumatriptan/naproxen 85mg/500mg", {"85/500mg"}),
        ("Plain text", set()),
    ],
)
def test_strength_tokens_are_canonical(text: str, tokens: set[str]) -> None:
    assert parse_strengths(text) == frozenset(tokens)


def test_decimal_comma_is_a_decimal() -> None:
    assert parse_strengths("Clobetasol 0,05%") == frozenset({"0.05%"})


@pytest.mark.parametrize(
    ("text", "form"),
    [
        ("Amoxil 500mg caps", "capsule"),
        ("PCM 500 mg TAB", "tablet"),
        ("Metformin film-coated tablets", "tablet"),
        ("Amoxicillin susp", "suspension"),
        ("Ceftriaxone inj", "injection"),
        ("Tobramycin eye drops", "eye drops"),
        ("Tobramycin eye ointment", "eye ointment"),
        ("Salbutamol MDI", "inhaler"),
        ("ORS sachet", "powder"),
        ("Paracetamol 500 mg", None),
    ],
)
def test_form_synonyms(text: str, form: str | None) -> None:
    assert parse_form(text) == form


@pytest.mark.parametrize(
    ("text", "pack"),
    [
        ("Amoxil 500mg caps 10x10", (10, 10)),
        ("Paracetamol 500 mg 10 x 10 x 10", (10, 10, 10)),
        ("Metformin 500 mg x100", (100,)),
        ("Aspirin 81 mg 100's", (100,)),
        ("Metformin 500 mg, 1000-count", (1000,)),
        ("Amoxicillin 500 mg", None),
    ],
)
def test_pack_patterns(text: str, pack: tuple[int, ...] | None) -> None:
    assert parse_pack(text) == pack


def test_name_drops_strength_form_pack_and_filler() -> None:
    assert normalise_name("METFORMIN HCL 500MG TAB BP 10x10") == "metformin"
    assert normalise_name("Co-amoxiclav 625 mg") == "amoxicillin clavulanic acid"
    # salt words are kept when nothing else is left
    assert normalise_name("Ferrous sulfate") == "ferrous sulfate"


def test_pack_consistency_accepts_strips_or_tablets() -> None:
    item = CATALOG[0]  # 10 strips of 10 capsules per pack
    assert pack_consistent((10, 10), item)
    assert pack_consistent((100,), item)
    assert pack_consistent(None, item)
    assert not pack_consistent((3, 10), item)


def test_agreements() -> None:
    assert strength_agreement(frozenset({"500mg"}), frozenset({"500mg"})) == "agree"
    assert strength_agreement(frozenset({"100iu/ml"}), frozenset({"100iu/ml", "10ml"})) == "agree"
    assert strength_agreement(frozenset({"0.1mg"}), frozenset({"0.1mg/dose"})) == "agree"
    assert strength_agreement(frozenset({"250mg"}), frozenset({"500mg"})) == "disagree"
    assert strength_agreement(frozenset(), frozenset({"500mg"})) == "unknown"
    assert form_agreement("syrup", "suspension") == "agree"
    assert form_agreement("tablet", "capsule") == "disagree"
    assert form_agreement(None, "tablet") == "unknown"


# --------------------------------------------------------------------- matching


@pytest.mark.parametrize(
    ("text", "pid"),
    [
        ("Amoxil 500mg caps 10x10", 1),
        ("AMOXICILLIN 500MG CAPS", 1),
        ("Amoxicillin 250 mg capsules", 2),
        ("Amox/Clav 625mg tab", 3),
        ("Co-amoxiclav 625 mg tablets", 3),
        ("Augmentin 625", 3),
        ("PCM 500 mg tab", 4),
        ("Acetaminophen 500 mg tablets USP", 4),
        ("METFORMIN HCL 850MG TAB", 6),
        ("Ventolin inhaler 100mcg", 7),
        ("Albuterol 100 mcg/dose MDI", 7),
        ("Insulin soluble 100IU/ml 10ml vial", 8),
        ("Amoxicillin 250mg/5ml susp 100ml", 9),
        ("Ceftriaxone 1g inj", 10),
    ],
)
def test_matches_realistic_invoice_text(text: str, pid: int) -> None:
    m = match_product(text, PREP)
    assert m.product_id == pid
    assert m.confidence in ("high", "medium")


def test_strength_separates_variants_with_high_confidence() -> None:
    m = match_product("Metformin 500 mg tablet", PREP)
    assert m.product_id == 5
    assert m.confidence == "high"
    assert m.runner_up is not None and m.runner_up.product_id == 6


def test_missing_strength_is_ambiguous_not_high() -> None:
    m = match_product("Metformin tablets", PREP)
    assert m.product_id in (5, 6)
    assert m.confidence != "high"


def test_truncated_names_match() -> None:
    m = match_product("PARACET 500MG TAB", PREP)
    assert m.product_id == 4


def test_combination_does_not_match_single_ingredient_perfectly() -> None:
    # "amoxicillin" alone must not look like a perfect match for the combination.
    m = match_product("Amoxicillin 625 mg tablet", PREP)
    assert m.product_id == 3 or m.confidence != "high"
    combo = next(p for p in PREP if p.item.product_id == 3)
    assert name_similarity("amoxicillin", combo.names) < 80


def test_unknown_text_is_unmatched() -> None:
    m = match_product("Widget cleaning fluid 5 L", PREP)
    assert m.product_id is None
    assert m.confidence is None
    assert not m.matched


def test_preferred_products_break_ties() -> None:
    plain = match_product("Metformin tablets", PREP)
    other = 6 if plain.product_id == 5 else 5
    assert match_product("Metformin tablets", PREP, prefer=frozenset({other})).product_id == other


def test_rxnorm_ingredients_rescue_an_unknown_brand() -> None:
    cat = [
        CatalogItem(1, "Metformin 500 mg tablet", "Metformin", "500 mg", "tablet",
                    ingredient_rxcuis=frozenset({"6809"})),
        CatalogItem(2, "Metoprolol 50 mg tablet", "Metoprolol", "50 mg", "tablet",
                    ingredient_rxcuis=frozenset({"6918"})),
    ]  # fmt: skip
    prep = prepare_catalog(cat)
    without = match_product("Glucophage 500 mg tablet", prep)
    with_hint = match_product(
        "Glucophage 500 mg tablet", prep, ingredient_rxcuis=frozenset({"6809"})
    )
    assert with_hint.product_id == 1
    assert with_hint.method == "rxnorm"
    assert with_hint.score > without.score


def test_whole_seed_catalogue_matches_its_own_names_and_aliases() -> None:
    products = build_products(random.Random(42))
    cat = [
        CatalogItem(p.key, p.name, p.generic, p.strength, p.form, p.trade_pack, p.doses, p.aliases)
        for p in products
    ]
    prep = prepare_catalog(cat)
    by_id = {p.key: p for p in products}
    wrong = []
    for p in products:
        m = match_product(p.name, prep)
        q = by_id[m.product_id] if m.product_id is not None else None
        # Identical names exist for a few variants that differ only by a qualifier; a
        # match to an equivalent (same generic, strength and form) counts as right.
        if q is None or (q.generic, q.strength, q.form) != (p.generic, p.strength, p.form):
            wrong.append((p.name, q.name if q else None))
    assert wrong == []


# --------------------------------------------------------------------- ingredients


@pytest.mark.parametrize(
    ("name", "canonical"),
    [
        ("METFORMIN HYDROCHLORIDE", "metformin"),
        ("Acetaminophen", "paracetamol"),
        ("Albuterol Sulfate", "salbutamol sulfate"),
        ("Ferrous sulfate", "ferrous sulfate"),
        ("Pantoprazole Sodium", "pantoprazole"),
        ("Phytonadione", "vitamin k"),
    ],
)
def test_canonical_ingredient(name: str, canonical: str) -> None:
    assert canonical_ingredient(name) == canonical


def test_split_ingredients() -> None:
    assert split_ingredients("Amoxicillin + Clavulanic acid") == {"amoxicillin", "clavulanic acid"}
    assert split_ingredients("Sumatriptan and Naproxen Sodium") == {"sumatriptan", "naproxen"}
    assert split_ingredients("Adrenaline (epinephrine)") == {"adrenaline"}
    assert split_ingredients("Amoxicillin and Clavulanate Potassium") == split_ingredients(
        "Amoxicillin + Clavulanic acid"
    )
