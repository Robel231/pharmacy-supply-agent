"""RxNorm through NLM's RxNav REST API (no key; NLM asks for at most 20 requests a
second, which the cache keeps us far below).

- `approximate_term(text)`: candidate concepts for free text such as "Amoxicillin
  500 mg capsule" or "Augmentin 625" (RxNav's approximate match), best first, one per
  rxcui.
- `ingredients(rxcui)`: the ingredient concepts (term type IN) of any concept: a
  clinical drug, a brand, or an ingredient itself. Combinations give several.
- `resolve_ingredients(text)`: the two together, the ingredient rxcui set the core
  matchers take (`CatalogItem.ingredient_rxcuis`, `RecallNotice.ingredient_rxcuis`).
  Low-scoring guesses are refused rather than returned.

Responses are cached on disk for 30 days (RxNorm releases monthly) and retried with
backoff. `FakeRxNorm` answers from dictionaries for tests and offline use.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from app.adapters.http_cache import CachedJSON
from app.adapters.http_retry import default_http, get_json

BASE_URL = "https://rxnav.nlm.nih.gov/REST"
# RxNav's approximate-match scores are unbounded. Real drug names score about 7 to 13
# ("Paracetamol 500 mg tablet" 7.0, "Amoxicillin 500 mg capsule" 12.6); gibberish
# about 2.5. Below this a "match" is a guess.
MIN_SCORE = 5.0


class RxCandidate(BaseModel):
    rxcui: str
    score: float
    rank: int
    name: str | None = None
    source: str | None = None


class RxConcept(BaseModel):
    rxcui: str
    name: str
    tty: str


class RxNormSource(Protocol):
    def approximate_term(self, term: str, max_entries: int = 5) -> list[RxCandidate]: ...

    def ingredients(self, rxcui: str) -> list[RxConcept]: ...


class RxNormClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        cache: CachedJSON | None = None,
        *,
        ttl_s: float = 30 * 86400,
        retries: int = 3,
        backoff_s: float = 0.5,
        base_url: str = BASE_URL,
    ) -> None:
        self.cache = cache or CachedJSON(http=http or default_http())
        self.ttl_s = ttl_s
        self.retries = retries
        self.backoff_s = backoff_s
        self.base = base_url.rstrip("/")

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        return get_json(
            self.cache, f"{self.base}/{path}", params, ttl_s=self.ttl_s, retries=self.retries,
            backoff_s=self.backoff_s, not_found_ok=True,
        )  # fmt: skip

    def approximate_term(self, term: str, max_entries: int = 5) -> list[RxCandidate]:
        data = self._get("approximateTerm.json", {"term": term, "maxEntries": max_entries})
        raw = ((data or {}).get("approximateGroup") or {}).get("candidate") or []
        by_rxcui: dict[str, list[RxCandidate]] = defaultdict(list)
        for c in raw:
            by_rxcui[str(c["rxcui"])].append(
                RxCandidate(
                    rxcui=str(c["rxcui"]),
                    score=float(c.get("score") or 0.0),
                    rank=int(c.get("rank") or 0),
                    name=c.get("name"),
                    source=c.get("source"),
                )
            )
        best = []
        for cands in by_rxcui.values():  # one per rxcui: its best rank, any name it has
            top = min(cands, key=lambda c: (c.rank, -c.score))
            name = top.name or next((c.name for c in cands if c.name), None)
            best.append(top.model_copy(update={"name": name}))
        return sorted(best, key=lambda c: (c.rank, -c.score, c.rxcui))

    def ingredients(self, rxcui: str) -> list[RxConcept]:
        data = self._get(f"rxcui/{rxcui}/related.json", {"tty": "IN"})
        groups = ((data or {}).get("relatedGroup") or {}).get("conceptGroup") or []
        out: list[RxConcept] = []
        for g in groups:
            for p in g.get("conceptProperties") or []:
                out.append(RxConcept(rxcui=str(p["rxcui"]), name=str(p["name"]), tty=str(p["tty"])))
        return sorted(out, key=lambda c: c.rxcui)

    def properties(self, rxcui: str) -> RxConcept | None:
        data = self._get(f"rxcui/{rxcui}/properties.json", {})
        p = (data or {}).get("properties")
        if not p:
            return None
        return RxConcept(rxcui=str(p["rxcui"]), name=str(p["name"]), tty=str(p["tty"]))


def resolve_ingredients(
    source: RxNormSource, text: str, min_score: float = MIN_SCORE
) -> frozenset[str]:
    """Ingredient rxcuis of the best concept for `text`, or an empty set when RxNav has
    no candidate scoring at least `min_score`."""
    for cand in source.approximate_term(text, max_entries=5):
        if cand.score < min_score:
            break
        ings = source.ingredients(cand.rxcui)
        if ings:
            return frozenset(i.rxcui for i in ings)
    return frozenset()


def ingredients_of_products(source: RxNormSource, rxcuis: list[str]) -> frozenset[str]:
    """Union of the ingredient rxcuis of product concepts (e.g. `openfda.rxcui`)."""
    out: set[str] = set()
    for r in rxcuis:
        out |= {i.rxcui for i in source.ingredients(r)}
    return frozenset(out)


class FakeRxNorm:
    """Dictionary-backed RxNorm: `terms` maps lower-case text to candidates, `related`
    maps an rxcui to its ingredient concepts."""

    def __init__(
        self,
        terms: Mapping[str, list[RxCandidate]] | None = None,
        related: Mapping[str, list[RxConcept]] | None = None,
    ) -> None:
        self.terms = {k.lower(): v for k, v in (terms or {}).items()}
        self.related = dict(related or {})

    def approximate_term(self, term: str, max_entries: int = 5) -> list[RxCandidate]:
        return list(self.terms.get(term.lower(), []))[:max_entries]

    def ingredients(self, rxcui: str) -> list[RxConcept]:
        return list(self.related.get(rxcui, []))
