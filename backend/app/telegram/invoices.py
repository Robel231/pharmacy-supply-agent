"""An invoice photo from Telegram to booked stock, through `services.receiving` like the web.

    photo            → `start`: a draft that holds Telegram's id of the file, not the file
    order button     → `read`: fetch the photo into memory, extract, match; nothing is booked
    Confirm button   → `book`: `receiving.confirm`, the same call as the web's Confirm

Between messages a draft row (`sync_state`) keeps the file id, then what the model read.
It belongs to the person who sent the photo and lasts a day. Every step checks again that
the order can be received and is of the person's own branch, since a button can be pressed
long after it was shown."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from app.core.receiving_schema import ExtractedInvoice
from app.core.three_way_match import MatchResult
from app.models import Branch, Product, PurchaseOrder, Supplier, SyncState
from app.models.enums import UserRole
from app.services import receiving
from app.services.auth import AuthUser
from app.services.context import Ctx
from app.services.receiving import RECEIVABLE, ReceivingError
from app.telegram.transport import Markup, buttons

MAX_BYTES = 8 * 1024 * 1024  # as in the web app
DRAFT_TTL = timedelta(hours=24)
PER_PAGE = 8
MAX_DIFFERENCES = 8
KEY_PREFIX = "telegram_invoice:"

GONE = "That photo is too old or already handled. Please send it again."


class InvoiceError(RuntimeError):
    """Something the sender should know; the message is for them."""


@dataclass(frozen=True)
class Reply:
    text: str
    markup: Markup | None = None


def image_type(data: bytes) -> str | None:
    """The type by content: a file name or a claimed type proves nothing."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# ---------------------------------------------------------------------------- drafts


def start(ctx: Ctx, user: AuthUser, file_id: str) -> Reply:
    """Keep the photo's id and ask which order it belongs to."""
    _forget_old(ctx, user)
    token = secrets.token_hex(6)
    ctx.session.add(
        SyncState(
            tenant_id=ctx.tenant_id,
            key=KEY_PREFIX + token,
            value={"user_id": user.user_id, "file_id": file_id, "at": ctx.now.isoformat()},
        )
    )
    ctx.session.flush()
    return choose(ctx, user, token)


def _draft(ctx: Ctx, user: AuthUser, token: str) -> SyncState:
    row = ctx.session.get(
        SyncState, (ctx.tenant_id, KEY_PREFIX + token), with_for_update=True, populate_existing=True
    )
    if row is None or row.value["user_id"] != user.user_id or _expired(ctx, row):
        raise InvoiceError(GONE)
    return row


def _expired(ctx: Ctx, row: SyncState) -> bool:
    return datetime.fromisoformat(row.value["at"]) + DRAFT_TTL < ctx.now


def _forget_old(ctx: Ctx, user: AuthUser) -> None:
    q = select(SyncState).where(SyncState.key.startswith(KEY_PREFIX))
    for row in ctx.session.scalars(q):
        if row.value["user_id"] == user.user_id and _expired(ctx, row):
            ctx.session.delete(row)


def discard(ctx: Ctx, user: AuthUser, token: str) -> Reply:
    ctx.session.delete(_draft(ctx, user, token))
    return Reply("Dropped. Nothing was booked.")


# ---------------------------------------------------------------------------- orders


def receivable_orders(ctx: Ctx, user: AuthUser) -> list[PurchaseOrder]:
    """Orders on their way to the user's branch (every branch for the owner), the one
    expected first on top."""
    q = select(PurchaseOrder).where(PurchaseOrder.status.in_(RECEIVABLE))
    if user.role != UserRole.OWNER:
        q = q.where(PurchaseOrder.branch_id == user.branch_id)
    q = q.order_by(PurchaseOrder.expected_at.asc().nulls_last(), PurchaseOrder.id)
    return list(ctx.session.scalars(q))


def _order(ctx: Ctx, user: AuthUser, po_id: int) -> PurchaseOrder:
    po = ctx.session.get(PurchaseOrder, po_id)
    if po is None or (user.role != UserRole.OWNER and po.branch_id != user.branch_id):
        raise InvoiceError("That order is not one of your branch's orders.")
    if po.status not in RECEIVABLE:
        raise InvoiceError(f"{po.reference} is {po.status.value.replace('_', ' ')} now, so it "
                           "cannot be received.")  # fmt: skip
    return po


