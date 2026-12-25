"""Phase 3 against the real database as the app role: the recall check quarantines a
planted lot at once and drafts a return for approval; receiving books batches from an
invoice photo and drafts a claim; the expiry-risk list and the backtest endpoint."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app.adapters.llm import FakeLLM
from app.api import deps
from app.config import get_settings
from app.core.receiving_schema import ExtractedInvoice, ExtractedLine
from app.db import tenant_session
from app.demo import recall_prep
from app.main import app
from app.models import Action, Batch, POLine, Product, PurchaseOrder, RecallMatch, Supplier, User
from app.models.enums import (
    ActionKind,
    ActionStatus,
    BatchStatus,
    POStatus,
    RecallMatchStatus,
    UserRole,
)
from app.seed.generator import generate
from app.seed.loader import load
from app.services import receiving
from app.services.context import Ctx, make_ctx
from tests.integration.conftest import END

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
ASSETS = Path(__file__).resolve().parents[2] / "app" / "demo" / "assets"


@pytest.fixture(scope="module")
def tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(data, slug="p3-test", name="Phase Three Pharmacy", engine=app_engine)
    return tid


@pytest.fixture(scope="module")
def client(app_engine: Engine, tenant: uuid.UUID) -> Iterator[TestClient]:
    def ctx_override(session: deps.DbDep, user: deps.UserDep) -> Ctx:
        return make_ctx(session, actor=f"user:{user.user_id}", user_id=user.user_id,
                        backend=FakeLLM(), now=NOW)  # fmt: skip

    app.dependency_overrides[deps.engine] = lambda: app_engine
    app.dependency_overrides[deps.ctx] = ctx_override
    with TestClient(app) as c:
        c.post(
            "/api/v1/auth/login",
            json={"email": "owner@p3-test.example", "password": get_settings().demo_owner_password},
        ).raise_for_status()
        yield c
    app.dependency_overrides.clear()


def test_recall_quarantines_planted_lot_and_drafts_return(
    app_engine: Engine, tenant: uuid.UUID, client: TestClient
) -> None:
    with tenant_session(tenant, app_engine) as s:
        ctx = make_ctx(s, now=NOW, backend=FakeLLM())
        ids, report = recall_prep.prepare(ctx)
        assert report.new_recalls >= 1
        planted = {b.lot_number: b for b in s.scalars(select(Batch).where(Batch.id.in_(ids)))}
        # The exact lot is quarantined at once; the unaffected lot is left alone.
        assert planted["26030140"].status == BatchStatus.QUARANTINED
        assert planted["25110902"].status == BatchStatus.AVAILABLE
        assert report.quarantined >= 1
        quarantine = s.scalars(select(Action).where(Action.kind == ActionKind.QUARANTINE)).all()
        assert quarantine and all(a.status == ActionStatus.EXECUTED for a in quarantine)
        returns = s.scalars(
            select(Action).where(Action.kind == ActionKind.RETURN_TO_SUPPLIER)
        ).all()
        assert returns and all(a.status == ActionStatus.PENDING_APPROVAL for a in returns)
        statuses = {m.status for m in s.scalars(select(RecallMatch))}
        assert RecallMatchStatus.QUARANTINED in statuses
        # Running it again adds nothing (idempotent actions and matches).
        _, again = recall_prep.prepare(ctx)
        assert again.new_recalls == 0 and again.matched_batches == 0

    recalls = client.get("/api/v1/recalls").json()
    hit = next(r for r in recalls if r["external_id"] == "D-0197-2027")
    assert hit["quarantined_batches"] >= 1
    assert "26030140" in hit["lot_numbers"]
    rows = client.get("/api/v1/recalls/hits", params={"recall_id": hit["id"]}).json()
    assert {r["lot_number"] for r in rows} >= {"26030140"}
    assert all(r["branch_name"] for r in rows)


def _confirmed_po(ctx: Ctx, ref: str) -> tuple[PurchaseOrder, list[POLine]]:
    s = ctx.session
    supplier = s.scalars(select(Supplier).order_by(Supplier.id)).first()
    products = s.scalars(select(Product).order_by(Product.id).limit(2)).all()
    assert supplier is not None and len(products) == 2
    branch_id = s.scalar(select(Batch.branch_id).limit(1))
    assert branch_id is not None
    po = PurchaseOrder(
        tenant_id=ctx.tenant_id, reference=ref, supplier_id=supplier.id,
        branch_id=branch_id, status=POStatus.CONFIRMED, total_value=0, origin="manual",
        created_at=ctx.now,
    )  # fmt: skip
    s.add(po)
    s.flush()
    lines = [
        POLine(
            tenant_id=ctx.tenant_id,
            po_id=po.id,
            product_id=p.id,
            packs=5,
            pack_size=10,
            price_per_pack=p.unit_cost * 10,
            qty_confirmed=50,
        )
        for p in products
    ]
    s.add_all(lines)
    s.flush()
    return po, lines


def test_receiving_books_batches_and_drafts_a_claim(app_engine: Engine, tenant: uuid.UUID) -> None:
    with tenant_session(tenant, app_engine) as s:
        fake = FakeLLM()
        ctx = make_ctx(s, now=NOW, backend=fake)
        po, lines = _confirmed_po(ctx, "PO-P3-0001")
        products = {p.id: p for p in s.scalars(select(Product))}
        good, short = lines
        ext = ExtractedInvoice(
            supplier_name="Test supplier",
            invoice_number="INV-77",
            lines=[
                ExtractedLine(line_no=1, product_text=products[good.product_id].name, qty=5,
                              qty_unit="pack", unit_price=good.price_per_pack / 100,
                              lot="A1", expiry=date(2028, 6, 30)),
                ExtractedLine(line_no=2, product_text=products[short.product_id].name, qty=3,
                              qty_unit="pack", unit_price=short.price_per_pack / 100,
                              lot="B2", expiry=date(2028, 6, 30)),
            ],
        )  # fmt: skip
        fake.push("receive_invoice", ext.model_dump(mode="json"))
        read = receiving.extract(ctx, po, b"\x89PNG fake photo", "image/png")
        assert read.invoice_number == "INV-77"
        result, batch_ids, claim = receiving.confirm(ctx, po, read)
        assert len(batch_ids) == 2
        booked = s.scalars(select(Batch).where(Batch.id.in_(batch_ids))).all()
        assert sorted(b.qty for b in booked) == [30, 50]
        assert all(b.branch_id == po.branch_id and b.supplier_id == po.supplier_id for b in booked)
        assert po.status == POStatus.RECEIVED
        assert claim is not None and claim.kind == ActionKind.CLAIM_EMAIL
        assert claim.status == ActionStatus.PENDING_APPROVAL  # claims always need a person
        assert result.claims
        with pytest.raises(receiving.ReceivingError):
            receiving.confirm(ctx, po, read)  # already received


def test_receiving_extract_endpoint_reads_a_demo_photo(
    app_engine: Engine, tenant: uuid.UUID, client: TestClient
) -> None:
    with tenant_session(tenant, app_engine) as s:
        ctx = make_ctx(s, now=NOW, backend=FakeLLM())
        po, _ = _confirmed_po(ctx, "PO-P3-0002")
        po_id = po.id
    png = ASSETS / "invoice_1_meridian_clean.png"
    r = client.post(
        f"/api/v1/receiving/{po_id}/extract",
        files={"image": (png.name, png.read_bytes(), "image/png")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["extraction"]["invoice_number"]
    assert len(body["lines"]) == len(body["extraction"]["lines"])
    assert body["batch_ids"] == []  # nothing booked by reading
    bad = client.post(
        f"/api/v1/receiving/{po_id}/extract", files={"image": ("x.txt", b"hi", "text/plain")}
    )
    assert bad.status_code == 415


def test_only_the_receiving_branch_and_the_owner_can_receive(
    app_engine: Engine, tenant: uuid.UUID, client: TestClient
) -> None:
    with tenant_session(tenant, app_engine) as s:
        po, _ = _confirmed_po(make_ctx(s, now=NOW, backend=FakeLLM()), "PO-P3-0003")
        po_id, branch_id = po.id, po.branch_id
        staff = select(User.email).where(User.role == UserRole.BRANCH_STAFF)
        own = s.scalar(staff.where(User.branch_id == branch_id))
        other = s.scalar(staff.where(User.branch_id != branch_id).limit(1))
    png = ASSETS / "invoice_1_meridian_clean.png"
    settings = get_settings()

    def extract_as(email: str | None, password: str) -> tuple[int, str]:
        client.cookies.clear()
        who = {"email": email, "password": password}
        client.post("/api/v1/auth/login", json=who).raise_for_status()
        r = client.post(
            f"/api/v1/receiving/{po_id}/extract",
            files={"image": (png.name, png.read_bytes(), "image/png")},
        )
        return r.status_code, r.text

    try:
        code, text = extract_as(own, settings.demo_staff_password)
        assert code == 200, text
        assert extract_as(other, settings.demo_staff_password)[0] == 404
        body = {"extraction": ExtractedInvoice(supplier_name="X", lines=[]).model_dump_json()}
        assert client.post(f"/api/v1/receiving/{po_id}/confirm", data=body).status_code == 404
    finally:  # the other tests of this module use the owner's session
        code, _ = extract_as("owner@p3-test.example", settings.demo_owner_password)
    assert code == 200


def test_expiry_risk_lists_return_deadlines(
    app_engine: Engine, tenant: uuid.UUID, client: TestClient
) -> None:
    with tenant_session(tenant, app_engine) as s:
        b = s.scalars(select(Batch).where(Batch.supplier_id.is_not(None))).first()
        assert b is not None
        s.add(
            Batch(tenant_id=b.tenant_id, product_id=b.product_id, branch_id=b.branch_id,
                  supplier_id=b.supplier_id, lot_number="EXP-SOON", qty=5000,
                  expiry_date=NOW.date() + timedelta(days=40), unit_cost=b.unit_cost,
                  received_at=NOW, status=BatchStatus.AVAILABLE, created_at=NOW)
        )  # fmt: skip
    rows = client.get("/api/v1/expiry/risk").json()
    soon = next(r for r in rows if r["lot_number"] == "EXP-SOON")
    assert soon["expected_unsold"] > 0 and soon["value_at_risk"] > 0
    assert soon["return_deadline"] is not None
    assert soon["actions"]


def test_expiry_risk_names_each_batch_s_own_supplier(
    app_engine: Engine, tenant: uuid.UUID, client: TestClient
) -> None:
    """The list is ordered by value at risk, the batches by id: they were paired by
    position, so most rows showed another batch's supplier and return deadline."""
    with tenant_session(tenant, app_engine) as s:
        suppliers = list(s.scalars(select(Supplier).order_by(Supplier.id)))
        b = s.scalars(select(Batch).where(Batch.supplier_id.is_not(None))).first()
        assert b is not None
        for i, sup in enumerate(suppliers):  # the last one has the most at risk
            s.add(
                Batch(tenant_id=b.tenant_id, product_id=b.product_id, branch_id=b.branch_id,
                      supplier_id=sup.id, lot_number=f"PAIR-{i}", qty=4000 * (i + 1),
                      expiry_date=NOW.date() + timedelta(days=50), unit_cost=b.unit_cost,
                      received_at=NOW, status=BatchStatus.AVAILABLE, created_at=NOW)
            )  # fmt: skip
        want = {
            f"PAIR-{i}": (
                sup.id,
                sup.name,
                (NOW.date() + timedelta(days=50 - sup.return_window_days)).isoformat(),
            )
            for i, sup in enumerate(suppliers)
        }
    rows = client.get("/api/v1/expiry/risk").json()
    got = {
        r["lot_number"]: (r["supplier_id"], r["supplier_name"], r["return_deadline"])
        for r in rows
        if r["lot_number"] in want
    }
    assert len(want) >= 3 and got == want


def test_backtest_endpoint_and_cache(client: TestClient) -> None:
    r = client.get("/api/v1/backtest", params={"products": 4, "service_level": 0.95})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["window_days"] == 90 and len(body["daily"]) == 90
    assert body["lines"] == 12
    assert body["agent"]["purchase_spend"] >= 0
    assert max(body["agent_weekly_spend"]) <= body["weekly_budget"]
    again = client.get("/api/v1/backtest", params={"products": 4, "service_level": 0.95}).json()
    assert again["cached"] is True
    assert again["agent"] == body["agent"]


def test_openapi_lists_phase3_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/v1/recalls", "/api/v1/recalls/hits", "/api/v1/recalls/poll",
              "/api/v1/expiry/risk", "/api/v1/backtest",
              "/api/v1/receiving/{po_id}/extract", "/api/v1/receiving/{po_id}/confirm"):  # fmt: skip
        assert p in paths
