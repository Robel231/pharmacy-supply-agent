"""FastAPI application. Phase 1 exposes only the health check; the versioned API
(`/api/v1`) arrives with the agents and the web app."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_engine

app = FastAPI(title="Pharmacy Supply Agent", version="0.1.0")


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
