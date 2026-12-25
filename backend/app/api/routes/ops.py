"""Chat with the agent, the audit log, model usage and cost, settings and jobs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi.sse import EventSourceResponse
from pydantic import TypeAdapter
from sqlalchemy import select

from app.agent.chat import ask
from app.agent.stream import stream_answer
from app.api.deps import CtxDep, DbDep, OpenCtxDep, OwnerDep, UserDep
from app.api.schemas import (
    AuditOut,
    ChatEvent,
    ChatIn,
    ChatMessageOut,
    ChatOut,
    JobOut,
    SettingsIn,
    SettingsOut,
    UsageOut,
    UsageRow,
)
from app.models import AuditLog, ChatMessage, Job, LLMCall, TenantSettings
from app.models.enums import UserRole
from app.services.audit import audit
from app.timeutil import now_utc

router = APIRouter(tags=["agent"])

EVENT: TypeAdapter[ChatEvent] = TypeAdapter(ChatEvent)


@router.post("/chat", response_model=ChatOut)
def chat(body: ChatIn, user: UserDep, ctx: CtxDep) -> ChatOut:
    reply = ask(
        ctx,
        body.message,
        role=UserRole(user.role),
        user_name=user.full_name,
        conversation_id=body.conversation_id,
    )
    return ChatOut.model_validate(reply.as_dict())


def uncompressed(response: Response) -> None:
    """Proxies that compress (the Next server does) would hold small events back."""
    response.headers["Cache-Control"] = "no-transform"


@router.post(
    "/chat/stream", response_class=EventSourceResponse, dependencies=[Depends(uncompressed)]
)
async def chat_stream(
    body: ChatIn, user: UserDep, open_ctx: OpenCtxDep
) -> AsyncIterator[ChatEvent]:
    """The same answer as `POST /chat`, as server-sent events: each tool call when it
    starts and ends, the text while it is written, then `done` with the saved answer.
    Send your own `conversation_id` to find the answer again if the connection drops."""
    async for event in stream_answer(
        open_ctx,
        body.message,
        role=UserRole(user.role),
        user_name=user.full_name,
        conversation_id=body.conversation_id or uuid.uuid4().hex,
    ):
        yield EVENT.validate_python(event)


@router.get("/chat/{conversation_id}", response_model=list[ChatMessageOut])
def chat_history(conversation_id: str, user: UserDep, session: DbDep) -> list[ChatMessage]:
    q = select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
    if user.role != UserRole.OWNER:
        q = q.where(ChatMessage.user_id == user.user_id)
    return list(session.scalars(q.order_by(ChatMessage.id)))


@router.get("/audit", response_model=list[AuditOut])
def audit_log(
    user: OwnerDep,
    session: DbDep,
    event: str | None = Query(default=None, max_length=64),
    action_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[AuditLog]:
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if event:
        q = q.where(AuditLog.event == event)
    if action_id is not None:
        q = q.where(AuditLog.action_id == action_id)
    return list(session.scalars(q))


@router.get("/llm/usage", response_model=UsageOut)
def llm_usage(
    user: OwnerDep, session: DbDep, days: int = Query(default=7, ge=1, le=90)
) -> UsageOut:
    """Model calls, tokens and estimated cost per purpose and model."""
    since = now_utc() - timedelta(days=days)
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for c in session.scalars(select(LLMCall).where(LLMCall.created_at >= since)):
        r = rows.setdefault(
            (c.purpose, c.model),
            {
                "purpose": c.purpose,
                "model": c.model,
                "calls": 0,
                "cached_calls": 0,
                "errors": 0,
                "tokens_in": 0,
                "tokens_out": 0,
                "micros": 0,
                "latency": 0,
            },
        )
        r["calls"] += 1
        r["cached_calls"] += int(c.cached)
        r["errors"] += int(c.error is not None)
        r["tokens_in"] += c.tokens_in
        r["tokens_out"] += c.tokens_out
        r["micros"] += c.cost_usd_micros
        r["latency"] += c.latency_ms
    out = [
        UsageRow(
            purpose=r["purpose"],
            model=r["model"],
            calls=r["calls"],
            cached_calls=r["cached_calls"],
            errors=r["errors"],
            tokens_in=r["tokens_in"],
            tokens_out=r["tokens_out"],
            cost_usd=r["micros"] / 1e6,
            latency_ms_mean=r["latency"] / r["calls"],
        )
        for r in sorted(rows.values(), key=lambda r: -r["micros"])
    ]
    return UsageOut(
        days=days,
        calls=sum(r.calls for r in out),
        tokens_in=sum(r.tokens_in for r in out),
        tokens_out=sum(r.tokens_out for r in out),
        cost_usd=sum(r.cost_usd for r in out),
        rows=out,
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings_(user: OwnerDep, session: DbDep) -> TenantSettings:
    s = session.get(TenantSettings, user.tenant_id)
    assert s is not None
    return s


@router.put("/settings", response_model=SettingsOut)
def put_settings(body: SettingsIn, user: OwnerDep, ctx: CtxDep) -> TenantSettings:
    s = ctx.settings
    changed = body.model_dump(exclude_none=True)
    before = {k: getattr(s, k) for k in changed}
    for k, v in changed.items():
        setattr(s, k, v)
    audit(
        ctx,
        "settings_changed",
        inputs={"before": before, "after": changed},
        approver_id=user.user_id,
    )
    ctx.session.flush()
    return s


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(
    user: OwnerDep, session: DbDep, limit: int = Query(default=50, ge=1, le=500)
) -> list[Job]:
    return list(session.scalars(select(Job).order_by(Job.id.desc()).limit(limit)))
