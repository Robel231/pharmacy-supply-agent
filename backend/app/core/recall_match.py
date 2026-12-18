"""Recall notices → our products and batches.

A notice (openFDA enforcement today; an EFDA notice would fill the same fields) names
a product in free text, its active ingredients (sometimes as RxNorm ids), and usually
the affected lots and expiry dates in a free-text `code_info` field such as
"Lot #: G2710017 and G2710018, Ex. Date November 2027" or "Lots 241209P3, 250129P3
& 260511P3, any Expiration Date between 9/26 and 8/28".

**1. Lots and dates.** `parse_code_info` removes NDC/UPC codes and dates, then takes
every token after the first "lot"/"batch" keyword that contains a digit, is at least
4 characters long, and is not a year, a quantity or a strength. "All lots" sets a flag
instead. Dates in any of the formats seen in openFDA (12/31/2025, 11/2025, Sep-25,
November 2027, 31OCT2028, 2028.06.09) are parsed as expiry dates; a month-only date
means the month's last day. Lots are compared after `normalise_lot` (upper case,
letters and digits only, "LOT" prefixes dropped).

**2. Ingredients.** The notice's ingredient set comes from RxNorm ids when the caller
resolved them (both the notice and the product need ids), otherwise from ingredient
names (`openfda.substance_name`, else the catalogue generics the description
mentions), canonicalised (salts dropped, synonyms unified: acetaminophen =
paracetamol). Relation to a product: `exact` (same set), `overlap` (a combination
shares an ingredient), or none.

**3. Confidence per batch** of a product with an exact or overlapping ingredient match:

| lots on the notice | our lot | ingredient | → confidence, action |
|---|---|---|---|
| listed | exact | exact | high, quarantine |
| listed | exact | overlap, or strength/form disagree | medium, review |
| listed | near (one edit, or O/0 I/1 S/5 B/8 confusions) | exact | medium, review |
| listed | not listed | exact | low, none (checked, not affected) |
| none, or "all lots" | — | exact, strength and form not disagreeing | medium, review |
| none | — | exact, strength or form disagree | low, none |

An ingredient overlap without a lot hit is not reported per batch: a recall of a
combination product does not concern our single-ingredient stock. A lot that matches
on a product with no ingredient in common is a coincidence of numbering and is
reported (low, none) only when the lot is at least 6 characters long. Matching can
only quarantine through a person: `quarantine` is a recommendation that the policy
engine turns into an action.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from rapidfuzz.distance import Levenshtein

from app.core.product_match import (
    Agreement,
    CatalogItem,
    canonical_ingredient,
    form_agreement,
    parse_form,
    parse_strengths,
    same_ingredient,
    split_ingredients,
    strength_agreement,
)
from app.core.three_way_match import normalise_lot

IngredientRelation = Literal["exact", "overlap", "none"]
LotRelation = Literal["exact", "near", "not_listed", "all_lots", "no_lots_listed", "none"]
RecallConfidence = Literal["high", "medium", "low"]
RecallAction = Literal["quarantine", "review", "none"]
ACTIVE_STATUSES = frozenset({"available", "quarantined"})
_ACTION: dict[RecallConfidence, RecallAction] = {
    "high": "quarantine",
    "medium": "review",
    "low": "none",
}


@dataclass(frozen=True)
class RecallNotice:
    recall_id: int | str
    product_description: str
    code_info: str = ""
    ingredient_names: tuple[str, ...] = ()
    ingredient_rxcuis: frozenset[str] = frozenset()
    lot_numbers: tuple[str, ...] | None = None  # None: parse `code_info`
    expiry_dates: tuple[date, ...] | None = None  # None: parse `code_info`


@dataclass(frozen=True)
class BatchRef:
    batch_id: int
    product_id: int
    branch_id: int
    lot: str
    expiry: date | None
    qty: int
    status: str = "available"


@dataclass(frozen=True)
class CodeInfo:
    lots: tuple[str, ...]
    expiry_dates: tuple[date, ...]
    all_lots: bool


@dataclass(frozen=True)
class ProductRecallMatch:
    product_id: int
    ingredient: IngredientRelation
    basis: Literal["rxnorm", "name"]
    strength: Agreement
    form: Agreement


@dataclass(frozen=True)
class BatchRecallMatch:
    batch_id: int
    product_id: int
    branch_id: int
    qty: int
    lot: str
    status: str
    match_type: Literal["lot", "ingredient"]
    lot_relation: LotRelation
    ingredient: IngredientRelation
    expiry_listed: bool | None  # None when the notice lists no dates
    confidence: RecallConfidence
    action: RecallAction
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RecallMatchResult:
    recall_id: int | str
    ingredients: frozenset[str]
    code: CodeInfo
    products: tuple[ProductRecallMatch, ...]
    batches: tuple[BatchRecallMatch, ...]

    @property
    def to_quarantine(self) -> tuple[BatchRecallMatch, ...]:
        return tuple(b for b in self.batches if b.action == "quarantine")

    @property
    def to_review(self) -> tuple[BatchRecallMatch, ...]:
        return tuple(b for b in self.batches if b.action == "review")


# ------------------------------------------------------------------ code info parsing

_MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"

_DATE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\d)(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})(?!\d)"), "ymd"),
    (re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{2,4})(?!\d)"), "mdy"),
    (re.compile(rf"(?<![a-z\d])(\d{{1,2}})[\s\-]?({_MON})[\s\-]?(\d{{2,4}})(?!\d)", re.I), "dMy"),
    (re.compile(rf"(?<![a-z])({_MON})[\s\-.,]*(\d{{4}}|\d{{2}})(?!\d)", re.I), "My"),
    (re.compile(r"(?<![\d/])(\d{1,2})/(\d{4}|\d{2})(?![\d/])"), "my"),
)
_CODES = re.compile(r"\b(?:NDC|UPC)\s*[#:]*\s*[\d][\d\s\-]{6,}\d", re.I)
_LOT_KEYWORD = re.compile(r"\b(?:lots?|batch(?:es)?|lot\s*(?:no|number)s?)\b", re.I)
_ALL_LOTS = re.compile(r"\ball\s+lots\b", re.I)
_NOT_LOTS = re.compile(
    r"^(?:(?:19|20)\d\d|\d+-?(?:mg|mcg|ml|g|l|ct|count|tablets?|capsules?|caps?|tabs?|units?))$",
    re.I,
)


def _year(y: str) -> int:
    v = int(y)
    return v + 2000 if v < 100 else v


def _month_end(y: int, m: int) -> date | None:
    if not 1 <= m <= 12 or not 1990 <= y <= 2100:
        return None
    return date(y, m, calendar.monthrange(y, m)[1])


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d) if 1990 <= y <= 2100 else None
    except ValueError:
        return None


def _date_from(kind: str, g: tuple[str, ...]) -> date | None:
    if kind == "ymd":
        return _safe_date(int(g[0]), int(g[1]), int(g[2]))
    if kind == "mdy":
        return _safe_date(_year(g[2]), int(g[0]), int(g[1]))
    if kind == "dMy":
        m = _MONTHS.get(g[1].lower()[:3])
        return _safe_date(_year(g[2]), m, int(g[0])) if m else None
    if kind == "My":
        m = _MONTHS.get(g[0].lower()[:3])
        return _month_end(_year(g[1]), m) if m else None
    return _month_end(_year(g[1]), int(g[0]))  # "my"


def parse_dates(text: str) -> tuple[tuple[date, ...], str]:
    """Expiry dates in `text`, and the text with the dates blanked out."""
    found: list[date] = []
    out = text
    for rx, kind in _DATE_PATTERNS:
        for m in rx.finditer(out):
            d = _date_from(kind, m.groups())
            if d is not None:
                found.append(d)
        out = rx.sub(" ", out)
    return tuple(sorted(set(found))), out


def parse_code_info(code_info: str) -> CodeInfo:
    """Lots, expiry dates and the "all lots" flag from a notice's free text."""
    dates, rest = parse_dates(code_info)
    rest = _CODES.sub(" ", rest)
    all_lots = bool(_ALL_LOTS.search(rest))
    lots: list[str] = []
    m = _LOT_KEYWORD.search(rest)
    if m is not None:
        for tok in re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", rest[m.end() :]):
            if len(tok) < 4 or not any(ch.isdigit() for ch in tok) or _NOT_LOTS.match(tok):
                continue
            norm = normalise_lot(tok)
            if norm and norm not in lots:
                lots.append(norm)
    return CodeInfo(tuple(lots), dates, all_lots and not lots)


