"""RxNav client against recorded responses (never the network)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.adapters.http_cache import CachedJSON
from app.adapters.recorded import replay_transport
from app.adapters.rxnorm import (
    FakeRxNorm,
    RxCandidate,
    RxConcept,
    RxNormClient,
    ingredients_of_products,
    resolve_ingredients,
)

RXNAV = Path(__file__).resolve().parents[1] / "fixtures" / "rxnav.json"


@pytest.fixture
def rx() -> RxNormClient:
    http = httpx.Client(transport=replay_transport(RXNAV))
    return RxNormClient(cache=CachedJSON(http=http, cache_dir=None))


def test_approximate_term_gives_one_candidate_per_concept(rx: RxNormClient) -> None:
    cands = rx.approximate_term("Amoxicillin 500 mg capsule")
    assert cands[0].rxcui == "308191"
    assert cands[0].name == "AMOXICILLIN 500MG CAP"
    assert cands[0].score > 10
    assert len({c.rxcui for c in cands}) == len(cands)
    assert [c.rank for c in cands] == sorted(c.rank for c in cands)


def test_ingredients_of_a_combination(rx: RxNormClient) -> None:
    top = rx.approximate_term("Augmentin 625")[0]
    names = {c.name for c in rx.ingredients(top.rxcui)}
    assert names == {"amoxicillin", "clavulanate"}
    assert all(c.tty == "IN" for c in rx.ingredients(top.rxcui))


@pytest.mark.parametrize(
    ("text", "ingredients"),
    [
        ("Amoxicillin 500 mg capsule", {"723"}),
        ("Amoxicillin + Clavulanic acid 625 mg tablet", {"723", "48203"}),
        ("Augmentin 625", {"723", "48203"}),  # a brand resolves to its ingredients
        ("Paracetamol 500 mg tablet", {"161"}),  # acetaminophen
        ("Metformin 500 mg tablet", {"6809"}),
        ("Glucophage 500 mg", {"6809"}),
        ("Pantoprazole 40 mg tablet", {"40790"}),
        ("Artemether + Lumefantrine 20/120 mg tablet", {"18343", "847728"}),
        ("Xq zzv", set()),  # gibberish scores too low to trust
    ],
)
def test_resolve_ingredients(rx: RxNormClient, text: str, ingredients: set[str]) -> None:
    assert resolve_ingredients(rx, text) == ingredients


def test_recall_product_concepts_map_to_ingredients(rx: RxNormClient) -> None:
    # openfda.rxcui on the pantoprazole and metformin recalls are product concepts.
    assert ingredients_of_products(rx, ["251872", "314200"]) == {"40790"}
    assert ingredients_of_products(rx, ["860975"]) == {"6809"}


def test_properties(rx: RxNormClient) -> None:
    p = rx.properties("860975")
    assert p is not None and p.tty == "SCD"
    assert "metformin" in p.name.lower()


def test_fake_rxnorm() -> None:
    fake = FakeRxNorm(
        {"panadol": [RxCandidate(rxcui="57", score=9.0, rank=1, name="Panadol")]},
        {"57": [RxConcept(rxcui="161", name="acetaminophen", tty="IN")]},
    )
    assert resolve_ingredients(fake, "Panadol") == {"161"}
    assert resolve_ingredients(fake, "unknown") == frozenset()
