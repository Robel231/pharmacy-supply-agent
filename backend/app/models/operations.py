"""Recalls, actions and approvals, audit log, jobs, model calls and the local mailbox."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin, fk, str_enum
from app.models.enums import (
    ActionKind,
    ActionStatus,
    ApprovalDecision,
    JobStatus,
    MailDirection,
    PolicyDecision,
    RecallMatchStatus,
    RecallMatchType,
)


class Recall(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "recalls"
    __table_args__ = (UniqueConstraint("tenant_id", "source", "external_id"),)

    source: Mapped[str] = mapped_column(String(32))  # e.g. openfda
    external_id: Mapped[str] = mapped_column(String(64))
    ingredient: Mapped[str] = mapped_column(String(200), index=True)
    product_description: Mapped[str] = mapped_column(Text)
    lot_numbers: Mapped[list[Any]] = mapped_column(default=list)
    classification: Mapped[str] = mapped_column(String(32), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    published_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)


class RecallMatch(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "recall_matches"
    __table_args__ = (UniqueConstraint("recall_id", "batch_id"),)

    recall_id: Mapped[int] = fk("recalls.id")
    batch_id: Mapped[int] = fk("batches.id")
    match_type: Mapped[RecallMatchType] = mapped_column(str_enum(RecallMatchType))
    status: Mapped[RecallMatchStatus] = mapped_column(
        str_enum(RecallMatchStatus), default=RecallMatchStatus.OPEN
    )


class Action(Base, IdMixin, TenantMixin, TimestampMixin):
    """Anything with an outside effect. Executed only by `services/actions.py`, and only
    once the policy engine says `auto` or a person approved it."""

    __tablename__ = "actions"
    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key"),)

    kind: Mapped[ActionKind] = mapped_column(str_enum(ActionKind), index=True)
    status: Mapped[ActionStatus] = mapped_column(
        str_enum(ActionStatus), default=ActionStatus.PROPOSED, index=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    value: Mapped[int] = mapped_column(BigInteger, default=0)  # santim at stake
    policy_decision: Mapped[PolicyDecision | None] = mapped_column(
        str_enum(PolicyDecision), nullable=True
    )
    policy_reasons: Mapped[list[Any]] = mapped_column(default=list)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(64), default="agent")
    executed_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Approval(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "approvals"

    action_id: Mapped[int] = fk("actions.id")
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[ApprovalDecision] = mapped_column(str_enum(ApprovalDecision))
    channel: Mapped[str] = mapped_column(String(16), default="web")
    comment: Mapped[str] = mapped_column(Text, default="")


class AuditLog(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_tenant_created", "tenant_id", "created_at"),)

    action_id: Mapped[int | None] = fk("actions.id", nullable=True)
    event: Mapped[str] = mapped_column(String(64))
    inputs: Mapped[dict[str, Any]] = mapped_column(default=dict)
    reasoning_summary: Mapped[str] = mapped_column(Text, default="")
    tool_calls: Mapped[list[Any]] = mapped_column(default=list)
    policy_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approver_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int] = mapped_column(BigInteger, default=0)


class Job(Base, IdMixin, TenantMixin, TimestampMixin):
    """Postgres-backed queue entry; `idempotency_key` is `tenant:job_name:period`."""

    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("idempotency_key"),
        Index("ix_jobs_status_run_after", "status", "run_after"),
    )

    name: Mapped[str] = mapped_column(String(64))
    period: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[JobStatus] = mapped_column(str_enum(JobStatus), default=JobStatus.QUEUED)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime]
    locked_at: Mapped[datetime | None]
    locked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[datetime | None]


class LLMCall(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "llm_calls"

    model: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(64), index=True)
    prompt_hash: Mapped[str] = mapped_column(String(64), index=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int] = mapped_column(BigInteger, default=0)
    cached: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What the call was for, e.g. "action:12" or "rfq:3", so cost adds up per action.
    ref: Mapped[str] = mapped_column(String(64), default="", index=True)


class LLMCache(Base, IdMixin, TenantMixin, TimestampMixin):
    """Model responses keyed by the hash of the whole request (model, system prompt,
    contents, schema, tools). A repeated request is answered from here at no cost."""

    __tablename__ = "llm_cache"
    __table_args__ = (UniqueConstraint("tenant_id", "prompt_hash"),)

    prompt_hash: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(64))
    response: Mapped[dict[str, Any]] = mapped_column(default=dict)


class SyncState(Base, TimestampMixin):
    """Small per-tenant cursors and markers, e.g. the last mailbox message processed."""

    __tablename__ = "sync_state"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ChatMessage(Base, IdMixin, TenantMixin, TimestampMixin):
    """One turn of a chat with the agent, with the tool calls it made to answer."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_conversation", "tenant_id", "conversation_id"),)

    conversation_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    tool_calls: Mapped[list[Any]] = mapped_column(default=list)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)


class MailboxMessage(Base, IdMixin, TenantMixin, TimestampMixin):
    """The DB-backed mailbox (`LocalMailbox`) that lets the demo run without Google."""

    __tablename__ = "mailbox"
    __table_args__ = (UniqueConstraint("message_id"),)

    mailbox: Mapped[str] = mapped_column(String(254), index=True)
    direction: Mapped[MailDirection] = mapped_column(str_enum(MailDirection))
    from_addr: Mapped[str] = mapped_column(String(254))
    to_addr: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    message_id: Mapped[str] = mapped_column(String(255))
    thread_id: Mapped[str] = mapped_column(String(255), index=True)
    in_reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    read_at: Mapped[datetime | None]
    # What the message is about once threaded, e.g. "rfq:5" or "po:12".
    ref: Mapped[str] = mapped_column(String(64), default="", index=True)
    # How the inbox parser read it (kind and fields), for the order and RFQ timelines.
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
