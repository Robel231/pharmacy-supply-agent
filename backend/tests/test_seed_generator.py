"""The demo seed: deterministic, and it contains every situation the build plan asks
for (expiring batches, stockouts, overstock next to shortage, personas)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

import pytest

from app.seed.generator import SeedData, generate

END = date(2026, 12, 17)


@pytest.fixture(scope="module")
def full() -> SeedData:
    return generate(seed=42, end=END)


def test_same_seed_same_data() -> None:
    a = generate(seed=3, end=END, days=60, product_limit=15)
    b = generate(seed=3, end=END, days=60, product_limit=15)
    c = generate(seed=4, end=END, days=60, product_limit=15)
    assert a.sales == b.sales
    assert [(x.product, x.branch, x.lot, x.qty, x.expiry) for x in a.batches] == [
        (x.product, x.branch, x.lot, x.qty, x.expiry) for x in b.batches
    ]
    assert a.sales != c.sales


def test_shape_of_the_catalogue_and_history(full: SeedData) -> None:
    assert [b.name for b in full.branches] == ["Bole", "Piassa", "Megenagna"]
    assert (full.branches[0].lat, full.branches[0].lon) == (9.0105, 38.7613)
    assert 280 <= len(full.products) <= 330
    assert full.end == END and full.start == END - timedelta(days=179)
    assert all(len(units) == 180 for units, _, _ in full.sales.values())
    names = " ".join(p.name.lower() for p in full.products)
    for generic in ("amoxicillin", "artemether", "metformin", "insulin", "oral rehydration",
                    "zinc", "tramadol", "diazepam"):  # fmt: skip
        assert generic in names, generic
    assert any(p.controlled for p in full.products)
    assert any(p.essential for p in full.products)
    assert {p.weather for p in full.products} >= {"none", "diarrhoeal", "respiratory", "allergy"}


def test_six_suppliers_with_distinct_personas(full: SeedData) -> None:
    personas = {s.persona for s in full.suppliers}
    assert personas == {
        "cheap_slow", "reliable_pricey", "short_dated", "partial_confirmer", "balanced",
        "injection",
    }  # fmt: skip
    assert all(s.email.endswith(".example") for s in full.suppliers)
    by_supplier: dict[int, list[float]] = defaultdict(list)
    for d in full.deliveries:
        if d.delivered is not None:
            by_supplier[d.supplier].append((d.delivered - d.ordered).days)
    mean_lt = {k: sum(v) / len(v) for k, v in by_supplier.items()}
    slow = next(s.key for s in full.suppliers if s.persona == "cheap_slow")
    reliable = next(s.key for s in full.suppliers if s.persona == "reliable_pricey")
    assert mean_lt[slow] > mean_lt[reliable] + 2
    short = next(s.key for s in full.suppliers if s.persona == "short_dated")
    short_rate = {
        k: sum(d.short_dated for d in full.deliveries if d.supplier == k)
        / max(1, sum(1 for d in full.deliveries if d.supplier == k))
        for k in by_supplier
    }
    assert short_rate[short] == max(short_rate.values())


def test_stockouts_and_expiring_batches(full: SeedData) -> None:
    stockout_days = sum(sum(out) for _, _, out in full.sales.values())
    assert stockout_days > 0
    lost = sum(d - u for units, demand, _ in full.sales.values()
               for u, d in zip(units, demand, strict=True))  # fmt: skip
    assert lost > 0
    today = END + timedelta(days=1)
    live = [b for b in full.batches if b.status == "available" and b.qty > 0]
    for horizon in (30, 60, 90):
        lo = horizon - 30
        n = sum(1 for b in live if lo < (b.expiry - today).days <= horizon)
        assert n > 0, f"no batch expiring in {lo + 1}-{horizon} days"


def test_overstock_next_to_shortage(full: SeedData) -> None:
    assert full.rebalance_products
    stock: dict[tuple[int, int], int] = defaultdict(int)
    for b in full.batches:
        if b.status == "available":
            stock[(b.product, b.branch)] += b.qty
    found = False
    for p in full.rebalance_products:
        levels = [stock[(p, br.key)] for br in full.branches]
        if max(levels) >= 5 * max(1, min(levels)):
            found = True
    assert found
