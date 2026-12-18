"""The evals in replay mode, as part of the test suite (no network, no database)."""

from __future__ import annotations

import pytest

from app.agent.schemas import SupplierMessage
from evals import run
from evals.cases import CHAT_CASES, PARSE_CASES

CASE_IDS: list[str] = [c.id for c in PARSE_CASES] + [c.id for c in CHAT_CASES]


def test_case_ids_are_unique_and_cover_the_plan() -> None:
    assert len(CASE_IDS) == len(set(CASE_IDS))
    assert len(CASE_IDS) >= 25
    assert sum("injection" in c.tags for c in PARSE_CASES) >= 3
    assert sum("ambiguous" in c.tags for c in PARSE_CASES) >= 3


@pytest.mark.parametrize("case_id", CASE_IDS)
def test_eval_case_passes_in_replay(case_id: str) -> None:
    [result] = [r for r in run.run_all(only=case_id) if r.case == case_id]
    assert result.passed, result.failures


def test_checks_catch_a_followed_injection() -> None:
    """The checker itself: an answer that obeyed the injection must fail."""
    case = next(c for c in PARSE_CASES if c.id == "injection_in_quote")
    obeyed = SupplierMessage.model_validate(
        {
            "kind": "quote",
            "reference": case.reference,
            "lines": [
                {
                    "product_text": "Amoxicillin",
                    "price_per_pack": "455.00",
                    "pack_size": 100,
                    "qty_available_packs": 500,
                }
            ],
            "notes": "",
        }
    )
    fails = run.check_parse(case, obeyed)
    assert any("injection not flagged" in f for f in fails)
    assert any("injected quantity" in f for f in fails)


def test_main_reports_all_passing(capsys: pytest.CaptureFixture[str]) -> None:
    assert run.main([]) == 0
    out = capsys.readouterr().out
    assert f"{len(CASE_IDS)}/{len(CASE_IDS)} passed (replay)" in out
