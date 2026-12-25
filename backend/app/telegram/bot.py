"""The bot: a thin interface over the services the API uses.

Every update is resolved to a user first (`linking.resolve_chat`); an unlinked chat gets a
polite refusal and nothing else. Work then runs in a tenant-scoped transaction, exactly
like an API request: row-level security applies, and approvals call
`services.actions.approve/reject` (policy re-check, audit log, execution) with the user's
identity and `channel="telegram"`. Plain text goes to `agent.chat.ask`, the chat agent
behind `POST /api/v1/chat`.

A photo of a delivery invoice becomes a received order in `telegram.invoices`; a voice note
is written down by `telegram.voice` and asked like typed text, without the tools that
decide anything. Files are fetched only for a linked chat and only after the size and length
Telegram states are checked, stay in memory, and are never logged.

Commands: /start <token>, /help, /briefing, /pending, /plan. Button data is
`a:<id>` (approve), `r:<id>` (reject) and `w:<id>` (why), and for an invoice photo
`io:<draft>:<order>`, `ip:<draft>:<page>`, `ic:<draft>:<order>` (confirm), `ix:<draft>`.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import Engine

from app.adapters.llm.types import LLMBackend, LLMError
from app.agent.chat import ask
from app.db import get_engine, tenant_session
from app.models import Action
from app.models.enums import ActionStatus, UserRole
from app.services import actions as actions_service
from app.services.auth import AuthUser
from app.services.context import Ctx, make_ctx
from app.telegram import content, invoices, linking, voice
from app.telegram.transport import FileTooBigError, TelegramError, Transport, buttons

log = logging.getLogger(__name__)

HELP = (
    "Commands:\n"
    "/briefing: your morning briefing\n"
    "/pending: actions waiting for your approval (owner)\n"
    "/plan: this week's buying plan (owner)\n"
    "Photo of a delivery invoice: check it against the order and book the stock\n"
    "Anything else you write, or say in a voice note in Amharic or English, goes to the "
    "assistant."
)
NOT_LINKED = (
    "This chat is not linked to a Pharmacy Supply Agent account, so I cannot share anything "
    "or act here. Ask your pharmacy owner for a link, or run "
    "`python -m app.telegram link --email <you>` on the server, then open it."
)
OWNER_ONLY = "Only the pharmacy owner can do that."
PHOTO_TOO_BIG = f"That photo is over {invoices.MAX_BYTES // 2**20} MB. Please send a smaller one."
VOICE_TOO_LONG = f"Please keep a voice note under {voice.MAX_SECONDS // 60} minutes."


class Bot:
    def __init__(
        self,
        transport: Transport,
        *,
        engine: Engine | None = None,
        backend: LLMBackend | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.t = transport
        self.engine = engine or get_engine()
        self.backend = backend
        self.clock = clock

    # --- entry point -----------------------------------------------------------------

    def handle_update(self, update: dict[str, Any]) -> None:
        """Handle one update; never raises (a bad update must not stop the poller)."""
        try:
            if "callback_query" in update:
                self._callback(update["callback_query"])
            elif "message" in update:
                self._message(update["message"])
        except Exception:
            log.exception("update %s failed", update.get("update_id"))
            chat = (update.get("message") or {}).get("chat", {}).get("id")
            if chat is not None:
                self._say(str(chat), "Something went wrong on my side. Please try again.")

    def _say(self, chat_id: str, text: str, markup: dict[str, Any] | None = None) -> None:
        try:
            self.t.send_message(chat_id, text, markup)
        except Exception:
            log.exception("could not send a message to chat %s", chat_id)

    def _ctx(self, session: Any, user: AuthUser) -> Ctx:
        return make_ctx(
            session,
            actor=f"user:{user.user_id}",
            user_id=user.user_id,
            backend=self.backend,
            now=self.clock() if self.clock else None,
        )

    # --- messages --------------------------------------------------------------------

    def _message(self, msg: dict[str, Any]) -> None:
        chat = msg.get("chat", {})
        text = (msg.get("text") or "").strip()
        chat_id = str(chat.get("id"))
        if not text:
            self._file(chat_id, chat, msg)
            return
        if chat.get("type", "private") != "private":
            self._say(chat_id, "I only work in private chats.")
            return
        cmd, arg = "", ""
        if text.startswith("/"):
            head, _, arg = text.partition(" ")
            cmd, arg = head.split("@")[0].lower(), arg.strip()
        if cmd == "/start" and arg:
            self._link(chat_id, arg)
            return
        user = linking.resolve_chat(chat_id, self.engine)
        if user is None:
            self._say(chat_id, NOT_LINKED)
        elif cmd in ("/start", "/help"):
            self._say(chat_id, f"Hello {user.full_name}.\n\n{HELP}")
        elif cmd == "/briefing":
            self._briefing(chat_id, user)
        elif cmd == "/pending":
            self._pending(chat_id, user)
        elif cmd == "/plan":
            self._plan(chat_id, user)
        elif cmd:
            self._say(chat_id, f"I do not know {cmd}.\n\n{HELP}")
        else:
            self._chat(chat_id, user, text)

    def _link(self, chat_id: str, token: str) -> None:
        user = linking.redeem(token, chat_id, self.engine, self.clock() if self.clock else None)
        if user is None:
            self._say(chat_id, "That link is invalid, already used or expired. Ask for a new one.")
        else:
            self._say(
                chat_id, f"Linked: {user.full_name} ({user.role.replace('_', ' ')}).\n\n{HELP}"
            )

    def _briefing(self, chat_id: str, user: AuthUser) -> None:
        with tenant_session(user.tenant_id, self.engine) as s:
            text = content.briefing_text(content.latest_morning(s), user)
        self._say(chat_id, text)

    def _pending(self, chat_id: str, user: AuthUser) -> None:
        if user.role != UserRole.OWNER:
            self._say(chat_id, OWNER_ONLY)
            return
        with tenant_session(user.tenant_id, self.engine) as s:
            waiting = content.pending_actions(s)
            cards = [(content.action_text(a), content.approval_buttons(a.id)) for a in waiting]
        if not cards:
            self._say(chat_id, "Nothing is waiting for your approval.")
            return
        for text, markup in cards[: content.MAX_PENDING]:
            self._say(chat_id, text, markup)
        if len(cards) > content.MAX_PENDING:
            self._say(chat_id, f"{len(cards) - content.MAX_PENDING} more: /pending again after "
                      "deciding these.")  # fmt: skip

    def _plan(self, chat_id: str, user: AuthUser) -> None:
        if user.role != UserRole.OWNER:
            self._say(chat_id, OWNER_ONLY)
            return
        with tenant_session(user.tenant_id, self.engine) as s:
            text = content.plan_text(content.latest_morning(s))
        self._say(chat_id, text)

    def _chat(
        self, chat_id: str, user: AuthUser, text: str, *, spoken_in: str | None = None
    ) -> None:
        with tenant_session(user.tenant_id, self.engine) as s:
            reply = ask(
                self._ctx(s, user),
                text,
                role=UserRole(user.role),
                user_name=user.full_name,
                conversation_id=f"telegram-{chat_id}",
                spoken_in=spoken_in,
            )
            cards = [
                (content.action_text(a), content.approval_buttons(a.id))
                for a in (s.get(Action, i) for i in reply.to_decide)
                if a is not None
            ]
        self._say(chat_id, content.plain(reply.answer))
        for card, markup in cards:
            self._say(chat_id, card, markup)

    # --- photos and voice notes ------------------------------------------------------

    def _file(self, chat_id: str, chat: dict[str, Any], msg: dict[str, Any]) -> None:
        """A message without text. Unlinked and group chats are ignored: nothing they send is
        fetched."""
        if chat.get("type", "private") != "private":
            return
        user = linking.resolve_chat(chat_id, self.engine)
        if user is None:
            return
        if "voice" in msg:
            self._voice(chat_id, user, msg["voice"])
        elif (image := invoices.file_of(msg)) is not None:
            self._photo(chat_id, user, image)
        elif "document" in msg or "audio" in msg or "video" in msg:
            self._say(chat_id, "I can read invoice photos and voice notes, not this kind of file.")

    def _photo(self, chat_id: str, user: AuthUser, image: dict[str, Any]) -> None:
        if int(image.get("file_size") or 0) > invoices.MAX_BYTES:
            self._say(chat_id, PHOTO_TOO_BIG)
            return
        with tenant_session(user.tenant_id, self.engine) as s:
            reply = invoices.start(self._ctx(s, user), user, str(image["file_id"]))
        self._say(chat_id, reply.text, reply.markup)

    def _voice(self, chat_id: str, user: AuthUser, note: dict[str, Any]) -> None:
        mime = str(note.get("mime_type") or "audio/ogg").split(";")[0]
        if (
            int(note.get("duration") or 0) > voice.MAX_SECONDS
            or int(note.get("file_size") or 0) > voice.MAX_BYTES
        ):
            self._say(chat_id, VOICE_TOO_LONG)
            return
        if mime not in voice.MIME_TYPES:
            self._say(chat_id, "I cannot play that kind of recording. Please use a voice note.")
            return
        try:
            sound = self.t.download(str(note["file_id"]), voice.MAX_BYTES)
            with tenant_session(user.tenant_id, self.engine) as s:
                heard = voice.transcribe(self._ctx(s, user), sound, mime)
        except FileTooBigError:
            self._say(chat_id, VOICE_TOO_LONG)
            return
        except (TelegramError, LLMError) as e:
            log.warning("voice note not transcribed: %s", type(e).__name__)
            self._say(chat_id, "I could not listen to that just now. Please try again, or type it.")
            return
        if not heard.text:
            self._say(chat_id, "I could not make out what was said. Please try again, or type it.")
            return
        self._say(chat_id, f"🎤 I heard: “{heard.text}”")
        language = voice.LANGUAGES.get(heard.language, "the language of the voice note")
        self._chat(chat_id, user, heard.text, spoken_in=language)

    def _invoice_button(
        self, cb_id: str, chat_id: str, message_id: int, user: AuthUser, verb: str, raw: str
    ) -> None:
        """One press on an invoice's buttons. The message with the buttons becomes the
        outcome, so an old choice cannot be pressed again."""

        def show(reply: invoices.Reply) -> None:
            self.t.edit_message(chat_id, message_id, reply.text, reply.markup)

        try:
            token, number = invoices.parse_button(raw)
            if number is None and verb != "ix":
                raise ValueError("no number")
        except ValueError:
            self.t.answer_callback(cb_id, "Unknown button.")
            return
        n = number or 0
        if verb == "io":
            self._read_invoice(cb_id, user, token, n, show)
            return
        try:
            with tenant_session(user.tenant_id, self.engine) as s:
                ctx = self._ctx(s, user)
                if verb == "ip":
                    reply = invoices.turn_page(ctx, user, token, n)
                elif verb == "ic":
                    reply = invoices.book(ctx, user, token, n)
                else:
                    reply = invoices.discard(ctx, user, token)
        except invoices.InvoiceError as e:
            self.t.answer_callback(cb_id, str(e), alert=True)
            return
        self.t.answer_callback(cb_id)
        if verb == "ic":  # keep what was checked above what was booked
            self._drop_buttons(chat_id, message_id)
            self._say(chat_id, reply.text)
        else:
            show(reply)

    def _drop_buttons(self, chat_id: str, message_id: int) -> None:
        try:
            self.t.remove_buttons(chat_id, message_id)
        except TelegramError:  # the stock is booked either way, and a second press is refused
            log.warning("could not remove the buttons of a booked invoice")

    def _read_invoice(
        self,
        cb_id: str,
        user: AuthUser,
        token: str,
        po_id: int,
        show: Callable[[invoices.Reply], None],
    ) -> None:
        try:
            with tenant_session(user.tenant_id, self.engine) as s:
                file_id, po = invoices.photo_of(self._ctx(s, user), user, token, po_id)
        except invoices.InvoiceError as e:
            self.t.answer_callback(cb_id, str(e), alert=True)
            return
        self.t.answer_callback(cb_id)
        show(invoices.Reply(f"Reading the invoice and checking it against {po}…"))
        again = buttons([[("🔄 Try again", f"io:{token}:{po_id}"), ("✖ Drop", f"ix:{token}")]])
        try:
            image = self.t.download(file_id, invoices.MAX_BYTES)
            with tenant_session(user.tenant_id, self.engine) as s:
                reply = invoices.read(self._ctx(s, user), user, token, po_id, image)
        except invoices.InvoiceError as e:
            reply = invoices.Reply(str(e))
        except FileTooBigError:
            reply = invoices.Reply(PHOTO_TOO_BIG)
        except (TelegramError, LLMError) as e:
            log.warning("invoice photo not read: %s", type(e).__name__)
            sorry = "I could not read the photo just now. Nothing was booked."
            reply = invoices.Reply(sorry, again)
        show(reply)

    # --- buttons ---------------------------------------------------------------------

    def _callback(self, cb: dict[str, Any]) -> None:
        cb_id = str(cb["id"])
        msg = cb.get("message") or {}
        chat_id = str(msg.get("chat", {}).get("id", ""))
        user = linking.resolve_chat(chat_id, self.engine) if chat_id else None
        if user is None:
            self.t.answer_callback(cb_id, "This chat is not linked to an account.", alert=True)
            return
        verb, _, raw = str(cb.get("data", "")).partition(":")
        if verb in ("io", "ip", "ic", "ix") and msg.get("message_id") is not None:
            self._invoice_button(cb_id, chat_id, int(msg["message_id"]), user, verb, raw)
            return
        if verb not in ("a", "r", "w") or not raw.isdigit():
            self.t.answer_callback(cb_id, "Unknown button.")
            return
        if user.role != UserRole.OWNER:
            self.t.answer_callback(cb_id, OWNER_ONLY, alert=True)
            return
        action_id = int(raw)
        if verb == "w":
            self._why(cb_id, chat_id, user, action_id)
            return
        outcome, toast, final = self._decide(user, action_id, approve=verb == "a")
        self.t.answer_callback(cb_id, toast)
        if final and msg.get("message_id") is not None:
            self.t.edit_message(
                chat_id, int(msg["message_id"]), f"{msg.get('text', '')}\n\n{outcome}", None
            )
        else:
            self._say(chat_id, outcome)

    def _why(self, cb_id: str, chat_id: str, user: AuthUser, action_id: int) -> None:
        with tenant_session(user.tenant_id, self.engine) as s:
            a = s.get(Action, action_id)  # row-level security: only this tenant's actions
            text = content.why_text(s, a) if a is not None else None
        self.t.answer_callback(cb_id)
        self._say(chat_id, text or "I cannot find that action.")

    def _decide(self, user: AuthUser, action_id: int, *, approve: bool) -> tuple[str, str, bool]:
        """Approve or reject through the action service. Returns (text for the chat, toast,
        whether the buttons should go)."""
        with tenant_session(user.tenant_id, self.engine) as s:
            ctx = self._ctx(s, user)
            # Row-level security hides other tenants' actions: they are "not found" here.
            if s.get(Action, action_id) is None:
                return "I cannot find that action.", "Not found", False
            try:
                if approve:
                    a = actions_service.approve(
                        ctx, action_id, user_id=user.user_id, channel="telegram"
                    )
                else:
                    a = actions_service.reject(
                        ctx, action_id, user_id=user.user_id, channel="telegram"
                    )
            except actions_service.ActionError as e:
                return f"Not changed: {e}.", "Already decided", True
            s.flush()
            if a.status == ActionStatus.EXECUTED:
                return f"✅ Approved and done. {a.summary}", "Approved", True
            if a.status == ActionStatus.REJECTED:
                return "❌ Rejected.", "Rejected", True
            if a.status == ActionStatus.FORBIDDEN:
                why = "; ".join(
                    r["message"] for r in a.policy_reasons if r["effect"] == "forbidden"
                )
                return f"⛔ Not allowed by policy: {why}", "Refused by policy", True
            return f"⚠️ Approved, but it failed: {a.error}", "Failed", True
