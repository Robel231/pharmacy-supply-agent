"""Database engine and tenant-scoped sessions.

Every query against tenant-owned data runs inside `tenant_session(tenant_id)`, which
opens a transaction and sets `app.tenant_id` with `SET LOCAL` semantics
(`set_config(..., is_local => true)`). The row-level security policies created by the
migrations compare each row's `tenant_id` with that setting, so a session can neither
read nor write another tenant's rows, even if a query forgets a `WHERE tenant_id`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


@lru_cache
def _engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, future=True)


def get_engine(url: str | None = None) -> Engine:
    return _engine_for(url or get_settings().database_url)


def set_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """Scope the current transaction to one tenant (transaction-local)."""
    session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


@contextmanager
def tenant_session(tenant_id: uuid.UUID, engine: Engine | None = None) -> Iterator[Session]:
    """A session in one transaction, scoped to `tenant_id`; commits on success."""
    factory = sessionmaker(bind=engine or get_engine(), expire_on_commit=False)
    with factory() as session, session.begin():
        set_tenant(session, tenant_id)
        yield session
