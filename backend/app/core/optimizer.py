"""The buying plan: what to buy, from whom, for which branch, and what to move between
branches instead, under a cash budget. One model, solved with Google OR-Tools' CP-SAT:
every line picks at most one way to fill its shelf, a purchase, a transfer or both.

The value of a stock level
--------------------------
A line is one product p at one branch b. Ending the plan at stock level L is worth

    f(L) = w·m · S(L) − H(L),   S(L) = E[min(D, L)] = μ − E[(D − L)+]
    H(L) = c_ref · r / 365 · L² / (2·d̄)

D is demand over the protection period (lead time + review period, from the
forecast's mean and standard deviation; negative binomial or Poisson for small means,
normal otherwise), m = price − c_ref the unit margin over the line's cheapest
obtainable unit cost c_ref (tiers whose minimum lot fits the shelf-life cap; a price
the line can never buy at must not make every usable offer look overpriced), w the
essential-medicine weight, so w·m·S(L) is the margin of the sales
the stock can serve. E[(D − L)+] is the loss function (the normal loss function for
large means). Stock left after the period is not lost: it carries over at cost and
sells later, so instead of a salvage loss it pays for the time it waits. Stock sells
at d̄ a day, the k-th unit on the shelf waits about k/d̄ days, and holding all L units
costs Σ_k c_ref·r·(k/d̄)/365 ≈ H(L) at annual holding rate r. This makes the marginal
unit expensive exactly when it would sit for months (a price break on a slow line)
and cheap for fast movers. f is concave: E[(D − L)+] and L² are convex.

What a purchase is worth
------------------------
A purchase k is a supplier s, a price tier and a number of packs: the pack counts run
from the MOQ (and each tier's minimum, all-units discounts) up to the shelf-life cap,
enumerated in full when short and on a grid of demand quantiles when long (see
`_candidate_packs`). Bought at stock level P its value is exact:

    g_k(P) = f(P + units_k) − f(P) − (price_k − c_ref·units_k) − e_s·units_k − risk_s + λ_s

e_s is the expiry risk per unit (c_ref · P(the marginal unit is unsold at the
supplier's guaranteed expiry less the sell margin)); risk_s the supplier risk cost

    P(late_s) · w·m · d̄ · E[delay | late] · P(stock runs out before the order arrives)
  + w·m · (E[lost during LT_s] − E[lost during LT_fastest])

the expected stockout cost of a late delivery plus the lost sales a slower supplier
causes compared with the fastest one, from lead times measured in its history. Sales
lost before even the fastest supplier can deliver are the same for every purchase, so
none of them is charged for them. A transfer can still save them (below).

λ_s is the credit for minimum lots on slow lines. f charges a level L its holding until
it sells out, but credits only the sales inside the protection period. When an offer's
minimum lot q = MOQ·pack takes longer than that to sell (a pack of 100 on a line selling
one a day), the pharmacy holds that lot whenever it buys it: its sell-through holding is
the price of stocking the line at all, not of buying *this week*. What buying now
costs over waiting is holding the lot for longer, about
c_ref·r/365 · q · max(cover days, days until the stock on hand falls to the cover
need). So

    λ_s = max(0, H(P + q) − H(P) − c_ref·r/365 · q · shift days)

(zero for any lot that sells within the period, so fast lines are unchanged; units above
the minimum lot still pay full holding). An offer whose minimum lot cannot pay for its
own holding over its life, q·(w·m − premium − e_s) ≤ H(q), is excluded as
`moq_exceeds_need`. Without the credit, a lumpy line is not bought until its shelf is
empty, and runs out during the lead time (found by the backtest, see `core.backtest`).

What a transfer is worth
------------------------
Moving u units to a line at level P is not worth f(P + u) − f(P): most of that is what
this week's purchase would have earned on the same shelf. Judged against doing nothing,
transfers win lines that a purchase fills just as well, and the backtest lost money on
them. What the units really change is

  1. the two branches' books, whatever else happens:
         U = (rescued − handling)·u − fixed − w·m · (S_src(P_src) − S_src(P_src − u))
     `rescued` is the write-off avoided per unit (expiry rescue only); the last term is
     the sales the source gives up (balancing only, and small: it gives only what is
     above its target). The source is *not* credited with the holding it saves: the same
     surplus puts off its next order and the risk of running out that comes with it, which
     f does not see because it ends with the cover period. Crediting the one without
     charging the other made branches give away slow, high-margin stock they missed a
     month later (found by the backtest);
  2. the days before the purchase arrives. With W the measured lead time of the line's
     best purchase, the units serve sales in the meantime that no purchase can:
         B = w·m · (E[(D_W − P)+] − E[(D_W − P − u)+]) − the same over the transit days;
  3. the cash the purchase would have cost, which other lines can use.

So, with V = max(0, max_k g_k(P)) the best purchase, a move is worth at most

    alone                         V + U        it does the purchase's work and no more: the
                                               purchase is put off a week, not avoided
    with a purchase beside it     V + U + B    the shelf is served sooner as well

and never more than if nothing else could fill the line, which must itself be positive
for the move to be considered at all:

    f(P + u) − f(P) + U − lost in transit      (+ g_k(P + u) for a purchase k beside it,
                                               + the sales saved before the fastest
                                                 supplier could deliver, which g forgives)

A line no supplier can fill has no V: only the second bound applies.

Point 3 needs no estimate of what cash is worth. A move alone costs 0 in the budget row
and a purchase costs its price, so when the budget binds the solver sees what the freed
cash earns on other lines; when it does not, a move alone beats the purchase only if
U > 0.

The model
---------
    z_k ∈ {0,1}    candidate k (purchase, transfer or both) is chosen, worth v_k
    o[s,b] ∈ {0,1} an order goes to supplier s for branch b
    y_l ∈ {0,1}    line l gives away excess stock
    max  Σ v_k z_k
    one per line   Σ_{k ∈ line l} z_k + y_l ≤ 1          (a giver is not refilled)
    budget         Σ cost_k z_k ≤ budget                              (santim, exact)
    min order      Σ_{k ∈ line, s} z_k ≤ o[s,b];  Σ_{k ∈ (s,b)} cost_k z_k ≥ MOV_s · o[s,b]
    source         Σ units_k z_k ≤ what the source can spare, for each kind of move;
                   z_k ≤ y_source for a move of excess
    shelf life     units_k ≤ d̄·(shelf_s − sell margin) − P (built into the candidates;
                   offers whose cap is below the MOQ are dropped)

A move and a purchase on one line are one candidate because their values do not add up:
the purchase is worth less on a shelf the move has already filled. That limits a line to
one source per plan. The sizes of a move are a short list (`_transfer_sizes`), and
candidates that move more units for no more value are left out.

Why this shape. Each line's candidates are the exact convex hull of its options, so
the relaxation is tight and the only hard coupling is the budget and the minimum
order values; a quantity-and-on/off formulation (packs q ≤ M·y) leaves the LP free
to pay a sliver of each fixed cost and was 10x slower to prove. Candidates that lose
more than `filler_loss_max` of their cost are dropped: a purchase never pays for
itself below that, and the few slightly-negative ones that remain are what lets an
order reach its supplier's minimum. Every cost is an integer in santim, so the budget and
the minimum order values hold exactly. The full catalogue (939 lines, about 2,400
candidates) is proven to a 0.2% gap in two to four seconds of search with 8 workers; SCIP
needed 4 to more than 15 on the same model.

What this leaves out. The plan sees one week. A source that gives stock away reorders
sooner, so under a cash shortage that never ends, part of the cash a move frees is owed
back later. That is the likely reason transfers still lose a little in the backtest at
half cash. And V is the line's best purchase as if cash allowed it: a move to a line the
budget would have skipped anyway is still capped at V + U, which is conservative about
sales it protects early.

Outputs: plan lines with a machine-readable "why" (binding constraints, rejected
alternatives), transfers, lines left unfunded and why, and `marginal_value_curve`,
which re-solves the model at several budgets (warm-started from the previous plan).
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from ortools.sat.python import cp_model

from app.core.demand_dist import DemandDistribution

TransferKind = Literal["excess", "expiry_rescue"]
LineKey = tuple[int, int]  # (product_id, branch_id)


# ------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class PriceTier:
    min_packs: int
    price_per_pack: int  # santim


@dataclass(frozen=True)
class SupplierOffer:
    """One supplier's offer for one product. `tiers[0]` is the list price; further
    tiers are all-units discounts at `min_packs` or more."""

    product_id: int
    supplier_id: int
    pack_size: int
    moq_packs: int
    tiers: tuple[PriceTier, ...]
    shelf_life_days: int
    lead_time_mean: float
    lead_time_std: float = 0.0
    p_late: float = 0.0
    mean_delay_when_late: float = 0.0


@dataclass(frozen=True)
class SupplierTerms:
    supplier_id: int
    name: str
    min_order_value: int  # santim, per order (per branch)


@dataclass(frozen=True)
class LineDemand:
    """One product at one branch, with its demand over the protection period."""

    product_id: int
    branch_id: int
    position: int  # usable stock + stock on order (units)
    cover_mean: float  # E[demand] over lead time + review period
    cover_std: float
    cover_days: float
    daily_mean: float
    daily_std: float
    unit_price: int  # santim per unit
    unit_cost: int  # catalogue cost per unit (santim), used if no offer is cheaper
    target_stock: float
    reorder_point: float
    is_essential: bool = False
    label: str = ""


@dataclass(frozen=True)
class TransferCandidate:
    product_id: int
    from_branch: int
    to_branch: int
    max_units: int  # pair cap (destination need)
    source_available: int  # source total for this kind (excess or at-risk units)
    handling_cost_per_unit: int  # santim
    kind: TransferKind = "excess"
    value_per_unit: int = 0  # santim: write-off avoided at the source (expiry rescue)
    fixed_cost: int = 0  # santim per transfer line: packing, paperwork, the trip
    # Move nothing or at least this many (below it the move does not pay for itself).
    min_units: int = 0
    transit_days: float = 1.0  # until the units are on the destination's shelf
    # Do not bother staff with a move that protects less than this (santim of sales).
    min_protected_sales: int = 0


@dataclass(frozen=True)
class PlanConfig:
    budget: int  # santim
    holding_rate_annual: float = 0.25
    essential_weight: float = 1.5
    min_sell_margin_days: int = 30
    # Share of today's sales already made when the plan runs: 0 for the morning plan, 1
    # for a plan made at closing time, which has one selling day less to wait for
    # anything it orders or moves.
    sold_today: float = 0.0
    time_limit_s: float = 10.0
    tail_sigmas: float = 4.0
    # A purchase that loses more than this share of its cost is never considered, not
    # even as filler to reach a supplier's minimum order value.
    filler_loss_max: float = 0.05
    # Stop once the solution is proven within this fraction of the optimum. Tight
    # budgets make the model a knapsack whose last 0.1% is slow to *prove*, not to find.
    relative_gap: float = 0.002
    num_workers: int = 8  # CP-SAT search workers
    # Stop on CP-SAT's deterministic clock (work done), not on the wall clock: with one
    # worker the same input then gives the same plan on any machine under any load. The
    # backtest needs that; the live plan needs an answer in time.
    reproducible: bool = False
    random_seed: int = 0
    log_search: bool = False


# ------------------------------------------------------------------------ outputs


@dataclass(frozen=True)
class Alternative:
    supplier_id: int
    unit_cost: float  # santim per unit, price plus risk and expiry costs per unit
    reason: str


@dataclass(frozen=True)
class LineWhy:
    position: int
    target_stock: float
    reorder_point: float
    need_units: int
    cover_days_after: float | None
    binding: tuple[str, ...]
    alternatives: tuple[Alternative, ...]
    risk_cost: int
    expiry_risk_per_unit: float


@dataclass(frozen=True)
class PlanLine:
    product_id: int
    branch_id: int
    supplier_id: int
    packs: int
    pack_size: int
    units: int
    price_per_pack: int
    tier_min_packs: int
    cost: int
    protected_units: float
    protected_sales: int
    protected_margin: int
    why: LineWhy


@dataclass(frozen=True)
class TransferLine:
    product_id: int
    from_branch: int
    to_branch: int
    units: int
    kind: TransferKind
    handling_cost: int
    protected_sales: int


@dataclass(frozen=True)
class DeferredLine:
    product_id: int
    branch_id: int
    need_units: int
    reason: str  # budget | not_worth_it | shelf_life_cap | no_offer
    best_supplier_id: int | None
    cost_of_first_order: int
    value_per_birr: float


@dataclass(frozen=True)
class SupplierOrder:
    supplier_id: int
    branch_id: int
    value: int
    min_order_value: int
    lines: int


@dataclass(frozen=True)
class Plan:
    status: str  # optimal | feasible | no_solution | empty
    budget: int
    spend: int
    objective: int
    protected_sales: int
    protected_margin: int
    protected_units: float
    budget_binding: bool
    lines: tuple[PlanLine, ...]
    transfers: tuple[TransferLine, ...]
    deferred: tuple[DeferredLine, ...]
    orders: tuple[SupplierOrder, ...]
    solve_seconds: float
    gap: float | None = None  # proven relative gap to the optimum, if known
    stats: dict[str, int] = field(default_factory=dict)

    def protected_by_line(self) -> dict[LineKey, int]:
        out: dict[LineKey, int] = defaultdict(int)
        for ln in self.lines:
            out[(ln.product_id, ln.branch_id)] += ln.protected_sales
        for tr in self.transfers:
            out[(tr.product_id, tr.to_branch)] += tr.protected_sales
        return dict(out)


@dataclass(frozen=True)
class CurvePoint:
    budget: int
    spend: int
    objective: int
    protected_sales: int
    protected_margin: int
    status: str
    top_products: tuple[tuple[int, int], ...]  # (product_id, extra protected sales) vs previous


# --------------------------------------------------------------- per-line economics


@dataclass
class _Line:
    d: LineDemand
    dist: DemandDistribution
    c_ref: float
    wm: float  # weighted unit margin
    hold_coef: float  # H(L) = hold_coef · L²
    offers: list[_Option] = field(default_factory=list)
    excluded: list[tuple[SupplierOffer, str]] = field(default_factory=list)

    def value(self, level: float) -> float:
        """f(L) = w·m·S(L) − H(L)."""
        return self.wm * self.dist.expected_sales(level) - self.hold_coef * level * level

    def lost(self, days: float, level: float) -> float:
        """w·m·E[(D over `days` − level)+]: weighted margin lost before `days` are over
        when nothing arrives in the meantime."""
        if days <= 0:
            return 0.0
        d = self.d
        dist = DemandDistribution.of(d.daily_mean * days, d.daily_std * math.sqrt(days))
        return self.wm * dist.expected_shortage(level)

    def at(self, position: int) -> _Line:
        """The same line (same reference cost and margin) at another stock level."""
        return replace(self, d=replace(self.d, position=position), offers=[], excluded=[])

    @property
    def need_units(self) -> int:
        return max(0, math.ceil(self.d.target_stock - self.d.position))


@dataclass
class _Option:
    offer: SupplierOffer
    line: _Line
    max_packs: int
    headroom: int  # units allowed by the shelf-life cap
    risk_cost: float
    expiry_risk_unit: float
    lot_credit: float = 0.0  # λ_s: see "Minimum lots on slow lines" in the module docstring


@dataclass(frozen=True)
class _Purchase:
    """This many packs from this offer at this price tier."""

    option: _Option = field(repr=False)
    tier: PriceTier
    packs: int
    cost: int  # santim
    gain: float  # santim, from the stock level it is bought at

    @property
    def units(self) -> int:
        return self.packs * self.option.offer.pack_size

    @property
    def choice(self) -> tuple[int, int, int]:
        return (self.option.offer.supplier_id, self.tier.min_packs, self.packs)


@dataclass(frozen=True)
class _Move:
    """This many units by one transfer candidate."""

    index: int  # into the list of transfer candidates
    transfer: TransferCandidate
    units: int
    gain: float  # santim


@dataclass(frozen=True)
class _Candidate:
    """One way to fill a line: a purchase, a transfer, or both."""

    var: cp_model.IntVar
    line: _Line = field(repr=False)  # at the stock level after the transfer
    purchase: _Purchase | None
    move: _Move | None

    @property
    def cost(self) -> int:
        return self.purchase.cost if self.purchase else 0

    @property
    def gain(self) -> float:
        return (self.purchase.gain if self.purchase else 0.0) + (
            self.move.gain if self.move else 0.0
        )

    @property
    def key(self) -> LineKey:
        return (self.line.d.product_id, self.line.d.branch_id)


def _obtainable_unit_prices(
    d: LineDemand, offers: Sequence[SupplierOffer], cfg: PlanConfig
) -> list[float]:
    """Unit prices of the tiers this line can actually buy: the tier's minimum lot fits
    under the offer's shelf-life cap. A deep tier or a large-MOQ offer the line can
    never use must not set its reference cost, or every usable offer would be charged
    a premium over a price that is out of reach. All tiers if none fits."""
    out: list[float] = []
    for o in offers:
        sellable = o.shelf_life_days - cfg.min_sell_margin_days
        cap = math.floor(d.daily_mean * max(0.0, sellable)) - d.position
        for t in o.tiers:
            if max(t.min_packs, o.moq_packs) * o.pack_size <= cap:
                out.append(t.price_per_pack / o.pack_size)
    return out or [t.price_per_pack / o.pack_size for o in offers for t in o.tiers]


def _line_economics(d: LineDemand, offers: Sequence[SupplierOffer], cfg: PlanConfig) -> _Line:
    unit_prices = _obtainable_unit_prices(d, offers, cfg)
    c_ref = min([float(d.unit_cost), *unit_prices]) if unit_prices else float(d.unit_cost)
    weight = cfg.essential_weight if d.is_essential else 1.0
    margin = max(0.0, d.unit_price - c_ref)
    hold_coef = c_ref * cfg.holding_rate_annual / 365.0 / (2.0 * max(d.daily_mean, 0.01))
    dist = DemandDistribution.of(d.cover_mean, d.cover_std)
    return _Line(d=d, dist=dist, c_ref=c_ref, wm=weight * margin, hold_coef=hold_coef)


def _lead_time_demand(d: LineDemand, o: SupplierOffer, sold_today: float) -> DemandDistribution:
    """Demand until an order placed now arrives, from the supplier's measured lead times."""
    days = max(o.lead_time_mean - sold_today, 0.0)
    return DemandDistribution.of(
        d.daily_mean * days,
        math.sqrt(days * d.daily_std**2 + d.daily_mean**2 * o.lead_time_std**2),
    )


