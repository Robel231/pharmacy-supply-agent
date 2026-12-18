"""openFDA drug enforcement reports (recalls), no key needed at low volume.

`OpenFDAClient.enforcement(since, until)` pages through the reports published in a
date window (`report_date`), newest first, with retries and an on-disk cache
(`CachedJSON`, 6 hours by default: the feed changes weekly). An empty window is not an
error: openFDA answers it with 404 NOT_FOUND, which becomes an empty list.

Each report becomes a typed `EnforcementRecord`; `to_notice()` turns it into the
core's `RecallNotice` (ingredient names from `openfda.substance_name`, else
`generic_name`; RxNorm ingredient ids are resolved later by the RxNav adapter, since
`openfda.rxcui` lists product concepts, not ingredients).

`FakeRecallSource` serves fixed records for tests and offline demos.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import date
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

from app.adapters.http_cache import CachedJSON
from app.adapters.http_retry import default_http, get_json
from app.core.recall_match import RecallNotice

ENFORCEMENT_URL = "https://api.fda.gov/drug/enforcement.json"
MAX_PAGE = 100  # openFDA caps `limit` at 1000; small pages keep responses light
MAX_SKIP = 25_000  # openFDA refuses skip beyond this


def _date(value: Any) -> date | None:
    s = str(value or "")
    if len(s) == 8 and s.isdigit():
        try:
            return date(int(s[:4]), int(s[4:6]), int(s[6:]))
        except ValueError:
            return None
    return None


class EnforcementRecord(BaseModel):
    recall_number: str
    event_id: str = ""
    status: str = ""
    classification: str = ""
    product_type: str = ""
    product_description: str = ""
    code_info: str = ""
    reason_for_recall: str = ""
    recalling_firm: str = ""
    distribution_pattern: str = ""
    product_quantity: str = ""
    voluntary_mandated: str = ""
    country: str = ""
    recall_initiation_date: date | None = None
    report_date: date | None = None
    termination_date: date | None = None
    generic_names: list[str] = Field(default_factory=list)
    brand_names: list[str] = Field(default_factory=list)
    substance_names: list[str] = Field(default_factory=list)
    product_rxcuis: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)

    @property
    def external_id(self) -> str:
        """The recall number when FDA has assigned one ("D-0197-2027"); unclassified
        reports carry "N/A" or nothing, so they get the event id plus a hash of the
        product text (one event recalls several products)."""
        rn = self.recall_number.strip()
        if rn and rn.upper() != "N/A":
            return rn
        digest = hashlib.sha1(self.product_description.encode()).hexdigest()[:10]
        return f"event-{self.event_id or 'unknown'}-{digest}"

    @property
    def ingredient_names(self) -> tuple[str, ...]:
        return tuple(self.substance_names or self.generic_names)

    def to_notice(self, ingredient_rxcuis: frozenset[str] = frozenset()) -> RecallNotice:
        return RecallNotice(
            recall_id=self.external_id,
            product_description=self.product_description,
            code_info=self.code_info,
            ingredient_names=self.ingredient_names,
            ingredient_rxcuis=ingredient_rxcuis,
        )

    @classmethod
    def from_api(cls, r: dict[str, Any]) -> EnforcementRecord:
        ofda = r.get("openfda") or {}

        def strs(key: str) -> list[str]:
            return [str(x) for x in ofda.get(key) or []]

        return cls(
            recall_number=str(r.get("recall_number") or ""),
            event_id=str(r.get("event_id") or ""),
            status=str(r.get("status") or ""),
            classification=str(r.get("classification") or ""),
            product_type=str(r.get("product_type") or ""),
            product_description=str(r.get("product_description") or ""),
            code_info=str(r.get("code_info") or ""),
            reason_for_recall=str(r.get("reason_for_recall") or ""),
            recalling_firm=str(r.get("recalling_firm") or ""),
            distribution_pattern=str(r.get("distribution_pattern") or ""),
            product_quantity=str(r.get("product_quantity") or ""),
            voluntary_mandated=str(r.get("voluntary_mandated") or ""),
            country=str(r.get("country") or ""),
            recall_initiation_date=_date(r.get("recall_initiation_date")),
            report_date=_date(r.get("report_date")),
            termination_date=_date(r.get("termination_date")),
            generic_names=strs("generic_name"),
            brand_names=strs("brand_name"),
            substance_names=strs("substance_name"),
            product_rxcuis=strs("rxcui"),
            raw=r,
        )


class RecallSource(Protocol):
    def enforcement(
        self, since: date, until: date | None = None, term: str | None = None
    ) -> list[EnforcementRecord]: ...


def _search(since: date, until: date | None, term: str | None) -> str:
    end = (until or date(2100, 1, 1)).strftime("%Y%m%d")
    q = f"report_date:[{since.strftime('%Y%m%d')} TO {end}]"
    if term:
        safe = term.replace('"', " ").strip()
        q += f' AND product_description:"{safe}"'
    return q


class OpenFDAClient:
    def __init__(
        self,
        http: httpx.Client | None = None,
        cache: CachedJSON | None = None,
        *,
        ttl_s: float = 6 * 3600,
        retries: int = 3,
        backoff_s: float = 1.0,
        page_size: int = MAX_PAGE,
        api_key: str | None = None,
    ) -> None:
        self.cache = cache or CachedJSON(http=http or default_http())
        self.ttl_s = ttl_s
        self.retries = retries
        self.backoff_s = backoff_s
        self.page_size = min(page_size, 1000)
        self.api_key = api_key

    def enforcement(
        self,
        since: date,
        until: date | None = None,
        term: str | None = None,
        max_records: int = 1000,
    ) -> list[EnforcementRecord]:
        """Reports published between `since` and `until` (inclusive), newest first,
        optionally only those whose product description contains `term`."""
        out: list[EnforcementRecord] = []
        skip = 0
        while len(out) < max_records and skip <= MAX_SKIP:
            limit = min(self.page_size, max_records - len(out))
            params: dict[str, Any] = {
                "search": _search(since, until, term),
                "sort": "report_date:desc",
                "limit": limit,
                "skip": skip,
            }
            if self.api_key:
                params["api_key"] = self.api_key
            data = get_json(
                self.cache, ENFORCEMENT_URL, params, ttl_s=self.ttl_s, retries=self.retries,
                backoff_s=self.backoff_s, not_found_ok=True,
            )  # fmt: skip
            if not data:
                break
            page = data.get("results") or []
            out.extend(EnforcementRecord.from_api(r) for r in page)
            total = int((data.get("meta") or {}).get("results", {}).get("total", 0))
            skip += len(page)
            if not page or skip >= total:
                break
        return out


class FakeRecallSource:
    """Serves fixed records, filtered like the real API (by report date and text)."""

    def __init__(self, records: Sequence[EnforcementRecord]) -> None:
        self.records = list(records)

    def enforcement(
        self, since: date, until: date | None = None, term: str | None = None
    ) -> list[EnforcementRecord]:
        out = [
            r
            for r in self.records
            if r.report_date is not None
            and r.report_date >= since
            and (until is None or r.report_date <= until)
            and (term is None or term.lower() in r.product_description.lower())
        ]
        return sorted(out, key=lambda r: r.report_date or date.min, reverse=True)
