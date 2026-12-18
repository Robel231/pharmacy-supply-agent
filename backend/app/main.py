"""FastAPI application: the versioned API under `/api/v1`, the scheduler entry points
under `/internal`, and the health check."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api import internal_router, v1
from app.config import get_settings
from app.db import get_engine

app = FastAPI(title="Pharmacy Supply Agent", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(v1)
app.include_router(internal_router)


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unreachable"]


@app.get("/healthz", response_model=Health, tags=["ops"])
def healthz() -> Health:
    """Liveness plus a database round trip."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return Health(status="degraded", database="unreachable")
    return Health(status="ok", database="ok")