def _risk_cost(line: _Line, o: SupplierOffer, fastest_lt: float) -> float:
    d = line.d
    if line.wm <= 0 or d.daily_mean <= 0:
        return 0.0
    lt_dist = _lead_time_demand(d, o, 0.0)
    p_out = lt_dist.prob_at_least(d.position + 1)
    late = o.p_late * line.wm * d.daily_mean * o.mean_delay_when_late * p_out
    fast_dist = DemandDistribution.of(
        d.daily_mean * fastest_lt, d.daily_std * math.sqrt(fastest_lt)
    )
    gap = max(0.0, lt_dist.expected_shortage(d.position) - fast_dist.expected_shortage(d.position))
    return late + line.wm * gap


def _expiry_risk_per_unit(line: _Line, o: SupplierOffer, sellable_days: float) -> float:
    """c_ref · P(the marginal unit at the target level is still unsold at sell-by)."""
    d = line.d
    if sellable_days <= 0:
        return line.c_ref
    if d.daily_mean <= 0:
        return line.c_ref
    dist = DemandDistribution.of(
        d.daily_mean * sellable_days, d.daily_std * math.sqrt(sellable_days)
    )
    level = max(d.target_stock, float(d.position + o.pack_size * o.moq_packs))
    return line.c_ref * (1.0 - dist.prob_at_least(level))


