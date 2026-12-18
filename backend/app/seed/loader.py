"""Write generated seed data to the database, as the restricted application role.

The seed goes through `tenant_session`, so it is itself subject to row-level security:
it scopes the transaction to the demo tenant (whose id is derived from its slug, so
re-seeding replaces the same tenant), deletes that tenant (everything cascades), and
inserts it again."""

from __future__ import annotations

import random
import uuid
from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, delete, insert, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import tenant_session
from app.models import (
    Batch,
    Branch,
    CalendarEvent,
    POEvent,
    POLine,
    Product,
    ProductAlias,
    PurchaseOrder,
    Sale,
    Supplier,
    SupplierDelivery,
    SupplierProduct,
    Tenant,
    TenantSettings,
    User,
    WeatherDaily,
)
from app.models.enums import POStatus, UserRole
from app.security import hash_password
from app.seed.generator import SeedData
from app.tenancy import tenant_id_for
from app.timeutil import at_eat

CHUNK = 5000


def _insert_returning(session: Session, model: Any, rows: Sequence[dict[str, Any]]) -> list[int]:
    if not rows:
        return []
    result = session.execute(
        insert(model).returning(model.id, sort_by_parameter_order=True), list(rows)
    )
    return [r[0] for r in result]


def _insert(session: Session, model: Any, rows: Iterable[dict[str, Any]]) -> int:
    buf: list[dict[str, Any]] = []
    n = 0
    for row in rows:
        buf.append(row)
        if len(buf) >= CHUNK:
            session.execute(insert(model), buf)
            n += len(buf)
            buf = []
    if buf:
        session.execute(insert(model), buf)
        n += len(buf)
    return n


def _insert_unnest(
    session: Session,
    table: str,
    columns: Sequence[tuple[str, str]],
    rows: Iterable[tuple[Any, ...]],
) -> int:
    """Bulk insert with `INSERT … SELECT FROM unnest(array, …)`: one statement per chunk
    of 20,000 rows. (COPY is not available to a role subject to row-level security.)"""
    names = ", ".join(c for c, _ in columns)
    arrays = ", ".join(f"CAST(:c{i} AS {t}[])" for i, (_, t) in enumerate(columns))
    stmt = text(f"INSERT INTO {table} ({names}) SELECT * FROM unnest({arrays})")
    n = 0
    buf: list[tuple[Any, ...]] = []

    def flush() -> None:
        cols = list(zip(*buf, strict=True))
        session.execute(stmt, {f"c{i}": list(col) for i, col in enumerate(cols)})

    for row in rows:
        buf.append(row)
        if len(buf) >= 20_000:
            flush()
            n += len(buf)
            buf = []
    if buf:
        flush()
        n += len(buf)
    return n


STALE_PRICE_SHARE = 0.15


def price_age_days(product_key: int) -> int:
    """How old every supplier's price list for a product is at the end of the history:
    20 days for most; 60-110 days for about 15% of products (deterministic per
    product), whose prices the sourcing agent should refresh with an RFQ."""
    rng = random.Random(f"price-age:{product_key}")
    return rng.randint(60, 110) if rng.random() < STALE_PRICE_SHARE else 20


