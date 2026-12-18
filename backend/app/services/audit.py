"""The audit log: for every action and decision, what the agent saw, its reasoning, the
tools it called, the policy decision, who approved, and the tokens it cost."""

from __future__ import annotations

from typing import Any

from app.adapters.llm import Usage
from app.models import AuditLog
from app.services.context import Ctx


def audit(
    ctx: Ctx,
    event: str,
    *,
    action_id: int | None = None,
    inputs: dict[str, Any] | None = None,
    reasoning: str = "",
    tool_calls: list[Any] | None = None,
    policy_decision: str | None = None,
    approver_id: int | None = None,
    usage: Usage | None = None,
) -> AuditLog:
    row = AuditLog(
        tenant_id=ctx.tenant_id,
        action_id=action_id,
        event=event,
        inputs={"actor": ctx.actor, **(inputs or {})},
        reasoning_summary=reasoning,
        tool_calls=tool_calls or [],
        policy_decision=policy_decision,
        approver_id=approver_id,
        tokens_in=usage.tokens_in if usage else 0,
        tokens_out=usage.tokens_out if usage else 0,
        cost_usd_micros=usage.cost_usd_micros if usage else 0,
        created_at=ctx.now,
    )
    ctx.session.add(row)
    ctx.session.flush()
    return row