# --------------------------------------------------------------------------- solve


def solve_plan(
    demands: Sequence[LineDemand],
    offers: Sequence[SupplierOffer],
    suppliers: Sequence[SupplierTerms],
    transfers: Sequence[TransferCandidate],
    config: PlanConfig,
) -> Plan:
    """Build and solve the plan (see the module docstring for the formulation)."""
    t0 = time.perf_counter()
    model = _PlanModel(demands, offers, suppliers, transfers, config)
    plan, _ = model.plan(config, t0 + config.time_limit_s, None, t0)
    return plan


# CP-SAT's deterministic time units one worker gets through in a second on these models
# (measured, roughly): keeps a reproducible solve about as long as `time_limit_s` says.
_WORK_PER_SECOND = 0.4


@dataclass
class _Solution:
    chosen: list[_Candidate]
    status: str
    gap: float | None
    solve_ms: int


class _PlanModel:
    """At most one candidate per line (a purchase, a transfer or both), under the budget,
    the suppliers' minimum order values and what each source branch can give, as a CP-SAT
    model (see the module docstring). Built once; `solve` changes only the budget row, so
    the marginal value curve re-solves the same model at each budget."""

    def __init__(
        self,
        demands: Sequence[LineDemand],
        offers: Sequence[SupplierOffer],
        suppliers: Sequence[SupplierTerms],
        transfers: Sequence[TransferCandidate],
        cfg: PlanConfig,
    ) -> None:
        t0 = time.perf_counter()
        self.terms = {s.supplier_id: s for s in suppliers}
        offers_by_product: dict[int, list[SupplierOffer]] = defaultdict(list)
        for o in offers:
            if o.supplier_id in self.terms and o.tiers:
                offers_by_product[o.product_id].append(o)
        self.lines: dict[LineKey, _Line] = {
            (d.product_id, d.branch_id): _line_economics(
                d, offers_by_product.get(d.product_id, []), cfg
            )
            for d in demands
        }
        incoming: dict[LineKey, list[tuple[int, TransferCandidate]]] = defaultdict(list)
        for i, c in enumerate(transfers):
            src, dst = (c.product_id, c.from_branch), (c.product_id, c.to_branch)
            if src != dst and src in self.lines and dst in self.lines:
                incoming[dst].append((i, c))
        given_up = _source_loss(self.lines, transfers)

        self.model = m = cp_model.CpModel()
        self.candidates: list[_Candidate] = []
        choices: dict[LineKey, list[cp_model.IntVar]] = {}
        n_options = 0
        for key, line in self.lines.items():
            line_offers = offers_by_product.get(key[0], [])
            menu: list[tuple[_Line, _Purchase | None, _Move | None]] = [
                (line, buy, None) for buy in _purchases(line, line_offers, cfg)
            ]
            n_options += len({buy.option.offer.supplier_id for _, buy, _ in menu if buy})
            menu += _with_transfers(line, line_offers, menu, incoming.get(key, []), given_up, cfg)
            zs: list[cp_model.IntVar] = []
            for at, buy, move in menu:
                z = m.new_bool_var(f"z_{key[0]}_{key[1]}_{len(zs)}")
                self.candidates.append(_Candidate(z, at, buy, move))
                zs.append(z)
            choices[key] = zs

        self.order_vars = self._minimum_orders()
        self.giving = self._source_limits(choices)
        for key, zs in choices.items():
            # A line that gives away excess stock is not refilled by the same plan.
            gives = [self.giving[key]] if key in self.giving else []
            if len(zs) + len(gives) > 1:
                m.add_at_most_one(zs + gives)
        self.budget_row = m.add(
            _weighted([(c.var, c.cost) for c in self.candidates if c.purchase]) <= cfg.budget
        )
        m.maximize(_weighted([(c.var, round(c.gain)) for c in self.candidates]))
        self.stats = {
            "lines": len(self.lines),
            "transfer_candidates": len(transfers),
            "options": n_options,
            "candidates": len(self.candidates),
            "with_transfer": sum(1 for c in self.candidates if c.move),
            "booleans": len(m.proto.variables),
            "constraints": len(m.proto.constraints),
            "build_ms": round((time.perf_counter() - t0) * 1000),
        }

    def _minimum_orders(self) -> dict[tuple[int, int], cp_model.IntVar]:
        """A placed order must reach the supplier's minimum order value."""
        by_order: dict[tuple[int, int], list[_Candidate]] = defaultdict(list)
        for c in self.candidates:
            if c.purchase:
                by_order[(c.purchase.option.offer.supplier_id, c.key[1])].append(c)
        out: dict[tuple[int, int], cp_model.IntVar] = {}
        for (s, b), cands in by_order.items():
            minimum = self.terms[s].min_order_value
            if minimum <= 0:
                continue
            placed = out[(s, b)] = self.model.new_bool_var(f"o_{s}_{b}")
            by_line: dict[LineKey, list[cp_model.IntVar]] = defaultdict(list)
            for c in cands:
                by_line[c.key].append(c.var)
            for zs in by_line.values():  # Σ z ≤ o: one row a line, tighter than z ≤ o for each
                self.model.add_at_most_one([*zs, placed.negated()])
            self.model.add(_weighted([(c.var, c.cost) for c in cands]) >= minimum * placed)
        return out

    def _source_limits(
        self, choices: dict[LineKey, list[cp_model.IntVar]]
    ) -> dict[LineKey, cp_model.IntVar]:
        """A source gives at most what it has for each kind of transfer. Returns, for each
        line that could also be bought or moved for, whether it gives away excess stock."""
        by_source: dict[tuple[LineKey, TransferKind], list[_Candidate]] = defaultdict(list)
        for c in self.candidates:
            if c.move:
                t = c.move.transfer
                by_source[((t.product_id, t.from_branch), t.kind)].append(c)
        giving: dict[LineKey, cp_model.IntVar] = {}
        for (src, kind), cands in by_source.items():
            available = max(c.move.transfer.source_available for c in cands if c.move)
            self.model.add(_weighted([(c.var, c.move.units) for c in cands if c.move]) <= available)
            if kind == "excess" and choices.get(src):
                gives = giving[src] = self.model.new_bool_var(f"g_{src[0]}_{src[1]}")
                for c in cands:
                    self.model.add_implication(c.var, gives)
        return giving

    def _solve(
        self, cfg: PlanConfig, deadline: float, hint: Sequence[_Candidate] | None
    ) -> _Solution:
        domain = self.budget_row.proto.linear.domain
        domain[len(domain) - 1] = cfg.budget  # the row's domain is [-inf, budget]
        m = self.model
        m.clear_hints()  # type: ignore[no-untyped-call]  # missing from the stubs
        if hint is not None:
            # A plan that fits a smaller budget fits this one: start from it.
            chosen = {id(c) for c in hint}
            orders = {(c.purchase.option.offer.supplier_id, c.key[1]) for c in hint if c.purchase}
            givers = {(c.key[0], c.move.transfer.from_branch) for c in hint if c.move}
            for c in self.candidates:
                m.add_hint(c.var, id(c) in chosen)
            for sb, var in self.order_vars.items():
                m.add_hint(var, sb in orders)
            for src, var in self.giving.items():
                m.add_hint(var, src in givers)
        solver = cp_model.CpSolver()
        if cfg.reproducible:
            solver.parameters.max_deterministic_time = cfg.time_limit_s * _WORK_PER_SECOND
        else:
            solver.parameters.max_time_in_seconds = max(0.5, deadline - time.perf_counter())
        solver.parameters.num_workers = cfg.num_workers
        solver.parameters.random_seed = cfg.random_seed
        solver.parameters.relative_gap_limit = cfg.relative_gap
        # Every row in the LP, and no probing in presolve: the LP is nearly tight here and
        # probing removes next to nothing (a quarter faster over 13 paired full-size solves).
        solver.parameters.linearization_level = 2
        solver.parameters.cp_model_probing_level = 0
        solver.parameters.log_search_progress = cfg.log_search
        code = solver.solve(m)
        status = {cp_model.OPTIMAL: "optimal", cp_model.FEASIBLE: "feasible"}.get(
            code, "no_solution"
        )
        picked: list[_Candidate] = []
        gap: float | None = None
        if status != "no_solution":
            picked = [c for c in self.candidates if solver.boolean_value(c.var)]
            value = solver.objective_value
            gap = max(0.0, (solver.best_objective_bound - value) / max(abs(value), 1.0))
        return _Solution(picked, status, gap, round(solver.wall_time * 1000))

    def plan(
        self, cfg: PlanConfig, deadline: float, hint: Sequence[_Candidate] | None, t0: float
    ) -> tuple[Plan, list[_Candidate]]:
        """Solve at `cfg.budget`, starting from `hint`, and turn the result into a plan."""
        found = self._solve(cfg, deadline, hint)
        stats = {**self.stats, "solve_ms": found.solve_ms}
        return _extract(self.lines, found, self.terms, cfg, stats, t0), found.chosen


