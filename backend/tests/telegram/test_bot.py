"""The bot on a FakeTransport, a FakeLLM and the real test database (as the app role):
linking, refusals, the morning push, approve / reject / why through the action service,
the policy re-check at approval, role and tenant isolation, and the chat agent."""

from __future__ import annotations

import itertools
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from app.adapters.llm import FakeLLM
from app.adapters.llm.types import FunctionCall, LLMResponse
from app.agent import chat
from app.db import tenant_session
from app.models import Action, Approval, AuditLog, ChatMessage, PlanRun, SyncState, User
from app.models.enums import ActionKind, ActionStatus, ApprovalDecision, PolicyDecision, UserRole
from app.services.context import make_ctx
from app.telegram import linking, notify
from app.telegram.bot import NOT_LINKED, Bot
from app.telegram.transport import FakeTransport
from tests.telegram.conftest import CHATS, LATER, NOW, first_user, pending_ids

pytestmark = pytest.mark.db

_ids = itertools.count(1)


def text_update(chat: str, text: str) -> dict[str, Any]:
    n = next(_ids)
    return {
        "update_id": n,
        "message": {
            "message_id": n,
            "chat": {"id": int(chat), "type": "private"},
            "from": {"id": int(chat)},
            "text": text,
        },
    }


def press(chat: str, data: str, message_id: int = 55, text: str = "card") -> dict[str, Any]:
    n = next(_ids)
    return {
        "update_id": n,
        "callback_query": {
            "id": f"cb{n}",
            "from": {"id": int(chat)},
            "data": data,
            "message": {
                "message_id": message_id,
                "chat": {"id": int(chat), "type": "private"},
                "text": text,
            },
        },
    }


def link(engine: Engine, bot: Bot, chat: str, email: str) -> None:
    token = linking.create_link_token(email, engine, now=LATER)
    bot.handle_update(text_update(chat, f"/start {token}"))


def email_of(engine: Engine, tid: uuid.UUID, role: UserRole) -> str:
    return first_user(engine, tid, role).email


@pytest.fixture(scope="module")
def linked(app_engine: Engine, tg_tenant: uuid.UUID, tg_other: uuid.UUID) -> None:
    """The owner and a staff member of the planned tenant, and the other tenant's owner,
    each linked to their own chat."""
    boot = Bot(FakeTransport(), engine=app_engine, backend=FakeLLM(), clock=lambda: LATER)
    link(app_engine, boot, CHATS.owner, email_of(app_engine, tg_tenant, UserRole.OWNER))
    link(app_engine, boot, CHATS.staff, email_of(app_engine, tg_tenant, UserRole.BRANCH_STAFF))
    link(app_engine, boot, CHATS.other_owner, email_of(app_engine, tg_other, UserRole.OWNER))


def action_state(engine: Engine, tid: uuid.UUID, action_id: int) -> ActionStatus:
    with tenant_session(tid, engine) as s:
        a = s.get(Action, action_id)
        assert a is not None
        return a.status


def audit_rows(engine: Engine, tid: uuid.UUID, action_id: int) -> list[AuditLog]:
    with tenant_session(tid, engine) as s:
        rows = list(
            s.scalars(select(AuditLog).where(AuditLog.action_id == action_id).order_by(AuditLog.id))
        )
        s.expunge_all()
        return rows


def approvals(engine: Engine, tid: uuid.UUID, action_id: int) -> list[Approval]:
    with tenant_session(tid, engine) as s:
        rows = list(s.scalars(select(Approval).where(Approval.action_id == action_id)))
        s.expunge_all()
        return rows


