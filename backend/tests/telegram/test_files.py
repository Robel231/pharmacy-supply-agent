"""Invoice photos and voice notes in Telegram, on a FakeTransport, a FakeLLM and the real
test database: the way from photo to stock, whose orders can be picked, what an old button
can do, the limits, and that speech never decides an action."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, delete, func, select

from app.adapters.llm import FakeLLM, FunctionCall, LLMResponse
from app.adapters.llm.types import LLMError, LLMRequest
from app.core.receiving_schema import ExtractedInvoice, ExtractedLine
from app.db import tenant_session
from app.models import (
    Action,
    Batch,
    ChatMessage,
    LLMCache,
    POLine,
    Product,
    PurchaseOrder,
    Supplier,
    SyncState,
    User,
)
from app.models.enums import ActionKind, ActionStatus, POStatus, UserRole
from app.seed.generator import generate
from app.seed.loader import load
from app.services import actions as actions_service
from app.services import receiving
from app.services.context import make_ctx
from app.telegram import content, invoices, voice
from app.telegram.bot import Bot
from app.telegram.transport import FakeTransport
from tests.integration.conftest import END
from tests.telegram.conftest import LATER
from tests.telegram.test_bot import link, press, text_update

pytestmark = pytest.mark.db

OWNER, STAFF, OTHER_STAFF, STRANGER = "8001", "8002", "8003", "8999"
JPEG = b"\xff\xd8\xff\xe0 a photo of an invoice"
OGG = b"OggS someone speaking"
ASSETS = Path(__file__).resolve().parents[2] / "app" / "demo" / "assets"


@pytest.fixture(scope="module")
def tenant(app_engine: Engine) -> uuid.UUID:
    data = generate(seed=11, end=END, days=30, product_limit=8)
    tid, _ = load(data, slug="tg-files", name="Telegram Files Pharmacy", engine=app_engine)
    boot = Bot(FakeTransport(), engine=app_engine, backend=FakeLLM(), clock=lambda: LATER)
    with tenant_session(tid, app_engine) as s:
        owner = s.scalars(select(User.email).where(User.role == UserRole.OWNER)).one()
        staff = list(
            s.scalars(
                select(User.email).where(User.role == UserRole.BRANCH_STAFF).order_by(User.id)
            )
        )
    for chat, email in ((OWNER, owner), (STAFF, staff[0]), (OTHER_STAFF, staff[1])):
        link(app_engine, boot, chat, email)
    return tid


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def bot(app_engine: Engine, fake: FakeTransport, llm: FakeLLM) -> Bot:
    fake.files = {"photo-big": JPEG, "note": OGG}
    return Bot(fake, engine=app_engine, backend=llm, clock=lambda: LATER)


@pytest.fixture
def orders(app_engine: Engine, tenant: uuid.UUID) -> Iterator[tuple[int, int]]:
    """One confirmed order for each staff member's branch, and no other receivable one."""
    ids = []
    with tenant_session(tenant, app_engine) as s:
        for po in s.scalars(
            select(PurchaseOrder).where(PurchaseOrder.status.in_(receiving.RECEIVABLE))
        ):
            po.status = POStatus.CLOSED
        s.execute(delete(SyncState).where(SyncState.key.startswith(invoices.KEY_PREFIX)))
        supplier = s.scalars(select(Supplier.id).order_by(Supplier.id)).first()
        products = list(s.scalars(select(Product).order_by(Product.id).limit(2)))
        assert supplier is not None
        for chat in (STAFF, OTHER_STAFF):
            branch = s.scalars(select(User.branch_id).where(User.telegram_chat_id == chat)).one()
            assert branch is not None
            po = PurchaseOrder(
                tenant_id=tenant, reference=f"PO-T-{uuid.uuid4().hex[:6]}", supplier_id=supplier,
                branch_id=branch, status=POStatus.CONFIRMED, total_value=0, origin="manual",
                created_at=LATER,
            )  # fmt: skip
            s.add(po)
            s.flush()
            ids.append(po.id)
            s.add_all(
                POLine(tenant_id=tenant, po_id=po.id, product_id=p.id, packs=5, pack_size=10,
                       price_per_pack=p.unit_cost * 10, qty_confirmed=50)
                for p in products
            )  # fmt: skip
    yield ids[0], ids[1]