def _weighted(terms: Sequence[tuple[cp_model.IntVar, int]]) -> cp_model.LinearExprT:
    return cp_model.LinearExpr.weighted_sum([v for v, _ in terms], [w for _, w in terms])


def _purchases(line: _Line, offers: Sequence[SupplierOffer], cfg: PlanConfig) -> list[_Purchase]:
    """Every purchase worth considering for a line at its stock level, with its value.
    Records the usable offers and the excluded ones (with the reason) on the line."""
    d = line.d
    useful_top = math.ceil(d.cover_mean + cfg.tail_sigmas * d.cover_std) + 1
    if not (line.wm > 0 and useful_top > d.position):
        line.excluded.extend((o, "no_need" if line.wm > 0 else "no_margin") for o in offers)
        return []
    fastest = min((o.lead_time_mean for o in offers), default=0.0)
    base = line.value(d.position)
    out: list[_Purchase] = []
    for o in offers:
        opt = _make_option(line, o, useful_top, fastest, cfg)
        if isinstance(opt, str):
            line.excluded.append((o, opt))
            continue
        line.offers.append(opt)
        for tier, packs in _candidate_packs(line, opt):
            units = packs * o.pack_size
            cost = packs * tier.price_per_pack
            gain = (
                line.value(d.position + units)
                - base
                - (cost - line.c_ref * units)  # price premium over the cheapest
                - opt.expiry_risk_unit * units
                - opt.risk_cost
                + opt.lot_credit
            )
            if gain > -cfg.filler_loss_max * cost:  # else not even to reach a minimum order
                out.append(_Purchase(opt, tier, packs, cost, gain))
    return out


