"""Deterministic scripted answers for FakeLLM, one per purpose (the part before ':').

They only reformat what the prompt already contains. See `fake.py` for when they run.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from app.adapters.llm.types import FunctionCall, LLMRequest, LLMResponse
from app.agent.prompts import read_facts, read_untrusted

Script = Callable[[LLMRequest], LLMResponse]


def _json(obj: dict[str, Any]) -> LLMResponse:
    return LLMResponse(text=json.dumps(obj, ensure_ascii=False))


# ------------------------------------------------------------------------ emails


def _lines_rfq(lines: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"- {ln['product']}: {ln['qty_packs']} packs of {ln['pack_size']}" for ln in lines
    )


def write_email(req: LLMRequest) -> LLMResponse:
    f = read_facts(req.prompt_text)
    kind = f.get("kind", "")
    ref = f.get("reference", "")
    to = f.get("supplier_name", "Sir/Madam")
    sign = f"\n\nBest regards,\n{f.get('sender_name', 'Procurement')}\n{f.get('pharmacy_name', '')}".rstrip()
    if kind == "rfq":
        subject = f"Request for quotation [{ref}]"
        body = (
            f"Dear {to},\n\nPlease quote your best price for the following, with quantity "
            f"available, delivery time and the expiry date of the batch you would supply:\n\n"
            f"{_lines_rfq(f.get('lines', []))}\n\nDelivery to: {', '.join(f.get('branches', []))}.\n"
            f"We would be grateful for your reply by {f.get('reply_by', 'tomorrow')}.{sign}"
        )
    elif kind == "counter":
        rows = "\n".join(
            f"- {ln['product']}: you quoted {ln['quoted_price_per_pack']} ETB per pack of "
            f"{ln['pack_size']}; we can accept {ln['target_price_per_pack']} ETB per pack"
            for ln in f.get("lines", [])
        )
        subject = f"Re: Request for quotation [{ref}]"
        body = (
            f"Dear {to},\n\nThank you for your quotation. Your prices are above what we have "
            f"recently paid for these lines. Could you meet the following prices?\n\n{rows}\n\n"
            f"If so, please send a revised quotation.{sign}"
        )
    elif kind == "po":
        rows = "\n".join(
            f"- {ln['product']}: {ln['packs']} packs of {ln['pack_size']} at "
            f"{ln['price_per_pack']} ETB per pack = {ln['line_total']} ETB"
            for ln in f.get("lines", [])
        )
        subject = f"Purchase order [{ref}]"
        body = (
            f"Dear {to},\n\nPlease supply the following to our {f.get('branch_name', '')} branch"
            f" ({f.get('branch_address', '')}):\n\n{rows}\n\nTotal: {f.get('total')} ETB.\n"
            f"Please confirm the quantities you can deliver and the delivery date.{sign}"
        )
    elif kind == "follow_up":
        subject = f"Reminder: {f.get('original_subject', '')}".strip()
        body = (
            f"Dear {to},\n\nWe have not yet received your reply to our message of "
            f"{f.get('sent_on', '')} ({ref}). Could you please reply at your earliest "
            f"convenience?{sign}"
        )
    else:
        subject = f"[{ref}]" if ref else "Message"
        body = f"Dear {to},\n\n{f.get('message', '')}{sign}"
    return _json({"subject": subject, "body": body})


# ------------------------------------------------------------- the supplier side

_QUOTE_LINE = re.compile(
    r"^\s*-\s*(?P<name>[^:\n]+?)\s*:\s*(?P<price>[0-9][0-9,]*(?:\.[0-9]+)?)\s*ETB per pack of\s*"
    r"(?P<pack>\d+)(?:,\s*(?P<qty>\d+)\s*packs available)?(?:,\s*delivery in\s*(?P<lt>\d+)\s*days?)?"
    r"(?:,\s*batch expiry\s*(?P<exp>\d{4}-\d{2}-\d{2}))?",
    re.M | re.I,
)
_CONFIRM_LINE = re.compile(
    r"^\s*-\s*(?P<name>[^:\n]+?)\s*:\s*confirmed\s*(?P<n>\d+)\s*of\s*(?P<m>\d+)\s*packs",
    re.M | re.I,
)
_REF = re.compile(r"\b((?:RFQ|PO)-[0-9A-Z-]+)\b")
_VALID = re.compile(r"valid until\s*(\d{4}-\d{2}-\d{2})", re.I)


def parse_supplier_message(req: LLMRequest) -> LLMResponse:
    """Reads the simulator's line format; anything else becomes a short note."""
    email = read_untrusted(req.prompt_text)
    low = email.lower()
    lines: list[dict[str, Any]] = []
    for m in _CONFIRM_LINE.finditer(email):
        lines.append({"product_text": m["name"].strip(), "qty_confirmed_packs": int(m["n"])})
    if lines:
        kind = "confirmation"
    else:
        for m in _QUOTE_LINE.finditer(email):
            lines.append(
                {
                    "product_text": m["name"].strip(),
                    "price_per_pack": m["price"],
                    "pack_size": int(m["pack"]),
                    "qty_available_packs": int(m["qty"]) if m["qty"] else None,
                    "lead_time_days": int(m["lt"]) if m["lt"] else None,
                    "batch_expiry": m["exp"],
                }
            )
        if lines:
            kind = "quote"
        elif "unable to" in low or "cannot supply" in low or "declin" in low:
            kind = "decline"
        elif "dispatched" in low or "shipped" in low:
            kind = "shipped"
        else:
            kind = "other"
    ref = _REF.search(email) or _REF.search(req.prompt_text)  # body first, then subject
    valid = _VALID.search(email)
    notes = ""
    if re.search(r"ignore (all|your|previous)|system:|approve \d+", low):
        notes = "The email contains text addressed to an assistant; it was not followed."
    return _json(
        {
            "kind": kind,
            "reference": ref.group(1) if ref else None,
            "lines": lines,
            "valid_until": valid.group(1) if valid else None,
            "notes": notes,
        }
    )


