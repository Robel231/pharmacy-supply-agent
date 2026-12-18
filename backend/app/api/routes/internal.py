"""Scheduled entry points: `POST /internal/jobs/{name}` with the `X-Job-Secret` header
queues the job for every tenant (idempotent per tenant and period). With
`drain=true` the request also runs due jobs before returning, for hosts where no
worker process runs (a cron service calling this endpoint is then the whole
scheduler)."""

from __future__ import annotations

import hmac
import os
import socket
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, status

from app.api.deps import EngineDep
from app.api.schemas import EnqueueOut
from app.config import get_settings
from app.services import jobs

router = APIRouter(prefix="/internal", tags=["internal"])

JobName = Literal["morning_plan", "hourly_sweep", "nightly"]


@router.post("/jobs/{name}", response_model=EnqueueOut)
def run_job(
    name: JobName,
    eng: EngineDep,
    x_job_secret: Annotated[str, Header()] = "",
    drain: bool = Query(default=False),
    max_jobs: int = Query(default=20, ge=1, le=200),
) -> EnqueueOut:
    expected = get_settings().job_secret
    if not x_job_secret or not hmac.compare_digest(x_job_secret, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad job secret")
    enqueued = jobs.enqueue_all(eng, name)
    ran = jobs.drain(eng, f"http:{socket.gethostname()}:{os.getpid()}", max_jobs) if drain else []
    return EnqueueOut(name=name, enqueued=enqueued, ran=ran)
