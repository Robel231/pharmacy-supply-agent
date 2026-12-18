"""The buying plan: what to buy, from whom, for which branch, and what to transfer,
under a cash budget. Solved with Google OR-Tools in two stages, transfers first (the
design's "transfers before purchases"), then buying.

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

Stage 1: transfers (MILP, OR-Tools' SCIP through pywraplp)
-----------------------------------------------------------
    x[c] ∈ ℤ≥0     units moved by transfer candidate c (from rebalance.py)
    t[c] ∈ {0,1}   c happens (when it has a fixed cost per transfer or a minimum size)
    max  Σ_lines f(L) − Σ_c (handling_c − rescued_c) · x[c] − Σ_c fixed_c · t[c]
    L = position + Σ_{c into b} x[c] − Σ_{c out of b, excess} x[c]
    Σ x over one source ≤ what it holds above its own target (or will expire unsold
    there), each x[c] ≤ the destination's need, min_c · t[c] ≤ x[c] ≤ max_c · t[c]
    (rebalance.py sets [min_c, max_c] to the sizes whose avoided lost margin at the
    destination pays for the move).
f enters through its chords at breakpoints on demand quantiles: since f is concave
the chord slopes decrease, so a maximising solver fills the segments in order and no
binaries are needed. A transfer out of an overstocked branch lowers that branch's H,
which is how relieving it is valued. Transfers are "a cheap supplier with a small
handling cost": they only use stock the source does not need, so they run first.

Stage 2: buying (CP-SAT, on the stock levels after the transfers)
------------------------------------------------------------------
Each line has a set of purchase candidates k = (supplier s, price tier, packs): the
pack counts run from the MOQ (and each tier's minimum, all-units discounts) up to the
shelf-life cap, enumerated in full when short and on a grid of demand quantiles when
long (see `_candidate_packs`). Every candidate's value is exact:

    g_k = f(L₀ + units_k) − f(L₀) − (price_k − c_ref·units_k) − e_s·units_k − risk_s

    z_k ∈ {0,1}    candidate k is bought;   o[s,b] ∈ {0,1}  an order goes to s for b
    max  Σ g_k z_k
    one per line   Σ_{k ∈ line} z_k ≤ 1
    budget         Σ cost_k z_k ≤ budget                              (santim, exact)
    min order      z_k ≤ o[s,b];  Σ_{k ∈ (s,b)} cost_k z_k ≥ MOV_s · o[s,b]
    shelf life     units_k ≤ d̄·(shelf_s − sell margin) − L₀ (built into the candidates;
                   offers whose cap is below the MOQ are dropped)

Minimum lots on slow lines. f charges a level L its holding until it sells out, but
credits only the sales inside the protection period. When an offer's minimum lot
q = MOQ·pack takes longer than that to sell (a pack of 100 on a line selling one a
day), the pharmacy holds that lot whenever it buys it: its sell-through holding is
the price of stocking the line at all, not of buying *this week*. What buying now
costs over waiting is holding the lot for longer, about
c_ref·r/365 · q · max(cover days, days until the stock on hand falls to the cover
need). So each option gets the credit

    λ_s = max(0, H(L₀ + q) − H(L₀) − c_ref·r/365 · q · shift days)

added to every one of its candidates (zero for any lot that sells within the period,
so fast lines are unchanged; units above the minimum lot still pay full holding). An
offer whose minimum lot cannot pay for its own holding over its life,
q·(w·m − premium − e_s) ≤ H(q), is excluded as `moq_exceeds_need`. Without the
credit, a lumpy line is not bought until its shelf is empty, and runs out during
the lead time (found by the backtest, see `core.backtest`).

e_s is the expiry risk per unit (c_ref · P(the marginal unit is unsold at the
supplier's guaranteed expiry less the sell margin)); risk_s the supplier risk cost

    P(late_s) · w·m · d̄ · E[delay | late] · P(stock runs out before the order arrives)
  + w·m · (E[lost during LT_s] − E[lost during LT_fastest])

the expected stockout cost of a late delivery plus the lost sales a slower supplier
causes compared with the fastest one, from lead times measured in its history.

Why this shape. Each line's candidates are the exact convex hull of its options, so
the relaxation is tight and the only hard coupling is the budget and the minimum
order values; a quantity-and-on/off formulation (packs q ≤ M·y) leaves the LP free
to pay a sliver of each fixed cost and was 10x slower to prove. Candidates that lose
more than `filler_loss_max` of their cost are dropped: a purchase never pays for
itself below that, and the few slightly-negative ones that remain are what lets an
order reach its supplier's minimum. CP-SAT with several workers solves the seed
scenario (≈900 lines, ≈1,000 candidates, 18 supplier-branch orders) to a 0.2% gap in
about a second; every cost is an integer in santim, so the budget and the minimum
order values hold exactly. Stage 1 has continuous chord segments, which suits an
LP-based MILP solver.

Outputs: plan lines with a machine-readable "why" (binding constraints, rejected
alternatives), transfers, lines left unfunded and why, and `marginal_value_curve`,
which re-solves stage 2 at several budgets (warm-started from the previous plan).
"""

