"""Long polling for local runs: `getUpdates` in a loop, one update at a time.

Telegram keeps updates until they are acknowledged by asking for a higher offset, so a
crash re-delivers at most the update being handled; approving twice is harmless because
the action service refuses a decision on an action that is no longer waiting."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from app.telegram.bot import Bot
from app.telegram.transport import TelegramError, Transport

log = logging.getLogger(__name__)


def run_poller(
    bot: Bot,
    transport: Transport,
    *,
    stop: Callable[[], bool] = lambda: False,
    poll_timeout: int = 30,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    offset: int | None = None
    failures = 0
    while not stop():
        try:
            updates = transport.get_updates(offset, poll_timeout)
            failures = 0
        except TelegramError as e:
            failures += 1
            wait = min(60.0, 2.0**failures)
            log.warning("%s; retrying in %.0f s", e, wait)
            sleep(wait)
            continue
        for update in updates:
            offset = int(update["update_id"]) + 1
            bot.handle_update(update)