# ----------------------------------------------------------------------- transfers


def _source_loss(
    lines: dict[LineKey, _Line], transfers: Sequence[TransferCandidate]
) -> dict[LineKey, float]:
    """Santim of weighted margin per unit a source gives up: the slope of the chord of
    w·m·S from where it stands down to the most it could give. S is concave, so for any
    smaller amount this overstates the loss."""
    asked: dict[LineKey, int] = defaultdict(int)
    available: dict[LineKey, int] = {}
    for c in transfers:
        src = (c.product_id, c.from_branch)
        if c.kind == "excess" and src in lines:
            asked[src] += max(0, c.max_units)
            available[src] = max(available.get(src, 0), c.source_available)
    out: dict[LineKey, float] = {}
    for src, units in asked.items():
        line, position = lines[src], lines[src].d.position
        most = min(units, available[src], position)
        if most > 0:
            kept = line.dist.expected_sales(position - most)
            out[src] = line.wm * (line.dist.expected_sales(position) - kept) / most
    return out


def _with_transfers(
    line: _Line,
    offers: Sequence[SupplierOffer],
    purchases: Sequence[tuple[_Line, _Purchase | None, _Move | None]],
    incoming: Sequence[tuple[int, TransferCandidate]],
    given_up: dict[LineKey, float],
    cfg: PlanConfig,
) -> list[tuple[_Line, _Purchase | None, _Move | None]]:
    """The candidates that move stock into the line: each useful size of each transfer,
    alone and together with each purchase that still makes sense after it.

    A candidate that makes the same purchase as another, for the same cash, with fewer
    units moved from the same source and at least the same value is always the better
    one, so the dominated candidate is left out: the optimum does not change."""
    if not incoming:
        return []
    fastest = min((o.lead_time_mean for o in offers), default=0.0)
    rival = max((buy for _, buy, _ in purchases if buy), key=lambda b: b.gain, default=None)
    no_move: dict[tuple[int, int, int] | None, float] = {None: 0.0}
    no_move |= {buy.choice: buy.gain for _, buy, _ in purchases if buy}
    levels: dict[int, tuple[_Line, list[_Purchase]]] = {}
    out: list[tuple[_Line, _Purchase | None, _Move | None]] = []
    for index, c in incoming:
        best = dict(no_move)
        for units in _transfer_sizes(line, c, offers):
            if units not in levels:
                at = line.at(line.d.position + units)
                levels[units] = (at, _purchases(at, offers, cfg))
            at, buys = levels[units]
            if round(_protected_sales(line, at)) < c.min_protected_sales:
                continue
            upkeep = (c.value_per_unit - c.handling_cost_per_unit) * units - float(c.fixed_cost)
            if c.kind == "excess":
                upkeep -= given_up.get((c.product_id, c.from_branch), 0.0) * units
            in_transit = _saved(line, at, c.transit_days - cfg.sold_today)
            alone = at.value(at.d.position) - line.value(line.d.position) - in_transit + upkeep
            if alone <= 0:
                continue  # not worth its cost even if nothing else could fill the line
            alone += _saved(line, at, fastest - cfg.sold_today)  # what purchases are forgiven
            postponed, bridged = math.inf, 0.0
            if line.offers:
                postponed = max(rival.gain if rival else 0.0, 0.0) + upkeep
            if rival:
                wait = _lead_time_demand(line.d, rival.option.offer, cfg.sold_today)
                short = wait.expected_shortage(line.d.position)
                bridged = line.wm * (short - wait.expected_shortage(at.d.position)) - in_transit
            for buy in (None, *buys):
                choice = buy.choice if buy else None
                bought = buy.gain if buy else 0.0
                total = min(alone + bought, postponed + (bridged if buy else 0.0))
                if total > best.get(choice, -math.inf):
                    best[choice] = total
                    out.append((at, buy, _Move(index, c, units, total - bought)))
    return out