def choose(ctx: Ctx, user: AuthUser, token: str, page: int = 0) -> Reply:
    orders = receivable_orders(ctx, user)
    if not orders:
        return Reply("There is no confirmed order waiting for delivery, so there is nothing to "
                     "receive this invoice against.")  # fmt: skip
    suppliers = {x.id: x.name for x in ctx.session.scalars(select(Supplier))}
    branches = {x.id: x.name for x in ctx.session.scalars(select(Branch))}
    page = min(page, (len(orders) - 1) // PER_PAGE)
    rows = []
    for po in orders[page * PER_PAGE : (page + 1) * PER_PAGE]:
        where = f" · {branches[po.branch_id]}" if user.role == UserRole.OWNER else ""
        rows.append([(f"{po.reference} · {suppliers[po.supplier_id]}{where}",
                      f"io:{token}:{po.id}")])  # fmt: skip
    turn = []
    if page > 0:
        turn.append(("◀ Back", f"ip:{token}:{page - 1}"))
    if (page + 1) * PER_PAGE < len(orders):
        turn.append(("More ▶", f"ip:{token}:{page + 1}"))
    if turn:
        rows.append(turn)
    rows.append([("✖ Not an invoice", f"ix:{token}")])
    return Reply("Which order did this invoice come with?", buttons(rows))


def turn_page(ctx: Ctx, user: AuthUser, token: str, page: int) -> Reply:
    _draft(ctx, user, token)
    return choose(ctx, user, token, page)


# --------------------------------------------------------------------- read and book


def photo_of(ctx: Ctx, user: AuthUser, token: str, po_id: int) -> tuple[str, str]:
    """(file id, order reference) once the choice is checked, before anything is fetched."""
    po = _order(ctx, user, po_id)
    return str(_draft(ctx, user, token).value["file_id"]), po.reference


def read(ctx: Ctx, user: AuthUser, token: str, po_id: int, image: bytes) -> Reply:
    """Extract and match. Nothing is booked: the reading waits in the draft for Confirm."""
    mime = image_type(image)
    if mime is None:
        raise InvoiceError("I can read PNG, JPEG or WebP photos only.")
    po = _order(ctx, user, po_id)
    ext = receiving.extract(ctx, po, image, mime)
    if not ext.lines:
        return Reply("I could not read any line on this photo. Please send a sharper one, taken "
                     "straight from above.")  # fmt: skip
    result = receiving.match(ctx, po, ext)
    row = _draft(ctx, user, token)
    row.value = {**row.value, "po_id": po.id, "extraction": ext.model_dump(mode="json")}
    rows = [
        [("✅ Confirm and book", f"ic:{token}:{po.id}")],
        [("↩ Other order", f"ip:{token}:0"), ("✖ Drop", f"ix:{token}")],
    ]
    named = _named_order(ctx, user, po, ext)
    if named is not None:  # it still takes a press: the paper does not choose the order
        rows.insert(0, [(f"➡ Use {named.reference}", f"io:{token}:{named.id}")])
    return Reply(match_text(ctx, po, ext, result), buttons(rows))


def _names_another(po: PurchaseOrder, ext: ExtractedInvoice) -> bool:
    return bool(ext.po_reference) and po.reference.lower() not in str(ext.po_reference).lower()


def _named_order(
    ctx: Ctx, user: AuthUser, po: PurchaseOrder, ext: ExtractedInvoice
) -> PurchaseOrder | None:
    """The other order printed on the invoice, if this person could have picked it."""
    if not _names_another(po, ext):
        return None
    printed = str(ext.po_reference).lower()
    found = [x for x in receivable_orders(ctx, user) if x.reference.lower() in printed]
    return found[0] if len(found) == 1 else None


def book(ctx: Ctx, user: AuthUser, token: str, po_id: int) -> Reply:
    """The person's Confirm: the same service call as the web's, on what was shown. The
    button names its order, so an earlier message cannot confirm a later choice."""
    row = _draft(ctx, user, token)
    if row.value.get("po_id") != po_id:
        raise InvoiceError("You chose another order for this photo since. Use the newest message.")
    po = _order(ctx, user, po_id)
    ext = ExtractedInvoice.model_validate(row.value["extraction"])
    try:
        _, batch_ids, claim = receiving.confirm(ctx, po, ext)
    except ReceivingError as e:
        raise InvoiceError(f"Not booked: {e}.") from e
    ctx.session.delete(row)
    n = len(batch_ids)
    text = f"✅ Booked: {n} batch{'' if n == 1 else 'es'} from {po.reference} are now in stock."
    if claim is not None:
        text += f"\nThe claim to the supplier (#{claim.id}) waits for the owner's approval."
    return Reply(text)


def match_text(ctx: Ctx, po: PurchaseOrder, ext: ExtractedInvoice, r: MatchResult) -> str:
    """The three-way match in words. Every figure is the match's own."""
    supplier = ctx.session.get(Supplier, po.supplier_id)
    branch = ctx.session.get(Branch, po.branch_id)
    assert supplier is not None and branch is not None
    lines = [
        f"{po.reference} · {supplier.name} · {branch.name}",
        f"Invoice {ext.invoice_number or '(no number)'}: {_count(len(r.lines), 'line')}, "
        f"{_etb(r.invoice_total)} ETB",
    ]
    if _names_another(po, ext):
        lines.append(f"⚠️ The invoice names another order: {_short(str(ext.po_reference), 40)}")
    ids = {o.product_id for o in r.order_lines if o.issues}
    names = {p.id: p.name for p in ctx.session.scalars(select(Product).where(Product.id.in_(ids)))}
    details = [
        f"• Line {ln.line_no}, {_short(ln.product_text)}: {i.detail}"
        for ln in r.lines
        for i in ln.issues
    ]
    details += [
        f"• {_short(names[o.product_id])}: {i.detail}" for o in r.order_lines for i in o.issues
    ]
    details += [f"• {_first_up(x)}" for x in ext.arithmetic_issues()]
    details += [f"• Line {ln.line_no}: hard to read, please check" for ln in ext.lines
                if not ln.legible]  # fmt: skip
    if ext.notes and ext.notes.strip():
        lines.append(f"📝 Also written on it (not acted on): “{_short(ext.notes, 200)}”")
    if details:
        head = "Needs a check:" if r.status == "needs_review" else "Differences:"
        lines += ["", f"⚠️ {head}", *details[:MAX_DIFFERENCES]]
        if len(details) > MAX_DIFFERENCES:
            lines.append(f"• and {len(details) - MAX_DIFFERENCES} more, shown in the web app")
    else:
        lines += ["", "✅ Order, confirmation and invoice agree."]
    lines += ["", "If you confirm:"]
    for ln in r.lines:
        what = _short(ln.product_text)
        booked = ln.product_id is not None and ln.suggested_units_to_book > 0 and ln.expiry
        if booked:
            lines.append(f"• {what}: {ln.suggested_units_to_book:,} units, lot "
                         f"{_short(ln.lot or 'not printed', 30)}, expires {ln.expiry}")  # fmt: skip
        else:
            lines.append(f"• {what}: not booked")
    if r.claims:
        money = r.credit_claimed + r.goods_claimed_value
        lines.append(f"• a claim of {_etb(money)} ETB is drafted for the owner to approve")
    lines += ["", "Count the boxes before you confirm. To correct a line, use the web app."]
    return "\n".join(lines)


def _etb(santim: int) -> str:
    return f"{santim // 100:,}.{santim % 100:02d}"


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _first_up(text: str) -> str:
    return text[:1].upper() + text[1:]


def _short(text: str, limit: int = 60) -> str:
    """Text printed on the invoice: one line, not endless."""
    one = " ".join(text.split())
    return one if len(one) <= limit else one[: limit - 1] + "…"


def parse_button(raw: str) -> tuple[str, int | None]:
    """`<token>` or `<token>:<number>`; ValueError for anything else."""
    token, _, number = raw.partition(":")
    if len(token) != 12 or not all(c in "0123456789abcdef" for c in token):
        raise ValueError("not an invoice button")
    if number and not (number.isascii() and number.isdigit() and len(number) <= 9):
        raise ValueError("not an invoice button")
    return token, int(number) if number else None


def file_of(msg: dict[str, Any]) -> dict[str, Any] | None:
    """The image in a message: the largest photo size within the limit, or an image sent as
    a file. None when there is none."""
    sizes = [p for p in msg.get("photo") or [] if (p.get("file_size") or 0) <= MAX_BYTES]
    if sizes:
        best: dict[str, Any] = max(sizes, key=lambda p: p.get("width", 0) * p.get("height", 0))
        return best
    doc: dict[str, Any] = msg.get("document") or {}
    if str(doc.get("mime_type", "")).startswith("image/"):
        return doc
    return None