def load(
    data: SeedData,
    *,
    slug: str = "selam",
    name: str = "Selam Pharmacy",
    engine: Engine | None = None,
    weekly_budget_etb: int = 60_000,
    autonomy_level: int = 1,
    password_hash_cache: dict[str, str] | None = None,
) -> tuple[uuid.UUID, dict[str, int]]:
    """Replace the tenant `slug` with `data`. Returns the tenant id and row counts."""
    settings = get_settings()
    tid = tenant_id_for(slug)
    counts: dict[str, int] = {}
    hashes = password_hash_cache if password_hash_cache is not None else {}

    def pw(password: str) -> str:
        if password not in hashes:
            hashes[password] = hash_password(password)
        return hashes[password]

    with tenant_session(tid, engine) as s:
        s.execute(delete(Tenant).where(Tenant.id == tid))
        s.execute(insert(Tenant).values(id=tid, name=name, slug=slug))
        s.execute(
            insert(TenantSettings).values(
                tenant_id=tid,
                weekly_budget=weekly_budget_etb * 100,
                autonomy_level=autonomy_level,
                mail_from=f"procurement@{slug}.example",
            )
        )

        branch_ids = _insert_returning(
            s, Branch,
            [dict(tenant_id=tid, name=b.name, code=b.code, address=b.address, lat=b.lat, lon=b.lon)
             for b in data.branches],
        )  # fmt: skip
        bmap = {b.key: bid for b, bid in zip(data.branches, branch_ids, strict=True)}

        users = [
            dict(tenant_id=tid, email=f"owner@{slug}.example", full_name="Meron Tadesse",
                 password_hash=pw(settings.demo_owner_password), role=UserRole.OWNER,
                 branch_id=None)
        ] + [
            dict(tenant_id=tid, email=b.staff_email.replace("selam", slug), full_name=b.staff_name,
                 password_hash=pw(settings.demo_staff_password), role=UserRole.BRANCH_STAFF,
                 branch_id=bmap[b.key])
            for b in data.branches
        ]  # fmt: skip
        counts["users"] = _insert(s, User, users)

        product_ids = _insert_returning(
            s, Product,
            [dict(tenant_id=tid, sku=p.sku, name=p.name, generic_name=p.generic,
                  strength=p.strength, form=p.form, unit=p.unit, pack_size=p.doses,
                  category=p.category, is_controlled=p.controlled, is_essential=p.essential,
                  weather_sensitivity=p.weather, unit_cost=p.unit_cost, unit_price=p.unit_price,
                  shelf_life_days=p.shelf_life_days)
             for p in data.products],
        )  # fmt: skip
        pmap = {p.key: pid for p, pid in zip(data.products, product_ids, strict=True)}
        counts["products"] = len(product_ids)
        seen_alias: set[str] = set()
        alias_rows = []
        for p in data.products:
            for a in p.aliases:
                if a.lower() not in seen_alias:
                    seen_alias.add(a.lower())
                    alias_rows.append(dict(tenant_id=tid, product_id=pmap[p.key], alias=a))
        counts["product_aliases"] = _insert(s, ProductAlias, alias_rows)

        supplier_ids = _insert_returning(
            s, Supplier,
            [dict(tenant_id=tid, name=x.name, email=x.email, phone=x.phone, persona=x.persona,
                  persona_notes=x.notes, lead_time_promised_days=x.lt_promised,
                  min_order_value=x.min_order_value_etb * 100,
                  return_window_days=x.return_window_days, return_credit_pct=x.return_credit_pct,
                  min_shelf_life_days=x.min_shelf_life_days,
                  payment_terms_days=x.payment_terms_days, is_preferred=x.preferred)
             for x in data.suppliers],
        )  # fmt: skip
        smap = {x.key: sid for x, sid in zip(data.suppliers, supplier_ids, strict=True)}
        counts["supplier_products"] = _insert(
            s, SupplierProduct,
            (dict(tenant_id=tid, supplier_id=smap[o.supplier], product_id=pmap[o.product],
                  supplier_sku=f"{o.supplier}-{o.product:04d}", pack_size=o.pack_size,
                  moq_packs=o.moq_packs, price_per_pack=o.price_per_pack,
                  price_breaks=o.price_breaks,
                  price_updated_at=at_eat(data.end - timedelta(days=price_age_days(o.product))))
             for o in data.offers),
        )  # fmt: skip

        counts["calendar_events"] = _insert(
            s, CalendarEvent,
            (dict(tenant_id=tid, kind=sp.kind, name=sp.name, start_date=sp.start,
                  end_date=sp.end, source="seed")
             for sp in data.spans),
        )  # fmt: skip
        counts["weather_daily"] = _insert(
            s, WeatherDaily,
            (dict(tenant_id=tid, branch_id=bmap[w.branch], day=w.day, temp_max_c=w.tmax,
                  temp_min_c=w.tmin, precip_mm=w.precip, source="synthetic")
             for w in data.weather),
        )  # fmt: skip

        days = [data.start + timedelta(days=i) for i in range((data.end - data.start).days + 1)]
        price = {p.key: p.unit_price for p in data.products}

        def sale_rows() -> Iterable[tuple[Any, ...]]:
            for (pk, bk), (units, demand, stocked) in data.sales.items():
                for d, u, dm, so in zip(days, units, demand, stocked, strict=True):
                    yield (tid, pmap[pk], bmap[bk], d, u, dm, so, u * price[pk])

        counts["sales"] = _insert_unnest(
            s, Sale.__tablename__,
            [("tenant_id", "uuid"), ("product_id", "bigint"), ("branch_id", "bigint"),
             ("day", "date"), ("units", "integer"), ("demand", "integer"),
             ("stocked_out", "boolean"), ("revenue", "bigint")],
            sale_rows(),
        )  # fmt: skip
        counts["batches"] = _insert_unnest(
            s, Batch.__tablename__,
            [("tenant_id", "uuid"), ("product_id", "bigint"), ("branch_id", "bigint"),
             ("supplier_id", "bigint"), ("lot_number", "varchar"), ("expiry_date", "date"),
             ("qty", "integer"), ("unit_cost", "bigint"), ("received_at", "timestamptz"),
             ("status", "varchar")],
            ((tid, pmap[b.product], bmap[b.branch],
              smap[b.supplier] if b.supplier is not None else None, b.lot, b.expiry, b.qty,
              b.unit_cost, at_eat(b.received, 11), b.status)
             for b in data.batches),
        )  # fmt: skip
        counts["supplier_deliveries"] = _insert_unnest(
            s, SupplierDelivery.__tablename__,
            [("tenant_id", "uuid"), ("supplier_id", "bigint"), ("product_id", "bigint"),
             ("branch_id", "bigint"), ("ordered_at", "timestamptz"), ("promised_at", "timestamptz"),
             ("delivered_at", "timestamptz"), ("qty_ordered", "integer"),
             ("qty_delivered", "integer"), ("short_dated", "boolean"), ("unit_cost", "bigint")],
            ((tid, smap[x.supplier], pmap[x.product], bmap[x.branch], at_eat(x.ordered, 10),
              at_eat(x.promised, 12), at_eat(x.delivered, 14) if x.delivered else None,
              x.qty_ordered, x.qty_delivered, x.short_dated, x.unit_cost)
             for x in data.deliveries),
        )  # fmt: skip

        counts["purchase_orders"] = 0
        for n, o in enumerate(
            sorted(data.open_orders, key=lambda o: (o.ordered, o.supplier, o.branch))
        ):
            partial = any(q < packs * size for _, packs, size, _, q in o.lines)
            status = POStatus.PARTLY_CONFIRMED if partial else POStatus.CONFIRMED
            total = sum(packs * ppp for _, packs, _, ppp, _ in o.lines)
            ref = f"PO-{o.ordered:%y%m%d}-{n + 1:03d}"
            [po_id] = _insert_returning(
                s, PurchaseOrder,
                [dict(tenant_id=tid, reference=ref, supplier_id=smap[o.supplier],
                      branch_id=bmap[o.branch], status=status, total_value=total, origin="manual",
                      expected_at=at_eat(o.expected, 12), sent_at=at_eat(o.ordered, 10),
                      thread_id=f"<{ref.lower()}@{slug}.example>",
                      notes="Placed by the pharmacist before the agent was switched on.")],
            )  # fmt: skip
            _insert(
                s, POLine,
                (dict(tenant_id=tid, po_id=po_id, product_id=pmap[pk], packs=packs,
                      pack_size=size, price_per_pack=ppp, qty_confirmed=q)
                 for pk, packs, size, ppp, q in o.lines),
            )  # fmt: skip
            steps = [
                (None, POStatus.DRAFT, "created"),
                (POStatus.DRAFT, POStatus.APPROVED, "approved"),
                (POStatus.APPROVED, POStatus.SENT, "sent"),
                (POStatus.SENT, status, "confirmation"),
            ]
            _insert(
                s, POEvent,
                (dict(tenant_id=tid, po_id=po_id, from_status=a.value if a else None,
                      to_status=b.value, event_type=e, actor="pharmacist",
                      created_at=at_eat(o.ordered, 10 + i))
                 for i, (a, b, e) in enumerate(steps)),
            )  # fmt: skip
            counts["purchase_orders"] += 1
    return tid, counts
