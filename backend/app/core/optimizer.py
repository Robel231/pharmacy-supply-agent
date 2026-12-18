"""The buying plan: what to buy, from whom, for which branch, and what to transfer,
under a cash budget. Solved with OR-Tools CP-SAT.

Why CP-SAT rather than an LP-based MILP solver: every quantity is an integer (packs,
units, santim), so the budget, minimum-order-value and price-break constraints hold
exactly with no floating-point tolerance, and CP-SAT is strong on models with many
on/off decisions (MOQ, supplier-per-branch orders, price tiers). The objective's
non-linear part is concave and handled with ordered segment variables (below), so
it needs no extra binaries.

Formulation
-----------
Lines are (product p, branch b). Offers are (p, supplier s). Indices: tier t.

Variables
    q[p,s,b,t] ∈ ℤ≥0   packs bought at price tier t (all-units discounts)
    y[p,s,b,t] ∈ {0,1} tier t chosen;   use[p,s,b] = Σ_t y[p,s,b,t] ≤ 1
    o[s,b]     ∈ {0,1} an order from supplier s is placed for branch b
    x[c]       ∈ ℤ≥0   units moved by transfer candidate c (from rebalance.py)
    seg[p,b,k] ∈ ℤ≥0   fill of segment k of the line's value curve

Stock level after the plan (units)
    L[p,b] = position + Σ_{s,t} packsize_s · q[p,s,b,t] + Σ_{c→b} x[c] − Σ_{c from b, excess} x[c]

Constraints
    budget        Σ price[p,s,t] · q[p,s,b,t] ≤ budget                       (santim)
    MOQ / tiers   min_packs[t] · y ≤ q ≤ ub · y                              (tier 0 min = MOQ)
    one supplier  Σ_s use[p,s,b] ≤ 1 per line
    min order     Σ_{p,t} price · q[p,s,b,t] ≥ MOV_s · o[s,b];  use[p,s,b] ≤ o[s,b]
    shelf life    units from s + transfers in ≤ d̄·(shelf_s − margin) − position
                  (nothing beyond what is expected to sell before the supplier's
                  guaranteed expiry less the sell-by margin; offers whose cap is below
                  the MOQ are dropped)
    transfers     Σ x[c] ≤ what the source holds above its own target (or will
                  expire unsold there), and ≤ the destination's need

Objective (santim, maximised)
    Σ_lines f(L)                                       value of the stock level
  − Σ (price − c_ref) · units                          price premium over the line's cheapest price
  − Σ expiry_risk · units                              P(unit unsold at sell-by) · c_ref
  − Σ risk[p,s,b] · use[p,s,b]                         late-delivery and slower-lead-time risk
  − Σ (handling − value_per_unit) · x[c]               transfer cost minus rescued value

with the newsvendor-style value of ending at level L:

    f(L) = (w·m + h) · S(L) − h · L,   S(L) = E[min(D, L)] = μ − E[(D − L)+]

D is demand over the protection period (lead time + review period, from the forecast),
m = price − c_ref the unit margin, w the essential-medicine weight, h the holding cost
of a unit over the period. Leftover stock carries over at cost, which is why only h
(not the full cost) is charged for it. f is concave (E[(D − L)+] is convex), so its
piecewise-linear chord approximation at breakpoints placed on demand quantiles has
decreasing slopes: a maximising solver fills the segments in order with no binaries.

The supplier risk cost is
    P(late_s) · w·m · d̄ · E[delay | late] · P(stock runs out before the order arrives)
  + w·m · (E[lost during L_s] − E[lost during L_fastest])
i.e. the expected stockout cost of a late delivery, plus the lost sales a slower
supplier causes compared with the fastest one. Lead times are those measured from the
supplier's history.

Outputs: plan lines with a machine-readable "why" (binding constraints, rejected
alternatives), transfers, lines left unfunded and why, and `marginal_value_curve`,
which re-solves at several budgets (warm-started from the previous solution).
"""

