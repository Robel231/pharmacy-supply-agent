"""Login: find a user by email before the tenant is known, then check the password.

Row-level security hides `users` until `app.tenant_id` is set, and the tenant is what
login is trying to find out. `app_auth_lookup(email)` is a SECURITY DEFINER function
(migration 0002) that returns that one user's row and nothing else; everything after
login runs in a tenant-scoped session."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from sqlalchemy import Engine, text

from app.config import get_settings
from app.db import get_engine
from app.security import hash_password, sign_token, verify_password, verify_token

# Verified when the email is unknown, so a miss takes as long as a wrong password.
_DUMMY_HASH = hash_password("not-a-real-password", salt=b"\0" * 16)


@dataclass(frozen=True)
class AuthUser:
    user_id: int
    tenant_id: uuid.UUID
    role: str
    branch_id: int | None
    full_name: str
    email: str


def authenticate(email: str, password: str, engine: Engine | None = None) -> AuthUser | None:
    with (engine or get_engine()).connect() as conn:
        row = conn.execute(
            text("SELECT * FROM app_auth_lookup(:email)"), {"email": email.strip()}
        ).first()
    if row is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row.password_hash) or not row.is_active:
        return None
    return AuthUser(
        user_id=row.user_id,
        tenant_id=row.tenant_id,
        role=row.role,
        branch_id=row.branch_id,
        full_name=row.full_name,
        email=email.strip().lower(),
    )


def issue_session(user: AuthUser, *, now: float | None = None) -> str:
    s = get_settings()
    issued = time.time() if now is None else now
    return sign_token(
        {
            "u": user.user_id,
            "t": str(user.tenant_id),
            "r": user.role,
            "b": user.branch_id,
            "n": user.full_name,
            "e": user.email,
            "exp": int(issued + s.session_max_age_s),
        },
        s.session_secret,
    )


def read_session(token: str) -> AuthUser | None:
    payload = verify_token(token, get_settings().session_secret)
    if payload is None:
        return None
    try:
        return AuthUser(
            user_id=int(payload["u"]),
            tenant_id=uuid.UUID(str(payload["t"])),
            role=str(payload["r"]),
            branch_id=int(payload["b"]) if payload.get("b") is not None else None,
            full_name=str(payload.get("n", "")),
            email=str(payload.get("e", "")),
        )
    except (KeyError, ValueError):
        return None


def tenant_ids(engine: Engine | None = None) -> list[uuid.UUID]:
    """Every tenant, for the scheduler that enqueues one job per tenant."""
    with (engine or get_engine()).connect() as conn:
        return [r[0] for r in conn.execute(text("SELECT * FROM app_tenant_ids()"))]