from __future__ import annotations

import itertools
import math
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from ortools.linear_solver import pywraplp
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


@dataclass(frozen=True)
class PlanConfig:
    budget: int  # santim
    holding_rate_annual: float = 0.25
    essential_weight: float = 1.5
    min_sell_margin_days: int = 30
    time_limit_s: float = 10.0  # for both stages together
    tail_sigmas: float = 4.0
    # A purchase that loses more than this share of its cost is never considered, not
    # even as filler to reach a supplier's minimum order value.
    filler_loss_max: float = 0.05
    # Stop once the solution is proven within this fraction of the optimum. Tight
    # budgets make the model a knapsack whose last 0.1% is slow to *prove*, not to find.
    relative_gap: float = 0.002
    num_workers: int = 8  # CP-SAT search workers (stage 2)
    random_seed: int = 0
    transfer_solver: str = "SCIP"  # OR-Tools MILP backend for stage 1: SCIP, HIGHS, CBC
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
    candidates: list[_Candidate] = field(default_factory=list)


@dataclass(frozen=True)
class _Candidate:
    """One way to buy for a line: this many packs from this offer at this price tier."""

    var: cp_model.IntVar
    packs: int
    tier: PriceTier
    cost: int  # santim
    gain: float  # objective contribution when chosen (santim)
    option: _Option = field(repr=False)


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


def _risk_cost(line: _Line, o: SupplierOffer, fastest_lt: float) -> float:
    d = line.d
    if line.wm <= 0 or d.daily_mean <= 0:
        return 0.0
    lt = max(o.lead_time_mean, 0.0)
    lt_dist = DemandDistribution.of(
        d.daily_mean * lt,
        math.sqrt(lt * d.daily_std**2 + d.daily_mean**2 * o.lead_time_std**2),
    )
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


class _Model:
    """A thin builder over pywraplp. Rows and objective coefficients are set directly,
    which is much faster than building Python expression trees for ~10k variables."""

    def __init__(self, cfg: PlanConfig) -> None:
        solver = pywraplp.Solver.CreateSolver(cfg.transfer_solver)
        if solver is None:
            raise RuntimeError(f"OR-Tools solver {cfg.transfer_solver!r} is not available")
        self.s: pywraplp.Solver = solver
        self.inf: float = solver.infinity()
        self.obj: pywraplp.Objective = solver.Objective()
        self.obj.SetMaximization()
        self.n_bool = 0
        if cfg.log_search:
            self.s.EnableOutput()
        self.params = pywraplp.MPSolverParameters()
        self.params.SetDoubleParam(pywraplp.MPSolverParameters.RELATIVE_MIP_GAP, cfg.relative_gap)

    def int_var(self, ub: float, name: str) -> pywraplp.Variable:
        return self.s.IntVar(0, ub, name)

    def bool_var(self, name: str) -> pywraplp.Variable:
        self.n_bool += 1
        return self.s.BoolVar(name)

    def num_var(self, ub: float, name: str) -> pywraplp.Variable:
        return self.s.NumVar(0, ub, name)

    def row(
        self, lb: float, ub: float, terms: Sequence[tuple[pywraplp.Variable, float]]
    ) -> pywraplp.Constraint:
        ct = self.s.Constraint(lb, ub)
        for v, c in terms:
            ct.SetCoefficient(v, ct.GetCoefficient(v) + c)
        return ct

    def gain(self, v: pywraplp.Variable, coeff: float) -> None:
        if coeff:
            self.obj.SetCoefficient(v, self.obj.GetCoefficient(v) + coeff)

    def solve(self, deadline: float) -> str:
        left = max(0.2, deadline - time.perf_counter())
        self.s.SetTimeLimit(round(left * 1000))
        code = self.s.Solve(self.params)
        if code == pywraplp.Solver.OPTIMAL:
            return "optimal"
        if code == pywraplp.Solver.FEASIBLE:
            return "feasible"
        return "no_solution"


