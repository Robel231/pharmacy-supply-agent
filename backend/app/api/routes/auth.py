"""Sign in with email and password; the session is a signed, httpOnly cookie."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status

from app.api.deps import COOKIE, DbDep, EngineDep, UserDep
from app.api.schemas import LoginIn, Me
from app.config import get_settings
from app.db import tenant_session
from app.models import Branch, Tenant
from app.models.enums import UserRole
from app.services.auth import AuthUser, authenticate, issue_session

router = APIRouter(prefix="/auth", tags=["auth"])


def me_of(user: AuthUser, tenant_name: str, branch_name: str | None) -> Me:
    return Me(
        user_id=user.user_id,
        tenant_id=str(user.tenant_id),
        tenant_name=tenant_name,
        full_name=user.full_name,
        email=user.email,
        role=UserRole(user.role),
        branch_id=user.branch_id,
        branch_name=branch_name,
    )


@router.post("/login", response_model=Me)
def login(body: LoginIn, response: Response, eng: EngineDep) -> Me:
    user = authenticate(body.email, body.password, eng)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    s = get_settings()
    response.set_cookie(
        COOKIE,
        issue_session(user),
        max_age=s.session_max_age_s,
        httponly=True,
        secure=s.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    with tenant_session(user.tenant_id, eng) as session:
        tenant = session.get(Tenant, user.tenant_id)
        branch = session.get(Branch, user.branch_id) if user.branch_id else None
        return me_of(user, tenant.name if tenant else "", branch.name if branch else None)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> Response:
    response.delete_cookie(COOKIE, path="/")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=Me)
def me(user: UserDep, session: DbDep) -> Me:
    tenant = session.get(Tenant, user.tenant_id)
    branch = session.get(Branch, user.branch_id) if user.branch_id else None
    return me_of(user, tenant.name if tenant else "", branch.name if branch else None)