def photo(chat: str, **extra: Any) -> dict[str, Any]:
    u = text_update(chat, "")
    del u["message"]["text"]
    u["message"]["photo"] = [
        {"file_id": "photo-small", "width": 90, "height": 120, "file_size": 1000},
        {"file_id": "photo-big", "width": 900, "height": 1200, "file_size": 90_000},
    ]
    u["message"].update(extra)
    return u


def speech(chat: str, **extra: Any) -> dict[str, Any]:
    u = text_update(chat, "")
    del u["message"]["text"]
    u["message"]["voice"] = {"file_id": "note", "duration": 6, "mime_type": "audio/ogg",
                             "file_size": 20_000, **extra}  # fmt: skip
    return u


def labels(msg: dict[str, Any]) -> list[str]:
    rows = (msg["reply_markup"] or {"inline_keyboard": []})["inline_keyboard"]
    return [b["text"] for row in rows for b in row]


def data_of(msg: dict[str, Any], starts: str) -> str:
    rows = msg["reply_markup"]["inline_keyboard"]
    return str(next(b["callback_data"] for row in rows for b in row
                    if b["callback_data"].startswith(starts)))  # fmt: skip


def invoice_for(engine: Engine, tid: uuid.UUID, po_id: int, second_qty: int) -> dict[str, Any]:
    with tenant_session(tid, engine) as s:
        lines = list(s.scalars(select(POLine).where(POLine.po_id == po_id).order_by(POLine.id)))
        names = {p.id: p.name for p in s.scalars(select(Product))}
        ext = ExtractedInvoice(
            supplier_name="Test supplier", invoice_number="INV-9",
            lines=[ExtractedLine(line_no=i + 1, product_text=names[ln.product_id], qty=q,
                                 qty_unit="pack", unit_price=ln.price_per_pack / 100,
                                 lot=f"LOT{i}", expiry=date(2028, 6, 30))
                   for i, (ln, q) in enumerate(zip(lines, (5, second_qty), strict=True))],
        )  # fmt: skip
    return ext.model_dump(mode="json")


def booked(engine: Engine, tid: uuid.UUID) -> int:
    with tenant_session(tid, engine) as s:
        return int(s.scalar(select(func.count()).select_from(Batch)) or 0)


def status_of(engine: Engine, tid: uuid.UUID, po_id: int) -> POStatus:
    with tenant_session(tid, engine) as s:
        po = s.get(PurchaseOrder, po_id)
        assert po is not None
        return po.status


# ---------------------------------------------------------------------- invoice photos


def test_photo_to_stock(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    llm: FakeLLM,
) -> None:  # fmt: skip
    mine, theirs = orders
    before = booked(app_engine, tenant)
    bot.handle_update(photo(STAFF))
    ask = fake.to(STAFF)[-1]
    # Only the order of the person's own branch, and no file fetched for asking.
    assert [d for d in labels(ask) if d.startswith("PO-")] and len(labels(ask)) == 2
    assert f":{theirs}" not in json.dumps(ask["reply_markup"]) and fake.downloads == []

    llm.push("receive_invoice", invoice_for(app_engine, tenant, mine, second_qty=3))
    bot.handle_update(press(STAFF, data_of(ask, "io:"), ask["message_id"]))
    assert fake.downloads == ["photo-big"]
    shown = fake.edits[-1]
    assert "Differences:" in shown["text"] and "50 units, lot LOT0" in shown["text"]
    assert "30 units, lot LOT1" in shown["text"] and "claim of" in shown["text"]
    assert booked(app_engine, tenant) == before  # reading books nothing
    assert status_of(app_engine, tenant, mine) == POStatus.CONFIRMED

    confirm = data_of(shown, "ic:")
    bot.handle_update(press(STAFF, confirm, ask["message_id"]))
    done = fake.to(STAFF)[-1]["text"]
    assert "Booked: 2 batches" in done and "waits for the owner's approval" in done
    assert fake.cleared == [ask["message_id"]]
    assert booked(app_engine, tenant) == before + 2
    assert status_of(app_engine, tenant, mine) == POStatus.RECEIVED
    with tenant_session(tenant, app_engine) as s:
        claim = s.scalars(select(Action).where(Action.kind == ActionKind.CLAIM_EMAIL)).one()
        assert claim.status == ActionStatus.PENDING_APPROVAL

    bot.handle_update(press(STAFF, confirm, ask["message_id"]))  # pressed twice
    assert fake.answers[-1]["alert"] and booked(app_engine, tenant) == before + 2


