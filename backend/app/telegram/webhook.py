"""Webhook mode: a function the API can mount later, for example

    @router.post("/telegram/webhook")
    def telegram(update: dict, x_telegram_bot_api_secret_token: Header = "") -> dict:
        if not handle_webhook(update, x_telegram_bot_api_secret_token):
            raise HTTPException(401)
        return {"ok": True}

Register the URL with `setWebhook` and the same value as `secret_token` in
TELEGRAM_WEBHOOK_SECRET. Telegram retries slow replies, so a host should run this in a
background task. Not mounted on the API yet."""

from __future__ import annotations

import hmac
from typing import Any

from app.config import get_settings
from app.telegram.bot import Bot
from app.telegram.transport import BotApiTransport


def handle_webhook(
    update: dict[str, Any], secret_header: str | None, *, bot: Bot | None = None
) -> bool:
    """Check the secret header, then handle the update. False means "refused": no secret
    configured, or the header does not match (compared in constant time)."""
    expected = get_settings().telegram_webhook_secret
    if not expected or not secret_header or not hmac.compare_digest(secret_header, expected):
        return False
    (bot or Bot(BotApiTransport(get_settings().telegram_bot_token))).handle_update(update)
    return True
