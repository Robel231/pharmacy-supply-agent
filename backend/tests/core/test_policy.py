"""Policy engine: hard rules at every autonomy level, then the levels themselves."""

from __future__ import annotations

import pytest

from app.core.policy import ActionFacts, PolicySettings, evaluate

ETB = 100


def settings(level: int = 1, **kw: object) -> PolicySettings:
    base: dict[str, object] = dict(
        autonomy_level=level,
        weekly_budget=60_000 * ETB,
        auto_order_value_limit=20_000 * ETB,
        price_rise_approval_pct=5.0,
        counter_offer_max_rounds=2,
    )
    base.update(kw)
    return PolicySettings(**base)  # type: ignore[arg-type]


def po(**kw: object) -> ActionFacts:
    base: dict[str, object] = dict(kind="send_po", value=5_000 * ETB, supplier_preferred=True)
    base.update(kw)
    return ActionFacts(**base)  # type: ignore[arg-type]


# ------------------------------------------------------------------ hard rules


@pytest.mark.parametrize("level", [0, 1, 2])
def test_controlled_substances_always_need_approval(level: int) -> None:
    r = evaluate(po(controlled_products=("Tramadol 50 mg",)), settings(level))
    assert r.decision == "needs_approval"
    assert "controlled_substance" in r.codes


@pytest.mark.parametrize("level", [0, 1, 2])
def test_nothing_exceeds_the_budget(level: int) -> None:
    r = evaluate(po(value=10_000 * ETB, committed_this_week=55_000 * ETB), settings(level))
    assert r.decision == "forbidden"
    assert "over_budget" in r.codes


def test_budget_edge_is_inclusive() -> None:
    r = evaluate(po(value=10_000 * ETB, committed_this_week=50_000 * ETB), settings(1))
    assert r.decision == "auto"


@pytest.mark.parametrize("level", [0, 1, 2])
def test_price_rise_above_limit_needs_approval(level: int) -> None:
    r = evaluate(po(price_rises=(("Insulin", 7.5),)), settings(level))
    assert r.decision == "needs_approval"
    assert "price_rise" in r.codes
    # at or below the limit is not a reason
    assert "price_rise" not in evaluate(po(price_rises=(("Insulin", 5.0),)), settings(2)).codes


@pytest.mark.parametrize("kind", ["transfer", "send_po"])
@pytest.mark.parametrize("level", [0, 1, 2])
def test_quarantined_lots_never_move(kind: str, level: int) -> None:
    r = evaluate(ActionFacts(kind=kind, quarantined_lots=("LOT-9",)), settings(level))  # type: ignore[arg-type]
    assert r.decision == "forbidden"
    assert "quarantined_lot" in r.codes


def test_quarantine_runs_at_once_even_at_level_0() -> None:
    assert evaluate(ActionFacts(kind="quarantine"), settings(0)).decision == "auto"


@pytest.mark.parametrize("kind", ["write_off", "return_to_supplier", "claim_email"])
def test_money_and_disputes_always_need_approval(kind: str) -> None:
    assert evaluate(ActionFacts(kind=kind), settings(2)).decision == "needs_approval"  # type: ignore[arg-type]


def test_counter_offers_capped_and_never_name_a_competitor() -> None:
    s = settings(2)
    assert evaluate(ActionFacts(kind="counter_offer", counter_round=2), s).decision == "auto"
    over = evaluate(ActionFacts(kind="counter_offer", counter_round=3), s)
    assert over.decision == "forbidden" and "counter_rounds" in over.codes
    named = evaluate(
        ActionFacts(kind="counter_offer", counter_round=1, mentions_other_supplier=True), s
    )
    assert named.decision == "forbidden" and "names_competitor" in named.codes


def test_forbidden_beats_needs_approval_and_all_reasons_are_kept() -> None:
    r = evaluate(
        po(value=70_000 * ETB, controlled_products=("Diazepam",), price_rises=(("x", 20.0),)),
        settings(2),
    )
    assert r.decision == "forbidden"
    assert {"over_budget", "controlled_substance", "price_rise", "above_auto_limit"} <= set(r.codes)


