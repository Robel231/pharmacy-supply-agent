"""The inventory endpoints against the real database as the app role: their numbers are
the plan's, tenants and branches stay separate, filters and pages add up, and the awkward
lines (no sales, a quarantined batch, a gap in the sales feed) read correctly."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select

from app.adapters.llm import FakeLLM
from app.api import deps
from app.config import get_settings
from app.core.forecast import forecast_many
from app.db import tenant_session
from app.main import app
from app.models import (
    Batch,
    Branch,
    CalendarEvent,
    Product,
    Sale,
    SyncState,
    User,
    WeatherDaily,
)
from app.models.enums import BatchStatus, CalendarKind, UserRole
from app.seed.generator import generate
from app.seed.loader import load
from app.services import forecast_store, inventory, planner, planning
from app.services.context import Ctx, make_ctx
from app.services.planning import PlanningInputs, load_inputs
from tests.integration.conftest import END, SeededTenant

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
TODAY = date(2026, 12, 18)
SLUG = "inventory-test"


@pytest.fixture(scope="module")
def tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(data, slug=SLUG, name="Inventory Test Pharmacy", engine=app_engine)
    with tenant_session(tid, app_engine) as s:
        planner.morning_plan(make_ctx(s, now=NOW, backend=FakeLLM()), curve=False, time_limit_s=5,
                             curve_time_limit_s=1)  # fmt: skip
    return tid


@pytest.fixture(scope="module")
def now_inputs(app_engine: Engine, tenant: uuid.UUID) -> PlanningInputs:
    """What a plan run now would read, stock and orders included, with the forecasts fitted
    again: comparing the page with the saved ones would compare them with themselves."""
    with tenant_session(tenant, app_engine) as s, pytest.MonkeyPatch.context() as mp:
        mp.setattr(planning, "saved_forecasts", lambda *_: None)
        return load_inputs(s, TODAY)


@pytest.fixture(scope="module")
def client(app_engine: Engine, tenant: uuid.UUID) -> Iterator[TestClient]:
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
    client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).raise_for_status()
    return client


@pytest.fixture
def owner(client: TestClient) -> TestClient:
    return login(client, f"owner@{SLUG}.example", get_settings().demo_owner_password)


def get(client: TestClient, path: str = "", **params: Any) -> dict[str, Any]:
    r = client.get(f"/api/v1/inventory{path}", params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def by_line(rows: list[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    return {(r["product_id"], r["branch_id"]): r for r in rows}


# ------------------------------------------------------------- agreement with the plan


def test_numbers_are_the_ones_the_plan_used(owner: TestClient) -> None:
    rows = by_line(get(owner, limit=200)["rows"])
    plan = owner.get("/api/v1/plan/latest").json()
    assert plan["lines"] and plan["deferred"]
    for x in [*plan["lines"], *plan["deferred"]]:
        row = rows[(x["product_id"], x["branch_id"])]
        assert (row["abc"], row["xyz"]) == (x["abc"], x["xyz"])
        assert round(row["daily_mean"], 3) == x["daily_mean"]
    for x in plan["lines"]:
        row = rows[(x["product_id"], x["branch_id"])]
        assert round(row["reorder_point"], 1) == x["why"]["reorder_point"]
        assert round(row["target_stock"], 1) == x["why"]["target_stock"]


def test_stock_is_counted_as_the_planner_counts_it(
    owner: TestClient, now_inputs: PlanningInputs
) -> None:
    """Every line, against a fresh read by the planner after the morning's orders."""
    rows = by_line(get(owner, limit=200)["rows"])
    assert rows.keys() == now_inputs.lines.keys()
    for key, li in now_inputs.lines.items():
        row = rows[key]
        assert (row["on_hand"], row["on_order"], row["expected_to_expire"], row["position"]) == (
            li.on_hand, li.on_order, li.expected_to_expire, li.position,
        )  # fmt: skip
        assert row["reorder_point"] == pytest.approx(li.policy.reorder_point)
        assert row["target_stock"] == pytest.approx(li.policy.target_stock)
        # the status matches the optimiser's own "below the reorder point" test
        if li.on_hand > 0:
            assert (row["status"] == "below_reorder") == (li.position < li.policy.reorder_point)
        else:
            assert row["status"] == "out"


