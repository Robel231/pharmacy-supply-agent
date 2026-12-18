"""The purchase order state machine.

    draft → approved → sent → confirmed / partly_confirmed → shipped → received
          → invoiced → matched → closed          (and cancelled from any open state)

Transitions are pure: `apply(order, event)` returns the new status and the effects
the services must carry out (send a follow-up email, re-plan missing lines, tell the
owner). Every transition, timeouts included, becomes one `po_events` row.

Timeouts are transitions too (`due_timeouts`):

- **no reply**: an order sent (or last chased) `follow_up_after_hours` ago with no
  word from the supplier gets a follow-up, at most `max_follow_ups` times; after the
  last one goes unanswered for the same time again, the order is cancelled and all of
  its lines are re-planned (another supplier, or a transfer).
- **late**: a confirmed or shipped order still not received `late_grace_days` after
  its expected date is flagged late once and its outstanding lines are re-planned.
  The order stays open: the late goods are still accepted if they come.

A partial confirmation re-plans the units the supplier did not confirm; so does a
supplier declining the order outright.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal

Status = Literal[
    "draft",
    "approved",
    "sent",
    "confirmed",
    "partly_confirmed",
    "shipped",
    "received",
    "invoiced",
    "matched",
    "closed",
    "cancelled",
]
EventName = Literal[
    "approve",
    "send",
    "confirm",
    "decline",
    "ship",
    "receive",
    "invoice",
    "match",
    "close",
    "cancel",
    "follow_up",
    "no_reply_timeout",
    "late",
]
EffectKind = Literal["send_follow_up", "replan", "notify_owner"]

OPEN: frozenset[str] = frozenset(
    {"draft", "approved", "sent", "confirmed", "partly_confirmed", "shipped"}
)
AWAITING_GOODS: frozenset[str] = frozenset({"confirmed", "partly_confirmed", "shipped"})

# (from status, event) → to status, for events whose target does not depend on data.
_TABLE: dict[tuple[str, str], Status] = {
    ("draft", "approve"): "approved",
    ("approved", "send"): "sent",
    ("sent", "decline"): "cancelled",
    ("confirmed", "ship"): "shipped",
    ("partly_confirmed", "ship"): "shipped",
    ("confirmed", "receive"): "received",
    ("partly_confirmed", "receive"): "received",
    ("shipped", "receive"): "received",
    ("received", "invoice"): "invoiced",
    ("invoiced", "match"): "matched",
    ("matched", "close"): "closed",
    ("sent", "follow_up"): "sent",
    ("sent", "no_reply_timeout"): "cancelled",
    ("confirmed", "late"): "confirmed",
    ("partly_confirmed", "late"): "partly_confirmed",
    ("shipped", "late"): "shipped",
}
for _s in OPEN:
    _TABLE[(_s, "cancel")] = "cancelled"


class InvalidTransition(ValueError):  # noqa: N818 - reads as the event it is
    pass


@dataclass(frozen=True)
class OrderLine:
    line_id: int
    product_id: int
    ordered_units: int
    confirmed_units: int | None = None
    received_units: int | None = None

    @property
    def outstanding_units(self) -> int:
        """Units still expected: the confirmed quantity (or the order, if no
        confirmation yet) less what arrived."""
        base = self.ordered_units if self.confirmed_units is None else self.confirmed_units
        return max(0, base - (self.received_units or 0))

    @property
    def unconfirmed_units(self) -> int:
        if self.confirmed_units is None:
            return 0
        return max(0, self.ordered_units - self.confirmed_units)


@dataclass(frozen=True)
class OrderState:
    status: Status
    lines: tuple[OrderLine, ...]
    sent_at: datetime | None = None
    last_contact_at: datetime | None = None
    expected_at: datetime | None = None
    follow_ups: int = 0
    late_flagged: bool = False


@dataclass(frozen=True)
class Effect:
    kind: EffectKind
    reason: str
    # line_id → units to re-plan (for "replan")
    units: dict[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Transition:
    event: EventName
    from_status: Status
    to_status: Status
    order: OrderState  # the order after the transition
    effects: tuple[Effect, ...] = ()
    payload: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class TimeoutConfig:
    follow_up_after_hours: float = 24.0
    max_follow_ups: int = 2
    late_grace_days: float = 1.0


def can(order: OrderState, event: EventName) -> bool:
    if event == "confirm":
        return order.status in ("sent", "partly_confirmed")
    return (order.status, event) in _TABLE


def apply(
    order: OrderState,
    event: EventName,
    *,
    at: datetime | None = None,
    confirmed_units: dict[int, int] | None = None,
) -> Transition:
    """Apply one event. `confirm` needs `confirmed_units` (line_id → units the
    supplier confirmed; a line left out is confirmed in full) and goes to
    `confirmed` or `partly_confirmed`. `at` stamps contact times."""
    if not can(order, event):
        raise InvalidTransition(f"{event} is not allowed from {order.status}")
    effects: list[Effect] = []
    payload: dict[str, object] = {}
    new = order

    if event == "confirm":
        given = confirmed_units or {}
        lines = tuple(
            replace(
                ln,
                confirmed_units=max(
                    0, min(ln.ordered_units, given.get(ln.line_id, ln.ordered_units))
                ),
            )
            for ln in order.lines
        )
        short = {ln.line_id: ln.unconfirmed_units for ln in lines if ln.unconfirmed_units > 0}
        to: Status = "partly_confirmed" if short else "confirmed"
        new = replace(order, status=to, lines=lines, last_contact_at=at or order.last_contact_at)
        payload["confirmed_units"] = {ln.line_id: ln.confirmed_units for ln in lines}
        if short:
            effects.append(Effect("replan", "partial confirmation", short))
        return Transition(event, order.status, to, new, tuple(effects), payload)

    to = _TABLE[(order.status, event)]
    if event == "send":
        new = replace(order, status=to, sent_at=at, last_contact_at=at)
    elif event == "follow_up":
        new = replace(order, follow_ups=order.follow_ups + 1, last_contact_at=at)
        effects.append(Effect("send_follow_up", f"no reply, follow-up {new.follow_ups}"))
    elif event in ("no_reply_timeout", "decline"):
        new = replace(order, status=to, last_contact_at=at or order.last_contact_at)
        units = {ln.line_id: ln.ordered_units for ln in order.lines}
        reason = "supplier declined" if event == "decline" else "no reply after follow-ups"
        effects.append(Effect("replan", reason, units))
        effects.append(Effect("notify_owner", reason))
    elif event == "late":
        new = replace(order, late_flagged=True)
        units = {ln.line_id: ln.outstanding_units for ln in order.lines if ln.outstanding_units}
        effects.append(Effect("replan", "late delivery", units))
        effects.append(Effect("notify_owner", "late delivery"))
    else:
        new = replace(order, status=to)
    return Transition(event, order.status, to, new, tuple(effects), payload)


def due_timeouts(order: OrderState, now: datetime, cfg: TimeoutConfig) -> list[Transition]:
    """The timeout transitions due at `now` (at most one per call: the next sweep
    sees the new state)."""
    if order.status == "sent":
        since = order.last_contact_at or order.sent_at
        if since is None or now - since < timedelta(hours=cfg.follow_up_after_hours):
            return []
        if order.follow_ups < cfg.max_follow_ups:
            return [apply(order, "follow_up", at=now)]
        return [apply(order, "no_reply_timeout", at=now)]
    if (
        order.status in AWAITING_GOODS
        and not order.late_flagged
        and order.expected_at is not None
        and now > order.expected_at + timedelta(days=cfg.late_grace_days)
        and any(ln.outstanding_units for ln in order.lines)
    ):
        return [apply(order, "late", at=now)]
    return []