def _protected_sales(before: _Line, after: _Line) -> float:
    """Santim of sales the extra stock of `after` serves over the cover period."""
    units = before.dist.expected_sales(after.d.position)
    return (units - before.dist.expected_sales(before.d.position)) * before.d.unit_price


def _saved(before: _Line, after: _Line, days: float) -> float:
    """Weighted margin the extra stock of `after` saves within `days`."""
    return before.lost(days, before.d.position) - before.lost(days, after.d.position)


def _transfer_sizes(
    line: _Line, c: TransferCandidate, offers: Sequence[SupplierOffer]
) -> list[int]:
    """Sizes considered for one transfer, ascending: all of a short range; for a longer
    one its ends and the sizes that reach the target, the cover period's demand and the
    demand of the fastest and slowest suppliers' lead times at μ + zσ (z = 0, 1, 2)."""
    hi = min(c.max_units, c.source_available)
    lo = max(1, min(c.min_units, c.max_units))
    if hi < lo:
        return []
    if hi - lo <= _TRANSFER_SIZES_ALL_UP_TO:
        return list(range(lo, hi + 1))
    d = line.d
    levels = [d.target_stock, d.cover_mean]
    lead_times = [o.lead_time_mean for o in offers]
    for days in {min(lead_times), max(lead_times)} if lead_times else ():
        levels += [d.daily_mean * days + z * d.daily_std * math.sqrt(days) for z in (0, 1, 2)]
    sizes = {math.ceil(level - d.position) for level in levels}
    return sorted({lo, hi} | {u for u in sizes if lo < u < hi})


_TRANSFER_SIZES_ALL_UP_TO = 6


def _make_option(
    line: _Line, o: SupplierOffer, useful_top: int, fastest_lt: float, cfg: PlanConfig
) -> _Option | str:
    """The buyable range of one offer on one line, or the reason the offer is excluded."""
    d = line.d
    sellable = o.shelf_life_days - cfg.min_sell_margin_days
    cap_units = math.floor(d.daily_mean * max(0.0, sellable))
    headroom = cap_units - d.position
    max_packs_shelf = headroom // o.pack_size if headroom > 0 else 0
    if max_packs_shelf < o.moq_packs:
        return "shelf_life_cap"
    need = max(useful_top - d.position, 1)
    packs_needed = math.ceil(need / o.pack_size)
    expiry_unit = _expiry_risk_per_unit(line, o, sellable)
    lot = o.moq_packs * o.pack_size
    premium = max(0.0, o.tiers[0].price_per_pack / o.pack_size - line.c_ref)
    if lot * (line.wm - premium - expiry_unit) <= line.hold_coef * lot * lot:
        return "moq_exceeds_need"  # the minimum lot never earns back its own holding
    top_tier_min = max(t.min_packs for t in o.tiers)
    ub = min(max_packs_shelf, max(o.moq_packs, packs_needed, top_tier_min))
    return _Option(
        offer=o,
        line=line,
        max_packs=ub,
        headroom=headroom,
        risk_cost=_risk_cost(line, o, fastest_lt),
        expiry_risk_unit=expiry_unit,
        lot_credit=_lot_credit(line, lot),
    )


def _lot_credit(line: _Line, lot: int) -> float:
    """λ for a minimum lot (module docstring): the lot's holding until it sells out,
    less the cost of holding it longer for buying now rather than when it is needed."""
    d = line.d
    rate = max(d.daily_mean, 0.01)
    unit_day = line.hold_coef * 2.0 * rate  # c_ref·r/365
    shift_days = max(d.cover_days, (d.position - d.cover_mean) / rate)
    l0 = d.position
    lot_hold = line.hold_coef * ((l0 + lot) ** 2 - l0**2)
    return max(0.0, lot_hold - unit_day * lot * shift_days)


_GRID_Z = (-1.0, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0)
_ENUMERATE_ALL_UP_TO = 12  # pack counts per tier enumerated one by one