from __future__ import annotations

import itertools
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
    value_per_unit: int = 0  # santim: holding/expiry cost avoided at the source


@dataclass(frozen=True)
class PlanConfig:
    budget: int  # santim
    holding_rate_annual: float = 0.25
    essential_weight: float = 1.5
    min_sell_margin_days: int = 30
    time_limit_s: float = 10.0
    num_workers: int = 8
    random_seed: int = 0
    tail_sigmas: float = 4.0
    # Stop once the solution is proven within this fraction of the optimum. Tight
    # budgets make the model a knapsack whose last 0.1% is slow to *prove*, not to find.
    relative_gap: float = 0.002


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
    stats: dict[str, int] = field(default_factory=dict)
    hint: dict[str, int] = field(default_factory=dict, repr=False)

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
    h: float  # holding cost per unit over the period
    offers: list[_Option] = field(default_factory=list)
    excluded: list[tuple[SupplierOffer, str]] = field(default_factory=list)

    def value(self, level: float) -> float:
        """f(L) = (w·m + h)·S(L) − h·L."""
        return (self.wm + self.h) * self.dist.expected_sales(level) - self.h * level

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
    q: list[cp_model.IntVar] = field(default_factory=list)
    y: list[cp_model.IntVar] = field(default_factory=list)


def _line_economics(d: LineDemand, offers: Sequence[SupplierOffer], cfg: PlanConfig) -> _Line:
    unit_prices = [t.price_per_pack / o.pack_size for o in offers for t in o.tiers]
    c_ref = min([float(d.unit_cost), *unit_prices]) if unit_prices else float(d.unit_cost)
    weight = cfg.essential_weight if d.is_essential else 1.0
    margin = max(0.0, d.unit_price - c_ref)
    h = c_ref * cfg.holding_rate_annual * max(d.cover_days, 1.0) / 365.0
    dist = DemandDistribution.of(d.cover_mean, d.cover_std)
    return _Line(d=d, dist=dist, c_ref=c_ref, wm=weight * margin, h=h)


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


