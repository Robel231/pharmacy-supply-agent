"""Actions waiting for a decision, and approving or rejecting them (owner only). The
policy engine re-checks the hard rules at approval; a forbidden action stays
forbidden whoever approves it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.api.deps import CtxDep, DbDep, OwnerDep
from app.api.schemas import ActionDetail, ActionOut, ApprovalOut, AuditOut, DecisionIn
from app.models import Action, Approval, AuditLog
from app.models.enums import ActionKind, ActionStatus
from app.services import actions as actions_service

router = APIRouter(prefix="/actions", tags=["actions"])


@router.get("", response_model=list[ActionOut])
def list_actions(
    session: DbDep,
    status_: Annotated[ActionStatus | None, Query(alias="status")] = None,
    kind: ActionKind | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[Action]:
    q = select(Action).order_by(Action.id.desc()).limit(limit)
    if status_ is not None:
        q = q.where(Action.status == status_)
    if kind is not None:
        q = q.where(Action.kind == kind)
    return list(session.scalars(q))


@router.get("/{action_id}", response_model=ActionDetail)
def get_action(action_id: int, session: DbDep) -> ActionDetail:
    a = session.get(Action, action_id)
    if a is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such action")
    approvals = session.scalars(
        select(Approval).where(Approval.action_id == a.id).order_by(Approval.id)
    )
    audit = session.scalars(
        select(AuditLog).where(AuditLog.action_id == a.id).order_by(AuditLog.id)
    )
    return ActionDetail.model_validate(
        {
            **ActionOut.model_validate(a).model_dump(),
            "approvals": [ApprovalOut.model_validate(x) for x in approvals],
            "audit": [AuditOut.model_validate(x) for x in audit],
        }
    )


@router.post("/{action_id}/approve", response_model=ActionOut)
def approve(action_id: int, body: DecisionIn, user: OwnerDep, ctx: CtxDep) -> Action:
    if ctx.session.get(Action, action_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such action")
    try:
        a = actions_service.approve(
            ctx, action_id, user_id=user.user_id, channel="web", comment=body.comment
        )
    except actions_service.ActionError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    ctx.session.flush()
    return a


@router.post("/{action_id}/reject", response_model=ActionOut)
def reject(action_id: int, body: DecisionIn, user: OwnerDep, ctx: CtxDep) -> Action:
    if ctx.session.get(Action, action_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such action")
    try:
        a = actions_service.reject(
            ctx, action_id, user_id=user.user_id, channel="web", comment=body.comment
        )
    except actions_service.ActionError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    ctx.session.flush()
    return a
