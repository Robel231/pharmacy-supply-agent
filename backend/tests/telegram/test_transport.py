"""The Bot API client (on httpx's mock transport: no network), the polling loop, the
webhook secret, and the refusal to start without a token."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.config import get_settings
from app.telegram import __main__ as cli
from app.telegram import webhook
from app.telegram.runner import run_poller
from app.telegram.transport import (
    BotApiTransport,
    FakeTransport,
    FileTooBigError,
    TelegramError,
    buttons,
)

TOKEN = "123456:SECRET-test-token"


def client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_send_message_and_inline_keyboard_payload() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 9}})

    t = BotApiTransport(TOKEN, client=client(handler))
    kb = buttons([[("Approve", "a:1"), ("Reject", "r:1")]])
    assert t.send_message("42", "hello", kb) == {"message_id": 9}
    assert seen[0].url.path == f"/bot{TOKEN}/sendMessage"
    body = json.loads(seen[0].content)
    assert body == {"chat_id": "42", "text": "hello", "reply_markup": kb,
                    "link_preview_options": {"is_disabled": True}}  # fmt: skip
    assert kb["inline_keyboard"][0][1] == {"text": "Reject", "callback_data": "r:1"}


def test_long_text_is_clipped_to_telegrams_limit() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": {}})

    BotApiTransport(TOKEN, client=client(handler)).send_message("1", "x" * 9000)
    assert len(seen[0]["text"]) == 4096


def test_errors_never_contain_the_token() -> None:
    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {req.url}")

    def refused(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})

    def garbage(req: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>bad gateway</html>")

    for handler in (down, refused, garbage):
        with pytest.raises(TelegramError) as e:
            BotApiTransport(TOKEN, client=client(handler)).get_me()
        assert TOKEN not in str(e.value) and "SECRET" not in str(e.value)
        # A chained httpx error (its message carries the URL) is hidden from tracebacks.
        assert e.value.__context__ is None or e.value.__suppress_context__


def test_download_is_capped_and_never_shows_the_token(caplog: pytest.LogCaptureFixture) -> None:
    claims, sent, status = {"file_path": "voice/f.oga", "file_size": 5}, b"12345", 200
    asked: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        asked.append(req.url.path)
        if req.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": claims})
        return httpx.Response(status, content=sent)

    t = BotApiTransport(TOKEN, client=client(handler))
    assert t.download("f1", 5) == b"12345"
    assert asked[-1] == f"/file/bot{TOKEN}/voice/f.oga"
    claims = {"file_path": "voice/f.oga", "file_size": 6}
    with pytest.raises(FileTooBigError):
        t.download("f1", 5)
    assert asked[-1].endswith("/getFile")  # refused on the stated size, nothing fetched
    claims, sent = {"file_path": "voice/f.oga"}, b"123456"  # no size stated: counted instead
    with pytest.raises(FileTooBigError):
        t.download("f1", 5)
    status = 404
    with pytest.raises(TelegramError) as e:
        t.download("f1", 5)
    assert TOKEN not in str(e.value) and TOKEN not in caplog.text


def test_no_token_no_transport() -> None:
    with pytest.raises(TelegramError, match="TELEGRAM_BOT_TOKEN"):
        BotApiTransport("")


class Recorder:
    def __init__(self) -> None:
        self.handled: list[int] = []

    def handle_update(self, update: dict[str, Any]) -> None:
        self.handled.append(update["update_id"])


def test_poller_acknowledges_with_the_next_offset_and_backs_off() -> None:
    offsets: list[int | None] = []
    sleeps: list[float] = []
    script: list[Any] = [
        TelegramError("getUpdates failed: timeout"),
        [{"update_id": 5}, {"update_id": 6}],
        [],
    ]

    class Flaky:
        def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[Any]:
            offsets.append(offset)
            step = script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step  # type: ignore[no-any-return]

    rec = Recorder()
    run_poller(
        rec,  # type: ignore[arg-type]
        Flaky(),  # type: ignore[arg-type]
        stop=lambda: not script,
        sleep=sleeps.append,
    )
    assert rec.handled == [5, 6]
    assert offsets == [None, None, 7]  # 7 acknowledges 5 and 6
    assert sleeps == [2.0]


def test_fake_transport_replays_queued_updates() -> None:
    t = FakeTransport()
    t.updates = [{"update_id": 1}, {"update_id": 2}]
    assert [u["update_id"] for u in t.get_updates(2)] == [2]
    assert t.get_updates() == []


def test_webhook_checks_the_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = Recorder()
    update = {"update_id": 3}
    monkeypatch.setattr(
        webhook,
        "get_settings",
        lambda: get_settings().model_copy(update={"telegram_webhook_secret": "s3cret"}),
    )
    assert webhook.handle_webhook(update, "s3cret", bot=rec) is True  # type: ignore[arg-type]
    assert webhook.handle_webhook(update, "wrong", bot=rec) is False  # type: ignore[arg-type]
    assert webhook.handle_webhook(update, None, bot=rec) is False  # type: ignore[arg-type]
    assert rec.handled == [3]
    monkeypatch.setattr(
        webhook,
        "get_settings",
        lambda: get_settings().model_copy(update={"telegram_webhook_secret": ""}),
    )
    assert webhook.handle_webhook(update, "", bot=rec) is False  # type: ignore[arg-type]
    assert rec.handled == [3]  # no secret configured: every call refused


def test_bot_refuses_to_start_without_a_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = get_settings().model_copy(
        update={"telegram_bot_token": "", "telegram_bot_username": ""}
    )
    monkeypatch.setattr(cli, "get_settings", lambda: empty)
    assert cli.main([]) == 2
    assert "TELEGRAM_BOT_TOKEN" in capsys.readouterr().err
    assert cli.main(["link", "--email", "owner@selam.example"]) == 2  # no username either
    assert "TELEGRAM_BOT_USERNAME" in capsys.readouterr().err
