"""The job worker: `python -m app.worker`.

    python -m app.worker                 # run jobs as they come (poll every 2 s)
    python -m app.worker --schedule      # ...and enqueue the three schedules itself
    python -m app.worker --once          # run what is due now, then exit

In production the schedules come from outside (`POST /internal/jobs/{name}` with
`X-Job-Secret`, e.g. from a cron service); in local development `--schedule` enqueues
`morning_plan` from 06:00, `hourly_sweep` every hour and `nightly` from 02:00 Addis
Ababa time. Idempotency keys make repeated enqueues harmless.

Supplier replies do not wait for a schedule: delivering a message queues `process_inbox`.
With `--schedule` the worker also looks once a minute for unread mail and queues the same
job, which covers a missed trigger and mailboxes that cannot call us (Gmail).
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import time
import uuid
from datetime import datetime

from sqlalchemy import Engine

from app.db import get_engine, tenant_session
from app.services import inbox, jobs
from app.services.auth import tenant_ids
from app.timeutil import EAT, now_utc

log = logging.getLogger("app.worker")

MORNING_HOUR = 6
NIGHTLY_HOUR = 2


def due_schedules(now: datetime) -> list[str]:
    """Jobs the local scheduler should (re-)enqueue at `now`; keys dedupe them."""
    hour = now.astimezone(EAT).hour
    names = ["hourly_sweep"]
    if hour >= MORNING_HOUR:
        names.append("morning_plan")
    if hour >= NIGHTLY_HOUR:
        names.append("nightly")
    return names


def schedule_tick(engine: Engine, now: datetime | None = None) -> None:
    at = now or now_utc()
    for name in due_schedules(at):
        jobs.enqueue_all(engine, name, now=at)
    inbox_tick(engine, at)


def inbox_tick(engine: Engine, now: datetime) -> list[uuid.UUID]:
    """The inbox safety net: queue `process_inbox` for every tenant with mail to read."""
    queued = []
    for tid in tenant_ids(engine):
        with tenant_session(tid, engine) as s:
            if inbox.needs_check(s) and jobs.enqueue(s, tid, "process_inbox", now=now):
                queued.append(tid)
    return queued


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.worker")
    ap.add_argument("--once", action="store_true", help="run due jobs, then exit")
    ap.add_argument("--schedule", action="store_true", help="also enqueue the schedules")
    ap.add_argument("--poll", type=float, default=2.0, help="seconds between polls")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    engine = get_engine()
    worker = f"{socket.gethostname()}:{os.getpid()}"
    last_tick = 0.0
    log.info("worker %s started", worker)
    while True:
        if args.schedule and time.monotonic() - last_tick >= 60:
            schedule_tick(engine)
            last_tick = time.monotonic()
        ran = jobs.drain(engine, worker)
        for st in ran:
            log.info("job finished: %s", st.value)
        if args.once:
            return
        if not ran:
            time.sleep(args.poll)


if __name__ == "__main__":
    main()
