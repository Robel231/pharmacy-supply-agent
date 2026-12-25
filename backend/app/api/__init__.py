"""The HTTP API: `/api/v1` for the web app, `/internal` for schedulers."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import actions, auth, internal, inventory, ops, phase3, plan, procurement

v1 = APIRouter(prefix="/api/v1")
for r in (
    auth.router,
    plan.router,
    actions.router,
    procurement.router,
    ops.router,
    phase3.router,
    inventory.router,
):
    v1.include_router(r)

internal_router = internal.router