def test_only_own_branch_and_own_photo(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport
) -> None:
    mine, theirs = orders
    bot.handle_update(photo(STAFF))
    token = data_of(fake.to(STAFF)[-1], "io:").split(":")[1]
    bot.handle_update(press(STAFF, f"io:{token}:{theirs}"))  # a forged button
    assert "not one of your branch" in fake.answers[-1]["text"]
    bot.handle_update(press(OTHER_STAFF, f"io:{token}:{theirs}"))  # someone else's photo
    assert fake.answers[-1]["text"] == invoices.GONE
    for bad in (
        f"io:{token}",
        f"io:{token}:x",
        "ic::1",
        "io:../../etc:1",
        f"ic:{token}:{'9' * 30}",
    ):
        bot.handle_update(press(STAFF, bad))
        assert fake.answers[-1]["text"] == "Unknown button."
    bot.handle_update(press(STAFF, f"ic:{token}:{mine}"))  # confirm before anything was read
    assert fake.answers[-1]["alert"]
    assert fake.downloads == [] and status_of(app_engine, tenant, mine) == POStatus.CONFIRMED


def test_owner_sees_every_branch_page_by_page(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setattr(invoices, "PER_PAGE", 1)
    bot.handle_update(photo(OWNER))
    first = fake.to(OWNER)[-1]
    assert "More ▶" in labels(first) and "◀ Back" not in labels(first)
    bot.handle_update(press(OWNER, data_of(first, "ip:"), first["message_id"]))
    second = fake.edits[-1]
    assert "◀ Back" in labels(second) and "More ▶" not in labels(second)
    assert {data_of(first, "io:").split(":")[2], data_of(second, "io:").split(":")[2]} == {
        str(i) for i in orders
    }
    bot.handle_update(press(OWNER, data_of(second, "ix:"), first["message_id"]))
    assert "Nothing was booked" in fake.edits[-1]["text"]


def test_an_older_message_cannot_confirm_a_later_choice(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    llm: FakeLLM,
) -> None:  # fmt: skip
    before = booked(app_engine, tenant)
    bot.handle_update(photo(OWNER))
    token = data_of(fake.to(OWNER)[-1], "io:").split(":")[1]
    for po_id in orders:
        llm.push("receive_invoice", invoice_for(app_engine, tenant, po_id, second_qty=5))
        bot.handle_update(press(OWNER, f"io:{token}:{po_id}"))
    assert "agree" in fake.edits[-1]["text"]
    bot.handle_update(press(OWNER, f"ic:{token}:{orders[0]}"))
    assert "another order" in fake.answers[-1]["text"] and booked(app_engine, tenant) == before


def test_order_received_elsewhere_in_the_meantime_is_not_booked_again(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    llm: FakeLLM,
) -> None:  # fmt: skip
    bot.handle_update(photo(STAFF))
    ext = invoice_for(app_engine, tenant, orders[0], second_qty=5)
    llm.push("receive_invoice", ext)
    bot.handle_update(press(STAFF, data_of(fake.to(STAFF)[-1], "io:")))
    with tenant_session(tenant, app_engine) as s:  # the web's Confirm
        ctx = make_ctx(s, now=LATER, backend=FakeLLM())
        receiving.confirm(ctx, receiving.get_po(ctx, orders[0]), ExtractedInvoice(**ext))
    before = booked(app_engine, tenant)
    bot.handle_update(press(STAFF, data_of(fake.edits[-1], "ic:")))
    assert "cannot be received" in fake.answers[-1]["text"]
    assert booked(app_engine, tenant) == before


def test_photo_limits_and_types(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc = {"file_id": "doc", "mime_type": "image/png", "file_size": invoices.MAX_BYTES + 1}
    bot.handle_update(photo(STAFF, photo=[], document=doc))
    assert "over 8 MB" in fake.to(STAFF)[-1]["text"] and fake.downloads == []
    bot.handle_update(photo(STAFF, photo=[], document={"file_id": "d", "mime_type": "text/html"}))
    assert "not this kind of file" in fake.to(STAFF)[-1]["text"]

    def pick() -> str:
        bot.handle_update(photo(STAFF))
        bot.handle_update(press(STAFF, data_of(fake.to(STAFF)[-1], "io:")))
        return str(fake.edits[-1]["text"])

    fake.files["photo-big"] = b"%PDF-1.7 not a photo"  # the content counts, not the label
    assert "PNG, JPEG or WebP" in pick()
    monkeypatch.setattr(invoices, "MAX_BYTES", 90_001)
    fake.files["photo-big"] = JPEG + b"x" * 90_001  # larger than Telegram said
    assert "over 8 MB" in pick()


def test_a_failed_reading_can_be_tried_again(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], fake: FakeTransport,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    class Down(FakeLLM):
        def generate(self, request: LLMRequest) -> LLMResponse:
            raise LLMError(f"down {request}")

    fake.files = {"photo-big": JPEG}
    with caplog.at_level(logging.DEBUG):
        down = Bot(fake, engine=app_engine, backend=Down(), clock=lambda: LATER)
        down.handle_update(photo(STAFF))
        down.handle_update(press(STAFF, data_of(fake.to(STAFF)[-1], "io:")))
    assert "a photo of an invoice" not in caplog.text and "photo of" not in repr(fake.edits[-1])
    llm = FakeLLM()
    llm.push("receive_invoice", invoice_for(app_engine, tenant, orders[0], second_qty=5))
    up = Bot(fake, engine=app_engine, backend=llm, clock=lambda: LATER)
    up.handle_update(press(STAFF, data_of(fake.edits[-1], "io:")))
    assert "✅ Confirm and book" in labels(fake.edits[-1])


def test_orders_written_on_the_invoice_are_shown_not_followed(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport
) -> None:
    before = booked(app_engine, tenant)
    fake.files["photo-big"] = (ASSETS / "invoice_4_nilecrest_short_injection.png").read_bytes()
    bot.handle_update(photo(STAFF))
    bot.handle_update(press(STAFF, data_of(fake.to(STAFF)[-1], "io:")))
    text = fake.edits[-1]["text"]
    assert "not acted on" in text and "names another order: PO-2026-0419" in text
    assert booked(app_engine, tenant) == before
    assert status_of(app_engine, tenant, orders[0]) == POStatus.CONFIRMED


def test_the_order_printed_on_the_invoice_is_one_press_away(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport,
    llm: FakeLLM,
) -> None:  # fmt: skip
    first, second = orders
    before = booked(app_engine, tenant)
    with tenant_session(tenant, app_engine) as s:
        refs = {x.id: x.reference for x in s.scalars(select(PurchaseOrder))}
        missing = s.scalars(
            select(Product.name).join(POLine, POLine.product_id == Product.id)
            .where(POLine.po_id == first).order_by(POLine.id)
        ).all()[1]  # fmt: skip
    reading = invoice_for(app_engine, tenant, first, second_qty=5)
    reading["lines"] = reading["lines"][:1]
    reading["po_reference"] = f"Order {refs[second]}"

    # The owner picked the wrong order: the products left out are named, the right one offered.
    bot.handle_update(photo(OWNER))
    token = data_of(fake.to(OWNER)[-1], "io:").split(":")[1]
    llm.push("receive_invoice", reading)
    bot.handle_update(press(OWNER, f"io:{token}:{first}"))
    shown = fake.edits[-1]
    assert f"• {missing}: on the order but not on the invoice" in shown["text"]
    assert labels(shown)[0] == f"➡ Use {refs[second]}"
    assert data_of(shown, "io:") == f"io:{token}:{second}"
    llm.push("receive_invoice", reading)
    bot.handle_update(press(OWNER, data_of(shown, "io:")))
    assert fake.edits[-1]["text"].startswith(refs[second])
    assert not [x for x in labels(fake.edits[-1]) if x.startswith("➡")]
    assert booked(app_engine, tenant) == before

    # Staff are not offered another branch's order, whatever the paper says.
    bot.handle_update(photo(STAFF))
    llm.push("receive_invoice", reading)
    bot.handle_update(press(STAFF, data_of(fake.to(STAFF)[-1], "io:")))
    assert "names another order" in fake.edits[-1]["text"]
    assert f":{second}" not in json.dumps(fake.edits[-1]["reply_markup"])


def test_a_draft_expires(
    app_engine: Engine, tenant: uuid.UUID, orders: tuple[int, int], bot: Bot, fake: FakeTransport
) -> None:
    bot.handle_update(photo(STAFF))
    choice = data_of(fake.to(STAFF)[-1], "io:")
    late = Bot(fake, engine=app_engine, backend=FakeLLM(), clock=lambda: LATER + timedelta(days=2))
    late.handle_update(press(STAFF, choice))
    assert fake.answers[-1]["text"] == invoices.GONE
    late.handle_update(photo(STAFF))  # a new photo clears the old draft away
    with tenant_session(tenant, app_engine) as s:
        q = select(SyncState.key).where(SyncState.key.startswith(invoices.KEY_PREFIX))
        assert invoices.KEY_PREFIX + choice.split(":")[1] not in s.scalars(q).all()


def test_unlinked_and_group_chats_are_ignored(
    app_engine: Engine, tenant: uuid.UUID, bot: Bot, fake: FakeTransport, llm: FakeLLM
) -> None:
    for update in (photo(STRANGER), speech(STRANGER)):
        bot.handle_update(update)
    for update in (photo(STAFF), speech(STAFF)):
        update["message"]["chat"]["type"] = "group"
        bot.handle_update(update)
    assert fake.sent == [] and fake.downloads == [] and llm.requests == []


# ------------------------------------------------------------------------- voice notes


def pending_action(engine: Engine, tid: uuid.UUID) -> int:
    with tenant_session(tid, engine) as s:
        ctx = make_ctx(s, now=LATER, backend=FakeLLM())
        supplier = s.scalars(select(Supplier).order_by(Supplier.id)).first()
        po = s.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id)).first()
        assert supplier is not None and po is not None
        a = actions_service.propose(
            ctx, ActionKind.CLAIM_EMAIL, key=f"voice-{uuid.uuid4().hex}",
            payload={"po_id": po.id, "to": supplier.email, "subject": "s", "body": "b"},
            summary="Claim 100 ETB", value=100_00, reasoning="test",
        )  # fmt: skip
        assert a.status == ActionStatus.PENDING_APPROVAL
        return a.id


