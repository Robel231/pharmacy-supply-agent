"""openFDA enforcement client against recorded responses (never the network)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import httpx
import pytest

from app.adapters.fda import EnforcementRecord, FakeRecallSource, OpenFDAClient
from app.adapters.http_cache import CachedJSON
from app.adapters.http_retry import ExternalAPIError, get_json
from app.adapters.recorded import UnrecordedRequestError, load_exchanges, replay_transport

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
OPENFDA = FIXTURES / "openfda_enforcement.json"
WINDOW = (date(2026, 10, 1), date(2026, 12, 18))
SINCE = date(2024, 1, 1)


def client(transport: httpx.BaseTransport | None = None, **kw: object) -> OpenFDAClient:
    http = httpx.Client(transport=transport or replay_transport(OPENFDA))
    return OpenFDAClient(cache=CachedJSON(http=http, cache_dir=None), page_size=20, **kw)  # type: ignore[arg-type]


def test_window_pages_through_reports_newest_first() -> None:
    recs = client().enforcement(*WINDOW, max_records=40)
    assert len(recs) == 40  # two recorded pages of 20
    dates = [r.report_date for r in recs]
    assert all(d is not None and WINDOW[0] <= d <= WINDOW[1] for d in dates)
    assert dates == sorted(dates, reverse=True)  # type: ignore[type-var]
    assert len({r.external_id for r in recs}) == len(recs)


def test_records_are_typed() -> None:
    (panto, *_) = client().enforcement(SINCE, WINDOW[1], term="pantoprazole")
    assert panto.recall_number == "D-0197-2027"
    assert panto.classification == "Class II"
    assert panto.report_date == date(2026, 12, 9)
    assert panto.recall_initiation_date is not None
    assert panto.substance_names == ["PANTOPRAZOLE SODIUM"]
    assert panto.product_rxcuis == ["251872", "314200"]
    assert "26020106" in panto.code_info
    assert panto.raw["recall_number"] == "D-0197-2027"


def test_search_by_product_text() -> None:
    recs = client().enforcement(SINCE, WINDOW[1], term="metformin")
    assert len(recs) == 4
    assert all("metformin" in r.product_description.lower() for r in recs)


def test_no_matches_is_an_empty_list_not_an_error() -> None:
    assert client().enforcement(SINCE, WINDOW[1], term="zzqqxx-no-such-product") == []


def test_notice_conversion_parses_lots_later_in_the_core() -> None:
    (panto, *_) = client().enforcement(SINCE, WINDOW[1], term="pantoprazole")
    n = panto.to_notice(frozenset({"40790"}))
    assert n.recall_id == "D-0197-2027"
    assert n.ingredient_names == ("PANTOPRAZOLE SODIUM",)
    assert n.ingredient_rxcuis == {"40790"}
    assert n.lot_numbers is None  # the core parses code_info


def test_unclassified_reports_get_a_stable_id() -> None:
    a = EnforcementRecord.from_api(
        {"recall_number": "N/A", "event_id": "98765", "product_description": "X 10 mg"}
    )
    b = EnforcementRecord.from_api(
        {"recall_number": "", "event_id": "98765", "product_description": "Y 10 mg"}
    )
    assert a.external_id.startswith("event-98765-")
    assert a.external_id != b.external_id
    assert a.external_id == EnforcementRecord.from_api(dict(a.raw)).external_id


def test_bad_dates_become_none() -> None:
    r = EnforcementRecord.from_api(
        {"recall_number": "D-1", "report_date": "2026", "recall_initiation_date": "20261340"}
    )
    assert r.report_date is None and r.recall_initiation_date is None


def test_unrecorded_request_fails_loudly() -> None:
    with pytest.raises(UnrecordedRequestError):
        client().enforcement(date(2020, 1, 1), date(2020, 1, 2))


# ------------------------------------------------------------- retries and cache


def _flaky(failures: list[int], then: Path = OPENFDA) -> tuple[httpx.MockTransport, list[str]]:
    """Fail with the given statuses (0 = timeout) first, then replay the fixture."""
    replay = replay_transport(then)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if failures:
            status = failures.pop(0)
            if status == 0:
                raise httpx.ReadTimeout("slow", request=request)
            headers = {"Retry-After": "2"} if status == 429 else {}
            return httpx.Response(status, json={"error": "x"}, headers=headers, request=request)
        return replay.handle_request(request)

    return httpx.MockTransport(handler), calls


def test_transient_failures_are_retried_with_backoff() -> None:
    transport, calls = _flaky([503, 0, 429])
    waits: list[float] = []
    http = httpx.Client(transport=transport)
    cache = CachedJSON(http=http, cache_dir=None)
    url = httpx.URL(next(iter(load_exchanges(OPENFDA)))[1])
    base, params = str(url.copy_with(query=None)), dict(url.params)
    data = get_json(cache, base, params, ttl_s=60, retries=3, backoff_s=1.0, sleep=waits.append)
    assert data["meta"]["results"]["total"] == 203
    assert len(calls) == 4
    assert waits == [1.0, 2.0, 2.0]  # backoff, backoff·2, then Retry-After: 2


def test_retries_give_up_with_a_clear_error() -> None:
    transport, calls = _flaky([500, 500, 500])
    http = httpx.Client(transport=transport)
    with pytest.raises(ExternalAPIError, match="HTTP 500"):
        get_json(CachedJSON(http=http, cache_dir=None), "https://api.fda.gov/x", ttl_s=60,
                 retries=2, sleep=lambda _: None)  # fmt: skip
    assert len(calls) == 3


def test_client_errors_are_not_retried() -> None:
    transport, calls = _flaky([400])
    http = httpx.Client(transport=transport)
    with pytest.raises(ExternalAPIError, match="HTTP 400"):
        get_json(CachedJSON(http=http, cache_dir=None), "https://api.fda.gov/x", ttl_s=60,
                 sleep=lambda _: None)  # fmt: skip
    assert len(calls) == 1


def test_disk_cache_serves_repeat_queries(tmp_path: Path) -> None:
    replay = replay_transport(OPENFDA)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return replay.handle_request(request)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    fda = OpenFDAClient(cache=CachedJSON(http=http, cache_dir=tmp_path), page_size=20)
    first = fda.enforcement(SINCE, WINDOW[1], term="metformin")
    second = fda.enforcement(SINCE, WINDOW[1], term="metformin")
    assert first == second
    assert len(calls) == 1
    assert list(tmp_path.glob("*.json"))


def test_fake_source_filters_like_the_api() -> None:
    recs = client().enforcement(SINCE, WINDOW[1], term="pantoprazole")
    fake = FakeRecallSource(recs)
    assert [r.recall_number for r in fake.enforcement(date(2026, 9, 1))] == [
        "D-0197-2027",
        "D-0812-2026",
    ]
    assert fake.enforcement(date(2026, 1, 1), term="injection")[0].recall_number == "D-0812-2026"
    assert fake.enforcement(date(2027, 1, 1)) == []