def _candidate_packs(line: _Line, opt: _Option) -> list[tuple[PriceTier, int]]:
    """The pack counts considered for one offer, per price tier.

    Each tier's range runs from its minimum (and the MOQ) to one pack below the next,
    cheaper tier (buying that much at the dearer price is never better), the top tier
    to the option's cap. Short ranges are enumerated in full; longer ones on a grid of
    stock levels at demand quantiles μ + zσ (z from −1 to 4), the target stock and the
    range ends, rounded to whole packs both ways. The grid is what keeps the model
    small; between grid points the value curve is nearly linear, so little is lost."""
    o, d = opt.offer, line.d
    tiers = sorted(o.tiers, key=lambda t: t.min_packs)
    out: list[tuple[PriceTier, int]] = []
    levels = [d.cover_mean + z * d.cover_std for z in _GRID_Z] + [d.target_stock]
    for i, t in enumerate(tiers):
        tmin = max(o.moq_packs, t.min_packs, 1)
        tmax = opt.max_packs
        if i + 1 < len(tiers) and tiers[i + 1].price_per_pack < t.price_per_pack:
            tmax = min(tmax, max(o.moq_packs, tiers[i + 1].min_packs) - 1)
        if tmin > tmax:
            continue
        if tmax - tmin <= _ENUMERATE_ALL_UP_TO:
            packs = set(range(tmin, tmax + 1))
        else:
            packs = {tmin, tmax}
            for level in levels:
                exact = (level - d.position) / o.pack_size
                for p in (math.floor(exact), math.ceil(exact)):
                    if tmin <= p <= tmax:
                        packs.add(p)
        out.extend((t, p) for p in sorted(packs))
    return out


def _extract(
    lines: dict[LineKey, _Line],
    found: _Solution,
    terms: dict[int, SupplierTerms],
    cfg: PlanConfig,
    stats: dict[str, int],
    t0: float,
) -> Plan:
    """Turn the chosen candidates into plan lines. What a line protects is measured
    against its stock before the plan. A transfer arrives first, so it is credited first
    and a purchase on the same line with what it adds."""
    by_line = {c.key: c for c in found.chosen}
    given: dict[LineKey, int] = defaultdict(int)
    order_totals: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for c in found.chosen:
        if c.move and c.move.transfer.kind == "excess":
            given[(c.key[0], c.move.transfer.from_branch)] += c.move.units
        if c.purchase:
            tot = order_totals[(c.purchase.option.offer.supplier_id, c.key[1])]
            tot[0] += c.cost
            tot[1] += 1
    spend = sum(c.cost for c in found.chosen)
    remaining = cfg.budget - spend

    plan_lines: list[PlanLine] = []
    transfer_lines: list[TransferLine] = []
    deferred: list[DeferredLine] = []
    total_sales = total_margin = total_units = 0.0
    budget_binding = False

    for key, base in lines.items():
        chosen = by_line.get(key)
        buy = chosen.purchase if chosen else None
        move = chosen.move if chosen else None
        line = chosen.line if chosen else base  # at the level after a transfer in
        d, start = line.d, base.d.position
        units_bought = buy.units if buy else 0
        level = d.position + units_bought - given.get(key, 0)
        gain_units = line.dist.expected_sales(level) - line.dist.expected_sales(start)
        gain_units = max(0.0, gain_units)  # a source branch gives up only unneeded stock
        gain_sales = gain_units * d.unit_price
        moved_sales = _protected_sales(base, line) if move else 0.0
        gain_margin = gain_units * max(0.0, d.unit_price - line.c_ref)
        total_sales += gain_sales
        total_margin += gain_margin
        total_units += gain_units

        if buy:
            opt, o = buy.option, buy.option.offer
            share = 1.0 - (moved_sales / gain_sales if gain_sales > 0 else 0.0)
            binding = _binding(line, buy, level, order_totals, terms, remaining)
            plan_lines.append(
                PlanLine(
                    product_id=d.product_id,
                    branch_id=d.branch_id,
                    supplier_id=o.supplier_id,
                    packs=buy.packs,
                    pack_size=o.pack_size,
                    units=buy.units,
                    price_per_pack=buy.tier.price_per_pack,
                    tier_min_packs=buy.tier.min_packs,
                    cost=buy.cost,
                    protected_units=gain_units * share,
                    protected_sales=round(gain_sales * share),
                    protected_margin=round(gain_margin * share),
                    why=LineWhy(
                        position=start,
                        target_stock=d.target_stock,
                        reorder_point=d.reorder_point,
                        need_units=max(0, math.ceil(d.target_stock - start)),
                        cover_days_after=(level / d.daily_mean) if d.daily_mean > 0 else None,
                        binding=binding,
                        alternatives=_alternatives(line, opt, buy.packs),
                        risk_cost=round(opt.risk_cost),
                        expiry_risk_per_unit=opt.expiry_risk_unit,
                    ),
                )
            )
            budget_binding = budget_binding or "budget" in binding
        if move:
            t = move.transfer
            transfer_lines.append(
                TransferLine(
                    product_id=t.product_id,
                    from_branch=t.from_branch,
                    to_branch=t.to_branch,
                    units=move.units,
                    kind=t.kind,
                    handling_cost=move.units * t.handling_cost_per_unit + t.fixed_cost,
                    protected_sales=round(moved_sales),
                )
            )
        if buy is None and d.position < d.reorder_point and line.need_units > 0:
            item = _deferred(line, remaining, move is not None)
            deferred.append(item)
            budget_binding = budget_binding or item.reason == "budget"

    orders = tuple(
        SupplierOrder(s, b, tot[0], terms[s].min_order_value, tot[1])
        for (s, b), tot in sorted(order_totals.items())
    )
    plan_lines.sort(key=lambda ln: -ln.protected_sales)
    deferred.sort(key=lambda dl: -dl.value_per_birr)
    return Plan(
        status=found.status,
        budget=cfg.budget,
        spend=spend,
        objective=round(sum(c.gain for c in found.chosen)),
        protected_sales=round(total_sales),
        protected_margin=round(total_margin),
        protected_units=total_units,
        budget_binding=budget_binding,
        lines=tuple(plan_lines),
        transfers=tuple(sorted(transfer_lines, key=lambda t: -t.protected_sales)),
        deferred=tuple(deferred),
        orders=orders,
        solve_seconds=time.perf_counter() - t0,
        gap=found.gap,
        stats=stats,
    )


