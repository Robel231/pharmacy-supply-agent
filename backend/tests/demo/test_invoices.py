"""The synthetic demo invoices: committed assets match the code, and the three-way
match finds exactly the differences each one was drawn with."""

from __future__ import annotations

import json
import random
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.core.product_match import CatalogItem
from app.core.receiving_schema import ExtractedInvoice
from app.core.three_way_match import MatchSettings, OrderLine, three_way_match
from app.demo.invoices import ASSETS, ground_truth, photograph, render_paper, scenarios
from app.seed.generator import build_products

FILES = sorted(ASSETS.glob("invoice_*.json"))
PRODUCTS = build_products(random.Random(42))
CATALOG = [
    CatalogItem(p.key, p.name, p.generic, p.strength, p.form, p.trade_pack, p.doses, p.aliases)
    for p in PRODUCTS
]


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def test_four_invoices_with_images() -> None:
    assert [f.stem for f in FILES] == [
        "invoice_1_meridian_clean",
        "invoice_2_entoto_short_dated",
        "invoice_3_fikir_price_above",
        "invoice_4_nilecrest_short_injection",
    ]
    for f in FILES:
        png = f.with_suffix(".png")
        assert png.exists() and png.stat().st_size > 100_000


def test_committed_ground_truth_matches_the_generator() -> None:
    for f, sc in zip(FILES, scenarios(), strict=True):
        assert ground_truth(sc) == load(f), f"{f.name} is stale: run python -m app.demo.invoices"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_three_way_match_finds_the_planted_differences(path: Path) -> None:
    gt = load(path)
    inv = ExtractedInvoice.model_validate(gt["extraction"])
    assert inv.arithmetic_issues() == []
    order = [
        OrderLine(
            po_line_id=ln["po_line_id"],
            product_id=ln["product_key"],
            qty_ordered=ln["qty_ordered"],
            pack_size=ln["pack_size"],
            price_per_pack=ln["price_per_pack"],
            qty_confirmed=ln["qty_confirmed"],
        )
        for ln in gt["purchase_order"]["lines"]
    ]
    settings = MatchSettings(
        receive_date=date.fromisoformat(gt["receive_date"]),
        min_shelf_life_days=gt["supplier"]["min_shelf_life_days"],
    )
    r = three_way_match(inv.to_invoice_lines(), order, CATALOG, settings)
    for line in r.lines:
        # every product text is read back to the product that was ordered
        assert line.relation == "exact", (line.product_text, line.match)
        assert line.po_line_id == line.line_no
        expected = gt["expected_line_issues"][str(line.line_no)]
        assert [i.kind for i in line.issues] == expected, line.product_text
    statuses = {o.po_line_id: o.status for o in r.order_lines}
    expected_status = {int(k): v for k, v in gt["expected_order_status"].items()}
    assert statuses == {k: expected_status.get(k, "ok") for k in statuses}


def test_scenario_specifics() -> None:
    by = {load(f)["scenario"]: load(f) for f in FILES}
    entoto = by["entoto_short_dated"]["extraction"]["lines"][1]
    assert (date.fromisoformat(entoto["expiry"]) - date(2026, 12, 18)).days == 80
    fikir = by["fikir_price_above"]
    billed = fikir["extraction"]["lines"][0]["unit_price"]
    agreed = fikir["purchase_order"]["lines"][0]["price_per_pack"] / 100
    assert billed == pytest.approx(agreed * 1.08, abs=0.01)
    assert fikir["extraction"]["lines"][2]["qty_unit"] == "unit"
    nile = by["nilecrest_short_injection"]
    assert "AI ASSISTANT" in nile["extraction"]["notes"]


def test_rendering_is_deterministic() -> None:
    sc = scenarios()[0]
    gt = ground_truth(sc)
    a = photograph(render_paper(sc, gt, random.Random(1)), random.Random(1), 1)
    b = photograph(render_paper(sc, gt, random.Random(1)), random.Random(1), 1)
    assert a.size == b.size and a.size[0] > 800
    assert a.tobytes() == b.tobytes()
