"""The chat agent: Gemini function calling over the typed tool registry.

One user message runs at most `MAX_STEPS` model turns: the model either answers or
asks for tool calls; each call runs through `agent.tools.call` (validated arguments,
role checks) and its result goes back as a tool message. Every tool call is logged on
the assistant's `chat_messages` row and in the audit log. The conversation's recent
turns (text only) are sent as context.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.adapters.llm import LLMError, Message
from app.adapters.llm.client import Usage
from app.agent import tools
from app.agent.prompts import PLANNER_SYSTEM, SPOKEN_SYSTEM
from app.models import ChatMessage
from app.models.enums import UserRole
from app.services.audit import audit
from app.services.context import Ctx
from app.timeutil import EAT

MAX_STEPS = 6
HISTORY_TURNS = 10
SPOKEN_MARK = "[voice note]"


@dataclass
class ChatReply:
    conversation_id: str
    answer: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    to_decide: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """The shape of the API's `ChatOut`."""
        return {
            "conversation_id": self.conversation_id,
            "answer": self.answer,
            "tool_calls": self.tool_calls,
            "tokens_in": self.usage.tokens_in,
            "tokens_out": self.usage.tokens_out,
        }


# What happens while the answer is made, for a page that shows it live: `tool_start`,
# `tool_end`, `text` (a piece of the answer) and `text_reset` (drop the text so far).
Emit = Callable[[dict[str, Any]], None]


def _silent(event: dict[str, Any]) -> None:
    """Nobody watches: the reply is all the caller needs."""


def history(ctx: Ctx, conversation_id: str) -> list[Message]:
    """The recent turns of this user's own conversation. The id comes from the client, so
    another user's conversation must not become context."""
    rows = list(
        ctx.session.scalars(
            select(ChatMessage)
            .where(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.user_id == ctx.user_id,
            )
            .order_by(ChatMessage.id.desc())
            .limit(HISTORY_TURNS)
        )
    )
    return [Message("user" if r.role == "user" else "model", r.content) for r in reversed(rows)]


def ask(
    ctx: Ctx,
    text: str,
    *,
    role: UserRole,
    user_name: str,
    conversation_id: str | None = None,
    emit: Emit = _silent,
    spoken_in: str | None = None,
) -> ChatReply:
    """Answer one message. `spoken_in` says it is the transcript of a voice note, and in
    which language: the answer comes in that language, and no tool can approve or reject
    (`ChatReply.to_decide` lists the actions to show with buttons instead)."""
    conv = conversation_id or uuid.uuid4().hex
    if spoken_in:
        text = f"{SPOKEN_MARK} {text}"  # so later turns know it was speech, too

    def on_text(delta: str | None) -> None:
        emit({"type": "text_reset"} if delta is None else {"type": "text", "delta": delta})

    messages = [*history(ctx, conv), Message("user", text)]
    ctx.session.add(
        ChatMessage(
            tenant_id=ctx.tenant_id,
            conversation_id=conv,
            user_id=ctx.user_id,
            role="user",
            content=text,
            created_at=ctx.now,
        )
    )
    system = PLANNER_SYSTEM.format(
        pharmacy=ctx.tenant_name,
        today=ctx.now.astimezone(EAT).date().isoformat(),
        user=user_name,
        role=role.value.replace("_", " "),
    )
    if spoken_in:
        system += SPOKEN_SYSTEM.format(language=spoken_in)
    tc = tools.ToolContext(ctx, role, ctx.user_id, spoken=spoken_in is not None)
    specs = tools.specs(role, spoken=tc.spoken)
    reply = ChatReply(conv, "", to_decide=tc.to_decide)
    answer = ""
    for _ in range(MAX_STEPS):
        try:
            step = ctx.llm.step(
                purpose="chat.turn",
                system=system,
                messages=messages,
                tools=specs,
                ref=f"chat:{conv}",
                on_text=on_text,
            )
        except LLMError as e:
            answer = f"Sorry, the assistant is unavailable right now ({str(e)[:120]})."
            break
        reply.usage.add(step.usage)
        resp = step.response
        if not resp.function_calls:
            answer = resp.text.strip()
            break
        messages.append(
            Message("model", resp.text, function_calls=resp.function_calls, raw=resp.raw)
        )
        if resp.text:
            emit({"type": "text_reset"})  # a remark before the tool calls, not the answer
        for fc in resp.function_calls:
            n = len(reply.tool_calls)
            emit({"type": "tool_start", "index": n, "name": fc.name, "args": fc.args})
            t0 = time.perf_counter()
            result = tools.call(tc, fc.name, fc.args)
            ms = round((time.perf_counter() - t0) * 1000)
            emit({"type": "tool_end", "index": n, "result": result, "ms": ms})
            reply.tool_calls.append({"name": fc.name, "args": fc.args, "result": result})
            messages.append(Message("tool", tool_name=fc.name, tool_result=result))
    else:
        # Out of tool steps: ask once more without tools, so the user gets the best
        # answer the gathered results allow rather than a refusal.
        messages.append(
            Message(
                "user",
                "Answer my question now from the tool results above, without calling "
                "more tools. Say briefly what you could not check.",
            )
        )
        try:
            step = ctx.llm.step(
                purpose="chat.turn",
                system=system,
                messages=messages,
                tools=[],
                ref=f"chat:{conv}",
                on_text=on_text,
            )
            reply.usage.add(step.usage)
            answer = step.response.text.strip()
        except LLMError:
            answer = ""
        answer = answer or "I could not finish that in a few steps; please ask more specifically."
    reply.answer = answer or "I have no answer to that."
    ctx.session.add(
        ChatMessage(
            tenant_id=ctx.tenant_id,
            conversation_id=conv,
            user_id=ctx.user_id,
            role="assistant",
            content=reply.answer,
            tool_calls=[{"name": c["name"], "args": c["args"]} for c in reply.tool_calls],
            tokens_in=reply.usage.tokens_in,
            tokens_out=reply.usage.tokens_out,
            created_at=ctx.now,
        )
    )
    if reply.tool_calls:
        audit(
            ctx,
            "chat_tool_calls",
            inputs={"conversation_id": conv, "question": text[:500]},
            reasoning=reply.answer[:1000],
            tool_calls=[{"name": c["name"], "args": c["args"]} for c in reply.tool_calls],
            usage=reply.usage,
            approver_id=ctx.user_id,
        )
    ctx.session.flush()
    return reply