def _binding(
    line: _Line,
    buy: _Purchase,
    level: int,
    order_totals: dict[tuple[int, int], list[int]],
    terms: dict[int, SupplierTerms],
    remaining: int,
) -> tuple[str, ...]:
    opt, packs, tier = buy.option, buy.packs, buy.tier
    o = opt.offer
    out: list[str] = []
    need = line.need_units
    if packs == o.moq_packs and packs * o.pack_size > need:
        out.append("moq")
    tiers = sorted(o.tiers, key=lambda t: t.min_packs)
    if tier.min_packs > tiers[0].min_packs:
        out.append("price_break")
    if packs == opt.max_packs and packs * o.pack_size <= opt.headroom < (packs + 1) * o.pack_size:
        out.append("shelf_life_cap")
    mov = terms[o.supplier_id].min_order_value
    total = order_totals[(o.supplier_id, line.d.branch_id)][0]
    if mov > 0 and total < mov * 1.1:
        out.append("min_order_value")
    cheapest_pack = min(t.price_per_pack for t in o.tiers)
    if level < line.d.target_stock and remaining < cheapest_pack:
        out.append("budget")
    return tuple(out)


def _alternatives(line: _Line, chosen: _Option, packs: int) -> tuple[Alternative, ...]:
    """Every other supplier for the line, with its landed unit cost and why it lost."""
    units = packs * chosen.offer.pack_size
    chosen_cost = _landed_unit_cost(chosen, units)
    out: list[Alternative] = []
    for opt in line.offers:
        if opt is chosen:
            continue
        alt_units = max(units, opt.offer.moq_packs * opt.offer.pack_size)
        cost = _landed_unit_cost(opt, alt_units)
        if opt.offer.moq_packs * opt.offer.pack_size > max(units, line.need_units) * 1.5:
            reason = "moq_exceeds_need"
        elif cost > chosen_cost:
            reason = f"higher_landed_cost:+{(cost / chosen_cost - 1) * 100:.0f}%"
        else:
            reason = "min_order_value_or_budget"
        out.append(Alternative(opt.offer.supplier_id, round(cost, 2), reason))
    for o, why in line.excluded:
        out.append(
            Alternative(o.supplier_id, min(t.price_per_pack for t in o.tiers) / o.pack_size, why)
        )
    return tuple(out)


def _landed_unit_cost(opt: _Option, units: int) -> float:
    o = opt.offer
    packs = max(1, math.ceil(units / o.pack_size))
    eligible = [t for t in o.tiers if packs >= max(t.min_packs, o.moq_packs)] or list(o.tiers)
    price = min(t.price_per_pack for t in eligible) / o.pack_size
    return price + opt.expiry_risk_unit + opt.risk_cost / max(units, 1)


def _deferred(line: _Line, remaining: int, has_transfer_in: bool) -> DeferredLine:
    d = line.d
    if not line.offers:
        reason = (
            "shelf_life_cap"
            if any(r == "shelf_life_cap" for _, r in line.excluded)
            else ("no_offer")
        )
        return DeferredLine(d.product_id, d.branch_id, line.need_units, reason, None, 0, 0.0)
    best: tuple[float, _Option, int] | None = None
    for opt in line.offers:
        o = opt.offer
        packs = max(o.moq_packs, math.ceil(line.need_units / o.pack_size))
        packs = min(packs, opt.max_packs)
        tiers = [t for t in o.tiers if packs >= max(t.min_packs, o.moq_packs)] or list(o.tiers)
        price = min(t.price_per_pack for t in tiers)
        cost = packs * price
        level = d.position + packs * o.pack_size
        gain = (
            line.value(level)
            - line.value(d.position)
            - (price - line.c_ref * o.pack_size) * packs
            - opt.expiry_risk_unit * packs * o.pack_size
            - opt.risk_cost
            + opt.lot_credit
        )
        per_birr = gain / (cost / 100) if cost > 0 else 0.0
        if best is None or per_birr > best[0]:
            best = (per_birr, opt, cost)
    assert best is not None
    per_birr, opt, cost = best
    reason = "budget" if per_birr > 0 and cost > remaining else "not_worth_it"
    if has_transfer_in:
        reason = "covered_elsewhere" if reason == "not_worth_it" else reason
    return DeferredLine(
        d.product_id, d.branch_id, line.need_units, reason, opt.offer.supplier_id, cost, per_birr
    )


# --------------------------------------------------------------------------- curve


def marginal_value_curve(
    demands: Sequence[LineDemand],
    offers: Sequence[SupplierOffer],
    suppliers: Sequence[SupplierTerms],
    transfers: Sequence[TransferCandidate],
    config: PlanConfig,
    budgets: Sequence[int],
    time_limit_per_solve_s: float = 3.0,
) -> list[CurvePoint]:
    """Re-solve the plan at each budget (ascending). The model is built once; each solve
    changes only the budget and starts from the previous plan, which still fits the
    larger budget. If a solve stops at its time limit with a worse plan than the previous
    point, the previous plan is kept, so the curve never goes down.
    Each point lists the products that gained the most protected sales since the last one."""
    if not budgets:
        return []
    model = _PlanModel(demands, offers, suppliers, transfers, config)
    points: list[CurvePoint] = []
    prev: Plan | None = None
    prev_chosen: list[_Candidate] | None = None
    for budget in sorted(set(budgets)):
        cfg = replace(config, budget=budget)
        start = time.perf_counter()
        plan, chosen = model.plan(cfg, start + time_limit_per_solve_s, prev_chosen, start)
        if prev is not None and (plan.status == "no_solution" or plan.objective < prev.objective):
            plan, chosen = replace(prev, budget=budget), prev_chosen or []
        top: tuple[tuple[int, int], ...] = ()
        if prev is not None:
            now_by = _by_product(plan)
            before = _by_product(prev)
            deltas = sorted(
                ((p, v - before.get(p, 0)) for p, v in now_by.items()),
                key=lambda kv: -kv[1],
            )
            top = tuple((p, dv) for p, dv in deltas[:5] if dv > 0)
        points.append(
            CurvePoint(
                budget=budget,
                spend=plan.spend,
                objective=plan.objective,
                protected_sales=plan.protected_sales,
                protected_margin=plan.protected_margin,
                status=plan.status,
                top_products=top,
            )
        )
        prev, prev_chosen = plan, chosen
    return points


def _by_product(plan: Plan) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for (p, _), v in plan.protected_by_line().items():
        out[p] += v
    return dict(out)