def solve_plan(
    demands: Sequence[LineDemand],
    offers: Sequence[SupplierOffer],
    suppliers: Sequence[SupplierTerms],
    transfers: Sequence[TransferCandidate],
    config: PlanConfig,
    hint: dict[str, int] | None = None,
) -> Plan:
    """Build and solve the buying plan (see module docstring for the formulation)."""
    t0 = time.perf_counter()
    terms = {s.supplier_id: s for s in suppliers}
    offers_by_product: dict[int, list[SupplierOffer]] = defaultdict(list)
    for o in offers:
        if o.supplier_id in terms and o.tiers:
            offers_by_product[o.product_id].append(o)

    lines: dict[LineKey, _Line] = {}
    for d in demands:
        lines[(d.product_id, d.branch_id)] = _line_economics(
            d, offers_by_product.get(d.product_id, []), config
        )

    t_in: dict[LineKey, list[TransferCandidate]] = defaultdict(list)
    t_out: dict[LineKey, list[TransferCandidate]] = defaultdict(list)
    valid_transfers = [
        c
        for c in transfers
        if c.max_units > 0
        and c.source_available > 0
        and (c.product_id, c.to_branch) in lines
        and (c.product_id, c.from_branch) in lines
        and c.from_branch != c.to_branch
    ]
    for c in valid_transfers:
        t_in[(c.product_id, c.to_branch)].append(c)
        t_out[(c.product_id, c.from_branch)].append(c)

    m = cp_model.CpModel()
    objective: list[cp_model.LinearExprT] = []
    spend_terms: list[cp_model.LinearExprT] = []
    order_value: dict[tuple[int, int], list[cp_model.LinearExprT]] = defaultdict(list)
    order_uses: dict[tuple[int, int], list[cp_model.LinearExprT]] = defaultdict(list)
    all_options: list[_Option] = []
    n_bool = 0

    # Transfer variables.
    x_vars: dict[int, cp_model.IntVar] = {}
    by_source: dict[tuple[int, int, str], list[int]] = defaultdict(list)
    for i, c in enumerate(valid_transfers):
        v = m.new_int_var(0, c.max_units, f"x_{c.product_id}_{c.from_branch}_{c.to_branch}_{i}")
        x_vars[i] = v
        by_source[(c.product_id, c.from_branch, c.kind)].append(i)
        objective.append(-round(c.handling_cost_per_unit - c.value_per_unit) * v)
    for idxs in by_source.values():
        cap = max(valid_transfers[i].source_available for i in idxs)
        m.add(cp_model.LinearExpr.sum([x_vars[i] for i in idxs]) <= cap)

    transfer_index = {id(c): i for i, c in enumerate(valid_transfers)}

    for key, line in lines.items():
        d = line.d
        product_offers = offers_by_product.get(d.product_id, [])
        tin_max = sum(c.max_units for c in t_in.get(key, []))
        tout_excess_max = sum(c.max_units for c in t_out.get(key, []) if c.kind == "excess")
        useful_top = math.ceil(d.cover_mean + config.tail_sigmas * d.cover_std) + 1
        if line.wm > 0 and useful_top > d.position:
            fastest = min((o.lead_time_mean for o in product_offers), default=0.0)
            for o in product_offers:
                sellable = o.shelf_life_days - config.min_sell_margin_days
                cap_units = math.floor(d.daily_mean * max(0.0, sellable))
                headroom = cap_units - d.position
                max_packs_shelf = headroom // o.pack_size if headroom > 0 else 0
                if max_packs_shelf < o.moq_packs:
                    line.excluded.append((o, "shelf_life_cap"))
                    continue
                packs_needed = math.ceil((useful_top - d.position) / o.pack_size)
                top_tier_min = max(t.min_packs for t in o.tiers)
                ub = min(max_packs_shelf, max(o.moq_packs, packs_needed, top_tier_min))
                if packs_needed < o.moq_packs and o.moq_packs * o.pack_size > 3 * max(
                    useful_top - d.position, 1
                ):
                    # The minimum order is far beyond anything that could sell: skip it.
                    line.excluded.append((o, "moq_exceeds_need"))
                    continue
                opt = _Option(
                    offer=o,
                    line=line,
                    max_packs=ub,
                    headroom=headroom,
                    risk_cost=_risk_cost(line, o, fastest),
                    expiry_risk_unit=_expiry_risk_per_unit(line, o, sellable),
                )
                line.offers.append(opt)
        elif product_offers:
            for o in product_offers:
                line.excluded.append((o, "no_need" if line.wm > 0 else "no_margin"))

        # Purchase variables for each option.
        level_vars: list[cp_model.IntVar] = []
        level_coeffs: list[int] = []
        tin_vars = [x_vars[transfer_index[id(c)]] for c in t_in.get(key, [])]
        uses: list[cp_model.LinearExpr] = []
        for opt in line.offers:
            o = opt.offer
            s, b = o.supplier_id, d.branch_id
            tiers = sorted(o.tiers, key=lambda t: t.min_packs)
            tier_mins = [max(o.moq_packs, t.min_packs) for t in tiers]
            for ti, (t, tmin) in enumerate(zip(tiers, tier_mins, strict=True)):
                if tmin > opt.max_packs:
                    continue
                y = m.new_bool_var(f"y_{d.product_id}_{s}_{b}_{ti}")
                q = m.new_int_var(0, opt.max_packs, f"q_{d.product_id}_{s}_{b}_{ti}")
                n_bool += 1
                m.add(q >= tmin * y)
                m.add(q <= opt.max_packs * y)
                opt.q.append(q)
                opt.y.append(y)
                spend_terms.append(t.price_per_pack * q)
                order_value[(s, b)].append(t.price_per_pack * q)
                premium = t.price_per_pack - line.c_ref * o.pack_size
                per_pack_cost = premium + opt.expiry_risk_unit * o.pack_size
                objective.append(-round(per_pack_cost) * q)
            if not opt.q:
                continue
            use = cp_model.LinearExpr.sum(opt.y)
            m.add(use <= 1)
            uses.append(use)
            order_uses[(s, b)].append(use)
            objective.append(-round(opt.risk_cost) * use)
            for qv in opt.q:
                level_vars.append(qv)
                level_coeffs.append(o.pack_size)
            # Shelf-life cap, counting transfers in when this supplier is used.
            if tin_max > 0:
                units_and_tin = cp_model.LinearExpr.weighted_sum(
                    [*opt.q, *tin_vars], [o.pack_size] * len(opt.q) + [1] * len(tin_vars)
                )
                m.add(units_and_tin <= opt.headroom + tin_max * (1 - use))
            all_options.append(opt)
        if uses:
            m.add(cp_model.LinearExpr.sum(uses) <= 1)

        has_tin = bool(tin_vars)
        has_tout = bool(t_out.get(key))
        if not level_vars and not has_tin and not has_tout:
            continue

        # Value curve of the line's stock level.
        lo = max(0, d.position - tout_excess_max)
        max_buy = max((opt.max_packs * opt.offer.pack_size for opt in line.offers), default=0)
        hi = d.position + max_buy + tin_max
        for xv in tin_vars:
            level_vars.append(xv)
            level_coeffs.append(1)
        for c in t_out.get(key, []):
            if c.kind == "excess":
                level_vars.append(x_vars[transfer_index[id(c)]])
                level_coeffs.append(-1)
        level_expr = cp_model.LinearExpr.weighted_sum(level_vars, level_coeffs) + d.position
        breaks = _breakpoints(line, lo, hi)
        segs: list[cp_model.IntVar] = []
        slopes: list[int] = []
        prev_slope = math.inf
        for a, bnd in itertools.pairwise(breaks):
            width = bnd - a
            slope = (line.value(bnd) - line.value(a)) / width
            slope = min(slope, prev_slope)  # enforce concavity against rounding
            prev_slope = slope
            sv = m.new_int_var(0, width, f"seg_{d.product_id}_{d.branch_id}_{a}")
            segs.append(sv)
            slopes.append(round(slope))
        m.add(sum(segs) == level_expr - lo)
        objective.extend(sl * sv for sl, sv in zip(slopes, segs, strict=True))

    # Minimum order value per supplier per branch.
    o_vars: dict[tuple[int, int], cp_model.IntVar] = {}
    for (s, b), uses_sb in order_uses.items():
        ov = m.new_bool_var(f"o_{s}_{b}")
        n_bool += 1
        o_vars[(s, b)] = ov
        for u in uses_sb:
            m.add(u <= ov)
        mov = terms[s].min_order_value
        if mov > 0:
            m.add(sum(order_value[(s, b)]) >= mov * ov)

    if spend_terms:
        m.add(sum(spend_terms) <= config.budget)
    m.maximize(sum(objective) if objective else 0)

    if hint:
        for v in _all_vars(m):
            if v.name in hint:
                m.add_hint(v, hint[v.name])

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = config.time_limit_s
    solver.parameters.num_workers = config.num_workers
    solver.parameters.random_seed = config.random_seed
    solver.parameters.relative_gap_limit = config.relative_gap
    status_code = solver.solve(m)
    status = {
        cp_model.OPTIMAL: "optimal",
        cp_model.FEASIBLE: "feasible",
    }.get(status_code, "no_solution")
    stats = {
        "lines": len(lines),
        "options": len(all_options),
        "transfer_candidates": len(valid_transfers),
        "booleans": n_bool,
        "variables": len(m.proto.variables),
        "constraints": len(m.proto.constraints),
    }
    if status == "no_solution":
        return Plan(
            status=status, budget=config.budget, spend=0, objective=0, protected_sales=0,
            protected_margin=0, protected_units=0.0, budget_binding=False, lines=(),
            transfers=(), deferred=(), orders=(), solve_seconds=time.perf_counter() - t0,
            stats=stats,
        )  # fmt: skip

    return _extract(
        solver, m, lines, all_options, valid_transfers, x_vars, t_in, terms, config, status,
        stats, t0,
    )  # fmt: skip


