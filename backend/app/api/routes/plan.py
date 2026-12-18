"""The buying plan: the latest morning plan, past runs, what-if budgets, re-running the
morning job, and a plain-English explanation of one line."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.agent.prompts import EXPLAINER_SYSTEM, facts_block
from app.agent.schemas import Explanation
from app.api.deps import CtxDep, DbDep, EngineDep, OwnerDep, UserDep
from app.api.schemas import (
    BriefingOut,
    ExplainIn,
    ExplainOut,
    JobOut,
    PlanRunOut,
    PlanRunSummary,
    RunPlanIn,
    WhatIfIn,
)
from app.db import tenant_session
from app.models import Job, PlanRun
from app.models.enums import UserRole
from app.services import jobs, planner
from app.services.briefing import next_money
from app.timeutil import EAT, now_utc

router = APIRouter(tags=["plan"])


def summary_of(run: PlanRun) -> dict[str, Any]:
    nm = next_money(run)
    return {
        "id": run.id,
        "kind": run.kind,
        "plan_date": run.plan_date,
        "status": run.status,
        "weekly_budget": run.weekly_budget,
        "committed": run.committed,
        "budget": run.budget,
        "spend": run.spend,
        "needs": run.needs,
        "protected_sales": run.protected_sales,
        "protected_margin": run.protected_margin,
        "solve_seconds": run.solve_seconds,
        "notes": run.notes,
        "parent_po_id": run.parent_po_id,
        "created_at": run.created_at,
        "lines_count": len(run.lines),
        "transfers_count": len(run.transfers),
        "deferred_count": len(run.deferred),
        "next_10k": nm,
    }


def full(run: PlanRun) -> PlanRunOut:
    return PlanRunOut.model_validate(
        {
            **summary_of(run),
            "lines": run.lines,
            "transfers": run.transfers,
            "deferred": run.deferred,
            "curve": run.curve,
            "summary": run.summary,
        }
    )


@router.get("/plan/latest", response_model=PlanRunOut)
def latest(session: DbDep) -> PlanRunOut:
    run = planner_latest(session)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No morning plan yet")
    return full(run)


def planner_latest(session: Any) -> PlanRun | None:
    run: PlanRun | None = session.scalar(
        select(PlanRun).where(PlanRun.kind == "morning").order_by(PlanRun.id.desc()).limit(1)
    )
    return run


@router.get("/plan/runs", response_model=list[PlanRunSummary])
def runs(
    session: DbDep,
    kind: str | None = Query(default=None, pattern="^(morning|replan|what_if)$"),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[PlanRunSummary]:
    q = select(PlanRun).order_by(PlanRun.id.desc()).limit(limit)
    if kind:
        q = q.where(PlanRun.kind == kind)
    return [PlanRunSummary.model_validate(summary_of(r)) for r in session.scalars(q)]


@router.get("/plan/runs/{run_id}", response_model=PlanRunOut)
def run_detail(run_id: int, session: DbDep) -> PlanRunOut:
    run = session.get(PlanRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such plan run")
    return full(run)


@router.post("/plan/what-if", response_model=PlanRunSummary)
def what_if(body: WhatIfIn, ctx: CtxDep) -> PlanRunSummary:
    """Re-solve today's plan at another budget (stored as kind `what_if`, no actions)."""
    run = planner.what_if(ctx, round(body.budget_etb * 100))
    return PlanRunSummary.model_validate(summary_of(run))


@router.post("/plan/run", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def run_morning(body: RunPlanIn, user: OwnerDep, eng: EngineDep) -> Job:
    """Queue the morning plan for today (the worker runs it). With `force`, a new run
    is made even if today's exists."""
    now = now_utc()
    period = now.astimezone(EAT).date().isoformat()
    if body.force:
        period = now.astimezone(EAT).strftime("%Y-%m-%dT%H:%M:%S")
    with tenant_session(user.tenant_id, eng) as s:
        job_id = jobs.enqueue(
            s,
            user.tenant_id,
            "morning_plan",
            now=now,
            period=period,
            payload={"options": {"force": body.force}},
        )
        job = (
            s.get(Job, job_id)
            if job_id
            else s.scalar(select(Job).where(Job.name == "morning_plan", Job.period == period))
        )
        assert job is not None
        s.expunge(job)
        return job


@router.post("/plan/explain", response_model=ExplainOut)
def explain(body: ExplainIn, ctx: CtxDep) -> ExplainOut:
    """The model explains one plan line from the optimiser's recorded facts."""
    run = ctx.session.get(PlanRun, body.plan_run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such plan run")
    line = next(
        (
            ln
            for ln in run.lines
            if ln["product_id"] == body.product_id and ln["branch_id"] == body.branch_id
        ),
        None,
    )
    if line is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That product and branch are not bought")
    facts = {
        "product": line["product"],
        "branch": line["branch"],
        "buy": f"{line['packs']} packs of {line['pack_size']} from {line['supplier']}",
        "price_per_pack_etb": line["price_per_pack"] / 100,
        "cost_etb": line["cost"] / 100,
        "daily_demand_units": line["daily_mean"],
        "stock_position_units": line["why"]["position"],
        "reorder_point_units": line["why"]["reorder_point"],
        "target_stock_units": line["why"]["target_stock"],
        "cover_days_after": line["why"]["cover_days_after"],
        "limits": line["why"]["binding"],
        "protected_sales_etb": line["protected_sales"] / 100,
        "protected_margin_etb": line["protected_margin"] / 100,
        "other_offers": [
            {
                "supplier": a["supplier"],
                "unit_cost_etb": a["unit_cost"] / 100,
                "why_not": a["reason"],
            }
            for a in line["why"]["alternatives"]
        ],
    }
    res = ctx.llm.structured(
        purpose="explain.plan_line",
        tier="agent",
        system=EXPLAINER_SYSTEM,
        prompt=facts_block({**facts, "summary": _plain(facts)}) + "\nExplain this line.",
        schema=Explanation,
        ref=f"plan_run:{run.id}",
    )
    return ExplainOut(text=res.value.text, facts=facts)


def _plain(f: dict[str, Any]) -> str:
    return (
        f"Buy {f['buy']} for {f['branch']} ({f['cost_etb']:,.2f} ETB): stock position "
        f"{f['stock_position_units']} units is below the reorder point of "
        f"{f['reorder_point_units']}; the order brings it towards {f['target_stock_units']} "
        f"and protects {f['protected_sales_etb']:,.0f} ETB of sales "
        f"({f['protected_margin_etb']:,.0f} ETB margin)."
    )


@router.get("/briefings/today", response_model=list[BriefingOut])
def briefings(user: UserDep, session: DbDep) -> list[BriefingOut]:
    """The latest morning briefings this user may read: the owner sees every one,
    branch staff their own branch's."""
    run = planner_latest(session)
    if run is None:
        return []
    out = []
    for key, b in run.briefings.items():
        if user.role != UserRole.OWNER and key != f"branch:{user.branch_id}":
            continue
        out.append(
            BriefingOut(
                audience=key,
                headline=b["headline"],
                text=b["text"],
                items=[str(x) for x in b.get("facts", {}).get("items", [])],
                plan_run_id=run.id,
                plan_date=run.plan_date,
            )
        )
    return out
