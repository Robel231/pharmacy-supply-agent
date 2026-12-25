"""The chat agent's tools: a fixed, typed registry. Each tool has Pydantic arguments
(their JSON schema is what the model sees) and a handler that reads or acts through the
services, never through SQL the model wrote. Each returns data plus a `summary` line
built here from that data, so the answer's numbers come from the database and the
optimiser, not from the model.

Approving and rejecting are offered to owners only, and only act on the action id the
user named; the policy engine re-checks the hard rules at approval. A spoken question (a
Telegram voice note) has neither tool: it can only bring up the buttons.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from app.adapters.llm import ToolSpec
from app.core.text_match import mention_score, similarity
from app.models import (
    Action,
    Batch,
    Branch,
    PlanRun,
    Product,
    ProductAlias,
    PurchaseOrder,
    Supplier,
)
from app.models.enums import ActionStatus, BatchStatus, POStatus, UserRole
from app.services import actions as actions_service
from app.services import planner
from app.services.briefing import next_money
from app.services.context import Ctx
from app.services.scorecards import scorecards
from app.timeutil import EAT


def birr(santim: float) -> str:
    return f"{santim / 100:,.0f}"


@dataclass(frozen=True)
class ToolContext:
    ctx: Ctx
    role: UserRole
    user_id: int | None
    # The question was spoken (a voice note). Speech can be misheard, so it has no tool
    # that decides an action: `ask_for_decision` puts the buttons in front of the person,
    # and `to_decide` collects which actions.
    spoken: bool = False
    to_decide: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[ToolContext, Any], dict[str, Any]]
    owner_only: bool = False
    when: Literal["always", "typed", "spoken"] = "always"


class ToolError(Exception):
    """A tool could not answer; the message goes back to the model as the result."""


# ------------------------------------------------------------------ lookups


def latest_plan(ctx: Ctx) -> PlanRun | None:
    return ctx.session.scalar(
        select(PlanRun).where(PlanRun.kind == "morning").order_by(PlanRun.id.desc()).limit(1)
    )


def find_products(
    ctx: Ctx, text: str, limit: int = 3, prefer: set[int] | None = None
) -> list[Product]:
    """Products the text names (by name, generic name or alias), best first. Among
    equally good matches (e.g. "metformin" names every strength), ids in `prefer`
    come first, then the shorter name."""
    names: dict[int, list[str]] = {}
    products = {p.id: p for p in ctx.session.scalars(select(Product))}
    for p in products.values():
        names[p.id] = [p.name, p.generic_name]
    for a in ctx.session.scalars(select(ProductAlias)):
        names.setdefault(a.product_id, []).append(a.alias)
    prefer = prefer or set()
    scored = []
    for pid, ns in names.items():
        s = max(max(mention_score(text, n), similarity(text, n)) for n in ns)
        if s >= 0.6:
            scored.append((round(s, 2), pid in prefer, -len(products[pid].name), pid))
    scored.sort(reverse=True)
    return [products[x[-1]] for x in scored[:limit]]


def find_branch(ctx: Ctx, text: str | None) -> Branch | None:
    if not text:
        return None
    for b in ctx.session.scalars(select(Branch)):
        if b.name.lower() in text.lower() or similarity(text, b.name) >= 0.8:
            return b
    return None


# -------------------------------------------------------------------- tools


class StockArgs(BaseModel):
    product: str = Field(description="Product name as the user said it")
    branch: str | None = Field(default=None, description="Branch name, if the user named one")


def get_stock(tc: ToolContext, a: StockArgs) -> dict[str, Any]:
    ctx = tc.ctx
    found = find_products(ctx, a.product)
    if not found:
        raise ToolError(f"No product matches '{a.product[:80]}'.")
    p = found[0]
    today = ctx.now.astimezone(EAT).date()
    branches = list(ctx.session.scalars(select(Branch).order_by(Branch.id)))
    only = find_branch(ctx, a.branch) or find_branch(ctx, a.product)
    run = latest_plan(ctx)
    daily = {
        ln["branch_id"]: ln["daily_mean"]
        for ln in (run.lines if run else [])
        if ln["product_id"] == p.id
    }
    rows = []
    for b in branches:
        if only and b.id != only.id:
            continue
        q = select(func.coalesce(func.sum(Batch.qty), 0)).where(
            Batch.product_id == p.id,
            Batch.branch_id == b.id,
            Batch.status == BatchStatus.AVAILABLE,
            Batch.expiry_date >= today,
        )
        on_hand = int(ctx.session.scalar(q) or 0)
        soon = int(
            ctx.session.scalar(q.where(Batch.expiry_date <= today + timedelta(days=60))) or 0
        )
        d = daily.get(b.id)
        rows.append(
            {
                "branch": b.name,
                "on_hand_units": on_hand,
                "expiring_60_days_units": soon,
                "daily_demand": d,
                "days_of_cover": round(on_hand / d, 1) if d else None,
            }
        )
    parts = []
    for r in rows:
        part = f"{r['branch']} {r['on_hand_units']} units"
        if r["days_of_cover"] is not None:
            part += f" ({r['days_of_cover']} days of cover)"
        if r["expiring_60_days_units"]:
            part += f", {r['expiring_60_days_units']} expire within 60 days"
        parts.append(part)
    return {
        "product": p.name,
        "other_matches": [x.name for x in found[1:]],
        "branches": rows,
        "summary": f"{p.name}: " + "; ".join(parts) + ".",
    }


class ExplainArgs(BaseModel):
    product: str = Field(description="Product name as the user said it")
    branch: str | None = None


def explain_plan_line(tc: ToolContext, a: ExplainArgs) -> dict[str, Any]:
    ctx = tc.ctx
    run = latest_plan(ctx)
    if run is None:
        raise ToolError("No plan has been made yet.")
    in_plan = {x["product_id"] for x in (*run.lines, *run.deferred, *run.transfers)}
    found = find_products(ctx, a.product, prefer=in_plan)
    if not found:
        raise ToolError(f"No product matches '{a.product[:80]}'.")
    p = found[0]
    only = find_branch(ctx, a.branch) or find_branch(ctx, a.product)
    lines = [
        ln
        for ln in run.lines
        if ln["product_id"] == p.id and (only is None or ln["branch_id"] == only.id)
    ]
    deferred = [
        d
        for d in run.deferred
        if d["product_id"] == p.id and (only is None or d["branch_id"] == only.id)
    ]
    moves = [t for t in run.transfers if t["product_id"] == p.id]
    parts: list[str] = []
    for ln in lines:
        w = ln["why"]
        alts = "; ".join(
            f"{x['supplier']} {x['unit_cost'] / 100:.2f} ETB/unit ({x['reason']})"
            for x in w.get("alternatives", [])[:2]
        )
        parts.append(
            f"{ln['branch']}: buy {ln['packs']} x {ln['pack_size']} from {ln['supplier']} at "
            f"{ln['price_per_pack'] / 100:,.2f} ETB/pack ({birr(ln['cost'])} ETB). Stock position "
            f"{w['position']} units against a reorder point of {w['reorder_point']} and a target "
            f"of {w['target_stock']}; protects {birr(ln['protected_sales'])} ETB of sales "
            f"({birr(ln['protected_margin'])} ETB margin)."
            + (f" Limits: {', '.join(w['binding'])}." if w.get("binding") else "")
            + (f" Other offers: {alts}." if alts else "")
        )  # fmt: skip
    for d in deferred:
        parts.append(
            f"{d['branch']}: needs {d['need_units']} units but not funded today "
            f"({d['reason'].replace('_', ' ')}); first order would cost "
            f"{birr(d['cost_of_first_order'])} ETB."
        )
    for t in moves:
        parts.append(
            f"Transfer {t['units']} units from {t['from_branch']} to {t['to_branch']} "
            f"({t['kind'].replace('_', ' ')}), protecting {birr(t['protected_sales'])} ETB "
            "of sales."
        )
    if not parts:
        parts.append(
            f"{p.name} is not in today's plan: every branch's stock position is above its "
            "reorder point, so nothing needs buying or moving."
        )
    return {
        "product": p.name,
        "plan_date": run.plan_date.isoformat(),
        "lines": lines,
        "deferred": deferred,
        "transfers": moves,
        "summary": " ".join(parts),
    }


class ScorecardArgs(BaseModel):
    supplier: str | None = Field(default=None, description="Supplier name; empty for all")


def supplier_scorecard(tc: ToolContext, a: ScorecardArgs) -> dict[str, Any]:
    cards = scorecards(tc.ctx)
    if a.supplier:
        named = [
            c
            for c in cards
            if mention_score(a.supplier, c["supplier"]) >= 0.3
            or similarity(a.supplier, c["supplier"]) >= 0.7
        ]
        cards = named or cards

    def line(c: dict[str, Any]) -> str:
        idx = c["price_index"]
        price = f"price index {idx:.2f}" if idx is not None else "no price data"
        return (
            f"{c['supplier']}: score {c['score']:.0f}/100, on time {c['on_time_rate']:.0%}, "
            f"fill rate {c['fill_rate']:.0%}, lead time {c['lead_time_mean']:.1f} days, "
            f"short-dated {c['short_dated_rate']:.0%}, {price}"
        )

    return {"scorecards": cards, "summary": "\n".join(line(c) for c in cards)}


class ListActionsArgs(BaseModel):
    status: Literal[
        "pending_approval", "executed", "rejected", "withdrawn", "forbidden", "failed", "all"
    ] = "pending_approval"
    limit: int = Field(default=10, ge=1, le=50)


def list_actions(tc: ToolContext, a: ListActionsArgs) -> dict[str, Any]:
    q = select(Action).order_by(Action.value.desc(), Action.id)
    if a.status != "all":
        q = q.where(Action.status == ActionStatus(a.status))
    rows = list(tc.ctx.session.scalars(q.limit(a.limit)))
    items = [
        {
            "id": x.id,
            "kind": x.kind.value,
            "status": x.status.value,
            "summary": x.summary,
            "value_etb": round(x.value / 100, 2),
            "reasons": [r.get("message", "") for r in x.policy_reasons],
        }
        for x in rows
    ]
    if not items:
        return {"actions": [], "summary": f"No actions with status {a.status.replace('_', ' ')}."}
    text = "\n".join(f"#{i['id']} {i['summary']}" for i in items)
    return {
        "actions": items,
        "summary": f"{len(items)} actions ({a.status.replace('_', ' ')}):\n{text}",
    }


class ActionIdArgs(BaseModel):
    action_id: int = Field(description="The action number the user named")


class RejectArgs(ActionIdArgs):
    reason: str = Field(default="", max_length=500)


def approve_action(tc: ToolContext, a: ActionIdArgs) -> dict[str, Any]:
    try:
        act = actions_service.approve(tc.ctx, a.action_id, user_id=tc.user_id, channel="chat")
    except (actions_service.ActionError, LookupError) as e:
        raise ToolError(str(e)) from e
    return {
        "id": act.id,
        "status": act.status.value,
        "summary": f"Action #{act.id} ({act.summary}) is now {act.status.value.replace('_', ' ')}."
        + (f" Error: {act.error}" if act.error else ""),
    }


def reject_action(tc: ToolContext, a: RejectArgs) -> dict[str, Any]:
    try:
        act = actions_service.reject(
            tc.ctx, a.action_id, user_id=tc.user_id, channel="chat", comment=a.reason
        )
    except (actions_service.ActionError, LookupError) as e:
        raise ToolError(str(e)) from e
    return {"id": act.id, "status": act.status.value,
            "summary": f"Action #{act.id} ({act.summary}) rejected."}  # fmt: skip


def ask_for_decision(tc: ToolContext, a: ActionIdArgs) -> dict[str, Any]:
    act = tc.ctx.session.get(Action, a.action_id)
    if act is None:
        raise ToolError(f"action {a.action_id} not found")
    if act.status != ActionStatus.PENDING_APPROVAL:
        raise ToolError(f"action #{act.id} is {act.status.value.replace('_', ' ')}, not waiting")
    if act.id not in tc.to_decide:
        tc.to_decide.append(act.id)
    return {"id": act.id, "status": act.status.value,
            "summary": f"Action #{act.id} ({act.summary}) is shown below with buttons. Nothing "
            "is decided until you press one."}  # fmt: skip


class WhatIfArgs(BaseModel):
    budget_etb: float = Field(gt=0, le=10_000_000, description="Weekly budget to try, in birr")


def what_if_budget(tc: ToolContext, a: WhatIfArgs) -> dict[str, Any]:
    ctx = tc.ctx
    base = latest_plan(ctx)
    run = planner.what_if(ctx, round(a.budget_etb * 100))
    out = {
        "budget": run.budget,
        "spend": run.spend,
        "protected_sales": run.protected_sales,
        "protected_margin": run.protected_margin,
        "lines": len(run.lines),
        "plan_run_id": run.id,
    }
    text = (
        f"With {birr(run.budget)} ETB the plan spends {birr(run.spend)} ETB on {len(run.lines)} "
        f"lines and protects {birr(run.protected_sales)} ETB of sales "
        f"({birr(run.protected_margin)} ETB margin)."
    )
    if base is not None:
        text += (
            f" Today's plan: {birr(base.spend)} ETB spent, {birr(base.protected_sales)} ETB of "
            f"sales ({birr(base.protected_margin)} ETB margin) protected."
        )
    return {**out, "summary": text}


class ListOrdersArgs(BaseModel):
    status: Literal[
        "open", "draft", "sent", "confirmed", "partly_confirmed", "shipped", "received", "all"
    ] = "open"
    limit: int = Field(default=10, ge=1, le=50)


def list_orders(tc: ToolContext, a: ListOrdersArgs) -> dict[str, Any]:
    ctx = tc.ctx
    q = select(PurchaseOrder).order_by(PurchaseOrder.id.desc())
    if a.status == "open":
        q = q.where(
            PurchaseOrder.status.in_(
                (POStatus.SENT, POStatus.CONFIRMED, POStatus.PARTLY_CONFIRMED, POStatus.SHIPPED)
            )
        )
    elif a.status != "all":
        q = q.where(PurchaseOrder.status == POStatus(a.status))
    rows = list(ctx.session.scalars(q.limit(a.limit)))
    sup = {s.id: s.name for s in ctx.session.scalars(select(Supplier))}
    br = {b.id: b.name for b in ctx.session.scalars(select(Branch))}
    items = [
        {
            "reference": po.reference,
            "supplier": sup.get(po.supplier_id, ""),
            "branch": br.get(po.branch_id, ""),
            "status": po.status.value,
            "value_etb": round(po.total_value / 100, 2),
            "expected": (
                po.expected_at.astimezone(EAT).date().isoformat() if po.expected_at else None
            ),
        }
        for po in rows
    ]
    text = "\n".join(
        f"{i['reference']} {i['supplier']} → {i['branch']}: {str(i['status']).replace('_', ' ')}, "
        f"{i['value_etb']:,.0f} ETB" + (f", expected {i['expected']}" if i["expected"] else "")
        for i in items
    )
    return {"orders": items, "summary": text or "No orders."}


class NoArgs(BaseModel):
    pass


def plan_summary(tc: ToolContext, a: NoArgs) -> dict[str, Any]:
    ctx = tc.ctx
    run = latest_plan(ctx)
    if run is None:
        raise ToolError("No plan has been made yet.")
    pending = ctx.session.scalar(
        select(func.count())
        .select_from(Action)
        .where(Action.status == ActionStatus.PENDING_APPROVAL)
    )
    nm = next_money(run)
    by_branch: dict[str, dict[str, Any]] = {}

    def row(name: str) -> dict[str, Any]:
        return by_branch.setdefault(
            name,
            {
                "bought": 0,
                "transfers_in": 0,
                "unfunded": 0,
                "unfunded_class_a": 0,
                "margin_at_risk_per_day": 0.0,
                "_top": [],
            },
        )

    for line in run.lines:
        row(line["branch"])["bought"] += 1
    for t in run.transfers:
        row(t["to_branch"])["transfers_in"] += 1
    for d in run.deferred:
        r = row(d["branch"])
        r["unfunded"] += 1
        r["unfunded_class_a"] += d.get("abc") == "A"
        at_risk = float(d.get("daily_mean", 0)) * float(d.get("unit_margin_weighted", 0))
        r["margin_at_risk_per_day"] += at_risk
        r["_top"].append((at_risk, d["product"]))
    for r in by_branch.values():
        r["top_unfunded"] = [name for _, name in sorted(r.pop("_top"), reverse=True)[:3]]
        r["margin_at_risk_per_day"] = round(r["margin_at_risk_per_day"])
    ranked = sorted(by_branch.items(), key=lambda kv: -kv[1]["margin_at_risk_per_day"])
    text = (
        f"Plan for {run.plan_date.isoformat()}: needs {birr(run.needs or run.spend)} ETB, budget "
        f"{birr(run.budget)} ETB (weekly {birr(run.weekly_budget)} ETB, {birr(run.committed)} ETB "
        f"already committed). Planned spend {birr(run.spend)} ETB protects "
        f"{birr(run.protected_sales)} ETB of expected sales ({birr(run.protected_margin)} ETB "
        f"margin). {len(run.lines)} purchase lines, {len(run.transfers)} transfer lines, "
        f"{len(run.deferred)} needs left unfunded; {pending} actions wait for approval."
    )
    if nm is not None:
        text += (
            f" The next 10,000 ETB would protect about {birr(nm['extra_sales'])} ETB more sales "
            f"({birr(nm['extra_margin'])} ETB margin)."
        )
    if ranked and ranked[0][1]["unfunded"]:
        text += (
            " Stockout risk by branch (needs left unfunded): "
            + "; ".join(
                f"{name} {r['unfunded']} lines ({r['unfunded_class_a']} class A, about "
                f"{birr(r['margin_at_risk_per_day'])} ETB margin a day), mostly "
                f"{', '.join(r['top_unfunded'])}"
                for name, r in ranked
                if r["unfunded"]
            )
            + "."
        )
    return {
        "plan_run_id": run.id,
        "by_branch": dict(ranked),
        "needs": run.needs,
        "budget": run.budget,
        "spend": run.spend,
        "protected_sales": run.protected_sales,
        "protected_margin": run.protected_margin,
        "pending_approvals": pending,
        "next_10k": nm,
        "summary": text,
    }


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "get_stock",
            "Stock on hand, days of cover and soon-expiring units for one product, per branch.",
            StockArgs,
            get_stock,
        ),
        Tool(
            "explain_plan_line",
            "Why today's plan buys, moves or skips a product: the optimiser's recorded reasons.",
            ExplainArgs,
            explain_plan_line,
        ),
        Tool(
            "supplier_scorecard",
            "Supplier scorecards: on-time rate, fill rate, lead time, short-dated "
            "share, price index, score.",
            ScorecardArgs,
            supplier_scorecard,
        ),
        Tool(
            "list_actions",
            "Actions (orders, RFQs, counter-offers, transfers) by status, largest first.",
            ListActionsArgs,
            list_actions,
        ),
        Tool(
            "approve_action",
            "Approve one action the user named by number. Only when the user explicitly asks.",
            ActionIdArgs,
            approve_action,
            owner_only=True,
            when="typed",
        ),
        Tool(
            "reject_action",
            "Reject one action the user named by number. Only when the user explicitly asks.",
            RejectArgs,
            reject_action,
            owner_only=True,
            when="typed",
        ),
        Tool(
            "ask_for_decision",
            "Show one action the user named by number with Approve and Reject buttons. A voice "
            "note cannot decide an action: the user presses a button.",
            ActionIdArgs,
            ask_for_decision,
            owner_only=True,
            when="spoken",
        ),
        Tool(
            "what_if_budget",
            "Re-solve today's buying plan with a different weekly budget (birr) and compare.",
            WhatIfArgs,
            what_if_budget,
        ),
        Tool(
            "list_orders",
            "Recent purchase orders by status.",
            ListOrdersArgs,
            list_orders,
        ),
        Tool(
            "plan_summary",
            "Today's plan: needs, budget, spend, protected sales and margin, what "
            "the next 10,000 birr buys, and per branch the lines bought, transfers in "
            "and needs left unfunded (stockout risk) with the products most at risk.",
            NoArgs,
            plan_summary,
        ),
    )
}


def available(role: UserRole, *, spoken: bool = False) -> list[Tool]:
    how = ("always", "spoken" if spoken else "typed")
    return [
        t for t in TOOLS.values() if (role == UserRole.OWNER or not t.owner_only) and t.when in how
    ]


def specs(role: UserRole, *, spoken: bool = False) -> list[ToolSpec]:
    return [
        ToolSpec(t.name, t.description, t.args.model_json_schema())
        for t in available(role, spoken=spoken)
    ]


def call(tc: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one tool call from the model. Errors come back as `{"error": ...}`."""
    tool = TOOLS.get(name)
    if tool is None or tool not in available(tc.role, spoken=tc.spoken):
        return {"error": f"No tool named {name} is available to a {tc.role.value}."}
    try:
        parsed = tool.args.model_validate(args)
    except ValidationError as e:
        return {"error": f"Bad arguments for {name}: {e.errors()[0]['msg']}"}
    try:
        return tool.run(tc, parsed)
    except ToolError as e:
        return {"error": str(e)}
