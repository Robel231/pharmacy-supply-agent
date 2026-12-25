"""The chat as a stream of events: what the page sees while the agent works, what is saved
when the browser goes away or the work fails, and whose conversation can be context."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app.adapters.llm import FakeLLM
from app.agent import chat, stream, tools
from app.api import deps
from app.config import get_settings
from app.db import tenant_session
from app.main import app
from app.models import ChatMessage, User
from app.models.enums import UserRole
from app.seed.generator import generate
from app.seed.loader import load
from app.services.context import Ctx, make_ctx

pytestmark = pytest.mark.db

QUESTION = "What is waiting for my approval?"


@pytest.fixture(scope="module")
def tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=9, end=date(2026, 12, 17), days=30, product_limit=8)
    tid, _ = load(data, slug="stream-test", name="Stream Test", engine=app_engine)
    return tid


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def client(app_engine: Engine, tenant: uuid.UUID, llm: FakeLLM) -> Iterator[TestClient]:
    def opener(user: deps.UserDep) -> stream.OpenCtx:
        return open_ctx_for(app_engine, user.tenant_id, user.user_id, llm)

    app.dependency_overrides[deps.engine] = lambda: app_engine
    app.dependency_overrides[deps.ctx_opener] = opener
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def open_ctx_for(engine: Engine, tid: uuid.UUID, user_id: int, llm: FakeLLM) -> stream.OpenCtx:
    @contextmanager
    def open_ctx() -> Iterator[Ctx]:
        with tenant_session(tid, engine) as s:
            yield make_ctx(s, actor=f"user:{user_id}", user_id=user_id, backend=llm)

    return open_ctx


def as_owner(client: TestClient) -> TestClient:
    r = client.post("/api/v1/auth/login", json={"email": "owner@stream-test.example",
                    "password": get_settings().demo_owner_password})  # fmt: skip
    assert r.status_code == 200, r.text
    return client


def users(engine: Engine, tid: uuid.UUID) -> tuple[int, int]:
    """(owner id, a staff member's id)"""
    with tenant_session(tid, engine) as s:
        owner = s.scalars(select(User.id).where(User.role == UserRole.OWNER)).one()
        staff = s.scalars(select(User.id).where(User.role == UserRole.BRANCH_STAFF)).first()
    assert staff is not None
    return owner, staff


def saved(engine: Engine, tid: uuid.UUID, conversation_id: str) -> list[tuple[str, str]]:
    with tenant_session(tid, engine) as s:
        q = select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
        return [(m.role, m.content) for m in s.scalars(q.order_by(ChatMessage.id))]


def events_of(client: TestClient, message: str, conversation_id: str) -> list[dict[str, Any]]:
    body = {"message": message, "conversation_id": conversation_id}
    with client.stream("POST", "/api/v1/chat/stream", json=body) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "no-transform" in r.headers["cache-control"]  # or a proxy's gzip holds it back
        return [json.loads(ln[6:]) for ln in r.iter_lines() if ln.startswith("data: ")]


def test_events_show_each_tool_call_and_the_text_then_the_saved_answer(
    client: TestClient, app_engine: Engine, tenant: uuid.UUID
) -> None:
    events = events_of(as_owner(client), QUESTION, "c-order")
    kinds = [e["type"] for e in events]
    assert kinds[:3] == ["start", "tool_start", "tool_end"] and kinds[-1] == "done"
    assert set(kinds[3:-1]) == {"text"}
    started, ended, reply = events[1], events[2], events[-1]["reply"]
    assert started["name"] == "list_actions" and started["index"] == ended["index"] == 0
    assert ended["ms"] >= 0 and ended["result"] == reply["tool_calls"][0]["result"]
    assert "".join(e["delta"] for e in events[3:-1]) == reply["answer"]
    assert saved(app_engine, tenant, "c-order") == [
        ("user", QUESTION), ("assistant", reply["answer"])]  # fmt: skip


def test_needs_a_session_and_a_question(client: TestClient) -> None:
    assert client.post("/api/v1/chat/stream", json={"message": "hi"}).status_code == 401
    assert as_owner(client).post("/api/v1/chat/stream", json={"message": ""}).status_code == 422


def test_a_failure_is_reported_and_saves_nothing(
    client: TestClient, app_engine: Engine, tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> dict[str, Any]:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(tools, "call", broken)
    events = events_of(as_owner(client), QUESTION, "c-broken")
    assert [e["type"] for e in events] == ["start", "tool_start", "error"]
    assert "secret detail" not in events[-1]["message"]
    assert saved(app_engine, tenant, "c-broken") == []


def test_the_answer_is_saved_when_the_browser_goes_away(
    app_engine: Engine, tenant: uuid.UUID, llm: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner, _ = users(app_engine, tenant)
    gone = threading.Event()
    real = tools.call

    def slow(*args: Any) -> dict[str, Any]:
        assert gone.wait(10)  # the tool returns only after the page was closed
        return real(*args)

    monkeypatch.setattr(tools, "call", slow)

    async def close_after_the_first_tool_starts() -> None:
        events = stream.stream_answer(open_ctx_for(app_engine, tenant, owner, llm), QUESTION,
                                      role=UserRole.OWNER, user_name="O",
                                      conversation_id="c-gone")  # fmt: skip
        assert (await anext(events))["type"] == "start"
        assert (await anext(events))["type"] == "tool_start"
        await events.aclose()  # type: ignore[attr-defined]

    asyncio.run(close_after_the_first_tool_starts())  # its event loop is closed afterwards too
    gone.set()
    for t in threading.enumerate():
        if t.name == "chat-answer":
            t.join(20)
    assert [role for role, _ in saved(app_engine, tenant, "c-gone")] == ["user", "assistant"]


def test_another_users_conversation_is_never_context(
    app_engine: Engine, tenant: uuid.UUID, llm: FakeLLM
) -> None:
    owner, staff = users(app_engine, tenant)
    with open_ctx_for(app_engine, tenant, owner, llm)() as ctx:
        chat.ask(ctx, "Our margin is private", role=UserRole.OWNER, user_name="O",
                 conversation_id="c-owner")  # fmt: skip
    with open_ctx_for(app_engine, tenant, staff, llm)() as ctx:
        assert chat.history(ctx, "c-owner") == []
    with open_ctx_for(app_engine, tenant, owner, llm)() as ctx:
        assert len(chat.history(ctx, "c-owner")) == 2