def _all_vars(m: cp_model.CpModel) -> list[cp_model.IntVar]:
    return [m.get_int_var_from_proto_index(i) for i in range(len(m.proto.variables))]


def _breakpoints(line: _Line, lo: int, hi: int) -> list[int]:
    d = line.d
    pts = {lo, hi, d.position}
    mu, sd = d.cover_mean, max(d.cover_std, 1e-9)
    for z in (-2.0, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0):
        pts.add(round(mu + z * sd))
    if line.dist.is_discrete:
        for k in range(0, math.ceil(mu + 4 * sd) + 1, max(1, math.ceil(sd / 2))):
            pts.add(k)
    out = sorted(p for p in pts if lo <= p <= hi)
    if len(out) < 2:
        out = [lo, max(lo + 1, hi)]
    return out


def _extract(
    solver: cp_model.CpSolver,
    m: cp_model.CpModel,
    lines: dict[LineKey, _Line],
    options: list[_Option],
    transfers: list[TransferCandidate],
    x_vars: dict[int, cp_model.IntVar],
    t_in: dict[LineKey, list[TransferCandidate]],
    terms: dict[int, SupplierTerms],
    cfg: PlanConfig,
    status: str,
    stats: dict[str, int],
    t0: float,
) -> Plan:
    hint = {v.name: int(solver.value(v)) for v in _all_vars(m)}
    bought: dict[LineKey, list[tuple[_Option, int, PriceTier]]] = defaultdict(list)
    for opt in options:
        for q, tier in zip(opt.q, _active_tiers(opt), strict=True):
            packs = int(solver.value(q))
            if packs > 0:
                bought[(opt.offer.product_id, opt.line.d.branch_id)].append((opt, packs, tier))

    moved_in: dict[LineKey, int] = defaultdict(int)
    moved_out: dict[LineKey, int] = defaultdict(int)
    transfer_units: list[tuple[TransferCandidate, int]] = []
    for i, c in enumerate(transfers):
        units = int(solver.value(x_vars[i]))
        if units > 0:
            transfer_units.append((c, units))
            moved_in[(c.product_id, c.to_branch)] += units
            if c.kind == "excess":
                moved_out[(c.product_id, c.from_branch)] += units

    spend = sum(packs * tier.price_per_pack for v in bought.values() for _, packs, tier in v)
    remaining = cfg.budget - spend

    order_totals: dict[tuple[int, int], list[int]] = defaultdict(lambda: [0, 0])
    for (_, b), items in bought.items():
        for opt, packs, tier in items:
            tot = order_totals[(opt.offer.supplier_id, b)]
            tot[0] += packs * tier.price_per_pack
            tot[1] += 1

    plan_lines: list[PlanLine] = []
    transfer_lines: list[TransferLine] = []
    deferred: list[DeferredLine] = []
    total_sales = total_margin = 0.0
    total_units = 0.0
    budget_binding = False

    for key, line in lines.items():
        d = line.d
        units_bought = sum(opt.offer.pack_size * packs for opt, packs, _ in bought.get(key, []))
        level = d.position + units_bought + moved_in.get(key, 0) - moved_out.get(key, 0)
        gain_units = line.dist.expected_sales(level) - line.dist.expected_sales(d.position)
        added = units_bought + moved_in.get(key, 0)
        gain_sales = gain_units * d.unit_price
        gain_margin = gain_units * max(0.0, d.unit_price - line.c_ref)
        total_sales += gain_sales
        total_margin += gain_margin
        total_units += gain_units

        for opt, packs, tier in bought.get(key, []):
            o = opt.offer
            units = packs * o.pack_size
            share = units / added if added else 0.0
            binding = _binding(line, opt, packs, tier, level, order_totals, terms, remaining)
            plan_lines.append(
                PlanLine(
                    product_id=d.product_id,
                    branch_id=d.branch_id,
                    supplier_id=o.supplier_id,
                    packs=packs,
                    pack_size=o.pack_size,
                    units=units,
                    price_per_pack=tier.price_per_pack,
                    tier_min_packs=tier.min_packs,
                    cost=packs * tier.price_per_pack,
                    protected_units=gain_units * share,
                    protected_sales=round(gain_sales * share),
                    protected_margin=round(gain_margin * share),
                    why=LineWhy(
                        position=d.position,
                        target_stock=d.target_stock,
                        reorder_point=d.reorder_point,
                        need_units=line.need_units,
                        cover_days_after=(level / d.daily_mean) if d.daily_mean > 0 else None,
                        binding=binding,
                        alternatives=_alternatives(line, opt, packs),
                        risk_cost=round(opt.risk_cost),
                        expiry_risk_per_unit=opt.expiry_risk_unit,
                    ),
                )
            )
            if "budget" in binding:
                budget_binding = True

        for c, units in transfer_units:
            if (c.product_id, c.to_branch) != key:
                continue
            share = units / added if added else 0.0
            transfer_lines.append(
                TransferLine(
                    product_id=c.product_id,
                    from_branch=c.from_branch,
                    to_branch=c.to_branch,
                    units=units,
                    kind=c.kind,
                    handling_cost=units * c.handling_cost_per_unit,
                    protected_sales=round(gain_sales * share),
                )
            )

        if added == 0 and d.position < d.reorder_point and line.need_units > 0:
            item = _deferred(line, remaining, t_in.get(key, []))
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
        objective=round(solver.objective_value),
        protected_sales=round(total_sales),
        protected_margin=round(total_margin),
        protected_units=total_units,
        budget_binding=budget_binding,
        lines=tuple(plan_lines),
        transfers=tuple(sorted(transfer_lines, key=lambda t: -t.protected_sales)),
        deferred=tuple(deferred),
        orders=orders,
        solve_seconds=time.perf_counter() - t0,
        stats=stats,
        hint=hint,
    )


