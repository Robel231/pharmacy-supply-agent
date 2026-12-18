"""Row-level security: the application role sees and writes only the tenant its
transaction is scoped to, and nothing at all when no tenant is set."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, func, insert, select, text
from sqlalchemy.exc import DBAPIError

from app.db import tenant_session
from app.models import Product, Sale, Tenant
from tests.integration.conftest import SeededTenant

pytestmark = pytest.mark.db


def test_each_tenant_sees_only_its_own_rows(
    app_engine: Engine, selam: SeededTenant, other: SeededTenant
) -> None:
    with tenant_session(selam.tenant_id, app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Product)) == len(selam.data.products)
        assert set(s.scalars(select(Tenant.id))) == {selam.tenant_id}
        assert set(s.scalars(select(Sale.tenant_id).distinct())) == {selam.tenant_id}
    with tenant_session(other.tenant_id, app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Product)) == len(other.data.products)
        assert set(s.scalars(select(Product.tenant_id).distinct())) == {other.tenant_id}


def test_without_a_tenant_nothing_is_visible(app_engine: Engine, selam: SeededTenant) -> None:
    with app_engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(Product)) == 0
        assert conn.scalar(select(func.count()).select_from(Tenant)) == 0


def test_writing_into_another_tenant_is_refused(
    app_engine: Engine, selam: SeededTenant, other: SeededTenant
) -> None:
    row = {
        "tenant_id": other.tenant_id, "sku": "X-1", "name": "Smuggled", "generic_name": "x",
        "strength": "1 mg", "form": "tablet", "unit": "strip", "pack_size": 10,
        "category": "analgesic", "unit_cost": 100, "unit_price": 150,
    }  # fmt: skip
    with pytest.raises(DBAPIError, match="row-level security"):  # noqa: SIM117
        with tenant_session(selam.tenant_id, app_engine) as s:
            s.execute(insert(Product).values(**row))


def test_app_role_cannot_bypass_rls(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        su, bypass = conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
    assert not su and not bypass


def test_every_tenant_table_forces_rls(app_engine: Engine) -> None:
    with app_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity "
                "FROM pg_class c JOIN information_schema.columns col "
                "  ON col.table_name = c.relname AND col.column_name = 'tenant_id' "
                "WHERE c.relkind = 'r' AND col.table_schema = 'public'"
            )
        ).all()
    assert len(rows) >= 25
    assert [r.relname for r in rows if not (r.relrowsecurity and r.relforcerowsecurity)] == []