def solve_plan(
    demands: Sequence[LineDemand],
    offers: Sequence[SupplierOffer],
    suppliers: Sequence[SupplierTerms],
    transfers: Sequence[TransferCandidate],
    config: PlanConfig,
) -> Plan:
    """Build and solve the buying plan (see the module docstring for the formulation)."""
    t0 = time.perf_counter()
    prep = _prepare(demands, offers, suppliers, transfers, config, t0 + config.time_limit_s)
    plan, _ = _plan_for(prep, config, t0 + config.time_limit_s, None, t0)
    return plan


@dataclass
class _Prepared:
    """Everything that does not depend on the budget: stage 1 and the stage-2 model."""

    terms: dict[int, SupplierTerms]
    lines: dict[LineKey, _Line]  # stock levels after the transfers
    start_position: dict[LineKey, int]  # stock levels before them
    transfers: list[TransferCandidate]
    moved: list[int]
    transfer_value: float
    transfer_status: str
    transfer_ms: int
    buy: _BuyModel


def _prepare(
    demands: Sequence[LineDemand],
    offers: Sequence[SupplierOffer],
    suppliers: Sequence[SupplierTerms],
    transfers: Sequence[TransferCandidate],
    config: PlanConfig,
    deadline: float,
) -> _Prepared:
    t0 = time.perf_counter()
    terms = {s.supplier_id: s for s in suppliers}
    offers_by_product: dict[int, list[SupplierOffer]] = defaultdict(list)
    for o in offers:
        if o.supplier_id in terms and o.tiers:
            offers_by_product[o.product_id].append(o)
    before: dict[LineKey, _Line] = {
        (d.product_id, d.branch_id): _line_economics(
            d, offers_by_product.get(d.product_id, []), config
        )
        for d in demands
    }
    valid_transfers = [
        c
        for c in transfers
        if c.max_units > 0
        and c.source_available > 0
        and (c.product_id, c.to_branch) in before
        and (c.product_id, c.from_branch) in before
        and c.from_branch != c.to_branch
    ]

    # Stage 1: transfers, before buying.
    moved, transfer_value, transfer_status = _solve_transfers(
        before, valid_transfers, config, deadline
    )
    shift: dict[LineKey, int] = defaultdict(int)
    for c, units in zip(valid_transfers, moved, strict=True):
        shift[(c.product_id, c.to_branch)] += units
        if c.kind == "excess":
            shift[(c.product_id, c.from_branch)] -= units
    lines = {
        key: _line_economics(
            replace(line.d, position=line.d.position + shift[key]),
            offers_by_product.get(key[0], []),
            config,
        )
        if shift.get(key)
        else line
        for key, line in before.items()
    }
    transfer_ms = round((time.perf_counter() - t0) * 1000)

    # Stage 2's model, on the stock levels after the transfers.
    buy = _BuyModel(lines, offers_by_product, terms, config)
    return _Prepared(
        terms=terms,
        lines=lines,
        start_position={key: line.d.position for key, line in before.items()},
        transfers=valid_transfers,
        moved=moved,
        transfer_value=transfer_value,
        transfer_status=transfer_status,
        transfer_ms=transfer_ms,
        buy=buy,
    )


