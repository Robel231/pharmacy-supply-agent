"""Run the supplier simulator against LocalMailbox.

    python -m app.simulator --once                 # answer what is due, then exit
    python -m app.simulator --interval 10 --delay 5
    python -m app.simulator --tenant selam --silent sales@meridian-pharma.example

`--delay` is the base reply delay in seconds (each persona multiplies it: the slow
wholesaler takes 3x, the reliable one half); 0 answers at once. `--silent` makes a
supplier never answer, to see follow-ups and re-planning.
"""

from __future__ import annotations

import argparse
import logging
import time
import uuid

from sqlalchemy import Engine, select

from app.adapters.llm import LLM
from app.db import get_engine, tenant_session
from app.models import Supplier
from app.services.auth import tenant_ids
from app.services.context import make_ctx
from app.simulator.engine import SimConfig, run_once, simulator_llm
from app.tenancy import tenant_id_for

log = logging.getLogger("app.simulator")


def answer_tenant(engine: Engine, tid: uuid.UUID, cfg: SimConfig, llm: LLM) -> None:
    """One transaction per supplier, so each reply arrives when it is written rather than
    all together, and one that fails is tried again next round without losing the others."""
    with tenant_session(tid, engine) as s:
        q = select(Supplier.id).where(Supplier.is_active).order_by(Supplier.id)
        supplier_ids = list(s.scalars(q))
    for sid in supplier_ids:
        try:
            with tenant_session(tid, engine) as s:
                ctx = make_ctx(s, actor="simulator")
                for line in run_once(ctx, cfg, llm, supplier_id=sid):
                    log.info(line)
        except Exception:
            log.exception("supplier %s could not answer; trying again next round", sid)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m app.simulator")
    ap.add_argument("--tenant", help="tenant slug (default: every tenant)")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=float, default=15.0, help="seconds between rounds")
    ap.add_argument("--delay", type=float, default=60.0, help="base reply delay, seconds")
    ap.add_argument("--silent", action="append", default=[], help="supplier email to mute")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    engine = get_engine()
    cfg = SimConfig(base_delay_s=args.delay, silent=frozenset(e.lower() for e in args.silent))
    llm = simulator_llm()
    while True:
        tids = [tenant_id_for(args.tenant)] if args.tenant else tenant_ids(engine)
        for tid in tids:
            answer_tenant(engine, tid, cfg, llm)
        if args.once:
            return
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