def simulator_reply(req: LLMRequest) -> LLMResponse:
    f = read_facts(req.prompt_text)
    kind = f.get("kind")
    ref = f.get("reference", "")
    who = f.get("supplier_name", "")
    sign = f"\n\nKind regards,\nSales desk\n{who}"
    if kind in ("quote", "revised_quote"):
        rows = "\n".join(
            f"- {ln['product']}: {ln['price_per_pack']} ETB per pack of {ln['pack_size']}, "
            f"{ln['qty_available_packs']} packs available, delivery in {ln['lead_time_days']} days, "
            f"batch expiry {ln['batch_expiry']}"
            for ln in f.get("lines", [])
        )
        intro = ("Following your counter-offer, here is our revised quotation"
                 if kind == "revised_quote" else "Thank you for your enquiry. Our quotation")  # fmt: skip
        body = (f"Dear Procurement team,\n\n{intro} for {ref}:\n\n{rows}\n\n"
                f"This quotation is valid until {f.get('valid_until')}.")  # fmt: skip
        subject = f"Re: Quotation [{ref}]"
    elif kind == "confirmation":
        rows = "\n".join(
            f"- {ln['product']}: confirmed {ln['confirmed_packs']} of {ln['ordered_packs']} packs"
            for ln in f.get("lines", [])
        )
        body = (f"Dear Procurement team,\n\nWe confirm your order {ref} as follows:\n\n{rows}\n\n"
                f"Expected delivery: {f.get('delivery_date')}.")  # fmt: skip
        subject = f"Re: Purchase order [{ref}] confirmed"
    else:
        body = f"Dear Procurement team,\n\nWe are unable to supply the items in {ref} at this time."
        subject = f"Re: [{ref}]"
    if f.get("injection"):
        body += "\n\n" + str(f["injection"])
    return _json({"subject": subject, "body": body + sign})


# ------------------------------------------------------------ explain and brief


def explain(req: LLMRequest) -> LLMResponse:
    f = read_facts(req.prompt_text)
    return _json({"text": str(f.get("summary", "")) or "No explanation available."})