def _plan_for(
    prep: _Prepared,
    config: PlanConfig,
    deadline: float,
    hint: list[_Candidate] | None,
    t0: float,
) -> tuple[Plan, list[_Candidate]]:
    """Solve stage 2 at `config.budget` and turn the result into a plan."""
    buy = prep.buy.solve(config, deadline, hint)
    status = buy.status
    if prep.transfer_status == "feasible" and status == "optimal":
        status = "feasible"
    stats = {
        "lines": len(prep.lines),
        "transfer_candidates": len(prep.transfers),
        "transfer_ms": prep.transfer_ms,
        **prep.buy.stats,
        "solve_ms": buy.solve_ms,
    }
    plan = _extract(
        prep.lines,
        prep.start_position,
        buy.chosen,
        prep.transfers,
        prep.moved,
        {(c.product_id, c.to_branch) for c, u in zip(prep.transfers, prep.moved, strict=True) if u},
        prep.terms,
        config,
        status,
        prep.transfer_value + buy.objective,
        buy.gap,
        stats,
        t0,
    )
    return plan, buy.chosen


def _solve_transfers(
    lines: dict[LineKey, _Line],
    transfers: list[TransferCandidate],
    cfg: PlanConfig,
    deadline: float,
) -> tuple[list[int], float, str]:
    """Stage 1: units per transfer candidate, maximising Σ Δf over the lines involved
    minus handling (per unit and per transfer) plus rescued write-offs. f is concave, so
    each line's level enters through ordered chord segments (no binaries); only the
    per-transfer fixed cost needs one."""
    if not transfers:
        return [], 0.0, "optimal"
    m = _Model(cfg)
    t_in: dict[LineKey, list[int]] = defaultdict(list)
    t_out: dict[LineKey, list[int]] = defaultdict(list)
    by_source: dict[tuple[int, int, str], list[int]] = defaultdict(list)
    xs: list[pywraplp.Variable] = []
    for i, c in enumerate(transfers):
        x = m.int_var(c.max_units, f"x_{c.product_id}_{c.from_branch}_{c.to_branch}_{i}")
        xs.append(x)
        t_in[(c.product_id, c.to_branch)].append(i)
        if c.kind == "excess":
            t_out[(c.product_id, c.from_branch)].append(i)
        by_source[(c.product_id, c.from_branch, c.kind)].append(i)
        m.gain(x, c.value_per_unit - c.handling_cost_per_unit)
        if c.fixed_cost > 0 or c.min_units > 0:
            z = m.bool_var(f"zt_{i}")
            m.row(-m.inf, 0, [(x, 1), (z, -c.max_units)])
            if c.min_units > 0:
                m.row(0, m.inf, [(x, 1), (z, -min(c.min_units, c.max_units))])
            m.gain(z, -c.fixed_cost)
    for idxs in by_source.values():
        cap = max(transfers[i].source_available for i in idxs)
        m.row(-m.inf, cap, [(xs[i], 1) for i in idxs])

    for key in t_in.keys() | t_out.keys():
        line, pos = lines[key], lines[key].d.position
        lo = max(0, pos - sum(transfers[i].max_units for i in t_out.get(key, [])))
        hi = pos + sum(transfers[i].max_units for i in t_in.get(key, []))
        segs: list[tuple[pywraplp.Variable, float]] = []
        prev_slope = math.inf
        for a, bnd in itertools.pairwise(_breakpoints(line, lo, hi)):
            slope = min((line.value(bnd) - line.value(a)) / (bnd - a), prev_slope)
            prev_slope = slope  # min() keeps the chords concave against rounding
            sv = m.num_var(bnd - a, f"seg_{key[0]}_{key[1]}_{a}")
            m.gain(sv, slope)
            segs.append((sv, 1))
        level = [(xs[i], -1.0) for i in t_in.get(key, [])]
        level += [(xs[i], 1.0) for i in t_out.get(key, [])]
        m.row(pos - lo, pos - lo, segs + level)  # Σ seg = L − lo

    status = m.solve(deadline)
    if status == "no_solution":
        return [0] * len(transfers), 0.0, "optimal"
    units = [round(x.solution_value()) for x in xs]
    # The value actually added, measured on f itself rather than on its chords.
    shift: dict[LineKey, int] = defaultdict(int)
    value = 0.0
    for c, u in zip(transfers, units, strict=True):
        if u > 0:
            shift[(c.product_id, c.to_branch)] += u
            if c.kind == "excess":
                shift[(c.product_id, c.from_branch)] -= u
            value += (c.value_per_unit - c.handling_cost_per_unit) * u - c.fixed_cost
    for key, delta in shift.items():
        pos = lines[key].d.position
        value += lines[key].value(pos + delta) - lines[key].value(pos)
    return units, value, status