def test_detail_shows_the_plans_forecast_and_decision(
    owner: TestClient, now_inputs: PlanningInputs
) -> None:
    plan = owner.get("/api/v1/plan/latest").json()
    x = plan["lines"][0]
    pid, bid = x["product_id"], x["branch_id"]
    d = get(owner, f"/{pid}/{bid}")
    fc = now_inputs.forecasts[(pid, bid)]

    f = d["forecast"]
    assert f["made_on"] == TODAY.isoformat()
    assert [p["day"] for p in f["days"]] == [
        (TODAY + timedelta(days=i)).isoformat() for i in range(28)
    ]
    assert [p["mean"] for p in f["days"]] == pytest.approx(list(fc.mean))
    assert all(p["low"] <= p["high"] for p in f["days"])
    assert f["weekday_profile"] == pytest.approx(list(fc.weekday_profile))
    assert len(f["history"]) == inventory.HISTORY_DAYS
    assert f["history"][-1]["day"] == END.isoformat()
    # Genna (7 Jan) falls in the horizon and moves every product.
    genna = next(e for e in f["drivers"] if e["key"] == "holiday")
    assert genna["name"].startswith("Genna") and genna["start"] == "2027-01-07"
    assert genna["multiplier"] == pytest.approx(fc.event_multipliers["holiday"])
    assert f["summary"].startswith("Expected to sell")

    assert d["plan"]["is_today"] and d["plan"]["outcome"] == "buy"
    assert d["plan"]["buy"] == x
    assert x["supplier"] in d["plan"]["reason"]
    assert d["batches"] == sorted(d["batches"], key=lambda b: b["expiry_date"])
    assert sum(b["qty"] for b in d["batches"] if b["status"] == "available") == d["line"]["on_hand"]


def test_every_plan_outcome_has_its_reason(owner: TestClient) -> None:
    plan = owner.get("/api/v1/plan/latest").json()
    bought = {(x["product_id"], x["branch_id"]) for x in plan["lines"]}
    moved = {
        (t["product_id"], b)
        for t in plan["transfers"]
        for b in (t["from_branch_id"], t["to_branch_id"])
    }
    short = {(x["product_id"], x["branch_id"]) for x in plan["deferred"]}
    everything = by_line(get(owner, limit=200)["rows"]).keys()
    cases = {
        "buy": bought,
        "transfer": moved - bought,
        "deferred": short - moved - bought,
        "none": everything - bought - moved - short,
    }
    for outcome, keys in cases.items():
        if not keys:
            continue
        pid, bid = min(keys)
        p = get(owner, f"/{pid}/{bid}")["plan"]
        assert p["outcome"] == outcome
        assert p["reason"]
    assert cases["buy"] and cases["transfer"] and cases["none"]


def test_open_orders_add_up_to_units_on_order(owner: TestClient) -> None:
    rows = [r for r in get(owner, limit=200)["rows"] if r["on_order"] > 0]
    assert rows
    for r in rows[:8]:
        orders = get(owner, f"/{r['product_id']}/{r['branch_id']}")["orders"]
        assert sum(o["units"] for o in orders if o["counted"]) == r["on_order"]
        assert all(o["counted"] == (o["status"] != "draft") for o in orders)


# -------------------------------------------------------------- filters and pagination


def test_sorted_by_risk_and_paged_without_gaps_or_repeats(owner: TestClient) -> None:
    whole = get(owner, limit=200)
    risks = [round(r["stockout_risk"], 2) for r in whole["rows"]]
    assert risks == sorted(risks, reverse=True)
    assert whole["total"] == len(whole["rows"]) == sum(whole["counts"].values()) == 90
    paged: list[dict[str, Any]] = []
    for offset in range(0, 90, 40):
        page = get(owner, limit=40, offset=offset)
        assert page["total"] == 90 and page["counts"] == whole["counts"]
        paged += page["rows"]
    assert paged == whole["rows"]
    assert get(owner, offset=500)["rows"] == []


def test_filters(owner: TestClient) -> None:
    whole = get(owner, limit=200)
    for status, n in whole["counts"].items():
        page = get(owner, status=status, limit=200)
        assert page["total"] == n == len(page["rows"])
        assert {r["status"] for r in page["rows"]} <= {status}
        assert page["counts"] == whole["counts"]  # the chips keep their numbers
    a = get(owner, abc="A", limit=200)
    assert a["total"] == sum(r["abc"] == "A" for r in whole["rows"]) == sum(a["counts"].values())
    ax = get(owner, abc="AX", limit=200)["rows"]
    assert ax == [r for r in whole["rows"] if r["abc"] + r["xyz"] == "AX"]
    first = whole["rows"][0]
    word = first["generic"].split()[0]
    found = get(owner, q=word.upper(), limit=200)["rows"]
    assert first in found and all(word.lower() in (r["product"] + r["generic"]).lower()
                                  for r in found)  # fmt: skip
    one = get(owner, branch_id=first["branch_id"], limit=200)
    assert one["total"] == 30 and {r["branch_id"] for r in one["rows"]} == {first["branch_id"]}
    assert get(owner, q="no such medicine")["total"] == 0
    for bad in ({"abc": "D"}, {"status": "fine"}, {"limit": 0}, {"limit": 1000}, {"offset": -1}):
        assert owner.get("/api/v1/inventory", params=bad).status_code == 422