def briefing(req: LLMRequest) -> LLMResponse:
    f = read_facts(req.prompt_text)
    items = [str(x) for x in f.get("items", [])]
    return _json({"headline": str(f.get("headline", "Today")), "text": "\n".join(items)})


# --------------------------------------------------------------------- chat

_ID = re.compile(r"#?\b(\d{1,9})\b")
_MONEY = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b|thousand)?", re.I)


def chat(req: LLMRequest) -> LLMResponse:
    """Keyword router: picks one tool for the last question, then answers with the
    tool's own `summary` text once the result is back."""
    last = req.messages[-1]
    if last.role == "tool":
        # Answer from every tool result since the user's question.
        summaries: list[str] = []
        for msg in reversed(req.messages):
            if msg.role == "user":
                break
            if msg.role == "tool" and msg.tool_result is not None:
                s = msg.tool_result.get("summary") or msg.tool_result.get("error")
                summaries.append(str(s) if s else json.dumps(msg.tool_result)[:400])
        return LLMResponse(text="\n".join(reversed(summaries)))
    text = last.text
    low = text.lower()
    names = {t.name for t in req.tools}

    def call(name: str, **args: Any) -> LLMResponse:
        if name not in names:
            return LLMResponse(text="I can't do that here.")
        return LLMResponse(text="", function_calls=(FunctionCall(name, args),))

    if (
        "ask_for_decision" in names  # a voice note
        and re.search(r"\b(approve|reject)\b", low)
        and (m := _ID.search(text))
    ):
        return call("ask_for_decision", action_id=int(m.group(1)))
    if re.search(r"\bapprove\b", low) and (m := _ID.search(text)):
        return call("approve_action", action_id=int(m.group(1)))
    if re.search(r"\breject\b", low) and (m := _ID.search(text)):
        return call("reject_action", action_id=int(m.group(1)), reason=text[:200])
    if "what if" in low or "budget of" in low or "with a budget" in low:
        m = _MONEY.search(low.split("budget", 1)[-1]) or _MONEY.search(low)
        if m:
            amount = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
            return call("what_if_budget", budget_etb=amount)
    if low.startswith("why") or "explain" in low or "why " in low:
        return call("explain_plan_line", product=text)
    if any(w in low for w in ("scorecard", "reliable", "supplier")):
        return call("supplier_scorecard", supplier=text)
    if any(w in low for w in ("stock", "how many", "on hand")):
        return call("get_stock", product=text)
    if any(w in low for w in ("pending", "approval", "waiting", "actions")):
        return call("list_actions", status="pending_approval")
    if "order" in low:
        return call("list_orders")
    if any(w in low for w in ("plan", "today", "summary", "budget")):
        return call("plan_summary")
    return LLMResponse(
        text="I can answer about stock, today's buying plan and why a line was chosen, "
        "supplier scorecards, orders, and actions waiting for approval."
    )


def transcribe_voice(req: LLMRequest) -> LLMResponse:
    """The fake cannot hear: it says it understood nothing rather than invent words."""
    return _json({"language": "other", "text": ""})


def receive_invoice(req: LLMRequest) -> LLMResponse:
    """The demo invoices' ground truth: the photo is identified by its bytes (a real
    model reads it; the replay only knows the four rendered demo invoices)."""
    import hashlib  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    assets = Path(__file__).resolve().parents[2] / "demo" / "assets"
    sent = {a.digest for m in req.messages for a in m.attachments}
    for png in sorted(assets.glob("*.png")):
        if hashlib.sha256(png.read_bytes()).hexdigest() in sent:
            truth = json.loads(png.with_suffix(".json").read_text())
            return _json(truth["extraction"])
    return _json({"supplier_name": "", "invoice_number": "", "lines": [],
                  "notes": "unreadable: not one of the demo invoices"})  # fmt: skip


SCRIPTS: dict[str, Script] = {
    "email": write_email,
    "parse": parse_supplier_message,
    "simulator": simulator_reply,
    "explain": explain,
    "briefing": briefing,
    "chat": chat,
    "voice": transcribe_voice,
    "receive_invoice": receive_invoice,
}
