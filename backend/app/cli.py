"""Command line entry points.

    python -m app.cli plan --date 2026-12-18 --budget 150000

prints the buying plan for one day (budget in birr): forecast quality, the plan's top
lines with the reasons behind them, transfers, orders per supplier and branch, lines
left unfunded, expiry risk, and the marginal value curve.
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from datetime import date

from app.core.optimizer import PlanLine
from app.db import tenant_session
from app.services.planning import PlanReport, forecast_summary, run_plan
from app.tenancy import tenant_id_for
from app.timeutil import today_eat


def birr(santim: float) -> str:
    return f"{santim / 100:,.0f}"


def _why(line: PlanLine, supplier_names: dict[int, str]) -> str:
    w = line.why
    parts = [f"stock {w.position} vs target {w.target_stock:.0f}"]
    if w.cover_days_after is not None:
        parts.append(f"covers {w.cover_days_after:.0f} d")
    parts += [b.replace("_", " ") for b in w.binding]
    lost = [a for a in w.alternatives if a.reason.startswith("higher_landed_cost")]
    if lost:
        a = lost[0]
        parts.append(
            f"beat {supplier_names.get(a.supplier_id, a.supplier_id)} ({a.reason.split(':')[1]})"
        )
    return "; ".join(parts)


def print_report(r: PlanReport, top: int) -> None:
    inp, plan = r.inputs, r.plan
    prod = {pid: p.name for pid, p in inp.products.items()}
    br = {bid: b.name for bid, b in inp.branches.items()}
    sup = {sid: s.name for sid, s in inp.suppliers.items()}
    fs = forecast_summary(inp.forecasts, inp.lines)
    out = sys.stdout.write

    out(f"\nBuying plan: {inp.tenant_name}, {inp.as_of} "
        f"(history {inp.history_start} to the day before)\n")  # fmt: skip
    out("=" * 100 + "\n")
    med = fs["median_wape"]
    med_a = fs["median_wape_a"]
    out(f"Forecasts  {fs['series']} product-branch series in {r.timings['forecast']:.1f} s; "
        f"methods {fs['methods']}\n")  # fmt: skip
    wk, wk_w = fs["median_wape_weekly"], fs["weighted_wape_weekly"]
    if isinstance(med, float) and isinstance(med_a, float):
        out(f"           28-day holdout: median daily WAPE {med:.2f} (A lines {med_a:.2f})\n")
    if isinstance(wk, float) and isinstance(wk_w, float):
        out(f"           weekly totals: median WAPE {wk:.2f}, volume-weighted {wk_w:.2f}\n")
    classes: dict[str, int] = defaultdict(int)
    for li in inp.lines.values():
        classes[li.abc] += 1
    out(f"Classes    A {classes['A']}, B {classes['B']}, C {classes['C']} lines\n")
    gap = f", gap {plan.gap:.2%}" if plan.gap is not None else ""
    out(f"Budget     {birr(plan.budget)} ETB   spend {birr(plan.spend)} ETB "
        f"({plan.spend / plan.budget:.1%})   solve {r.timings['solve']:.1f} s ({plan.status}{gap})\n"
        if plan.budget else f"Budget     0   status {plan.status}\n")  # fmt: skip
    out(f"Protected  {birr(plan.protected_sales)} ETB of expected sales "
        f"({birr(plan.protected_margin)} ETB margin, {plan.protected_units:,.0f} units) "
        f"over each line's lead time + review period\n")  # fmt: skip
    out(f"Model      {plan.stats}\n")

    out(f"\nTop {top} lines by protected sales ({len(plan.lines)} lines in the plan)\n")
    out(f"{'Product':<42}{'Branch':<11}{'Supplier':<28}{'Packs':>6}{'Units':>7}"
        f"{'Cost':>10}{'Protects':>10}\n")  # fmt: skip
    for ln in plan.lines[:top]:
        out(f"{prod[ln.product_id][:41]:<42}{br[ln.branch_id]:<11}{sup[ln.supplier_id][:27]:<28}"
            f"{ln.packs:>4}x{ln.pack_size:<1}{ln.units:>7}{birr(ln.cost):>10}"
            f"{birr(ln.protected_sales):>10}\n")  # fmt: skip
        out(f"    why: {_why(ln, sup)}\n")

    out(f"\nTransfers ({len(plan.transfers)}), before buying\n")
    for t in plan.transfers[:top]:
        out(f"  {prod[t.product_id][:44]:<45} {br[t.from_branch]:>9} -> {br[t.to_branch]:<10}"
            f"{t.units:>5} units  {t.kind:<14} protects {birr(t.protected_sales)} ETB\n")  # fmt: skip

    out(f"\nOrders by supplier and branch ({len(plan.orders)})\n")
    for o in plan.orders:
        flag = "" if o.value >= o.min_order_value else "  BELOW MINIMUM"
        out(f"  {sup[o.supplier_id][:30]:<31}{br[o.branch_id]:<11}{o.lines:>4} lines "
            f"{birr(o.value):>10} ETB (minimum {birr(o.min_order_value)}){flag}\n")  # fmt: skip

    reasons: dict[str, int] = defaultdict(int)
    for d in plan.deferred:
        reasons[d.reason] += 1
    out(f"\nBelow reorder point but not bought ({len(plan.deferred)}): {dict(reasons)}\n")
    for d in [x for x in plan.deferred if x.reason == "budget"][:5]:
        out(f"  {prod[d.product_id][:44]:<45}{br[d.branch_id]:<11} needs {d.need_units:>4}, "
            f"first order {birr(d.cost_of_first_order)} ETB, "
            f"{d.value_per_birr:.2f} birr of value per birr\n")  # fmt: skip

    risky = [a for a in inp.expiry if a.expected_unsold >= 1]
    value = sum(a.value_at_risk for a in risky)
    out(f"\nExpiry risk: {len(risky)} batches expected to expire unsold, "
        f"{birr(value)} ETB at cost\n")  # fmt: skip
    for a in risky[:5]:
        best = a.actions[0] if a.actions else None
        act = f"{best.kind} ({birr(best.value)} ETB)" if best else "-"
        out(f"  {prod[a.product_id][:40]:<41}{br[a.branch_id]:<11}{a.qty:>5} units, "
            f"{a.days_left:>3} d left, P(sell all) {a.p_sell_all:.2f}, best action: {act}\n")  # fmt: skip

    out(
        "\nMarginal value curve (re-solved at each budget; at 0 birr only the transfers protect sales)\n"
    )
    out(f"{'Budget':>12}{'Spend':>12}{'Protected sales':>17}{'Extra per birr':>16}  Gains most\n")
    prev = None
    for c in r.curve:
        per = ""
        if prev is not None and c.budget > prev.budget:
            per = f"{(c.protected_sales - prev.protected_sales) / (c.budget - prev.budget):.2f}"
        names = ", ".join(prod[p][:22] for p, _ in c.top_products[:3])
        out(
            f"{birr(c.budget):>12}{birr(c.spend):>12}{birr(c.protected_sales):>17}{per:>16}  {names}\n"
        )
        prev = c
    base = next((c for c in r.curve if c.budget == inp.budget), None)
    nxt = next((c for c in r.curve if c.budget == inp.budget + 10_000_00), None)
    if base and nxt:
        extra = nxt.protected_sales - base.protected_sales
        if base.budget - base.spend >= 10_000_00 or extra <= 0:
            out(f"\nThe budget is not binding: the plan needs {birr(base.spend)} of {birr(base.budget)} birr, "
                f"and more money would not protect more sales this week.\n")  # fmt: skip
        else:
            names = ", ".join(prod[p] for p, _ in nxt.top_products[:5])
            out(f"\nThe next 10,000 birr would protect about {birr(extra)} birr of sales, "
                f"mostly on: {names}.\n")  # fmt: skip
    tm = r.timings
    out(f"\nTimings: load {tm.get('load_sales', 0):.1f} s, forecast {tm['forecast']:.1f} s, "
        f"inputs {tm['inputs_total']:.1f} s, solve {tm['solve']:.1f} s, curve {tm['curve']:.1f} s\n")  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan", help="print the buying plan and the marginal value curve")
    p.add_argument("--date", type=date.fromisoformat, default=None,
                   help="planning day (default: today in Addis Ababa)")  # fmt: skip
    p.add_argument("--budget", type=float, default=None, help="birr (default: tenant setting)")
    p.add_argument("--tenant", default="selam", help="tenant slug")
    p.add_argument("--top", type=int, default=15)
    p.add_argument("--time-limit", type=float, default=10.0, help="seconds for the main solve")
    args = parser.parse_args(argv)

    if args.command == "plan":
        as_of = args.date or today_eat()
        budget = round(args.budget * 100) if args.budget is not None else None
        with tenant_session(tenant_id_for(args.tenant)) as session:
            report = run_plan(session, as_of, budget, time_limit_s=args.time_limit)
        print_report(report, args.top)


if __name__ == "__main__":
    main()
