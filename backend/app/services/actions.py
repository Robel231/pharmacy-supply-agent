"""Actions: the only path by which the agent changes anything outside its own tables.

    propose → policy → auto: execute now
                     → needs_approval: wait; approve → policy again → execute
                                               reject → the handler undoes its draft
                     → forbidden: never runs
              a newer plan → withdrawn: it can no longer be approved (`withdraw`)

- An action is a typed row (`actions`) with an idempotency key, so proposing the same
  thing twice (a retried job, a double trigger) returns the first action.
- `core.policy.evaluate` decides; the facts it needs come from the action's handler,
  recomputed at approval time (the week's spend may have moved since the proposal).
- Only `execute` runs a handler, and only for an auto or approved action. It runs
  inside a savepoint: if the handler fails, its database effects roll back and the
  action is marked failed with the error.
- Every step writes the audit log: inputs, reasoning, tool calls, the policy decision
  and its reasons, the approver, and the tokens spent (drafting emails, parsing).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import select

from app.adapters.llm import Usage
from app.core.policy import ActionFacts, PolicyResult, PolicySettings, evaluate
from app.models import Action, Approval
from app.models.enums import ActionKind, ActionStatus, ApprovalDecision, PolicyDecision
from app.services.audit import audit
from app.services.context import Ctx


@dataclass
class ExecResult:
    summary: str
    usage: Usage = field(default_factory=Usage)
    details: dict[str, Any] = field(default_factory=dict)


class ActionHandler(Protocol):
    def facts(self, ctx: Ctx, action: Action) -> ActionFacts: ...

    def execute(self, ctx: Ctx, action: Action) -> ExecResult: ...

    def on_reject(self, ctx: Ctx, action: Action) -> None: ...


_HANDLERS: dict[ActionKind, ActionHandler] = {}
_HANDLER_MODULES = (
    "app.services.orders",
    "app.services.sourcing",
    "app.services.transfers",
    "app.services.recalls",
    "app.services.receiving",
)


def register(kind: ActionKind, handler: ActionHandler) -> None:
    _HANDLERS[kind] = handler


def handler_for(kind: ActionKind) -> ActionHandler:
    if kind not in _HANDLERS:
        for mod in _HANDLER_MODULES:
            importlib.import_module(mod)
    return _HANDLERS[kind]


class ActionError(RuntimeError):
    pass


def policy_settings(ctx: Ctx) -> PolicySettings:
    s = ctx.settings
    return PolicySettings(
        autonomy_level=s.autonomy_level,
        weekly_budget=s.weekly_budget,
        auto_order_value_limit=s.auto_order_value_limit,
        price_rise_approval_pct=s.price_rise_approval_pct,
        price_drop_approval_pct=s.price_drop_approval_pct,
        counter_offer_max_rounds=s.counter_offer_max_rounds,
    )


def _reasons_json(result: PolicyResult) -> list[dict[str, str]]:
    return [{"code": r.code, "message": r.message, "effect": r.effect} for r in result.reasons]


def propose(
    ctx: Ctx,
    kind: ActionKind,
    *,
    key: str,
    payload: dict[str, Any],
    summary: str,
    value: int,
    reasoning: str,
    inputs: dict[str, Any] | None = None,
    tool_calls: list[Any] | None = None,
    usage: Usage | None = None,
    execute_now: bool = True,
) -> Action:
    """Create the action (or return the one with this key), decide it, and run it if
    the policy says auto."""
    existing = ctx.session.scalar(select(Action).where(Action.idempotency_key == key))
    if existing is not None:
        return existing
    action = Action(
        tenant_id=ctx.tenant_id,
        kind=kind,
        status=ActionStatus.PROPOSED,
        payload=payload,
        summary=summary,
        value=value,
        idempotency_key=key,
        created_by=ctx.actor,
        created_at=ctx.now,
    )
    ctx.session.add(action)
    ctx.session.flush()
    result = evaluate(handler_for(kind).facts(ctx, action), policy_settings(ctx))
    action.policy_decision = PolicyDecision(result.decision)
    action.policy_reasons = _reasons_json(result)
    action.status = {
        "auto": ActionStatus.APPROVED,
        "needs_approval": ActionStatus.PENDING_APPROVAL,
        "forbidden": ActionStatus.FORBIDDEN,
    }[result.decision]
    audit(
        ctx,
        "action_proposed",
        action_id=action.id,
        inputs={"kind": kind.value, "value": value, "payload": payload, **(inputs or {})},
        reasoning=reasoning,
        tool_calls=tool_calls,
        policy_decision=result.decision,
        usage=usage,
    )
    if action.status == ActionStatus.FORBIDDEN:
        handler_for(kind).on_reject(ctx, action)
    elif action.status == ActionStatus.APPROVED and execute_now:
        execute(ctx, action)
    return action


def approve(
    ctx: Ctx, action_id: int, *, user_id: int | None, channel: str = "web", comment: str = ""
) -> Action:
    action = _get(ctx, action_id)
    if action.status != ActionStatus.PENDING_APPROVAL:
        raise ActionError(f"action {action_id} is {action.status.value}, not waiting for approval")
    # The hard rules still apply: re-check with today's facts.
    result = evaluate(handler_for(action.kind).facts(ctx, action), policy_settings(ctx))
    action.policy_reasons = _reasons_json(result)
    if result.decision == "forbidden":
        action.status = ActionStatus.FORBIDDEN
        action.policy_decision = PolicyDecision.FORBIDDEN
        audit(
            ctx,
            "approval_refused_by_policy",
            action_id=action.id,
            approver_id=user_id,
            policy_decision="forbidden",
            reasoning="; ".join(r.message for r in result.reasons if r.effect == "forbidden"),
        )
        handler_for(action.kind).on_reject(ctx, action)
        return action
    ctx.session.add(
        Approval(
            tenant_id=ctx.tenant_id,
            action_id=action.id,
            user_id=user_id,
            decision=ApprovalDecision.APPROVED,
            channel=channel,
            comment=comment,
            created_at=ctx.now,
        )
    )
    action.status = ActionStatus.APPROVED
    audit(
        ctx,
        "action_approved",
        action_id=action.id,
        approver_id=user_id,
        inputs={"channel": channel, "comment": comment},
        policy_decision=result.decision,
    )
    execute(ctx, action)
    return action


def reject(
    ctx: Ctx, action_id: int, *, user_id: int | None, channel: str = "web", comment: str = ""
) -> Action:
    action = _get(ctx, action_id)
    if action.status not in (ActionStatus.PENDING_APPROVAL, ActionStatus.PROPOSED):
        raise ActionError(f"action {action_id} is {action.status.value}, it cannot be rejected")
    ctx.session.add(
        Approval(
            tenant_id=ctx.tenant_id,
            action_id=action.id,
            user_id=user_id,
            decision=ApprovalDecision.REJECTED,
            channel=channel,
            comment=comment,
            created_at=ctx.now,
        )
    )
    action.status = ActionStatus.REJECTED
    handler_for(action.kind).on_reject(ctx, action)
    audit(
        ctx,
        "action_rejected",
        action_id=action.id,
        approver_id=user_id,
        inputs={"channel": channel, "comment": comment},
    )
    return action


def withdraw(ctx: Ctx, action: Action, *, reasoning: str, inputs: dict[str, Any]) -> None:
    """Take back a proposal nobody has decided. It is not a rejection: no person decided,
    and `on_reject` does not run, since refusing the last request of a sourcing event
    orders from the price list instead. The caller settles the draft behind it."""
    if action.status != ActionStatus.PENDING_APPROVAL:
        raise ActionError(f"action {action.id} is {action.status.value}, it cannot be withdrawn")
    action.status = ActionStatus.WITHDRAWN
    audit(ctx, "action_withdrawn", action_id=action.id, inputs=inputs, reasoning=reasoning)


def execute(ctx: Ctx, action: Action) -> Action:
    if action.status != ActionStatus.APPROVED:
        raise ActionError(f"action {action.id} is {action.status.value}; only approved actions run")
    savepoint = ctx.session.begin_nested()
    try:
        result = handler_for(action.kind).execute(ctx, action)
        savepoint.commit()
    except Exception as e:
        savepoint.rollback()
        action.status = ActionStatus.FAILED
        action.error = f"{type(e).__name__}: {e}"[:2000]
        audit(ctx, "action_failed", action_id=action.id, reasoning=action.error)
        return action
    action.status = ActionStatus.EXECUTED
    action.executed_at = ctx.now
    audit(
        ctx,
        "action_executed",
        action_id=action.id,
        reasoning=result.summary,
        inputs=result.details,
        usage=result.usage,
    )
    return action


def _get(ctx: Ctx, action_id: int) -> Action:
    # Locked until the decision commits: a second one arriving meanwhile (a double click,
    # the web app and Telegram at once) waits, then finds the action already decided.
    action = ctx.session.get(Action, action_id, with_for_update=True, populate_existing=True)
    if action is None:
        raise ActionError(f"no action {action_id}")
    return action
