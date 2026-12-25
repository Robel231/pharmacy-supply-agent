"""What the bot says: plain-text renderings of the same records the API serves (the
briefing stored on the plan run, pending actions, the plan summary). Nothing here
decides or computes anything; amounts are formatted from the stored santim values."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Action, AuditLog, PlanRun
from app.models.enums import ActionStatus, UserRole
from app.services.auth import AuthUser
from app.services.briefing import birr, next_money
from app.telegram.transport import Markup, buttons

TOP_LINES = 5
MAX_PENDING = 10


_FENCE = re.compile(r"^ *(```|~~~).*$\n?", re.M)
_HEADING = re.compile(r"^ {0,3}#{1,6} +", re.M)
_DIVIDER = re.compile(r"^ *\|? *:?-{2,}:? *(\| *:?-{2,}:? *)*\|? *$\n?", re.M)
_ROW = re.compile(r"^ *\|(.+)\| *$", re.M)
_BULLET = re.compile(r"^( *)[-*+] +", re.M)
_MARKS = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|`([^`\n]+)`")


def plain(answer: str) -> str:
    """The chat agent's Markdown as the plain text Telegram shows: no marks, bullets as
    dots, and a table row as its cells on one line."""
    text = _FENCE.sub("", answer)
    text = _DIVIDER.sub("", text)
    text = _ROW.sub(lambda m: " · ".join(c.strip() for c in m.group(1).split("|")), text)
    text = _HEADING.sub("", text)
    text = _BULLET.sub(r"\1• ", text)
    return _MARKS.sub(lambda m: m.group(1) or m.group(2), text).strip()


def approval_buttons(action_id: int) -> Markup:
    return buttons(
        [
            [("✅ Approve", f"a:{action_id}"), ("❌ Reject", f"r:{action_id}")],
            [("❓ Why", f"w:{action_id}")],
        ]
    )


def latest_morning(session: Session) -> PlanRun | None:
    run: PlanRun | None = session.scalar(
        select(PlanRun).where(PlanRun.kind == "morning").order_by(PlanRun.id.desc()).limit(1)
    )
    return run


def pending_actions(session: Session) -> list[Action]:
    """Waiting for a decision, largest value first (the order the briefing lists them)."""
    return list(
        session.scalars(
            select(Action)
            .where(Action.status == ActionStatus.PENDING_APPROVAL)
            .order_by(Action.value.desc(), Action.id)
        )
    )


def briefing_text(run: PlanRun | None, user: AuthUser) -> str:
    """The user's own briefing: the owner's, or the one for the staff member's branch."""
    if run is None:
        return "There is no morning plan yet. It is made every day at 06:00."
    key = "owner" if user.role == UserRole.OWNER else f"branch:{user.branch_id}"
    b = run.briefings.get(key)
    if b is None:
        return f"No briefing for you in the plan of {run.plan_date.isoformat()}."
    return f"{b['headline']}\n{run.plan_date.isoformat()}\n\n{b['text']}"


def action_text(a: Action) -> str:
    reasons = [r["message"] for r in a.policy_reasons if r.get("effect") != "auto"][:2]
    lines = [
        f"#{a.id} · {a.kind.value.replace('_', ' ')} · {birr(a.value)} ETB",
        a.summary,
    ]
    if reasons:
        lines.append("Needs you because: " + " ".join(reasons))
    return "\n".join(lines)


def why_text(session: Session, a: Action) -> str:
    """The policy's reasons and the reasoning recorded when the action was proposed."""
    decision = a.policy_decision.value if a.policy_decision else "not decided"
    lines = [f"#{a.id} {a.summary}", "", f"Policy: {decision.replace('_', ' ')}"]
    lines += [f"• {r['message']}" for r in a.policy_reasons] or ["• no rule applied"]
    proposed: str | None = session.scalar(
        select(AuditLog.reasoning_summary)
        .where(AuditLog.action_id == a.id, AuditLog.event == "action_proposed")
        .order_by(AuditLog.id)
        .limit(1)
    )
    lines += ["", "Why the plan proposed it:", proposed or "No reasoning was recorded."]
    return "\n".join(lines)


def plan_text(run: PlanRun | None) -> str:
    """This week's plan: spend against budget, protected sales, the biggest lines."""
    if run is None:
        return "There is no morning plan yet. It is made every day at 06:00."
    out = [
        f"Buying plan {run.plan_date.isoformat()}",
        f"Spend {birr(run.spend)} ETB of {birr(run.budget)} ETB left "
        f"(weekly budget {birr(run.weekly_budget)} ETB, {birr(run.committed)} ETB already "
        f"committed).",
        f"The plan needs {birr(run.needs or run.spend)} ETB in all.",
        f"Protects {birr(run.protected_sales)} ETB of expected sales "
        f"({birr(run.protected_margin)} ETB margin).",
    ]
    nm = next_money(run)
    if nm and nm["extra_sales"] > 0:
        out.append(
            f"The next 10,000 ETB would protect {birr(nm['extra_sales'])} ETB more sales "
            f"({', '.join(nm['products'][:3])})."
        )
    lines: list[dict[str, Any]] = sorted(
        run.lines, key=lambda ln: ln["protected_margin"], reverse=True
    )[:TOP_LINES]
    if lines:
        out += ["", f"Top lines of {len(run.lines)}, by margin protected:"]
        out += [
            f"• {ln['product']} · {ln['branch']}: {ln['packs']} packs from {ln['supplier']}, "
            f"{birr(ln['cost'])} ETB"
            for ln in lines
        ]
    if run.deferred:
        out.append(f"{len(run.deferred)} lines are left unfunded this week.")
    return "\n".join(out)
