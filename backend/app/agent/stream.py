"""One chat answer as a stream of events, for the web app.

The agent runs in its own thread with its own transaction, and its events cross to the
HTTP response through a queue. Closing the browser therefore stops the events, not the
work: the question, the answer and every tool call are still committed, and the page
finds them under the conversation id. `done` is sent only after the commit and carries
the whole answer; the text before it is a preview.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager
from typing import Any

from app.agent.chat import ask
from app.models.enums import UserRole
from app.services.context import Ctx

log = logging.getLogger(__name__)

# Opens one committed-on-success transaction with the agent context in it.
OpenCtx = Callable[[], AbstractContextManager[Ctx]]

FAILED = "The assistant could not finish this answer."


async def stream_answer(
    open_ctx: OpenCtx,
    text: str,
    *,
    role: UserRole,
    user_name: str,
    conversation_id: str,
) -> AsyncIterator[dict[str, Any]]:
    loop = asyncio.get_running_loop()
    events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def emit(event: dict[str, Any] | None) -> None:
        try:
            loop.call_soon_threadsafe(events.put_nowait, event)
        except RuntimeError:  # the server is stopping: nobody listens any more
            log.debug("chat event dropped: the event loop is closed")

    def run() -> None:
        try:
            with open_ctx() as ctx:
                reply = ask(
                    ctx,
                    text,
                    role=role,
                    user_name=user_name,
                    conversation_id=conversation_id,
                    emit=emit,
                )
            emit({"type": "done", "reply": reply.as_dict()})
        except Exception:
            log.exception("chat answer failed")  # rolled back: nothing was saved
            emit({"type": "error", "message": FAILED})
        finally:
            emit(None)

    yield {"type": "start", "conversation_id": conversation_id}
    threading.Thread(target=run, name="chat-answer", daemon=True).start()
    while (event := await events.get()) is not None:
        yield event
