"""The HTTP API against the real database as the app role: sign-in and roles, the plan
with both protected figures, briefings by role, approving actions, transfer orders
dispatched and received by the right branches, orders, suppliers, chat with tool
calls, settings, usage, and the scheduler endpoint."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app.adapters.llm import FakeLLM
from app.api import deps
from app.config import get_settings
from app.db import tenant_session
from app.main import app
from app.models import Branch, User
from app.models.enums import UserRole
from app.seed.generator import generate
from app.seed.loader import load
from app.services import planner
from app.services.context import Ctx, make_ctx
from tests.integration.conftest import END

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def api_tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(data, slug="api-test", name="API Test Pharmacy", engine=app_engine)
    with tenant_session(tid, app_engine) as s:
        planner.morning_plan(make_ctx(s, now=NOW, backend=FakeLLM()), time_limit_s=5,
                             curve_time_limit_s=1)  # fmt: skip
    return tid


@pytest.fixture(scope="module")
def client(app_engine: Engine, api_tenant: uuid.UUID) -> Iterator[TestClient]:
    def ctx_override(session: deps.DbDep, user: deps.UserDep) -> Ctx:
        return make_ctx(session, actor=f"user:{user.user_id}", user_id=user.user_id,
                        backend=FakeLLM(), now=NOW)  # fmt: skip

    app.dependency_overrides[deps.engine] = lambda: app_engine
    app.dependency_overrides[deps.ctx] = ctx_override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def login(client: TestClient, email: str, password: str) -> TestClient:
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return client


def as_owner(client: TestClient) -> TestClient:
    return login(client, "owner@api-test.example", get_settings().demo_owner_password)


def staff_of(app_engine: Engine, tid: uuid.UUID, branch_id: int) -> str:
    with tenant_session(tid, app_engine) as s:
        email = s.scalar(
            select(User.email).where(
                User.role == UserRole.BRANCH_STAFF, User.branch_id == branch_id
            )
        )
    assert email is not None
    return email


def as_staff(client: TestClient, app_engine: Engine, tid: uuid.UUID, branch_id: int) -> TestClient:
    return login(client, staff_of(app_engine, tid, branch_id), get_settings().demo_staff_password)


def test_sign_in_and_roles(client: TestClient, app_engine: Engine, api_tenant: uuid.UUID) -> None:
    client.cookies.clear()
    assert client.get("/api/v1/plan/latest").status_code == 401
    bad = client.post(
        "/api/v1/auth/login", json={"email": "owner@api-test.example", "password": "x"}
    )
    assert bad.status_code == 401
    me = as_owner(client).get("/api/v1/auth/me").json()
    assert me["role"] == "owner" and me["tenant_name"] == "API Test Pharmacy"
    with tenant_session(api_tenant, app_engine) as s:
        branch = s.scalar(select(Branch.id).order_by(Branch.id).limit(1))
    assert branch is not None
    staff = as_staff(client, app_engine, api_tenant, branch)
    assert staff.get("/api/v1/auth/me").json()["branch_id"] == branch
    assert staff.get("/api/v1/settings").status_code == 403
    assert staff.post("/api/v1/actions/1/approve", json={}).status_code == 403
    assert staff.get("/api/v1/audit").status_code == 403
    assert client.post("/api/v1/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_plan_and_briefings(client: TestClient, app_engine: Engine, api_tenant: uuid.UUID) -> None:
    owner = as_owner(client)
    plan = owner.get("/api/v1/plan/latest").json()
    assert plan["kind"] == "morning" and plan["budget"] == 60_000_00
    assert plan["lines"] and plan["curve"]
    for ln in plan["lines"]:
        assert (
            ln["protected_sales"] >= ln["protected_margin"] >= 0
            and ln["why"]["alternatives"] is not None
        )
    assert plan["protected_sales"] > plan["protected_margin"] > 0
    line = plan["lines"][0]
    ex = owner.post("/api/v1/plan/explain", json={"plan_run_id": plan["id"],
                    "product_id": line["product_id"], "branch_id": line["branch_id"]}).json()  # fmt: skip
    assert ex["text"] and ex["facts"]["product"] == line["product"]
    runs = owner.get("/api/v1/plan/runs", params={"kind": "morning"}).json()
    assert runs[0]["id"] == plan["id"] and runs[0]["lines_count"] == len(plan["lines"])
    wi = owner.post("/api/v1/plan/what-if", json={"budget_etb": 1000}).json()
    assert wi["kind"] == "what_if" and wi["spend"] <= 1000_00
    briefs = owner.get("/api/v1/briefings/today").json()
    assert {b["audience"] for b in briefs} >= {"owner"} and len(briefs) == 4
    staff = as_staff(client, app_engine, api_tenant, line["branch_id"])
    mine = staff.get("/api/v1/briefings/today").json()
    assert [b["audience"] for b in mine] == [f"branch:{line['branch_id']}"]


def test_actions_and_orders(client: TestClient) -> None:
    owner = as_owner(client)
    pending = owner.get("/api/v1/actions", params={"status": "pending_approval"}).json()
    assert pending, "the morning plan leaves something for the owner"
    a = pending[0]
    detail = owner.get(f"/api/v1/actions/{a['id']}").json()
    assert detail["audit"] and detail["audit"][0]["event"] == "action_proposed"
    done = owner.post(f"/api/v1/actions/{a['id']}/approve", json={"comment": "ok"}).json()
    assert done["status"] in ("executed", "forbidden", "failed")
    again = owner.post(f"/api/v1/actions/{a['id']}/approve", json={})
    assert again.status_code == 409
    assert owner.post("/api/v1/actions/999999/approve", json={}).status_code == 404
    orders = owner.get("/api/v1/orders").json()
    assert orders
    sent = [o for o in orders if o["status"] == "sent"]
    if sent:
        d = owner.get(f"/api/v1/orders/{sent[0]['id']}").json()
        assert [e["event_type"] for e in d["events"]][:3] == ["created", "approve", "send"]
        assert d["mail"] and d["mail"][0]["direction"] == "outbound"
        assert d["lines"] and all("protected_margin" in ln for ln in d["lines"])


def test_transfer_orders_by_branch(
    client: TestClient, app_engine: Engine, api_tenant: uuid.UUID
) -> None:
    owner = as_owner(client)
    tos = owner.get("/api/v1/transfer-orders").json()
    if not tos:
        pytest.skip("this small tenant needs no transfers")
    to = next((t for t in tos if t["status"] == "approved"), None)
    if to is None:  # waiting for approval: approve the transfer order's action
        acts = owner.get("/api/v1/actions", params={"kind": "transfer",
                         "status": "pending_approval"}).json()  # fmt: skip
        owner.post(f"/api/v1/actions/{acts[0]['id']}/approve", json={})
        to = owner.get(f"/api/v1/transfer-orders/{acts[0]['payload']['transfer_order_id']}").json()
    detail = owner.get(f"/api/v1/transfer-orders/{to['id']}").json()
    assert detail["items"] and len(detail["items"]) <= 25
    receiver = as_staff(client, app_engine, api_tenant, to["to_branch_id"])
    assert receiver.post(f"/api/v1/transfer-orders/{to['id']}/dispatch").status_code == 403
    sender = as_staff(client, app_engine, api_tenant, to["from_branch_id"])
    r = sender.post(f"/api/v1/transfer-orders/{to['id']}/dispatch")
    assert r.status_code == 200 and r.json()["status"] == "in_transit"
    receiver = as_staff(client, app_engine, api_tenant, to["to_branch_id"])
    got = receiver.post(f"/api/v1/transfer-orders/{to['id']}/receive").json()
    assert got["transfer_order"]["status"] == "received"
    assert got["moved_units"] + got["short_units"] == to["units"]


def test_suppliers_chat_usage_settings(client: TestClient) -> None:
    owner = as_owner(client)
    sups = owner.get("/api/v1/suppliers").json()
    assert len(sups) == 6 and all(0 <= s["score"] <= 100 for s in sups)
    chat = owner.post("/api/v1/chat", json={"message": "What is waiting for my approval?"}).json()
    assert [c["name"] for c in chat["tool_calls"]] == ["list_actions"]
    hist = owner.get(f"/api/v1/chat/{chat['conversation_id']}").json()
    assert [m["role"] for m in hist] == ["user", "assistant"]
    usage = owner.get("/api/v1/llm/usage").json()
    assert usage["calls"] > 0 and any(r["purpose"].startswith("email.") for r in usage["rows"])
    s = owner.put("/api/v1/settings", json={"autonomy_level": 2, "weekly_budget": 55_000_00})
    assert s.status_code == 200 and s.json()["autonomy_level"] == 2
    assert owner.put("/api/v1/settings", json={"autonomy_level": 5}).status_code == 422
    audit = owner.get("/api/v1/audit", params={"event": "settings_changed"}).json()
    assert audit and audit[0]["inputs"]["after"]["autonomy_level"] == 2
    owner.put("/api/v1/settings", json={"autonomy_level": 1, "weekly_budget": 60_000_00})


def test_internal_job_endpoint(client: TestClient) -> None:
    r = client.post("/internal/jobs/hourly_sweep", headers={"X-Job-Secret": "wrong"})
    assert r.status_code == 401
    assert client.post("/internal/jobs/not_a_job", headers={"X-Job-Secret": "x"}).status_code == 422
    ok = client.post("/internal/jobs/hourly_sweep",
                     headers={"X-Job-Secret": get_settings().job_secret})  # fmt: skip
    assert ok.status_code == 200 and ok.json()["enqueued"]


def test_openapi_lists_every_endpoint(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    for p in ("/api/v1/plan/latest", "/api/v1/actions/{action_id}/approve", "/api/v1/chat",
              "/api/v1/transfer-orders/{to_id}/receive", "/api/v1/rfqs", "/internal/jobs/{name}"):  # fmt: skip
        assert p in paths
