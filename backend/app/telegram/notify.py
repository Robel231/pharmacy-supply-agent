"""The morning push: after the `morning_plan` job, every linked user gets their briefing,
and the owner one message per action awaiting approval, with Approve / Reject / Why buttons.

Runs inside the job (its context and session). A failure here never fails the job: the plan
is the work, the message is a courtesy. A marker per (day, user) in `sync_state`, written in
its own transaction before sending, keeps a job retry or a second run on the same day from
sending the briefing twice."""

from __future__ import annotations

import logging

from sqlalchemy import Engine, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import get_settings
from app.db import get_engine, tenant_session
from app.models import PlanRun, SyncState, User
from app.models.enums import UserRole
from app.services.auth import AuthUser
from app.services.context import Ctx
from app.telegram import content
from app.telegram.transport import BotApiTransport, Transport

log = logging.getLogger(__name__)


def _claim(engine: Engine, ctx: Ctx, key: str) -> bool:
    with tenant_session(ctx.tenant_id, engine) as s:
        got = s.execute(
            pg_insert(SyncState)
            .values(tenant_id=ctx.tenant_id, key=key, value={"at": ctx.now.isoformat()})
            .on_conflict_do_nothing()
            .returning(SyncState.key)
        ).scalar_one_or_none()
    return got is not None


def _release(engine: Engine, ctx: Ctx, key: str) -> None:
    with tenant_session(ctx.tenant_id, engine) as s:
        s.execute(delete(SyncState).where(SyncState.key == key))


def send_morning(ctx: Ctx, run: PlanRun, transport: Transport, engine: Engine | None = None) -> int:
    """Send the briefings (and the owner's approval cards). Returns users messaged."""
    eng = engine or get_engine()
    users = list(
        ctx.session.scalars(
            select(User).where(User.telegram_chat_id.is_not(None), User.is_active.is_(True))
        )
    )
    sent = 0
    for u in users:
        key = f"telegram_morning:{run.plan_date.isoformat()}:{u.id}"
        if not _claim(eng, ctx, key):
            continue
        auth = AuthUser(u.id, u.tenant_id, u.role.value, u.branch_id, u.full_name, u.email)
        chat = str(u.telegram_chat_id)
        try:
            transport.send_message(chat, content.briefing_text(run, auth))
            if u.role == UserRole.OWNER:
                waiting = content.pending_actions(ctx.session)
                for a in waiting[: content.MAX_PENDING]:
                    transport.send_message(
                        chat, content.action_text(a), content.approval_buttons(a.id)
                    )
                if len(waiting) > content.MAX_PENDING:
                    transport.send_message(
                        chat, f"{len(waiting) - content.MAX_PENDING} more waiting: /pending"
                    )
            sent += 1
        except Exception:
            log.exception("morning message to user %s failed", u.id)
            _release(eng, ctx, key)
    return sent


def after_morning_plan(ctx: Ctx, run: PlanRun) -> int:
    """Job hook: does nothing unless a bot token is configured."""
    token = get_settings().telegram_bot_token
    if not token:
        return 0
    try:
        return send_morning(ctx, run, BotApiTransport(token))
    except Exception:
        log.exception("telegram morning push failed")
        return 0