# --------------------------------------------------------------- autonomy levels


def test_level_0_only_suggests() -> None:
    s = settings(0)
    for kind in ["send_po", "send_rfq", "counter_offer", "transfer", "follow_up"]:
        assert evaluate(ActionFacts(kind=kind, supplier_preferred=True), s).decision == (  # type: ignore[arg-type]
            "needs_approval"
        ), kind


def test_level_1_routine_reorders_from_preferred_suppliers_below_the_limit() -> None:
    s = settings(1)
    assert evaluate(po(), s).decision == "auto"
    assert evaluate(po(supplier_preferred=False), s).decision == "needs_approval"
    big = evaluate(po(value=25_000 * ETB), s)
    assert big.decision == "needs_approval" and "above_auto_limit" in big.codes
    # an award is not routine at level 1
    assert evaluate(po(supplier_preferred=False, origin="award"), s).decision == "needs_approval"
    assert evaluate(ActionFacts(kind="transfer"), s).decision == "auto"
    assert evaluate(ActionFacts(kind="follow_up"), s).decision == "auto"
    assert evaluate(ActionFacts(kind="send_rfq"), s).decision == "needs_approval"
    assert (
        evaluate(ActionFacts(kind="counter_offer", counter_round=1), s).decision == "needs_approval"
    )


def test_level_2_runs_sourcing_and_sourced_orders() -> None:
    s = settings(2)
    assert evaluate(ActionFacts(kind="send_rfq"), s).decision == "auto"
    assert evaluate(ActionFacts(kind="counter_offer", counter_round=1), s).decision == "auto"
    assert evaluate(po(supplier_preferred=False, origin="award"), s).decision == "auto"
    assert evaluate(po(supplier_preferred=False, origin="replan"), s).decision == "auto"
    assert evaluate(po(supplier_preferred=False, origin="plan"), s).decision == "needs_approval"
    assert evaluate(
        po(origin="award", value=21_000 * ETB, supplier_preferred=False), s
    ).decision == ("needs_approval")


def test_below_supplier_minimum_needs_approval() -> None:
    r = evaluate(po(below_supplier_minimum=True), settings(2))
    assert r.decision == "needs_approval" and "below_minimum" in r.codes


def test_every_decision_has_a_reason() -> None:
    for level in (0, 1, 2):
        for kind in ["send_po", "send_rfq", "counter_offer", "transfer", "quarantine",
                     "claim_email", "write_off", "return_to_supplier", "follow_up"]:  # fmt: skip
            r = evaluate(ActionFacts(kind=kind), settings(level))  # type: ignore[arg-type]
            assert r.reasons, (level, kind)
            assert all(x.message for x in r.reasons)


@pytest.mark.parametrize("level", [0, 1, 2])
def test_price_far_below_best_recent_needs_approval(level: int) -> None:
    """A per-tablet price taken for a per-box price looks like a 90% bargain."""
    r = evaluate(po(price_drops=(("Amoxicillin 500mg", 90.0),)), settings(level))
    assert r.decision == "needs_approval"
    assert "price_drop" in r.codes
    assert "per tablet" in next(x.message for x in r.reasons if x.code == "price_drop")


def test_price_drop_threshold_default_and_edge() -> None:
    assert PolicySettings(2, 1, 1, 5.0, 2).price_drop_approval_pct == 35.0
    # Below the limit: an ordinary discount, no reason; at the limit: approval.
    assert evaluate(po(price_drops=(("Metformin", 20.0),)), settings(2)).decision == "auto"
    assert "price_drop" in evaluate(po(price_drops=(("Metformin", 35.0),)), settings(2)).codes
    stricter = settings(2, price_drop_approval_pct=15.0)
    assert "price_drop" in evaluate(po(price_drops=(("Metformin", 20.0),)), stricter).codes


def test_price_drop_only_applies_to_orders() -> None:
    r = evaluate(ActionFacts(kind="follow_up", price_drops=(("Metformin", 80.0),)), settings(2))
    assert "price_drop" not in r.codes
