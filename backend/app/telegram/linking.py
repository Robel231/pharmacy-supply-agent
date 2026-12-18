"""Binding a Telegram chat to a user.

- `python -m app.telegram link --email ...` makes a one-time token and prints
  `https://t.me/<bot>?start=<token>`; the user opens it and Telegram sends `/start <token>`.
- The token is `<tenant id as 32 hex><16 random url-safe characters>` (48 characters, inside
  Telegram's 64 for deep-link parameters). Only its SHA-256 is stored, in `sync_state`
  under the tenant (key `telegram_link:<hash>`), so no migration is needed and a database
  read does not reveal a usable token. It works once and expires after 30 minutes.
- `users` is hidden by row-level security until a tenant is set, and there is no
  cross-tenant lookup by chat id, so `resolve_chat` opens each tenant in turn. That is
  fine for a handful of pharmacies; at scale a SECURITY DEFINER lookup (a migration) is
  the replacement.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import get_engine, tenant_session
from app.models import SyncState, User
from app.services.auth import AuthUser, tenant_ids
from app.timeutil import now_utc

TOKEN_TTL = timedelta(minutes=30)
KEY_PREFIX = "telegram_link:"


class LinkError(RuntimeError):
    pass


def _key(token: str) -> str:
    return KEY_PREFIX + hashlib.sha256(token.encode()).hexdigest()


def _auth_user(u: User) -> AuthUser:
    return AuthUser(
        user_id=u.id,
        tenant_id=u.tenant_id,
        role=u.role.value,
        branch_id=u.branch_id,
        full_name=u.full_name,
        email=u.email,
    )


def create_link_token(email: str, engine: Engine | None = None, now: datetime | None = None) -> str:
    """A one-time token for the user with this email (any role)."""
    eng = engine or get_engine()
    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM app_auth_lookup(:email)"), {"email": email.strip()}
        ).first()
    if row is None or not row.is_active:
        raise LinkError(f"no active user with the email {email}")
    at = now or now_utc()
    token: str = row.tenant_id.hex + secrets.token_urlsafe(12)
    with tenant_session(row.tenant_id, eng) as s:
        s.execute(
            pg_insert(SyncState).values(
                tenant_id=row.tenant_id,
                key=_key(token),
                value={"user_id": row.user_id, "expires_at": (at + TOKEN_TTL).isoformat()},
            )
        )
    return token


def deep_link(bot_username: str, token: str) -> str:
    return f"https://t.me/{bot_username.lstrip('@')}?start={token}"


def redeem(
    token: str, chat_id: str, engine: Engine | None = None, now: datetime | None = None
) -> AuthUser | None:
    """Bind `chat_id` to the token's user and burn the token. None when the token is
    unknown, used, expired, or its user is gone or inactive."""
    eng = engine or get_engine()
    at = now or now_utc()
    token = token.strip()
    try:
        tid = uuid.UUID(hex=token[:32])
    except ValueError:
        return None
    with tenant_session(tid, eng) as s:
        row = s.get(SyncState, (tid, _key(token)))
        if row is None:
            return None
        info = dict(row.value)
        s.delete(row)  # single use, even when expired
        if datetime.fromisoformat(info["expires_at"]) < at:
            return None
        user = s.get(User, int(info["user_id"]))
        if user is None or not user.is_active:
            return None
        user.telegram_chat_id = str(chat_id)
        bound = _auth_user(user)
    # Anyone else (in any tenant) who held this chat loses it: one chat, one user.
    unlink_chat(chat_id, eng, keep=bound)
    return bound


def unlink_chat(chat_id: str, engine: Engine | None = None, keep: AuthUser | None = None) -> None:
    eng = engine or get_engine()
    for tid in tenant_ids(eng):
        with tenant_session(tid, eng) as s:
            for u in s.scalars(select(User).where(User.telegram_chat_id == str(chat_id))):
                if keep is None or (u.tenant_id, u.id) != (keep.tenant_id, keep.user_id):
                    u.telegram_chat_id = None


def resolve_chat(chat_id: str, engine: Engine | None = None) -> AuthUser | None:
    """Who is behind this chat? Looked up fresh on every update, so a deactivated user
    or a changed role takes effect at once."""
    eng = engine or get_engine()
    for tid in tenant_ids(eng):
        with tenant_session(tid, eng) as s:
            u = s.scalar(
                select(User).where(User.telegram_chat_id == str(chat_id), User.is_active.is_(True))
            )
            if u is not None:
                return _auth_user(u)
    return None