def _active_tiers(opt: _Option) -> list[PriceTier]:
    o = opt.offer
    tiers = sorted(o.tiers, key=lambda t: t.min_packs)
    return [t for t in tiers if max(o.moq_packs, t.min_packs) <= opt.max_packs]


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


def _deferred(line: _Line, remaining: int, t_in: list[TransferCandidate]) -> DeferredLine:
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
        )
        per_birr = gain / (cost / 100) if cost > 0 else 0.0
        if best is None or per_birr > best[0]:
            best = (per_birr, opt, cost)
    assert best is not None
    per_birr, opt, cost = best
    reason = "budget" if per_birr > 0 and cost > remaining else "not_worth_it"
    if t_in:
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
    """Re-solve at each budget (ascending). Each solve is warm-started with the
    previous solution, which stays feasible when the budget grows, so the objective is
    non-decreasing even when a solve stops at its time limit. Each point lists the
    products that gained the most protected sales compared with the previous budget."""
    points: list[CurvePoint] = []
    prev: Plan | None = None
    for budget in sorted(set(budgets)):
        cfg = replace(config, budget=budget, time_limit_s=time_limit_per_solve_s)
        plan = solve_plan(
            demands, offers, suppliers, transfers, cfg, hint=prev.hint if prev else None
        )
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
        prev = plan
    return points


def _by_product(plan: Plan) -> dict[int, int]:
    out: dict[int, int] = defaultdict(int)
    for (p, _), v in plan.protected_by_line().items():
        out[p] += v
    return dict(out)
