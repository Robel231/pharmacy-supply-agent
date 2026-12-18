"""Record the openFDA and RxNav fixtures the adapter tests replay.

Run once, by hand, with network access (both APIs are free and need no key):

    uv run python -m tests.fixtures.record_api

It drives the real clients through a recording transport, so the fixtures hold
exactly the requests the clients make. Tests never run this module.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx

from app.adapters.fda import OpenFDAClient
from app.adapters.http_cache import CachedJSON
from app.adapters.http_retry import USER_AGENT
from app.adapters.recorded import RecordingTransport
from app.adapters.rxnorm import RxNormClient, resolve_ingredients

HERE = Path(__file__).resolve().parent
OPENFDA = HERE / "openfda_enforcement.json"
RXNAV = HERE / "rxnav.json"

# The window and searches the tests use.
WINDOW = (date(2026, 10, 1), date(2026, 12, 18))
SEARCH_SINCE = date(2024, 1, 1)
SEARCH_TERMS = ("metformin", "pantoprazole", "zzqqxx-no-such-product")
RX_TERMS = (
    "Amoxicillin 500 mg capsule",
    "Amoxicillin + Clavulanic acid 625 mg tablet",
    "Augmentin 625",
    "Paracetamol 500 mg tablet",
    "Metformin 500 mg tablet",
    "Pantoprazole 40 mg tablet",
    "Artemether + Lumefantrine 20/120 mg tablet",
    "Glucophage 500 mg",
    "Xq zzv",
)


def _client(rec: RecordingTransport) -> CachedJSON:
    http = httpx.Client(transport=rec, timeout=30.0, headers={"User-Agent": USER_AGENT})
    return CachedJSON(http=http, cache_dir=None)


def record_openfda() -> list[str]:
    rec = RecordingTransport()
    fda = OpenFDAClient(cache=_client(rec), page_size=20)
    window = fda.enforcement(*WINDOW, max_records=40)
    rxcuis: list[str] = []
    for term in SEARCH_TERMS:
        found = fda.enforcement(SEARCH_SINCE, WINDOW[1], term=term)
        for r in found:
            rxcuis += r.product_rxcuis
    rec.save(OPENFDA, "openFDA drug enforcement (api.fda.gov/drug/enforcement.json)")
    print(f"openFDA: {len(window)} reports in the window, {len(rec.exchanges)} requests")
    return sorted(set(rxcuis))


def record_rxnav(product_rxcuis: list[str]) -> None:
    rec = RecordingTransport()
    rx = RxNormClient(cache=_client(rec))
    for term in RX_TERMS:
        print(f"  {term!r}: {sorted(resolve_ingredients(rx, term))}")
        for cand in rx.approximate_term(term)[:2]:
            rx.ingredients(cand.rxcui)
    for rxcui in product_rxcuis:
        rx.ingredients(rxcui)
    rx.properties("860975")
    rec.save(RXNAV, "NLM RxNav REST (rxnav.nlm.nih.gov/REST)")
    print(f"RxNav: {len(rec.exchanges)} requests")


if __name__ == "__main__":
    record_rxnav(record_openfda())