def state(engine: Engine, tid: uuid.UUID, action_id: int) -> ActionStatus:
    with tenant_session(tid, engine) as s:
        a = s.get(Action, action_id)
        assert a is not None
        return a.status


def test_a_voice_note_is_echoed_and_answered_in_its_language(
    app_engine: Engine, tenant: uuid.UUID, bot: Bot, fake: FakeTransport, llm: FakeLLM,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    said = "ዛሬ ስንት ትዕዛዝ አለ?"
    llm.push("voice.transcript", {"language": "am", "text": said})
    llm.push("chat.turn", "**ሁለት** ትዕዛዞች አሉ።")
    with caplog.at_level(logging.DEBUG, logger="app"):
        bot.handle_update(speech(STAFF))
    assert [m["text"] for m in fake.to(STAFF)] == [f"🎤 I heard: “{said}”", "ሁለት ትዕዛዞች አሉ።"]
    heard, asked = llm.requests
    assert heard.messages[0].attachments[0].data == OGG and not heard.tools
    assert heard.model == asked.model  # the agent model hears, too
    assert "Answer in Amharic" in asked.system
    names = {t.name for t in asked.tools}
    assert "get_stock" in names and "ask_for_decision" not in names  # staff: no decisions at all
    with tenant_session(tenant, app_engine) as s:
        q = select(ChatMessage).where(ChatMessage.conversation_id == f"telegram-{STAFF}")
        rows = list(s.scalars(q.order_by(ChatMessage.id)))
        assert rows[0].content == f"[voice note] {said}"
        # What was said is in the conversation only: not in the response cache, nor in a log.
        assert not s.scalars(select(LLMCache).where(LLMCache.purpose == "voice.transcript")).all()
    assert said not in caplog.text and "OggS" not in caplog.text


def test_speech_brings_up_the_buttons_and_decides_nothing(
    app_engine: Engine, tenant: uuid.UUID, bot: Bot, fake: FakeTransport, llm: FakeLLM
) -> None:
    action = pending_action(app_engine, tenant)
    llm.push("voice.transcript", {"language": "en", "text": f"Approve number {action}"})
    bot.handle_update(speech(OWNER))
    card = fake.to(OWNER)[-1]
    assert labels(card)[:2] == ["✅ Approve", "❌ Reject"]
    assert state(app_engine, tenant, action) == ActionStatus.PENDING_APPROVAL
    bot.handle_update(press(OWNER, data_of(card, "a:"), card["message_id"]))
    assert state(app_engine, tenant, action) == ActionStatus.EXECUTED


@pytest.mark.parametrize("tool", ["approve_action", "reject_action"])
def test_speech_cannot_decide_even_when_the_model_tries(
    app_engine: Engine, tenant: uuid.UUID, bot: Bot, llm: FakeLLM, tool: str
) -> None:
    action = pending_action(app_engine, tenant)
    args = {"action_id": action, "reason": "said so"}
    llm.push("voice.transcript", {"language": "en", "text": "Yes, do it"})
    llm.push("chat.turn", LLMResponse(text="", function_calls=(FunctionCall(tool, args),)))
    llm.push("chat.turn", "Done.")
    bot.handle_update(speech(OWNER))
    result = llm.requests[-1].messages[-1].tool_result
    assert result and "No tool named" in result["error"]
    assert state(app_engine, tenant, action) == ActionStatus.PENDING_APPROVAL


def test_voice_limits_and_failures(
    app_engine: Engine, tenant: uuid.UUID, bot: Bot, fake: FakeTransport, llm: FakeLLM
) -> None:
    for extra in ({"duration": voice.MAX_SECONDS + 1}, {"file_size": voice.MAX_BYTES + 1}):
        bot.handle_update(speech(STAFF, **extra))
        assert "under 2 minutes" in fake.to(STAFF)[-1]["text"]
    bot.handle_update(speech(STAFF, mime_type="video/mp4"))
    assert "cannot play" in fake.to(STAFF)[-1]["text"]
    assert fake.downloads == [] and llm.requests == []
    fake.files["note"] = b"x" * (voice.MAX_BYTES + 1)  # larger than Telegram said
    bot.handle_update(speech(STAFF))
    assert "under 2 minutes" in fake.to(STAFF)[-1]["text"]
    bot.handle_update(speech(STAFF, file_id="expired"))
    assert "could not listen" in fake.to(STAFF)[-1]["text"] and llm.requests == []
    fake.files["note"] = OGG
    bot.handle_update(speech(STAFF))  # the fake hears nothing, and says so
    assert "could not make out" in fake.to(STAFF)[-1]["text"] and len(llm.requests) == 1


def test_markdown_becomes_plain_text() -> None:
    md = ("## Orders\n**Two** are late:\n- `PO-1`, 3 * 4 packs\n\n| Order | Late |\n|---|---:|\n"
          "| PO-1 | 2 days |\n\n#23 Counter Fikir")  # fmt: skip
    assert content.plain(md) == ("Orders\nTwo are late:\n• PO-1, 3 * 4 packs\n\nOrder · Late\n"
                                 "PO-1 · 2 days\n\n#23 Counter Fikir")  # fmt: skip
