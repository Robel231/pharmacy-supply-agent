"""A real openFDA recall, resolved through recorded RxNav answers, matched against the
seed catalogue with a planted batch: the path the nightly recall job will take."""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path

import httpx

from app.adapters.fda import OpenFDAClient
from app.adapters.http_cache import CachedJSON
from app.adapters.recorded import replay_transport
from app.adapters.rxnorm import RxNormClient, ingredients_of_products, resolve_ingredients
from app.core.product_match import CatalogItem
from app.core.recall_match import BatchRef, match_recall
from app.seed.generator import build_products

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_pantoprazole_recall_quarantines_the_planted_lot() -> None:
    http = httpx.Client(
        transport=replay_transport(FIXTURES / "openfda_enforcement.json", FIXTURES / "rxnav.json")
    )
    cache = CachedJSON(http=http, cache_dir=None)
    fda, rx = OpenFDAClient(cache=cache, page_size=20), RxNormClient(cache=cache)
    record = next(
        r
        for r in fda.enforcement(date(2024, 1, 1), date(2026, 12, 18), term="pantoprazole")
        if r.recall_number == "D-0197-2027"
    )
    notice = record.to_notice(ingredients_of_products(rx, record.product_rxcuis))

    products = build_products(random.Random(42))
    panto = next(p for p in products if p.name == "Pantoprazole 40 mg tablet")
    panto_ings = resolve_ingredients(rx, panto.name)
    catalog = [
        CatalogItem(
            p.key, p.name, p.generic, p.strength, p.form, p.trade_pack, p.doses, p.aliases,
            ingredient_rxcuis=panto_ings if p.key == panto.key else frozenset(),
        )
        for p in products
    ]  # fmt: skip
    batches = [
        BatchRef(1, panto.key, 0, "26030140", date(2028, 2, 29), 60),  # planted: listed lot
        BatchRef(2, panto.key, 1, "SH2611042K", date(2028, 5, 31), 25),  # our own lot
    ]
    r = match_recall(notice, catalog, batches)
    assert [m.batch_id for m in r.to_quarantine] == [1]
    assert r.to_quarantine[0].ingredient == "exact"
    assert {p.product_id for p in r.products} == {
        p.key for p in products if p.generic == "Pantoprazole"
    }
