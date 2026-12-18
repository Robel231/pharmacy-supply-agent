"""Store a solved plan as a `plan_runs` row: the solver's lines with their "why",
transfers, unfunded lines and the marginal value curve, with names resolved, so the
API, the briefing and the chat agent read exactly what the optimiser returned.

Both protected figures are kept everywhere a plan is summarised: protected sales
(expected sales the plan serves) and protected margin (the gross margin on them)."""

from __future__ import annotations

from typing import Any

from app.core.optimizer import LineDemand, Plan
from app.models import PlanRun
from app.services.context import Ctx
from app.services.planning import PlanReport, forecast_summary


def _margin_share(price: int, cost: int) -> float:
    return max(0.0, (price - cost) / price) if price > 0 else 0.0


def serialise(report: PlanReport, essential_weight: float) -> dict[str, Any]:
    inp, plan = report.inputs, report.plan
    prod, br = inp.products, inp.branches
    sup = {sid: s.name for sid, s in inp.suppliers.items()}
    demand: dict[tuple[int, int], LineDemand] = {
        (d.product_id, d.branch_id): d for d in inp.demands
    }

    def line_meta(pid: int, bid: int) -> dict[str, Any]:
        d = demand.get((pid, bid))
        li = inp.lines.get((pid, bid))
        p = prod[pid]
        w = essential_weight if p.is_essential else 1.0
        return {
            "product_id": pid,
            "product": p.name,
            "generic": p.generic_name,
            "branch_id": bid,
            "branch": br[bid].name,
            "daily_mean": round(d.daily_mean, 3) if d else 0.0,
            "unit_margin_weighted": round(w * max(0, p.unit_price - p.unit_cost), 1),
            "abc": li.abc if li else None,
            "xyz": li.xyz if li else None,
            "wape": round(li.forecast.wape, 3) if li and li.forecast.wape is not None else None,
            "is_controlled": p.is_controlled,
            "is_essential": p.is_essential,
        }

    lines = []
    for ln in plan.lines:
        w = ln.why
        lines.append(
            {
                **line_meta(ln.product_id, ln.branch_id),
                "supplier_id": ln.supplier_id,
                "supplier": sup.get(ln.supplier_id, ""),
                "packs": ln.packs,
                "pack_size": ln.pack_size,
                "units": ln.units,
                "price_per_pack": ln.price_per_pack,
                "tier_min_packs": ln.tier_min_packs,
                "cost": ln.cost,
                "protected_units": round(ln.protected_units, 2),
                "protected_sales": ln.protected_sales,
                "protected_margin": ln.protected_margin,
                "why": {
                    "position": w.position,
                    "target_stock": round(w.target_stock, 1),
                    "reorder_point": round(w.reorder_point, 1),
                    "need_units": w.need_units,
                    "cover_days_after": None
                    if w.cover_days_after is None
                    else round(w.cover_days_after, 1),
                    "binding": list(w.binding),
                    "risk_cost": w.risk_cost,
                    "expiry_risk_per_unit": round(w.expiry_risk_per_unit, 2),
                    "alternatives": [
                        {
                            "supplier_id": a.supplier_id,
                            "supplier": sup.get(a.supplier_id, ""),
                            "unit_cost": round(a.unit_cost, 1),
                            "reason": a.reason,
                        }
                        for a in w.alternatives
                    ],
                },
            }
        )
    transfers = []
    for t in plan.transfers:
        p = prod[t.product_id]
        share = _margin_share(p.unit_price, p.unit_cost)
        transfers.append(
            {
                "product_id": t.product_id,
                "product": p.name,
                "from_branch_id": t.from_branch,
                "from_branch": br[t.from_branch].name,
                "to_branch_id": t.to_branch,
                "to_branch": br[t.to_branch].name,
                "units": t.units,
                "kind": t.kind,
                "handling_cost": t.handling_cost,
                "unit_cost": p.unit_cost,
                "protected_sales": t.protected_sales,
                "protected_margin": round(t.protected_sales * share),
                "rescued_value": t.units * p.unit_cost if t.kind == "expiry_rescue" else 0,
            }
        )
    deferred = [
        {
            **line_meta(d.product_id, d.branch_id),
            "need_units": d.need_units,
            "reason": d.reason,
            "best_supplier_id": d.best_supplier_id,
            "best_supplier": sup.get(d.best_supplier_id or 0, ""),
            "cost_of_first_order": d.cost_of_first_order,
            "value_per_birr": round(d.value_per_birr, 3),
        }
        for d in plan.deferred
    ]
    curve = [
        {
            "budget": c.budget,
            "spend": c.spend,
            "protected_sales": c.protected_sales,
            "protected_margin": c.protected_margin,
            "status": c.status,
            "top_products": [
                {
                    "product_id": pid,
                    "product": prod[pid].name if pid in prod else str(pid),
                    "extra_protected_sales": v,
                }
                for pid, v in c.top_products
            ],
        }
        for c in report.curve
    ]
    return {"lines": lines, "transfers": transfers, "deferred": deferred, "curve": curve}


def plan_summary(plan: Plan, report: PlanReport) -> dict[str, Any]:
    fs = forecast_summary(report.inputs.forecasts, report.inputs.lines)
    return {
        "lines": len(plan.lines),
        "transfers": len(plan.transfers),
        "deferred": len(plan.deferred),
        "orders": [
            {
                "supplier_id": o.supplier_id,
                "branch_id": o.branch_id,
                "value": o.value,
                "min_order_value": o.min_order_value,
                "lines": o.lines,
            }
            for o in plan.orders
        ],
        "protected_units": round(plan.protected_units, 1),
        "budget_binding": plan.budget_binding,
        "gap": plan.gap,
        "forecast": fs,
        "timings": {k: round(v, 2) for k, v in report.timings.items()},
        "expiry_risk_batches": sum(1 for a in report.inputs.expiry if a.expected_unsold >= 1),
        "expiry_risk_value": sum(
            a.value_at_risk for a in report.inputs.expiry if a.expected_unsold >= 1
        ),
    }


def store_plan(
    ctx: Ctx,
    report: PlanReport,
    *,
    kind: str,
    weekly_budget: int,
    committed: int,
    needs: int | None,
    parent_po_id: int | None = None,
    notes: str = "",
) -> PlanRun:
    plan = report.plan
    data = serialise(report, ctx.settings.essential_weight)
    run = PlanRun(
        tenant_id=ctx.tenant_id,
        kind=kind,
        plan_date=report.inputs.as_of,
        status=plan.status,
        weekly_budget=weekly_budget,
        committed=committed,
        budget=plan.budget,
        spend=plan.spend,
        needs=needs,
        protected_sales=plan.protected_sales,
        protected_margin=plan.protected_margin,
        objective=plan.objective,
        solve_seconds=round(plan.solve_seconds, 2),
        summary=plan_summary(plan, report),
        parent_po_id=parent_po_id,
        notes=notes,
        created_at=ctx.now,
        **data,
    )
    ctx.session.add(run)
    ctx.session.flush()
    return run
