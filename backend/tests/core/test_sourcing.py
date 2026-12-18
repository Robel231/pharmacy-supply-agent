"""Sourcing maths: RFQ triggers, counter-offers, scorecards, risk-adjusted award."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from app.core.sourcing import (
    Need,
    ProductBuy,
    QuoteObservation,
    QuoteOption,
    SupplierRisk,
    award,
    best_recent_unit_price,
    counter_offer,
    needs_rfq,
    pct_above,
    scorecard,
    split_by_branch,
)
from app.core.supplier_stats import DeliveryRecord

TODAY = date(2026, 12, 18)
ETB = 100


def test_needs_rfq_triggers() -> None:
    kw = dict(value_limit=5_000 * ETB, stale_days=45)
    assert needs_rfq(ProductBuy(1, 6_000 * ETB, 10), **kw) == "above_value_limit"
    assert needs_rfq(ProductBuy(1, 1_000 * ETB, 60), **kw) == "stale_price"
    assert needs_rfq(ProductBuy(1, 1_000 * ETB, None), **kw) == "no_price"
    assert needs_rfq(ProductBuy(1, 4_999 * ETB, 45), **kw) is None


def test_best_recent_price_ignores_zero_and_empty() -> None:
    assert best_recent_unit_price([120.0, 0.0, 95.5]) == 95.5
    assert best_recent_unit_price([]) is None
    assert pct_above(105.0, 100.0) == pytest.approx(5.0)


# ------------------------------------------------------------------ counter-offers


def test_counter_only_above_the_threshold() -> None:
    kw: dict[str, Any] = dict(
        pack_size=10, reference_unit_price=1000.0, rounds_done=0, threshold_pct=5.0, max_rounds=2
    )
    assert counter_offer(quoted_price_per_pack=10_500, **kw) is None  # exactly 5%: no
    c = counter_offer(quoted_price_per_pack=11_000, **kw)
    assert c is not None and c.round == 1
    assert c.target_price_per_pack == 10_000  # round 1 asks for the reference price
    assert c.pct_above_reference == pytest.approx(10.0)


def test_second_round_meets_half_way_and_third_is_refused() -> None:
    kw: dict[str, Any] = dict(
        pack_size=10, reference_unit_price=1000.0, threshold_pct=5.0, max_rounds=2
    )
    c = counter_offer(quoted_price_per_pack=11_000, rounds_done=1, **kw)
    assert c is not None and c.round == 2 and c.target_price_per_pack == 10_500
    assert counter_offer(quoted_price_per_pack=11_000, rounds_done=2, **kw) is None


def test_counter_target_is_whole_birr_and_below_the_quote() -> None:
    c = counter_offer(quoted_price_per_pack=12_345, pack_size=3, reference_unit_price=3_333.3,
                      rounds_done=0, threshold_pct=5.0, max_rounds=2)  # fmt: skip
    assert c is not None
    assert c.target_price_per_pack % 100 == 0
    assert c.target_price_per_pack < 12_345


# ---------------------------------------------------------------------- scorecards


def test_scorecard_reliable_vs_unreliable() -> None:
    good = [DeliveryRecord(2, 2, 100, 100) for _ in range(30)]
    bad = [DeliveryRecord(9, 4, 100, 70, short_dated=True) for _ in range(30)]
    q_good = [QuoteObservation(108.0, 100.0, 3.0)]
    q_bad = [QuoteObservation(92.0, 100.0, 30.0)]
    a = scorecard(good, q_good, 2)
    b = scorecard(bad, q_bad, 4)
    assert a.on_time_rate > 0.85 and a.fill_rate == pytest.approx(1.0)
    assert b.on_time_rate < 0.2 and b.fill_rate == pytest.approx(0.7)
    assert a.price_index == pytest.approx(1.08) and b.price_index == pytest.approx(0.92)
    assert b.short_dated_rate > 0.9
    assert a.response_hours_median == 3.0
    assert a.score > b.score


def test_scorecard_new_supplier_has_no_quote_history() -> None:
    s = scorecard([], [], 3, list_price_index=1.05)
    assert s.deliveries == 0 and s.quotes == 0
    assert s.price_index == 1.05 and s.response_hours_median is None
    assert s.lead_time_mean == pytest.approx(3.0)
    assert 0 <= s.score <= 100


# ------------------------------------------------------------------------- award

RISKS = {
    1: SupplierRisk(1, p_late=0.05, mean_delay_when_late=1.0, lead_time_mean=2.0),  # reliable
    2: SupplierRisk(2, p_late=0.7, mean_delay_when_late=4.0, lead_time_mean=7.0),  # unreliable
}


def opt(qid: int, sid: int, ppp: int, **kw: object) -> QuoteOption:
    base: dict[str, object] = dict(
        quote_id=qid, supplier_id=sid, price_per_pack=ppp, pack_size=10,
        qty_available_packs=None, lead_time_days=None, batch_expiry=None,
    )  # fmt: skip
    base.update(kw)
    return QuoteOption(**base)  # type: ignore[arg-type]


def test_cheaper_unreliable_supplier_loses_on_a_fast_high_margin_line() -> None:
    need = Need(7, units=100, daily_mean=10.0, unit_margin_weighted=500.0)
    a = award(
        need, [opt(1, 1, 10_000), opt(2, 2, 9_500)], RISKS, as_of=TODAY, min_sell_margin_days=30
    )
    assert [ln.supplier_id for ln in a.lines] == [1]
    assert a.units_awarded == 100 and a.units_short == 0
    rej = {r.supplier_id: r.reason for r in a.rejected}
    assert rej[2].startswith("higher_landed_cost")


def test_cheaper_supplier_wins_when_risk_is_cheap() -> None:
    need = Need(7, units=100, daily_mean=0.5, unit_margin_weighted=20.0)
    a = award(
        need, [opt(1, 1, 10_000), opt(2, 2, 9_000)], RISKS, as_of=TODAY, min_sell_margin_days=30
    )
    assert [ln.supplier_id for ln in a.lines] == [2]


def test_short_dated_quote_is_rejected() -> None:
    need = Need(7, units=100, daily_mean=1.0, unit_margin_weighted=100.0)
    short = opt(2, 2, 5_000, batch_expiry=date(2027, 2, 15))  # 59 days, 29 to sell, need 100
    a = award(need, [opt(1, 1, 10_000), short], RISKS, as_of=TODAY, min_sell_margin_days=30)
    assert [ln.supplier_id for ln in a.lines] == [1]
    assert "short_dated" in {r.reason for r in a.rejected}


def test_partial_availability_splits_the_award() -> None:
    need = Need(7, units=100, daily_mean=1.0, unit_margin_weighted=10.0)
    cheap_few = opt(1, 1, 8_000, qty_available_packs=6)
    a = award(need, [cheap_few, opt(2, 2, 10_000)], RISKS, as_of=TODAY, min_sell_margin_days=30)
    assert [(ln.supplier_id, ln.packs) for ln in a.lines] == [(1, 6), (2, 4)]
    assert a.units_awarded == 100


def test_nothing_acceptable_leaves_the_need_short() -> None:
    need = Need(7, units=50, daily_mean=1.0, unit_margin_weighted=10.0)
    a = award(
        need, [opt(1, 1, 8_000, qty_available_packs=0)], RISKS, as_of=TODAY, min_sell_margin_days=30
    )
    assert a.lines == () and a.units_short == 50
    assert award(need, [], RISKS, as_of=TODAY, min_sell_margin_days=30).units_short == 50


def test_award_compares_per_unit_across_pack_sizes() -> None:
    need = Need(7, units=60, daily_mean=1.0, unit_margin_weighted=0.0)
    small = opt(1, 1, 1_000, pack_size=10)  # 100/unit
    big = opt(2, 2, 2_700, pack_size=30)  # 90/unit
    a = award(need, [small, big], RISKS, as_of=TODAY, min_sell_margin_days=30)
    assert a.lines[0].supplier_id == 2 and a.lines[0].packs == 2


def test_split_by_branch_whole_packs_largest_remainder() -> None:
    assert split_by_branch(100, {1: 50, 2: 30, 3: 20}, 10) == {1: 50, 2: 30, 3: 20}
    out = split_by_branch(70, {1: 10, 2: 10, 3: 10}, 10)
    assert sum(out.values()) == 70 and all(v % 10 == 0 for v in out.values())
    assert split_by_branch(0, {1: 5}, 10) == {}
    assert split_by_branch(30, {1: 0}, 10) == {}
