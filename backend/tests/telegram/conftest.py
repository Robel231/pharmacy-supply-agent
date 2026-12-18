"""Fixtures for the Telegram tests: two tenants on the real test database (as the app
role, so row-level security applies), the first with a morning plan made on a simulated
day. The bot runs on a FakeTransport and a FakeLLM: no network, no real model."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select

from app.adapters.llm import FakeLLM
from app.db import tenant_session
from app.models import Action, User
from app.models.enums import ActionStatus, UserRole
from app.seed.generator import generate
from app.seed.loader import load
from app.services import planner
from app.services.context import make_ctx
from app.telegram.bot import Bot
from app.telegram.transport import FakeTransport
from tests.integration.conftest import END, app_engine  # noqa: F401 - the fixture

NOW = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)  # 06:00 in Addis Ababa
LATER = NOW + timedelta(hours=1)


@dataclass(frozen=True)
class Chats:
    """Telegram chat ids used for each person."""

    owner: str = "7001"
    staff: str = "7002"
    other_owner: str = "7003"
    stranger: str = "7999"


CHATS = Chats()


@pytest.fixture(scope="module")
def tg_tenant(app_engine: Engine) -> uuid.UUID:  # noqa: F811
    data = generate(seed=7, end=END, days=120, product_limit=30)
    tid, _ = load(data, slug="tg-test", name="Telegram Test Pharmacy", engine=app_engine)
    with tenant_session(tid, app_engine) as s:
        planner.morning_plan(
            make_ctx(s, now=NOW, backend=FakeLLM()), time_limit_s=5, curve_time_limit_s=1
        )
    return tid


@pytest.fixture(scope="module")
def tg_other(app_engine: Engine) -> uuid.UUID:  # noqa: F811
    data = generate(seed=8, end=END, days=30, product_limit=8)
    tid, _ = load(data, slug="tg-other", name="Other Telegram Pharmacy", engine=app_engine)
    return tid


def first_user(engine: Engine, tid: uuid.UUID, role: UserRole) -> User:
    with tenant_session(tid, engine) as s:
        u = s.scalars(select(User).where(User.role == role).order_by(User.id)).first()
        assert u is not None
        s.expunge(u)
        return u


def pending_ids(engine: Engine, tid: uuid.UUID) -> list[int]:
    with tenant_session(tid, engine) as s:
        return list(
            s.scalars(
                select(Action.id)
                .where(Action.status == ActionStatus.PENDING_APPROVAL)
                .order_by(Action.id)
            )
        )


@pytest.fixture
def fake() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def bot(app_engine: Engine, fake: FakeTransport) -> Bot:  # noqa: F811
    return Bot(fake, engine=app_engine, backend=FakeLLM(), clock=lambda: LATER)
