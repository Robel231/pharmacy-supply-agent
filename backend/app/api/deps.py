"""Request dependencies: the signed session cookie, a tenant-scoped database session
per request (row-level security on), roles, and the agent context."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.agent.stream import OpenCtx
from app.db import get_engine, tenant_session
from app.models.enums import UserRole
from app.services.auth import AuthUser, read_session
from app.services.context import Ctx, make_ctx

COOKIE = "psa_session"


def engine() -> Engine:
    """The application-role engine (tests override this dependency)."""
    return get_engine()


EngineDep = Annotated[Engine, Depends(engine)]


def current_user(request: Request) -> AuthUser:
    token = request.cookies.get(COOKIE)
    user = read_session(token) if token else None
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return user


UserDep = Annotated[AuthUser, Depends(current_user)]


def owner(user: UserDep) -> AuthUser:
    if user.role != UserRole.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can do this")
    return user


OwnerDep = Annotated[AuthUser, Depends(owner)]


def db(user: UserDep, eng: EngineDep) -> Iterator[Session]:
    """One transaction per request, scoped to the user's tenant; commits on success."""
    with tenant_session(user.tenant_id, eng) as s:
        yield s


DbDep = Annotated[Session, Depends(db)]


def ctx(session: DbDep, user: UserDep) -> Ctx:
    return make_ctx(session, actor=f"user:{user.user_id}", user_id=user.user_id)


CtxDep = Annotated[Ctx, Depends(ctx)]


def ctx_opener(user: UserDep, eng: EngineDep) -> OpenCtx:
    """For work that outlives the request handler (the chat stream): opens its own
    transaction instead of borrowing the request's."""

    @contextmanager
    def open_ctx() -> Iterator[Ctx]:
        with tenant_session(user.tenant_id, eng) as s:
            yield make_ctx(s, actor=f"user:{user.user_id}", user_id=user.user_id)

    return open_ctx


OpenCtxDep = Annotated[OpenCtx, Depends(ctx_opener)]
