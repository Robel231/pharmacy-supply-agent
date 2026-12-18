"""Integration fixtures: a real Postgres test database (`TEST_DATABASE_URL`), reset and
migrated once per test session, then seeded with two small tenants. Tests connect as
the restricted application role, so row-level security applies exactly as in the app."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

from app.config import get_settings
from app.dbsetup import ensure_database, ensure_role, reset_schema
from app.seed.generator import SeedData, generate
from app.seed.loader import load

pytestmark = pytest.mark.db

END = date(2026, 12, 17)  # last day of seeded history; plans are made for the 18th


@dataclass(frozen=True)
class SeededTenant:
    tenant_id: uuid.UUID
    data: SeedData


@pytest.fixture(scope="session")
def app_engine() -> Iterator[Engine]:
    s = get_settings()
    admin_url = s.test_migration_database_url
    name = make_url(admin_url).database
    assert name and name != make_url(s.migration_database_url).database, (
        "the test database must not be the dev database"
    )
    ensure_role(admin_url, s.app_db_role, s.app_db_password)
    ensure_database(admin_url, name)
    reset_schema(admin_url, s.app_db_role)
    cfg = Config("alembic.ini")
    cfg.attributes["url"] = admin_url
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    engine = create_engine(s.test_database_url, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def selam(app_engine: Engine) -> SeededTenant:
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(data, slug="selam-test", name="Selam Test", engine=app_engine)
    return SeededTenant(tid, data)


@pytest.fixture(scope="session")
def other(app_engine: Engine) -> SeededTenant:
    data = generate(seed=8, end=END, days=30, product_limit=8)
    tid, _ = load(data, slug="other-test", name="Other Pharmacy", engine=app_engine)
    return SeededTenant(tid, data)
