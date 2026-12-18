"""The Telegram Bot API behind a small interface: plain httpx in production, a
recording fake in tests (which never touch the network).

Only the calls the bot needs: long polling (`getUpdates`), `sendMessage` with an inline
keyboard, `answerCallbackQuery`, and `editMessageText` (to replace the buttons with the
outcome). The bot token is part of every Bot API URL, so errors are redacted before they
leave this module and the `httpx` request log (which prints URLs) is silenced.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

import httpx

API = "https://api.telegram.org"
MAX_TEXT = 4096  # Telegram's limit for one message

Markup = dict[str, Any]


class TelegramError(RuntimeError):
    """A Bot API call failed. The message never contains the bot token."""


class Transport(Protocol):
    def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict[str, Any]]: ...

    def send_message(
        self, chat_id: str, text: str, reply_markup: Markup | None = None
    ) -> dict[str, Any]: ...

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> None: ...

    def edit_message(
        self, chat_id: str, message_id: int, text: str, reply_markup: Markup | None = None
    ) -> None: ...


def buttons(rows: list[list[tuple[str, str]]]) -> Markup:
    """An inline keyboard from rows of (label, callback_data)."""
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": data} for label, data in row] for row in rows
        ]
    }


def clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


class BotApiTransport:
    """Bot API over httpx (no extra dependency)."""

    def __init__(self, token: str, *, client: httpx.Client | None = None) -> None:
        if not token:
            raise TelegramError("TELEGRAM_BOT_TOKEN is not set")
        self._token = token
        # httpx logs every request URL at INFO, and the URL carries the token.
        logging.getLogger("httpx").setLevel(logging.WARNING)
        self._client = client or httpx.Client(timeout=httpx.Timeout(15.0, read=45.0))

    def _call(self, method: str, **params: Any) -> Any:
        read_timeout = float(params.get("timeout", 0)) + 15.0
        try:
            r = self._client.post(
                f"{API}/bot{self._token}/{method}",
                json={k: v for k, v in params.items() if v is not None},
                timeout=httpx.Timeout(15.0, read=read_timeout),
            )
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise TelegramError(
                f"{method} failed: {type(e).__name__}: {str(e).replace(self._token, '<token>')}"
            ) from None
        if not body.get("ok"):
            raise TelegramError(f"{method} refused: {body.get('description', r.status_code)}")
        return body["result"]

    def get_me(self) -> dict[str, Any]:
        result: dict[str, Any] = self._call("getMe")
        return result

    def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = self._call(
            "getUpdates",
            offset=offset,
            timeout=timeout,
            allowed_updates=["message", "callback_query"],
        )
        return result

    def send_message(
        self, chat_id: str, text: str, reply_markup: Markup | None = None
    ) -> dict[str, Any]:
        result: dict[str, Any] = self._call(
            "sendMessage", chat_id=chat_id, text=clip(text), reply_markup=reply_markup
        )
        return result

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> None:
        self._call(
            "answerCallbackQuery",
            callback_query_id=callback_id,
            text=text[:200] or None,
            show_alert=alert or None,
        )

    def edit_message(
        self, chat_id: str, message_id: int, text: str, reply_markup: Markup | None = None
    ) -> None:
        self._call(
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=clip(text),
            reply_markup=reply_markup,
        )


class FakeTransport:
    """Records what the bot sends; tests queue updates and read `sent` back."""

    def __init__(self) -> None:
        self.updates: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self._next_id = 100

    def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict[str, Any]]:
        out = [u for u in self.updates if offset is None or u["update_id"] >= offset]
        self.updates = []
        return out

    def send_message(
        self, chat_id: str, text: str, reply_markup: Markup | None = None
    ) -> dict[str, Any]:
        self._next_id += 1
        msg = {
            "message_id": self._next_id,
            "chat_id": str(chat_id),
            "text": clip(text),
            "reply_markup": reply_markup,
        }
        self.sent.append(msg)
        return {"message_id": self._next_id}

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> None:
        self.answers.append({"id": callback_id, "text": text, "alert": alert})

    def edit_message(
        self, chat_id: str, message_id: int, text: str, reply_markup: Markup | None = None
    ) -> None:
        self.edits.append(
            {
                "chat_id": str(chat_id),
                "message_id": message_id,
                "text": clip(text),
                "reply_markup": reply_markup,
            }
        )

    def to(self, chat_id: str) -> list[dict[str, Any]]:
        """Messages sent to one chat."""
        return [m for m in self.sent if m["chat_id"] == str(chat_id)]
