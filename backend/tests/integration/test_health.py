from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine

import app.main
from app.main import app as fastapi_app

pytestmark = pytest.mark.db


def test_healthz_reports_the_database(app_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.main, "get_engine", lambda: app_engine)
    res = TestClient(fastapi_app).get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "database": "ok"}


def test_healthz_degrades_when_the_database_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    dead = create_engine("postgresql+psycopg://nobody:x@127.0.0.1:9/none?connect_timeout=1")
    monkeypatch.setattr(app.main, "get_engine", lambda: dead)
    res = TestClient(fastapi_app).get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "degraded", "database": "unreachable"}