# ---------------------------------------------------------------- who may see what


def test_sign_in_is_required(client: TestClient) -> None:
    client.cookies.clear()
    assert client.get("/api/v1/inventory").status_code == 401
    assert client.get("/api/v1/inventory/1/1").status_code == 401


def test_branch_staff_see_only_their_branch(
    client: TestClient, app_engine: Engine, tenant: uuid.UUID
) -> None:
    with tenant_session(tenant, app_engine) as s:
        mine, other_branch = s.scalars(select(Branch.id).order_by(Branch.id).limit(2)).all()
        email = s.scalar(
            select(User.email).where(User.role == UserRole.BRANCH_STAFF, User.branch_id == mine)
        )
        pid = s.scalar(select(Product.id).order_by(Product.id).limit(1))
    assert email is not None
    staff = login(client, email, get_settings().demo_staff_password)
    page = get(staff, limit=200)
    assert page["total"] == 30 and {r["branch_id"] for r in page["rows"]} == {mine}
    # asking for another branch does not widen the view
    asked = get(staff, branch_id=other_branch, limit=200)
    assert {r["branch_id"] for r in asked["rows"]} == {mine}
    d = get(staff, f"/{pid}/{mine}")
    if d["plan"]:
        assert all(mine in (t["from_branch_id"], t["to_branch_id"])
                   for t in d["plan"]["transfers"])  # fmt: skip
    assert staff.get(f"/api/v1/inventory/{pid}/{other_branch}").status_code == 404


def test_tenants_are_isolated(
    client: TestClient, app_engine: Engine, tenant: uuid.UUID, other: SeededTenant
) -> None:
    """The other pharmacy has no plan yet: its first page load computes its own figures."""
    with tenant_session(tenant, app_engine) as s:
        foreign = s.execute(select(Batch.product_id, Batch.branch_id).limit(1)).one()
    theirs = login(client, "owner@other-test.example", get_settings().demo_owner_password)
    page = get(theirs, limit=200)
    assert page["total"] == len(other.data.products) * len(other.data.branches)
    assert {r["product"] for r in page["rows"]} == {p.name for p in other.data.products}
    r = theirs.get(f"/api/v1/inventory/{foreign.product_id}/{foreign.branch_id}")
    assert r.status_code == 404
    row = page["rows"][0]
    assert get(theirs, f"/{row['product_id']}/{row['branch_id']}")["plan"] is None


# --------------------------------------------------------------------- awkward lines


def test_a_quarantined_batch_is_not_stock(
    owner: TestClient, app_engine: Engine, tenant: uuid.UUID
) -> None:
    row = next(r for r in get(owner, limit=200)["rows"] if r["on_hand"] > 0)
    path = f"/{row['product_id']}/{row['branch_id']}"
    batch = get(owner, path)["batches"][0]
    try:
        with tenant_session(tenant, app_engine) as s:
            b = s.get(Batch, batch["batch_id"])
            assert b is not None
            b.status = BatchStatus.QUARANTINED
        d = get(owner, path)
        assert d["line"]["quarantined"] == batch["qty"]
        assert d["line"]["on_hand"] == row["on_hand"] - batch["qty"]
        assert d["line"]["stock_value"] == row["stock_value"] - batch["value"]
        shown = next(x for x in d["batches"] if x["batch_id"] == batch["batch_id"])
        assert shown["status"] == "quarantined" and shown["expected_unsold"] is None
    finally:
        with tenant_session(tenant, app_engine) as s:
            b = s.get(Batch, batch["batch_id"])
            assert b is not None
            b.status = BatchStatus.AVAILABLE


def test_a_product_that_never_sold(
    owner: TestClient, app_engine: Engine, tenant: uuid.UUID
) -> None:
    """A product added after the morning plan has no stored forecast: the next page load
    computes one, and with no sales there is no demand, no risk and nothing to divide."""
    with tenant_session(tenant, app_engine) as s:
        like = s.scalars(select(Product).order_by(Product.id)).first()
        assert like is not None
        new = Product(tenant_id=tenant, sku="NEW-1", name="Newly listed 5 mg tablet",
                      generic_name="Newly listed", strength="5 mg", form="tablet",
                      unit=like.unit, pack_size=10, category=like.category, unit_cost=1000,
                      unit_price=1500)  # fmt: skip
        s.add(new)
        s.flush()
        pid = new.id
    try:
        rows = get(owner, q="newly listed")["rows"]
        assert len(rows) == 3
        for r in rows:
            assert r["status"] == "out" and r["stockout_risk"] == 0
            assert r["days_of_cover"] is None and r["daily_mean"] == 0
            assert r["reorder_point"] == r["target_stock"] == 0
            assert (r["abc"], r["xyz"]) == ("C", "Z") and r["nearest_expiry"] is None
        d = get(owner, f"/{pid}/{rows[0]['branch_id']}")
        assert d["forecast"]["method"] == "zero"
        assert "No sales on record" in d["forecast"]["summary"]
        assert all(p["mean"] == p["high"] == 0 for p in d["forecast"]["days"])
        assert d["batches"] == [] and d["plan"]["outcome"] == "none"
        assert "no demand" in d["plan"]["reason"]
    finally:
        with tenant_session(tenant, app_engine) as s:
            s.execute(delete(Product).where(Product.id == pid))