@dataclass
class _BuyResult:
    chosen: list[_Candidate]
    objective: float
    status: str
    gap: float | None
    solve_ms: int


class _BuyModel:
    """Stage 2: at most one purchase candidate per line, under the budget and the
    suppliers' minimum order values, as a CP-SAT model (see the module docstring).
    Built once; `solve` changes only the budget row, so the marginal value curve
    re-solves the same model at each budget."""

    def __init__(
        self,
        lines: dict[LineKey, _Line],
        offers_by_product: dict[int, list[SupplierOffer]],
        terms: dict[int, SupplierTerms],
        cfg: PlanConfig,
    ) -> None:
        t0 = time.perf_counter()
        m = cp_model.CpModel()
        candidates: list[_Candidate] = []
        by_order: dict[tuple[int, int], list[_Candidate]] = defaultdict(list)
        n_options = 0
        for line in lines.values():
            d = line.d
            product_offers = offers_by_product.get(d.product_id, [])
            useful_top = math.ceil(d.cover_mean + cfg.tail_sigmas * d.cover_std) + 1
            if not (line.wm > 0 and useful_top > d.position):
                for o in product_offers:
                    line.excluded.append((o, "no_need" if line.wm > 0 else "no_margin"))
                continue
            fastest = min((o.lead_time_mean for o in product_offers), default=0.0)
            base = line.value(d.position)
            line_zs: list[cp_model.IntVar] = []
            for o in product_offers:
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
                    if gain <= -cfg.filler_loss_max * cost:
                        continue  # not worth buying, not even to reach a minimum order
                    z = m.new_bool_var(f"z_{d.product_id}_{o.supplier_id}_{d.branch_id}_{packs}")
                    cand = _Candidate(z, packs, tier, cost, gain, opt)
                    opt.candidates.append(cand)
                    candidates.append(cand)
                    by_order[(o.supplier_id, d.branch_id)].append(cand)
                    line_zs.append(z)
                if opt.candidates:
                    n_options += 1
            if len(line_zs) > 1:
                m.add_at_most_one(line_zs)  # one supplier, one quantity

        # A placed order must reach the supplier's minimum order value.
        self.order_vars: dict[tuple[int, int], cp_model.IntVar] = {}
        for (s, b), cands in by_order.items():
            mov = terms[s].min_order_value
            if mov <= 0:
                continue
            placed = m.new_bool_var(f"o_{s}_{b}")
            self.order_vars[(s, b)] = placed
            for c in cands:
                m.add_implication(c.var, placed)
            m.add(
                cp_model.LinearExpr.weighted_sum([c.var for c in cands], [c.cost for c in cands])
                >= mov * placed
            )
        zs = [c.var for c in candidates]
        costs = [c.cost for c in candidates]
        self.budget_row = m.add(cp_model.LinearExpr.weighted_sum(zs, costs) <= cfg.budget)
        m.maximize(cp_model.LinearExpr.weighted_sum(zs, [round(c.gain) for c in candidates]))
        self.model = m
        self.candidates = candidates
        self.stats = {
            "options": n_options,
            "candidates": len(candidates),
            "booleans": len(m.proto.variables),
            "constraints": len(m.proto.constraints),
            "build_ms": round((time.perf_counter() - t0) * 1000),
        }

    def solve(self, cfg: PlanConfig, deadline: float, hint: list[_Candidate] | None) -> _BuyResult:
        domain = self.budget_row.proto.linear.domain
        domain[len(domain) - 1] = cfg.budget  # the row's domain is [-inf, budget]
        m = self.model
        m.clear_hints()  # type: ignore[no-untyped-call]  # missing from the stubs
        if hint is not None:
            # A plan that fits a smaller budget fits this one: start from it.
            chosen = {id(c) for c in hint}
            orders = {(c.option.offer.supplier_id, c.option.line.d.branch_id) for c in hint}
            for c in self.candidates:
                m.add_hint(c.var, id(c) in chosen)
            for sb, ov in self.order_vars.items():
                m.add_hint(ov, sb in orders)
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = max(0.5, deadline - time.perf_counter())
        solver.parameters.num_workers = cfg.num_workers
        solver.parameters.random_seed = cfg.random_seed
        solver.parameters.relative_gap_limit = cfg.relative_gap
        solver.parameters.log_search_progress = cfg.log_search
        code = solver.solve(m)
        status = {cp_model.OPTIMAL: "optimal", cp_model.FEASIBLE: "feasible"}.get(
            code, "no_solution"
        )
        chosen_list: list[_Candidate] = []
        gap: float | None = None
        if status != "no_solution":
            chosen_list = [c for c in self.candidates if solver.boolean_value(c.var)]
            value = solver.objective_value
            gap = max(0.0, (solver.best_objective_bound - value) / max(abs(value), 1.0))
        return _BuyResult(
            chosen=chosen_list,
            objective=sum(c.gain for c in chosen_list),
            status=status,
            gap=gap,
            solve_ms=round(solver.wall_time * 1000),
        )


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


