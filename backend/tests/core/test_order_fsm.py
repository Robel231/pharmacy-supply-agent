"""Order state machine: the happy path, partial confirmations, timeouts, invalid moves."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.order_fsm import (
    InvalidTransition,
    OrderLine,
    OrderState,
    TimeoutConfig,
    apply,
    can,
    due_timeouts,
)

T0 = datetime(2026, 12, 18, 7, 0, tzinfo=UTC)
CFG = TimeoutConfig(follow_up_after_hours=24, max_follow_ups=2, late_grace_days=1)


def order(status: str = "draft", **kw: object) -> OrderState:
    lines = (OrderLine(1, 101, 100), OrderLine(2, 102, 40))
    base: dict[str, object] = dict(status=status, lines=lines)
    base.update(kw)
    return OrderState(**base)  # type: ignore[arg-type]


def test_happy_path_to_closed() -> None:
    o = order()
    steps = ["approve", "send", "confirm", "ship", "receive", "invoice", "match", "close"]
    seen = [o.status]
    for ev in steps:
        t = apply(o, ev, at=T0)  # type: ignore[arg-type]
        assert t.from_status == o.status
        o = t.order
        seen.append(o.status)
    assert seen == ["draft", "approved", "sent", "confirmed", "shipped", "received",
                    "invoiced", "matched", "closed"]  # fmt: skip


def test_send_stamps_contact_time() -> None:
    t = apply(order("approved"), "send", at=T0)
    assert t.order.sent_at == T0 and t.order.last_contact_at == T0


def test_partial_confirmation_replans_the_missing_units() -> None:
    t = apply(order("sent"), "confirm", at=T0, confirmed_units={1: 70})
    assert t.to_status == "partly_confirmed"
    assert [ln.confirmed_units for ln in t.order.lines] == [70, 40]
    (eff,) = t.effects
    assert eff.kind == "replan" and eff.units == {1: 30}


def test_full_confirmation_has_no_effects_and_caps_over_confirmation() -> None:
    t = apply(order("sent"), "confirm", at=T0, confirmed_units={1: 500})
    assert t.to_status == "confirmed" and t.effects == ()
    assert t.order.lines[0].confirmed_units == 100


def test_zero_confirmed_line_is_fully_replanned() -> None:
    t = apply(order("sent"), "confirm", confirmed_units={1: 0, 2: 0})
    assert t.to_status == "partly_confirmed"
    assert t.effects[0].units == {1: 100, 2: 40}


def test_decline_cancels_and_replans_everything() -> None:
    t = apply(order("sent"), "decline", at=T0)
    assert t.to_status == "cancelled"
    kinds = {e.kind for e in t.effects}
    assert kinds == {"replan", "notify_owner"}
    assert next(e for e in t.effects if e.kind == "replan").units == {1: 100, 2: 40}


@pytest.mark.parametrize(
    ("status", "event"),
    [
        ("draft", "send"),
        ("sent", "ship"),
        ("closed", "cancel"),
        ("cancelled", "approve"),
        ("received", "confirm"),
        ("draft", "receive"),
    ],
)
def test_invalid_transitions_raise(status: str, event: str) -> None:
    assert not can(order(status), event)  # type: ignore[arg-type]
    with pytest.raises(InvalidTransition):
        apply(order(status), event)  # type: ignore[arg-type]


def test_cancel_from_any_open_state_only() -> None:
    for s in ["draft", "approved", "sent", "confirmed", "partly_confirmed", "shipped"]:
        assert apply(order(s), "cancel").to_status == "cancelled"
    for s in ["received", "invoiced", "matched", "closed", "cancelled"]:
        assert not can(order(s), "cancel")


def test_no_reply_follow_ups_then_cancel_and_replan() -> None:
    o = order("sent", sent_at=T0, last_contact_at=T0)
    assert due_timeouts(o, T0 + timedelta(hours=23), CFG) == []
    (t1,) = due_timeouts(o, T0 + timedelta(hours=25), CFG)
    assert t1.event == "follow_up" and t1.to_status == "sent" and t1.order.follow_ups == 1
    assert t1.effects[0].kind == "send_follow_up"
    o = t1.order
    # the follow-up resets the clock
    assert due_timeouts(o, T0 + timedelta(hours=30), CFG) == []
    (t2,) = due_timeouts(o, T0 + timedelta(hours=50), CFG)
    assert t2.event == "follow_up" and t2.order.follow_ups == 2
    (t3,) = due_timeouts(t2.order, T0 + timedelta(hours=75), CFG)
    assert t3.event == "no_reply_timeout" and t3.to_status == "cancelled"
    assert any(e.kind == "replan" for e in t3.effects)


def test_late_delivery_flags_once_and_replans_outstanding_units() -> None:
    lines = (
        OrderLine(1, 101, 100, confirmed_units=80, received_units=20),
        OrderLine(2, 102, 40, 40, 40),
    )
    o = order("confirmed", lines=lines, expected_at=T0)
    assert due_timeouts(o, T0 + timedelta(hours=20), CFG) == []
    (t,) = due_timeouts(o, T0 + timedelta(days=2), CFG)
    assert t.event == "late" and t.to_status == "confirmed" and t.order.late_flagged
    replan = next(e for e in t.effects if e.kind == "replan")
    assert replan.units == {1: 60}
    assert due_timeouts(t.order, T0 + timedelta(days=5), CFG) == []


def test_nothing_due_for_drafts_or_closed_orders() -> None:
    for s in ["draft", "approved", "received", "closed", "cancelled"]:
        o = order(s, sent_at=T0, expected_at=T0)
        assert due_timeouts(o, T0 + timedelta(days=30), CFG) == []
