"""Demo prep for recalls: plant batches that carry the lot numbers of a real, recent
openFDA recall, then run the recall check so the demo shows a hit.

The recall is D-0197-2027 (FDA report date 2026-12-09): pantoprazole sodium 40 mg
delayed-release tablets, lots 26020106, 26020107, 26030140, 26030141. Two branches
get a batch of lot 26030140 (one of them under the look-alike spelling "26O30140", as
a hand-typed lot would read), and one branch a batch of an unaffected lot, so the demo
shows a lot-level match, a near match and stock that is left alone.

    uv run python -m app.demo.recall_prep [--tenant selam] [--live]

By default the openFDA answer is replayed from `tests/fixtures/openfda_enforcement.json`
(recorded from the live API), so the demo works offline; `--live` asks openFDA.
Idempotent: planted batches are found by lot and not added twice.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from app.adapters.fda import EnforcementRecord, FakeRecallSource, OpenFDAClient, RecallSource
from app.db import tenant_session
from app.models import Batch, Branch, Product, Supplier
from app.models.enums import BatchStatus
from app.services.context import Ctx, make_ctx
from app.services.recalls import PollReport, poll_recalls
from app.tenancy import tenant_id_for

FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "openfda_enforcement.json"
RECALL_SINCE = date(2026, 12, 1)
PLANTED = (("26030140", 24), ("26O30140", 12), ("25110902", 30))  # lot, units (last: unaffected)
EXPIRY = date(2028, 2, 29)


def recorded_source() -> RecallSource:
    """Every record in the recorded openFDA answers, filtered like the live API."""
    data = json.loads(FIXTURE.read_text())
    records: dict[str, EnforcementRecord] = {}
    for x in data["exchanges"]:
        for r in (x.get("body") or {}).get("results", []):
            rec = EnforcementRecord.from_api(r)
            records[rec.external_id] = rec
    return FakeRecallSource(list(records.values()))


def plant(ctx: Ctx) -> list[int]:
    product = ctx.session.scalar(
        select(Product).where(Product.generic_name.ilike("pantoprazole%")).order_by(Product.id)
    )
    if product is None:
        raise LookupError("no pantoprazole product in the catalogue")
    branches = list(ctx.session.scalars(select(Branch).order_by(Branch.id)))
    supplier = ctx.session.scalar(select(Supplier).order_by(Supplier.id))
    ids: list[int] = []
    for (lot, qty), branch in zip(PLANTED, branches, strict=False):
        existing = ctx.session.scalar(
            select(Batch).where(Batch.lot_number == lot, Batch.product_id == product.id)
        )
        if existing is not None:
            ids.append(existing.id)
            continue
        b = Batch(
            tenant_id=ctx.tenant_id,
            product_id=product.id,
            branch_id=branch.id,
            supplier_id=supplier.id if supplier else None,
            lot_number=lot,
            expiry_date=EXPIRY,
            qty=qty,
            unit_cost=product.unit_cost,
            received_at=datetime.combine(RECALL_SINCE - timedelta(days=40), datetime.min.time()),
            status=BatchStatus.AVAILABLE,
            created_at=ctx.now,
        )
        ctx.session.add(b)
        ctx.session.flush()
        ids.append(b.id)
    return ids


def prepare(ctx: Ctx, source: RecallSource | None = None) -> tuple[list[int], PollReport]:
    batch_ids = plant(ctx)
    report = poll_recalls(
        ctx, source or recorded_source(), since=RECALL_SINCE, terms=["pantoprazole"]
    )
    return batch_ids, report


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--tenant", default="selam")
    p.add_argument("--live", action="store_true", help="ask openFDA instead of the recording")
    args = p.parse_args(argv)
    with tenant_session(tenant_id_for(args.tenant)) as session:
        ctx = make_ctx(session, actor="system")
        ids, r = prepare(ctx, OpenFDAClient() if args.live else None)
    print(f"planted batches {ids}")
    print(
        f"recalls fetched {r.fetched}, new {r.new_recalls}, matched batches "
        f"{r.matched_batches}, quarantined {r.quarantined}, for review {r.to_review}, "
        f"returns drafted {r.returns_drafted}"
    )
    for e in r.errors:
        print("error:", e)


if __name__ == "__main__":
    main()