def test_unrecorded_days_are_gaps_and_an_old_forecast_starts_today(
    app_engine: Engine, tenant: uuid.UUID
) -> None:
    later = TODAY + timedelta(days=5)
    with tenant_session(tenant, app_engine) as s:
        ctx = make_ctx(s, now=NOW + timedelta(days=5), backend=FakeLLM())
        pid, bid = s.execute(select(Batch.product_id, Batch.branch_id).limit(1)).one()
        d = inventory.inventory_detail(ctx, later, pid, bid)
    assert d is not None
    assert d.sales_through == END
    assert [h.units for h in d.forecast.history[-5:]] == [None] * 5
    assert all(h.units is not None for h in d.forecast.history[:-5])
    assert d.forecast.made_on == TODAY  # this morning's plan has not run yet
    assert d.forecast.days[0].day == later and len(d.forecast.days) == 23
    assert d.plan is not None and not d.plan.is_today


def test_a_forecast_older_than_a_week_is_made_again(app_engine: Engine, tenant: uuid.UUID) -> None:
    later = TODAY + timedelta(days=inventory.MAX_SNAPSHOT_AGE_DAYS + 1)
    with tenant_session(tenant, app_engine) as s:
        before = s.scalar(select(SyncState.value).where(SyncState.key == inventory.LINES_KEY))
        assert before is not None and before["as_of"] == TODAY.isoformat()
        ctx = make_ctx(s, now=NOW, backend=FakeLLM())
        assert inventory.list_inventory(ctx, later).forecast_as_of == later
        s.rollback()


# ------------------------------------------------------- reusing the plan's forecasts


def test_a_what_if_reuses_the_plans_forecasts_and_gets_the_same_plan(
    app_engine: Engine, tenant: uuid.UUID, now_inputs: PlanningInputs
) -> None:
    def refuse(*_: object) -> None:
        raise AssertionError("the forecasts were fitted again")

    with tenant_session(tenant, app_engine) as s, pytest.MonkeyPatch.context() as mp:
        inventory.save_snapshot(make_ctx(s, now=NOW, backend=FakeLLM()), now_inputs)
        mp.setattr(planning, "forecast_many", refuse)
        reused = load_inputs(s, TODAY)
        s.rollback()
    assert reused.forecasts == now_inputs.forecasts  # every digit
    assert list(reused.forecasts) == list(now_inputs.forecasts)
    assert reused.demands == now_inputs.demands
    assert reused.transfers == now_inputs.transfers


@pytest.mark.parametrize("change", ["sale", "stockout", "event", "weather", "day", "code"])
def test_forecasts_are_fitted_again_when_anything_behind_them_changed(
    app_engine: Engine, tenant: uuid.UUID, now_inputs: PlanningInputs, change: str
) -> None:
    fits: list[int] = []

    def counted(inputs: Any, *rest: Any) -> Any:
        fits.append(len(inputs))
        return forecast_many(inputs, *rest)

    with tenant_session(tenant, app_engine) as s, pytest.MonkeyPatch.context() as mp:
        inventory.save_snapshot(make_ctx(s, now=NOW, backend=FakeLLM()), now_inputs)
        mp.setattr(planning, "forecast_many", counted)
        load_inputs(s, TODAY)
        assert fits == []  # nothing changed yet: reused
        day = TODAY
        sale = s.scalars(select(Sale).order_by(Sale.day.desc(), Sale.id)).first()
        assert sale is not None
        if change == "sale":
            sale.units += 1
        elif change == "stockout":
            sale.stocked_out = not sale.stocked_out
        elif change == "event":
            s.add(CalendarEvent(tenant_id=tenant, kind=CalendarKind.HOLIDAY, name="New holiday",
                                start_date=TODAY + timedelta(days=9),
                                end_date=TODAY + timedelta(days=9)))  # fmt: skip
        elif change == "weather":
            for w in s.scalars(select(WeatherDaily).where(WeatherDaily.day >= sale.day)):
                w.precip_mm, w.temp_min_c = 80.0, 2.0
        elif change == "day":
            day += timedelta(days=1)
        else:
            mp.setattr(forecast_store, "_code", lambda: b"another release")
        s.flush()
        load_inputs(s, day)
        s.rollback()
    assert len(fits) == 1
