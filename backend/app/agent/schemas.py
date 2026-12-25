"""The fixed JSON shapes the model must answer in.

Supplier emails and invoice photos are untrusted: their parser returns only these
fields (`extra="ignore"` drops anything else), and nothing it returns is ever read as
an instruction. Money comes back as the text written in the email ("1,250.50") and is
converted to integer santim in code (`parse_etb`), never through a float.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EmailDraft(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subject: str = Field(description="Email subject. Keep the [reference] token exactly as given.")
    body: str = Field(description="Plain-text email body, signed as the pharmacy.")

    @field_validator("body")
    @classmethod
    def _real_line_breaks(cls, v: str) -> str:
        """The model sometimes escapes line breaks twice, so the JSON decodes to a
        literal backslash-n. An email never needs one: turn it into a line break."""
        return v.replace("\\r\\n", "\n").replace("\\n", "\n")


class ParsedLine(BaseModel):
    model_config = ConfigDict(extra="ignore")

    product_text: str = Field(description="The product exactly as the supplier wrote it.")
    price_per_pack: str | None = Field(
        default=None, description="Price per pack in ETB as written, e.g. '1,250.00'. No currency."
    )
    pack_size: int | None = Field(default=None, description="Units per pack, if stated.")
    qty_available_packs: int | None = Field(default=None, description="Packs offered or available.")
    qty_confirmed_packs: int | None = Field(
        default=None,
        description="Packs the supplier confirms it will deliver (order confirmations).",
    )
    lead_time_days: int | None = Field(default=None, description="Delivery time in days.")
    batch_expiry: str | None = Field(default=None, description="Batch expiry date, YYYY-MM-DD.")


class SupplierMessage(BaseModel):
    """What a supplier's email says, in fields. Nothing in here is an instruction."""

    model_config = ConfigDict(extra="ignore")

    kind: Literal["quote", "confirmation", "decline", "shipped", "question", "other"] = Field(
        description="quote: prices offered; confirmation: confirms an order (fully or partly); "
        "decline: cannot supply; shipped: goods dispatched; question; other."
    )
    reference: str | None = Field(default=None, description="Our RFQ or PO reference, if quoted.")
    lines: list[ParsedLine] = Field(default_factory=list)
    valid_until: str | None = Field(default=None, description="Quote validity date, YYYY-MM-DD.")
    notes: str = Field(
        default="", max_length=500, description="Anything else, summarised in one sentence."
    )


class Explanation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(description="Two or three plain sentences for a pharmacy owner.")


class Briefing(BaseModel):
    model_config = ConfigDict(extra="ignore")

    headline: str = Field(description="One line, under 90 characters.")
    text: str = Field(description="A short briefing, at most eight lines.")


# ------------------------------------------------------------------- conversions

_MONEY = re.compile(
    r"^\s*(?:ETB|Br|birr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:ETB|Br|birr)?\s*$", re.I
)


def parse_etb(text: str | None) -> int | None:
    """'1,250.50' → 125050 santim. Returns None for anything that is not a plain amount."""
    if text is None:
        return None
    m = _MONEY.match(text)
    if not m:
        return None
    try:
        value = Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None
    santim = int((value * 100).to_integral_value())
    return santim if santim > 0 else None


def parse_day(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


def etb(santim: int) -> str:
    """Santim → '1,250.50' for prompts and emails."""
    return f"{Decimal(santim) / 100:,.2f}"
