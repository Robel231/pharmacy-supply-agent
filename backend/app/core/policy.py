"""The policy engine: may this action run on its own, wait for a person, or never run?

Every action with an outside effect (send an order, send a request for quotes, make a
counter-offer, move stock, quarantine, send a claim, write off) is described by plain
facts (`ActionFacts`) the services compute from the database. `evaluate` applies the
rules below in code, never through the model, and returns a decision with every
reason that applied, so the audit log and the UI can show why.

Decision order: `forbidden` beats `needs_approval`, which beats `auto`.

Hard rules (every autonomy level):

- a quarantined lot is never received, sold or transferred: forbidden;
- nothing exceeds the weekly budget: an order that would take this week's committed
  spend above it is forbidden;
- counter-offers stop after the owner's maximum number of rounds, and never name
  another supplier: forbidden;
- controlled substances always need a person's approval;
- a price more than `price_rise_approval_pct` above the best recent price needs
  approval;
- a price `price_drop_approval_pct` or more *below* the best recent price needs
  approval too: a per-tablet price read as a per-box price (or the reverse) looks
  like a bargain, and a too-good price in a supplier's email is the cheapest way for
  a bad email to trigger an order;
- write-offs, returns and claims always need approval (they give up money or open a
  dispute);
- quarantining a recalled lot always runs at once: it only blocks stock, is
  reversible, and waiting would let a recalled lot be sold.

Autonomy levels (per pharmacy):

- 0, suggest only: everything else waits for approval;
- 1, routine reorders run on their own: orders from a preferred supplier up to the
  auto-order value limit; internal transfers and follow-up emails;
- 2, sourcing runs on its own too: requests for quotes and counter-offers within the
  limits, and orders up to the value limit that came out of a quote award or a
  re-plan (the supplier was chosen on risk-adjusted cost, not habit).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

Decision = Literal["auto", "needs_approval", "forbidden"]
_Adder = Callable[[str, str, Decision], None]
ActionKindName = Literal[
    "send_po",
    "send_rfq",
    "counter_offer",
    "transfer",
    "quarantine",
    "claim_email",
    "write_off",
    "return_to_supplier",
    "follow_up",
]
_RANK: dict[Decision, int] = {"auto": 0, "needs_approval": 1, "forbidden": 2}


@dataclass(frozen=True)
class PolicySettings:
    autonomy_level: int  # 0, 1 or 2
    weekly_budget: int  # santim
    auto_order_value_limit: int  # santim
    price_rise_approval_pct: float
    counter_offer_max_rounds: int
    price_drop_approval_pct: float = 35.0


@dataclass(frozen=True)
class ActionFacts:
    """What the policy needs to know about one action. Money in santim."""

    kind: ActionKindName
    value: int = 0
    # Spend already committed this week (approved, sent or later orders), not
    # counting this action.
    committed_this_week: int = 0
    supplier_preferred: bool = False
    origin: str = "plan"  # plan | award | replan | manual
    controlled_products: tuple[str, ...] = ()
    # (product label, % above the best recent price per unit), for rises only.
    price_rises: tuple[tuple[str, float], ...] = ()
    # (product label, % below the best recent price per unit), for drops only.
    price_drops: tuple[tuple[str, float], ...] = ()
    quarantined_lots: tuple[str, ...] = ()
    counter_round: int = 0
    mentions_other_supplier: bool = False
    below_supplier_minimum: bool = False


@dataclass(frozen=True)
class Reason:
    code: str
    message: str
    effect: Decision


@dataclass(frozen=True)
class PolicyResult:
    decision: Decision
    reasons: tuple[Reason, ...]

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(r.code for r in self.reasons)


def _birr(santim: int) -> str:
    return f"{santim / 100:,.0f} ETB"


def evaluate(facts: ActionFacts, s: PolicySettings) -> PolicyResult:
    """Apply the hard rules, then the autonomy level. Returns every reason that
    applied; the decision is the strictest effect among them."""
    reasons: list[Reason] = []

    def add(code: str, message: str, effect: Decision) -> None:
        reasons.append(Reason(code, message, effect))

    kind = facts.kind
    # ---- hard rules -----------------------------------------------------------
    if facts.quarantined_lots and kind in ("transfer", "send_po"):
        add(
            "quarantined_lot",
            f"lot(s) {', '.join(facts.quarantined_lots)} are quarantined and can never be "
            "received, sold or transferred",
            "forbidden",
        )
    if kind == "send_po":
        total = facts.committed_this_week + facts.value
        if total > s.weekly_budget:
            add(
                "over_budget",
                f"this order ({_birr(facts.value)}) would take the week's committed spend to "
                f"{_birr(total)}, above the {_birr(s.weekly_budget)} budget",
                "forbidden",
            )
        if facts.controlled_products:
            add(
                "controlled_substance",
                f"contains controlled substances ({', '.join(facts.controlled_products)})",
                "needs_approval",
            )
        for label, pct in facts.price_rises:
            if pct > s.price_rise_approval_pct:
                add(
                    "price_rise",
                    f"{label} costs {pct:.1f}% more than the best recent price "
                    f"(limit {s.price_rise_approval_pct:g}%)",
                    "needs_approval",
                )
        for label, pct in facts.price_drops:
            if pct >= s.price_drop_approval_pct:
                add(
                    "price_drop",
                    f"{label} costs {pct:.1f}% less than the best recent price "
                    f"(limit {s.price_drop_approval_pct:g}%): check the unit (per tablet "
                    "or per box) before ordering",
                    "needs_approval",
                )
        if facts.below_supplier_minimum:
            add(
                "below_minimum",
                "below the supplier's minimum order value: the supplier may refuse it",
                "needs_approval",
            )
    if kind == "counter_offer":
        if facts.counter_round > s.counter_offer_max_rounds:
            add(
                "counter_rounds",
                f"round {facts.counter_round} exceeds the limit of "
                f"{s.counter_offer_max_rounds} counter-offers",
                "forbidden",
            )
        if facts.mentions_other_supplier:
            add(
                "names_competitor",
                "the counter-offer text names another supplier",
                "forbidden",
            )
    if kind in ("write_off", "return_to_supplier", "claim_email"):
        add(
            "money_or_dispute",
            "write-offs, returns and claims always need an owner's approval",
            "needs_approval",
        )
    if kind == "quarantine":
        add(
            "safety_first",
            "blocking a recalled lot runs at once at every autonomy level",
            "auto",
        )

    # ---- autonomy level ------------------------------------------------------------
    if kind != "quarantine" and kind not in ("write_off", "return_to_supplier", "claim_email"):
        _autonomy(facts, s, add)

    decision: Decision = "auto"
    for r in reasons:
        if _RANK[r.effect] > _RANK[decision]:
            decision = r.effect
    return PolicyResult(decision, tuple(reasons))


def _autonomy(
    facts: ActionFacts,
    s: PolicySettings,
    add: _Adder,
) -> None:
    level = s.autonomy_level
    kind = facts.kind
    if level <= 0:
        add("autonomy_0", "autonomy level 0: the agent only suggests", "needs_approval")
        return
    if kind == "send_po":
        if facts.value > s.auto_order_value_limit:
            add(
                "above_auto_limit",
                f"{_birr(facts.value)} is above the auto-order limit of "
                f"{_birr(s.auto_order_value_limit)}",
                "needs_approval",
            )
        elif facts.supplier_preferred:
            add("routine_reorder", "routine reorder from a preferred supplier", "auto")
        elif level >= 2 and facts.origin in ("award", "replan"):
            add(
                "sourced_order",
                f"supplier chosen by {facts.origin} on risk-adjusted cost (level 2)",
                "auto",
            )
        else:
            add(
                "not_routine",
                "not a preferred supplier at this autonomy level",
                "needs_approval",
            )
    elif kind in ("send_rfq", "counter_offer"):
        if level >= 2:
            add("sourcing_autonomy", "requests for quotes and counters run at level 2", "auto")
        else:
            add(
                "sourcing_needs_level_2",
                "requests for quotes and counter-offers run on their own only at level 2",
                "needs_approval",
            )
    elif kind in ("transfer", "follow_up"):
        add("routine", f"{kind.replace('_', ' ')} is routine at level {level}", "auto")