def _breakpoints(line: _Line, lo: int, hi: int) -> list[int]:
    """Breakpoints for the chords of f: demand quantiles, every unit-ish step for
    small discrete demand, and a few points across the holding-only tail."""
    d = line.d
    pts = {lo, hi, d.position}
    mu, sd = d.cover_mean, max(d.cover_std, 1e-9)
    for z in (-2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
        pts.add(round(mu + z * sd))
    if line.dist.is_discrete:
        for k in range(0, math.ceil(mu + 4 * sd) + 1, max(1, math.ceil(sd / 2))):
            pts.add(k)
    tail_start = max(lo, round(mu + 4 * sd))
    if hi > tail_start:
        for frac in (0.25, 0.5, 0.75):
            pts.add(tail_start + round((hi - tail_start) * frac))
    out = sorted(p for p in pts if lo <= p <= hi)
    if len(out) < 2:
        out = [lo, max(lo + 1, hi)]
    return out


def _extract(
    lines: dict[LineKey, _Line],
    start_position: dict[LineKey, int],
    chosen: list[_Candidate],
    transfers: list[TransferCandidate],
    moved: list[int],
    receiving: set[LineKey],
    terms: dict[int, SupplierTerms],
    cfg: PlanConfig,
    status: str,
    objective: float,
    gap: float | None,
    stats: dict[str, int],
    t0: float,
) -> Plan:
    """Turn the solution into plan lines. `lines` hold the stock levels after the
    transfers; `start_position` the levels before them, which is what a line protects
    sales against."""
    bought: dict[LineKey, list[_Candidate]] = defaultdict(list)
    for c in chosen:
        bought[(c.option.offer.product_id, c.option.line.d.branch_id)].append(c)
    moved_in: dict[LineKey, int] = defaultdict(int)
    transfer_units: list[tuple[TransferCandidate, int]] = []
    for tc, units in zip(transfers, moved, strict=True):
        if units > 0:
            transfer_units.append((tc, units))
            moved_in[(tc.product_id, tc.to_branch)] += units

    spend = sum(c.cost for c in chosen)
    remaining = cfg.budget - spend
    order_totals: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for c in chosen:
        tot = order_totals[(c.option.offer.supplier_id, c.option.line.d.branch_id)]
        tot[0] += c.cost
        tot[1] += 1

    plan_lines: list[PlanLine] = []
    transfer_lines: list[TransferLine] = []
    deferred: list[DeferredLine] = []
    total_sales = total_margin = total_units = 0.0
    budget_binding = False

    for key, line in lines.items():
        d = line.d
        start = start_position[key]
        units_bought = sum(c.packs * c.option.offer.pack_size for c in bought.get(key, []))
        level = d.position + units_bought
        gain_units = line.dist.expected_sales(level) - line.dist.expected_sales(start)
        gain_units = max(0.0, gain_units)  # a source branch gives up only unneeded stock
        added = units_bought + moved_in.get(key, 0)
        gain_sales = gain_units * d.unit_price
        gain_margin = gain_units * max(0.0, d.unit_price - line.c_ref)
        total_sales += gain_sales
        total_margin += gain_margin
        total_units += gain_units

        for c in bought.get(key, []):
            opt, o = c.option, c.option.offer
            units = c.packs * o.pack_size
            share = units / added if added else 0.0
            binding = _binding(line, opt, c.packs, c.tier, level, order_totals, terms, remaining)
            plan_lines.append(
                PlanLine(
                    product_id=d.product_id,
                    branch_id=d.branch_id,
                    supplier_id=o.supplier_id,
                    packs=c.packs,
                    pack_size=o.pack_size,
                    units=units,
                    price_per_pack=c.tier.price_per_pack,
                    tier_min_packs=c.tier.min_packs,
                    cost=c.cost,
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
                        alternatives=_alternatives(line, opt, c.packs),
                        risk_cost=round(opt.risk_cost),
                        expiry_risk_per_unit=opt.expiry_risk_unit,
                    ),
                )
            )
            if "budget" in binding:
                budget_binding = True

        for tc, units in transfer_units:
            if (tc.product_id, tc.to_branch) != key:
                continue
            share = units / added if added else 0.0
            transfer_lines.append(
                TransferLine(
                    product_id=tc.product_id,
                    from_branch=tc.from_branch,
                    to_branch=tc.to_branch,
                    units=units,
                    kind=tc.kind,
                    handling_cost=units * tc.handling_cost_per_unit + tc.fixed_cost,
                    protected_sales=round(gain_sales * share),
                )
            )

        if units_bought == 0 and d.position < d.reorder_point and line.need_units > 0:
            item = _deferred(line, remaining, key in receiving)
            deferred.append(item)
            if item.reason == "budget":
                budget_binding = True

    orders = tuple(
        SupplierOrder(s, b, tot[0], terms[s].min_order_value, tot[1])
        for (s, b), tot in sorted(order_totals.items())
    )
    plan_lines.sort(key=lambda ln: -ln.protected_sales)
    deferred.sort(key=lambda dl: -dl.value_per_birr)
    return Plan(
        status=status,
        budget=cfg.budget,
        spend=spend,
        objective=round(objective),
        protected_sales=round(total_sales),
        protected_margin=round(total_margin),
        protected_units=total_units,
        budget_binding=budget_binding,
        lines=tuple(plan_lines),
        transfers=tuple(sorted(transfer_lines, key=lambda t: -t.protected_sales)),
        deferred=tuple(deferred),
        orders=orders,
        solve_seconds=time.perf_counter() - t0,
        gap=gap,
        stats=stats,
    )


def _binding(
    line: _Line,
    opt: _Option,
    packs: int,
    tier: PriceTier,
    level: int,
    order_totals: dict[tuple[int, int], list[int]],
    terms: dict[int, SupplierTerms],
    remaining: int,
) -> tuple[str, ...]:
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
    """Re-solve the buying stage at each budget (ascending). Transfers and the model
    are built once; each solve changes only the budget and starts from the previous
    plan, which still fits the larger budget. If a solve stops at its time limit with
    a worse plan than the previous point, the previous plan is kept, so the curve
    never goes down. Each point lists the products that gained the most protected
    sales compared with the previous budget."""
    t0 = time.perf_counter()
    prep = _prepare(demands, offers, suppliers, transfers, config, t0 + config.time_limit_s)
    points: list[CurvePoint] = []
    prev: Plan | None = None
    prev_chosen: list[_Candidate] | None = None
    for budget in sorted(set(budgets)):
        cfg = replace(config, budget=budget)
        start = time.perf_counter()
        plan, chosen = _plan_for(prep, cfg, start + time_limit_per_solve_s, prev_chosen, start)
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