def test_linking_with_a_one_time_token(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    staff = next(
        u
        for u in _users(app_engine, tg_tenant)
        if u.role == UserRole.BRANCH_STAFF and u.telegram_chat_id is None
    )
    token = linking.create_link_token(staff.email, app_engine, now=LATER)
    assert len(token) <= 64  # Telegram's limit for a deep-link parameter
    assert linking.deep_link("@psa_bot", token) == f"https://t.me/psa_bot?start={token}"
    # Only a hash is stored: the database does not hold a usable token.
    with tenant_session(tg_tenant, app_engine) as s:
        keys = list(s.scalars(select(SyncState.key).where(SyncState.key.like("telegram_link:%"))))
    assert keys and all(token not in k for k in keys)

    bot.handle_update(text_update("7010", f"/start {token}"))
    assert (
        "Linked" in fake.to("7010")[-1]["text"] and staff.full_name in fake.to("7010")[-1]["text"]
    )
    assert _chat_of(app_engine, tg_tenant, staff.id) == "7010"

    # It works once: the same token from another chat is refused.
    bot.handle_update(text_update("7011", f"/start {token}"))
    assert "invalid" in fake.to("7011")[-1]["text"]
    assert linking.resolve_chat("7011", app_engine) is None


def test_expired_and_unknown_tokens_are_refused(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    owner = email_of(app_engine, tg_tenant, UserRole.OWNER)
    old = linking.create_link_token(owner, app_engine, now=LATER - timedelta(hours=2))
    bot.handle_update(text_update("7020", f"/start {old}"))
    bot.handle_update(text_update("7020", "/start not-a-token"))
    bot.handle_update(text_update("7020", f"/start {tg_tenant.hex}{'x' * 16}"))
    assert all("invalid" in m["text"] for m in fake.to("7020")) and len(fake.to("7020")) == 3
    assert linking.resolve_chat("7020", app_engine) is None
    with pytest.raises(linking.LinkError):
        linking.create_link_token("nobody@nowhere.example", app_engine)


def _users(engine: Engine, tid: uuid.UUID) -> list[User]:
    with tenant_session(tid, engine) as s:
        rows = list(s.scalars(select(User).order_by(User.id)))
        s.expunge_all()
        return rows


def _chat_of(engine: Engine, tid: uuid.UUID, user_id: int) -> str | None:
    with tenant_session(tid, engine) as s:
        u = s.get(User, user_id)
        assert u is not None
        return u.telegram_chat_id


def test_a_chat_belongs_to_one_user(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    tg_other: uuid.UUID,
    bot: Bot,
) -> None:
    a = email_of(app_engine, tg_tenant, UserRole.OWNER)
    b = email_of(app_engine, tg_other, UserRole.OWNER)
    link(app_engine, bot, "7030", a)
    link(app_engine, bot, "7030", b)  # the same chat now means the other tenant's owner
    who = linking.resolve_chat("7030", app_engine)
    assert who is not None and who.tenant_id == tg_other
    assert first_user(app_engine, tg_tenant, UserRole.OWNER).telegram_chat_id != "7030"
    linking.unlink_chat("7030", app_engine)
    assert linking.resolve_chat("7030", app_engine) is None


def test_unlinked_chat_gets_a_polite_refusal(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    ids = pending_ids(app_engine, tg_tenant)
    assert ids
    for text in ("/briefing", "/pending", "/plan", "How much stock do we have?", "/start"):
        bot.handle_update(text_update(CHATS.stranger, text))
    bot.handle_update(press(CHATS.stranger, f"a:{ids[0]}"))
    assert [m["text"] for m in fake.to(CHATS.stranger)] == [NOT_LINKED] * 5
    assert "not linked" in fake.answers[-1]["text"] and fake.answers[-1]["alert"]
    assert fake.edits == []
    assert pending_ids(app_engine, tg_tenant) == ids  # nothing was decided
    # Group chats are not served at all.
    group = text_update("-100", "/briefing")
    group["message"]["chat"]["type"] = "group"
    bot.handle_update(group)
    assert fake.to("-100")[-1]["text"] == "I only work in private chats."


def test_morning_push_sends_briefings_and_approval_cards_once(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    fake: FakeTransport,
) -> None:
    with tenant_session(tg_tenant, app_engine) as s:
        run = s.scalars(select(PlanRun).where(PlanRun.kind == "morning")).first()
        assert run is not None
        ctx = make_ctx(s, now=LATER, backend=FakeLLM())
        waiting = pending_ids(app_engine, tg_tenant)
        assert notify.send_morning(ctx, run, fake, app_engine) == 2
        assert notify.send_morning(ctx, run, fake, app_engine) == 0  # once per day and user
    owner_msgs, staff_msgs = fake.to(CHATS.owner), fake.to(CHATS.staff)
    assert "Needs" in owner_msgs[0]["text"] or "budget" in owner_msgs[0]["text"].lower()
    cards = owner_msgs[1:]
    assert len(cards) == min(len(waiting), 10)
    by_value = sorted(waiting, key=lambda i: -_value(app_engine, tg_tenant, i))
    for card, aid in zip(cards, by_value, strict=False):  # at most ten cards are sent
        kb = card["reply_markup"]["inline_keyboard"]
        assert [b["callback_data"] for row in kb for b in row] == [
            f"a:{aid}",
            f"r:{aid}",
            f"w:{aid}",
        ]
        assert [b["text"] for row in kb for b in row] == ["✅ Approve", "❌ Reject", "❓ Why"]
    assert len(staff_msgs) == 1 and staff_msgs[0]["reply_markup"] is None  # no approvals for staff


def _value(engine: Engine, tid: uuid.UUID, action_id: int) -> int:
    with tenant_session(tid, engine) as s:
        a = s.get(Action, action_id)
        assert a is not None
        return a.value


def test_approve_goes_through_the_action_service_policy_and_audit(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    aid = pending_ids(app_engine, tg_tenant)[0]
    owner = first_user(app_engine, tg_tenant, UserRole.OWNER)
    bot.handle_update(press(CHATS.owner, f"a:{aid}", message_id=77, text="the card"))

    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.EXECUTED
    (ap,) = approvals(app_engine, tg_tenant, aid)
    assert (ap.user_id, ap.channel, ap.decision) == (
        owner.id,
        "telegram",
        ApprovalDecision.APPROVED,
    )
    events = {r.event: r for r in audit_rows(app_engine, tg_tenant, aid)}
    approved = events["action_approved"]
    assert approved.approver_id == owner.id
    assert approved.policy_decision == "needs_approval"  # the engine ran again at approval
    assert (
        approved.inputs["channel"] == "telegram" and approved.inputs["actor"] == f"user:{owner.id}"
    )
    assert "action_executed" in events
    # The buttons are replaced by the outcome, and the tap is acknowledged.
    (edit,) = fake.edits
    assert edit["message_id"] == 77 and edit["reply_markup"] is None
    assert edit["text"].startswith("the card") and "Approved" in edit["text"]
    assert fake.answers[-1]["text"] == "Approved"
    # A second tap changes nothing and says so.
    bot.handle_update(press(CHATS.owner, f"a:{aid}", message_id=77))
    assert "Not changed" in fake.edits[-1]["text"]
    assert len(approvals(app_engine, tg_tenant, aid)) == 1


def test_reject_records_the_decision(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    aid = pending_ids(app_engine, tg_tenant)[0]
    owner = first_user(app_engine, tg_tenant, UserRole.OWNER)
    bot.handle_update(press(CHATS.owner, f"r:{aid}", message_id=78))
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.REJECTED
    (ap,) = approvals(app_engine, tg_tenant, aid)
    assert (ap.user_id, ap.channel, ap.decision) == (
        owner.id,
        "telegram",
        ApprovalDecision.REJECTED,
    )
    rejected = [r for r in audit_rows(app_engine, tg_tenant, aid) if r.event == "action_rejected"]
    assert len(rejected) == 1 and rejected[0].approver_id == owner.id
    assert "Rejected" in fake.edits[-1]["text"] and fake.edits[-1]["reply_markup"] is None
    # It cannot be approved afterwards.
    bot.handle_update(press(CHATS.owner, f"a:{aid}", message_id=78))
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.REJECTED


def test_policy_still_refuses_at_approval(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    """A counter-offer past the round limit waits for approval, but the hard rule holds
    when the owner taps Approve: the engine says forbidden, nothing is sent."""
    with tenant_session(tg_tenant, app_engine) as s:
        a = Action(
            tenant_id=tg_tenant,
            kind=ActionKind.COUNTER_OFFER,
            status=ActionStatus.PENDING_APPROVAL,
            payload={"round": 99, "rfq_id": 0},
            summary="Counter-offer round 99",
            value=1_000_00,
            policy_decision=PolicyDecision.NEEDS_APPROVAL,
            policy_reasons=[{"code": "x", "message": "asked", "effect": "needs_approval"}],
            idempotency_key=f"tg-test-forbidden-{uuid.uuid4()}",
            created_by="agent",
            created_at=NOW,
        )
        s.add(a)
        s.flush()
        aid = a.id
    bot.handle_update(press(CHATS.owner, f"a:{aid}", message_id=79))
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.FORBIDDEN
    assert "Not allowed by policy" in fake.edits[-1]["text"]
    assert not any(
        ap.decision == ApprovalDecision.APPROVED for ap in approvals(app_engine, tg_tenant, aid)
    )
    events = [r.event for r in audit_rows(app_engine, tg_tenant, aid)]
    assert "approval_refused_by_policy" in events and "action_executed" not in events


def test_why_shows_policy_reasons_and_the_plan_reasoning(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    aid = pending_ids(app_engine, tg_tenant)[0]
    bot.handle_update(press(CHATS.owner, f"w:{aid}"))
    reply = fake.to(CHATS.owner)[-1]["text"]
    assert "Policy: needs approval" in reply and "Why the plan proposed it:" in reply
    with tenant_session(tg_tenant, app_engine) as s:
        a = s.get(Action, aid)
        assert a is not None
        assert all(r["message"] in reply for r in a.policy_reasons)
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.PENDING_APPROVAL
    assert fake.edits == []  # the buttons stay


def test_a_user_cannot_decide_another_tenants_action(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    tg_other: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    aid = pending_ids(app_engine, tg_tenant)[0]
    before = len(audit_rows(app_engine, tg_tenant, aid))
    for verb in ("a", "r", "w"):
        bot.handle_update(press(CHATS.other_owner, f"{verb}:{aid}"))
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.PENDING_APPROVAL
    assert approvals(app_engine, tg_tenant, aid) == []
    assert len(audit_rows(app_engine, tg_tenant, aid)) == before
    assert all("cannot find" in m["text"] for m in fake.to(CHATS.other_owner))
    with tenant_session(tg_other, app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Approval)) == 0
    # The other owner's own queue holds none of this tenant's actions.
    bot.handle_update(text_update(CHATS.other_owner, "/pending"))
    assert all(f"#{aid} " not in m["text"] for m in fake.to(CHATS.other_owner))


def test_staff_cannot_approve_and_see_no_cash_plan(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    aid = pending_ids(app_engine, tg_tenant)[0]
    bot.handle_update(press(CHATS.staff, f"a:{aid}"))
    assert fake.answers[-1]["alert"] and "owner" in fake.answers[-1]["text"]
    assert action_state(app_engine, tg_tenant, aid) == ActionStatus.PENDING_APPROVAL
    for cmd in ("/pending", "/plan"):
        bot.handle_update(text_update(CHATS.staff, cmd))
    assert [m["text"] for m in fake.to(CHATS.staff)] == ["Only the pharmacy owner can do that."] * 2
    bot.handle_update(text_update(CHATS.staff, "/briefing"))
    branch_headline = fake.to(CHATS.staff)[-1]["text"].splitlines()[0]
    with tenant_session(tg_tenant, app_engine) as s:
        run = s.scalars(select(PlanRun).where(PlanRun.kind == "morning")).first()
        assert run is not None
        assert branch_headline in {
            b["headline"] for k, b in run.briefings.items() if k.startswith("branch:")
        }


def test_briefing_pending_and_plan_commands(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    waiting = pending_ids(app_engine, tg_tenant)
    assert waiting
    bot.handle_update(text_update(CHATS.owner, "/briefing"))
    with tenant_session(tg_tenant, app_engine) as s:
        run = s.scalars(select(PlanRun).where(PlanRun.kind == "morning")).first()
        assert run is not None
        owner_brief = run.briefings["owner"]
        top = max(run.lines, key=lambda ln: ln["protected_margin"])
        spend, budget = run.spend, run.budget
    brief = fake.to(CHATS.owner)[-1]["text"]
    assert brief.startswith(owner_brief["headline"]) and owner_brief["text"] in brief

    fake.sent.clear()
    bot.handle_update(text_update(CHATS.owner, "/pending"))
    cards = fake.to(CHATS.owner)
    assert len(cards) == len(waiting)
    assert all(c["reply_markup"] is not None for c in cards)
    assert {f"a:{i}" for i in waiting} == {
        b["callback_data"]
        for c in cards
        for row in c["reply_markup"]["inline_keyboard"]
        for b in row
        if b["callback_data"].startswith("a:")
    }

    fake.sent.clear()
    bot.handle_update(text_update(CHATS.owner, "/plan"))
    plan = fake.to(CHATS.owner)[-1]["text"]
    assert f"Spend {spend / 100:,.0f} ETB of {budget / 100:,.0f} ETB" in plan
    assert "Protects" in plan and "Top lines" in plan and top["product"] in plan


def test_plain_text_goes_to_the_chat_agent(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    bot: Bot,
    fake: FakeTransport,
) -> None:
    owner = first_user(app_engine, tg_tenant, UserRole.OWNER)
    bot.handle_update(text_update(CHATS.owner, "What is waiting for my approval?"))
    answer = fake.to(CHATS.owner)[-1]["text"]
    assert answer and "went wrong" not in answer
    with tenant_session(tg_tenant, app_engine) as s:
        rows = list(
            s.scalars(
                select(ChatMessage).where(ChatMessage.conversation_id == f"telegram-{CHATS.owner}")
            )
        )
        assert [r.role for r in rows] == ["user", "assistant"] and rows[1].content == answer
        assert rows[0].user_id == owner.id
        assert [c["name"] for c in rows[1].tool_calls] == ["list_actions"]
        logged = s.scalars(select(AuditLog).where(AuditLog.event == "chat_tool_calls")).all()
        assert any(r.approver_id == owner.id for r in logged)


def test_chat_out_of_tool_steps_still_answers_from_what_it_gathered(
    app_engine: Engine,
    tg_tenant: uuid.UUID,
    linked: None,
    fake: FakeTransport,
) -> None:
    llm = FakeLLM()
    for _ in range(chat.MAX_STEPS):
        llm.push(
            "chat.turn", LLMResponse(text="", function_calls=(FunctionCall("plan_summary", {}),))
        )
    llm.push("chat.turn", "Piassa is most at risk: it has the most unfunded lines.")
    bot = Bot(fake, engine=app_engine, backend=llm, clock=lambda: LATER)
    bot.handle_update(text_update(CHATS.owner, "Which branch is most at risk of stockouts?"))
    assert (
        fake.to(CHATS.owner)[-1]["text"]
        == "Piassa is most at risk: it has the most unfunded lines."
    )
    last = llm.requests[-1]
    assert not last.tools  # the final turn may not call tools
    summary = next(
        m.tool_result for m in last.messages if m.role == "tool" and m.tool_name == "plan_summary"
    )
    assert summary and "by_branch" in summary


def test_a_failing_update_does_not_stop_the_bot(
    app_engine: Engine,
    linked: None,
    fake: FakeTransport,
) -> None:
    class Boom:
        def structured(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("model exploded")

        def generate(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("model exploded")

    bot = Bot(fake, engine=app_engine, backend=Boom(), clock=lambda: LATER)  # type: ignore[arg-type]
    bot.handle_update(text_update(CHATS.owner, "hello"))
    assert fake.to(CHATS.owner)[-1]["text"]  # an apology, not silence
    bot.handle_update({"update_id": 1, "edited_message": {}})  # ignored without error