# --------------------------------------------------------------------- matching

_CONFUSABLE = str.maketrans({"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})


def lot_relation(lot: str, listed: Sequence[str]) -> Literal["exact", "near", "none"]:
    """Exact after normalisation; near when one edit apart (lots of 6+ characters) or
    equal once look-alike characters are unified (O/0, I/1, S/5, B/8)."""
    ours = normalise_lot(lot)
    if not ours:
        return "none"
    if ours in listed:
        return "exact"
    ours_c = ours.translate(_CONFUSABLE)
    for theirs in listed:
        if ours_c == theirs.translate(_CONFUSABLE):
            return "near"
        if min(len(ours), len(theirs)) >= 6 and Levenshtein.distance(ours, theirs) <= 1:
            return "near"
    return "none"


def _names_relation(a: frozenset[str], b: frozenset[str]) -> IngredientRelation:
    if not a or not b:
        return "none"
    a_in_b = all(any(same_ingredient(x, y) for y in b) for x in a)
    b_in_a = all(any(same_ingredient(y, x) for x in a) for y in b)
    if a_in_b and b_in_a:
        return "exact"
    if any(same_ingredient(x, y) for x in a for y in b):
        return "overlap"
    return "none"


def _rxcui_relation(a: frozenset[str], b: frozenset[str]) -> IngredientRelation:
    if a == b:
        return "exact"
    return "overlap" if a & b else "none"


def _mentions(text: str, ingredient: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(ingredient)}(?![a-z])", text) is not None


def notice_ingredients(notice: RecallNotice, catalog: Sequence[CatalogItem]) -> frozenset[str]:
    """Canonical ingredient names of a notice: from its names, else from the catalogue
    generics its description mentions (all of a generic's ingredients must appear)."""
    names: set[str] = set()
    for n in notice.ingredient_names:
        names |= split_ingredients(n)
    if names:
        return frozenset(names)
    words = re.findall(r"[a-z0-9]+", notice.product_description.lower())
    text = " ".join(canonical_ingredient(w) for w in words)
    for item in catalog:
        ings = split_ingredients(item.generic)
        if ings and all(_mentions(text, i) for i in ings):
            names |= ings
    return frozenset(names)


def match_recall(
    notice: RecallNotice,
    catalog: Sequence[CatalogItem],
    batches: Sequence[BatchRef],
    include_unaffected: bool = False,
) -> RecallMatchResult:
    """Match one notice to the catalogue and to our batches (see the module docstring).

    Only batches that still hold stock (available or quarantined, qty > 0) are
    considered. With `include_unaffected`, low-confidence "checked, not affected"
    rows are returned too (for the UI's audit trail)."""
    parsed = parse_code_info(notice.code_info)
    code = CodeInfo(
        notice.lot_numbers if notice.lot_numbers is not None else parsed.lots,
        notice.expiry_dates if notice.expiry_dates is not None else parsed.expiry_dates,
        parsed.all_lots,
    )
    listed = tuple(n for n in (normalise_lot(x) for x in code.lots) if n)
    ingredients = notice_ingredients(notice, catalog)
    desc_strengths = parse_strengths(notice.product_description)
    desc_form = parse_form(notice.product_description)
    expiry_months = {(d.year, d.month) for d in code.expiry_dates}

    products: dict[int, ProductRecallMatch] = {}
    for item in catalog:
        if notice.ingredient_rxcuis and item.ingredient_rxcuis:
            rel = _rxcui_relation(notice.ingredient_rxcuis, item.ingredient_rxcuis)
            basis: Literal["rxnorm", "name"] = "rxnorm"
        else:
            rel = _names_relation(ingredients, split_ingredients(item.generic))
            basis = "name"
        if rel == "none":
            continue
        products[item.product_id] = ProductRecallMatch(
            item.product_id,
            rel,
            basis,
            strength_agreement(desc_strengths, parse_strengths(item.strength)),
            form_agreement(desc_form, parse_form(item.form) or item.form.lower()),
        )

    out: list[BatchRecallMatch] = []
    for b in batches:
        if b.status not in ACTIVE_STATUSES or b.qty <= 0:
            continue
        pm = products.get(b.product_id)
        lot_rel: LotRelation
        if listed:
            lot_rel = lot_relation(b.lot, listed)
            if lot_rel == "none":
                lot_rel = "not_listed"
        else:
            lot_rel = "all_lots" if code.all_lots else "no_lots_listed"
        expiry_listed = (
            None
            if not expiry_months or b.expiry is None
            else (b.expiry.year, b.expiry.month) in expiry_months
        )
        reasons: list[str] = []
        confidence: RecallConfidence
        match_type: Literal["lot", "ingredient"] = "ingredient"
        ing: IngredientRelation = pm.ingredient if pm else "none"
        disagree = pm is not None and "disagree" in (pm.strength, pm.form)

        if pm is None:
            # Same lot number on an unrelated product: report only long lots.
            if lot_rel != "exact" or len(normalise_lot(b.lot) or "") < 6:
                continue
            match_type, confidence = "lot", "low"
            reasons.append("lot number listed, but the product has none of the ingredients")
        elif lot_rel == "exact":
            match_type = "lot"
            confidence = "high" if ing == "exact" and not disagree else "medium"
            reasons.append(f"lot {b.lot} is listed on the notice")
        elif lot_rel == "near":
            if ing != "exact":
                continue
            match_type, confidence = "lot", "medium"
            reasons.append(f"lot {b.lot} is one character from a listed lot: check the label")
        elif lot_rel == "not_listed":
            if ing != "exact":
                continue
            confidence = "low"
            reasons.append("same ingredient, but this lot is not listed")
        else:  # no lots on the notice, or all lots
            if ing != "exact":
                continue
            confidence = "low" if disagree else "medium"
            reasons.append(
                "notice covers all lots" if lot_rel == "all_lots" else "notice lists no lots"
            )
        if pm is not None:
            reasons.append(f"ingredient {pm.ingredient} ({pm.basis})")
            if pm.strength == "disagree":
                reasons.append("different strength from the notice")
            if pm.form == "disagree":
                reasons.append("different dosage form from the notice")
        if expiry_listed is True:
            reasons.append("expiry month is listed on the notice")
        if confidence == "low" and not include_unaffected and match_type != "lot":
            continue
        action = _ACTION[confidence]
        out.append(
            BatchRecallMatch(
                batch_id=b.batch_id,
                product_id=b.product_id,
                branch_id=b.branch_id,
                qty=b.qty,
                lot=b.lot,
                status=b.status,
                match_type=match_type,
                lot_relation=lot_rel,
                ingredient=ing,
                expiry_listed=expiry_listed,
                confidence=confidence,
                action=action,
                reasons=tuple(reasons),
            )
        )
    rank = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda m: (rank[m.confidence], m.product_id, m.branch_id, m.batch_id))
    return RecallMatchResult(
        recall_id=notice.recall_id,
        ingredients=ingredients,
        code=code,
        products=tuple(sorted(products.values(), key=lambda p: p.product_id)),
        batches=tuple(out),
    )
