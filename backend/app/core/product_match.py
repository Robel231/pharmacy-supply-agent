"""Product text → catalogue item: the fuzzy matcher behind receiving and recalls.

Supplier invoices and recall notices describe products in free text ("Amoxil 500mg
caps 10x10", "METFORMIN HCL 500MG TAB BP", "Amoxicillin Capsules, USP, 500 mg, 100
count"). This module parses such text into a name, strength tokens, a dosage form and
a pack pattern, then scores it against every catalogue item.

**Strength tokens.** Every "number(/number…) unit(/number unit)" in the text becomes
one canonical token, with masses in mg (`0.5 g` → `500mg`, `100 mcg` → `0.1mg`), IU
and percentages kept as they are, and ratios kept whole (`125 mg/5 ml` →
`125mg/5ml`, `20/120 mg` → `20/120mg`). Two products agree on strength when one token
set contains the other (an invoice may omit the fill volume the catalogue lists),
disagree when both are non-empty and share nothing, and are "unknown" otherwise.

**Name similarity.** The text with strength, form, pack and filler words (USP, BP,
"film coated", salt names) removed is compared with each catalogue name (the generic
and every alias, without their strengths) by RapidFuzz's `token_sort_ratio` (order
insensitive, but extra words cost, so "amoxicillin" does not score 100 against
"amoxicillin clavulanic acid"). A truncation rule lifts names whose words are all
prefixes of the catalogue name's words in order ("PARACET", "amox clav"), and a short
abbreviation table expands what pharmacy invoices commonly write ("co-amoxiclav").

**Score** (0–100) = 0.7·name + strength (20 agree, 8 unknown, 0 disagree)
+ form (10 agree, 5 unknown, 0 disagree), plus a 3-point tie-break for products the
caller expects (the purchase order's lines). Confidence:

- `high`: name ≥ 88, strength agrees, form does not disagree, and the runner-up (a
  different product) is at least 4 points behind;
- `medium`: score ≥ 70 and name ≥ 75;
- `low`: anything else above `min_score`; below it the text is unmatched.

When the caller resolved the text to RxNorm ingredients (the RxNav adapter, outside
the core), a catalogue item with exactly that ingredient set gets a name similarity of
at least 85: it rescues brand names the catalogue does not list, while strength and
form still have to agree for a confident match.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

Confidence = Literal["high", "medium", "low"]
Agreement = Literal["agree", "unknown", "disagree"]


@dataclass(frozen=True)
class CatalogItem:
    """One catalogue product as the matchers need it."""

    product_id: int
    name: str
    generic: str  # ingredient(s), e.g. "Amoxicillin + Clavulanic acid"
    strength: str
    form: str
    pack_size: int = 1  # sales units per supplier pack
    doses_per_unit: int = 1  # e.g. 10 tablets per strip
    aliases: tuple[str, ...] = ()
    rxcui: str | None = None
    ingredient_rxcuis: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ParsedText:
    raw: str
    name: str  # normalised words left after removing strength, form and pack
    strengths: frozenset[str]
    form: str | None
    pack: tuple[int, ...] | None  # "10x10" → (10, 10), "x100" → (100,)


@dataclass(frozen=True)
class Candidate:
    product_id: int
    score: float
    name_score: float
    strength: Agreement
    form: Agreement


@dataclass(frozen=True)
class ProductMatch:
    text: str
    product_id: int | None
    score: float
    confidence: Confidence | None  # None when unmatched
    name_score: float
    strength: Agreement
    form: Agreement
    runner_up: Candidate | None
    method: str  # "fuzzy" | "rxnorm" | "given" | "none"

    @property
    def matched(self) -> bool:
        return self.product_id is not None


# --------------------------------------------------------------------------- parsing

_FORMS: tuple[tuple[str, str], ...] = (
    # (pattern, canonical form); longest phrases first
    (r"paediatric nasal drops?|pediatric nasal drops?", "paediatric nasal drops"),
    (r"nebuli[sz]er solution|nebules?|respules?", "nebuliser solution"),
    (r"eye ointment|ophthalmic ointment|eye oint", "eye ointment"),
    (r"eye drops?|ophthalmic solution|e/d", "eye drops"),
    (r"ear drops?|otic solution", "ear drops"),
    (r"nasal drops?|nasal spray", "nasal drops"),
    (r"oral drops?", "oral drops"),
    (r"oral gel", "oral gel"),
    (r"test strips?", "test strip"),
    (r"co-?pack", "co-pack"),
    (r"film[- ]coated tablets?|tablets?|tabs?|tbl|caplets?", "tablet"),
    (r"capsules?|caps?", "capsule"),
    (r"syrups?|syr", "syrup"),
    (r"oral suspension|suspension|susp|dry syrup", "suspension"),
    (r"injections?|injectable|inj|for injection|ampoules?|ampuls?|amps?|vials?", "injection"),
    (r"infusion|iv fluid|i\.v\. fluid", "infusion"),
    (r"inhalers?|mdi|puffer|inhalation aerosol", "inhaler"),
    (r"ointment|oint", "ointment"),
    (r"creams?|crm", "cream"),
    (r"gel", "gel"),
    (r"lotion", "lotion"),
    (r"pessar(?:y|ies)|vaginal tablets?|vag tabs?", "pessary"),
    (r"suppositor(?:y|ies)|supp", "suppository"),
    (r"lozenges?", "lozenge"),
    (r"mouthwash|mouth wash|oral rinse", "mouthwash"),
    (r"shampoo", "shampoo"),
    (r"sachets?|powder|granules", "powder"),
    (r"solution|soln", "solution"),
    (r"condoms?", "condom"),
    (r"kit", "kit"),
)
_FORM_RE = [(re.compile(rf"(?<![a-z]){p}(?![a-z])"), f) for p, f in _FORMS]

# Words that say nothing about which product it is.
_FILLER = frozenset(
    [
        "usp",
        "bp",
        "ph",
        "eur",
        "ip",
        "rx",
        "only",
        "oral",
        "film",
        "coated",
        "fc",
        "tab",
        "tabs",
        "blister",
        "bottle",
        "bottles",
        "box",
        "boxes",
        "carton",
        "count",
        "ct",
        "pack",
        "packs",
        "of",
        "per",
        "x",
        "each",
        "units",
        "unit",
        "pcs",
        "pc",
        "strip",
        "strips",
        "in",
        "a",
        "the",
        "and",
        "with",
        "for",
        "mfg",
        "mfd",
        "manufactured",
        "by",
        "distributed",
        "lot",
        "batch",
        "exp",
        "hydrochloride",
        "hcl",
        "hyclate",
        "monohydrate",
        "trihydrate",
        "dihydrate",
        "sodium",
        "potassium",
        "maleate",
        "besylate",
        "besilate",
        "mesylate",
        "tartrate",
        "succinate",
    ]
)
# Salts are only dropped when other words remain (keeps "ferrous sulfate", "zinc").
_ABBREVIATIONS: dict[str, str] = {
    "co-amoxiclav": "amoxicillin clavulanic acid",
    "coamoxiclav": "amoxicillin clavulanic acid",
    "amox/clav": "amoxicillin clavulanic acid",
    "amox-clav": "amoxicillin clavulanic acid",
    "clavulanate": "clavulanic acid",
    "acetaminophen": "paracetamol",
    "albuterol": "salbutamol",
    "epinephrine": "adrenaline",
    "sulfamethoxazole/trimethoprim": "cotrimoxazole",
    "sulfamethoxazole and trimethoprim": "cotrimoxazole",
    "smx/tmp": "cotrimoxazole",
    "ors": "oral rehydration salts",
    "o.r.s": "oral rehydration salts",
    "metformin er": "metformin",
    "vit": "vitamin",
}

_NUM = r"\d+(?:[.,]\d+)*"
_UNIT = r"(?:mg|mcg|µg|ug|g|gm|iu|i\.u\.|miu|ml|%|meq|mmol)"
_STRENGTH_RE = re.compile(
    rf"(?P<nums>{_NUM}(?:\s*/\s*{_NUM})*)\s*(?P<unit>{_UNIT})"
    rf"(?:\s*/\s*(?P<den>{_NUM})?\s*(?P<dunit>ml|l|g|dose|tab|actuation))?"
    r"(?![a-z])",
)
_PACK_RE = re.compile(
    r"(?<![\d.])(?P<a>\d{1,4})\s*[x×\*]\s*(?P<b>\d{1,4})(?:\s*[x×\*]\s*(?P<c>\d{1,4}))?(?![\d.])"
    r"|(?<![a-z\d])[x×](?P<d>\d{1,4})(?![\d.])"
    r"|(?<![\d.])(?P<e>\d{1,4})[\s-]*(?:'s|s\b|count|ct\b|tablets per|capsules per)"
    r"|pack of (?P<f>\d{1,4})"
)


def _num(text: str) -> float:
    """ "100,000" is a thousands separator; "0,5" a decimal comma."""
    if "," in text:
        groups = text.split(",")
        if all(len(g) == 3 for g in groups[1:]) and "." not in text:
            return float(text.replace(",", ""))
        return float(text.replace(",", "."))
    return float(text)


def _fmt(value: float) -> str:
    return f"{value:.6g}"


def _canonical_strength(nums: str, unit: str, den: str | None, dunit: str | None) -> str:
    unit = unit.lower().replace("i.u.", "iu").replace("µg", "mcg").replace("ug", "mcg")
    if unit == "gm":
        unit = "g"
    values = [_num(n.strip()) for n in nums.split("/")]
    if unit == "g":
        values, unit = [v * 1000 for v in values], "mg"
    elif unit == "mcg":
        values, unit = [v / 1000 for v in values], "mg"
    token = "/".join(_fmt(v) for v in values) + unit
    if dunit:
        token += "/" + (_fmt(_num(den)) if den else "") + dunit.lower()
    return token


_SAME_UNIT_RATIO = re.compile(rf"({_NUM})\s*(mg|mcg|g)\s*/\s*({_NUM})\s*\2(?![a-z])")


def parse_strengths(text: str) -> frozenset[str]:
    """Canonical strength tokens in `text` (see the module docstring)."""
    low = _SAME_UNIT_RATIO.sub(r"\1/\3\2", text.lower())  # "85mg/500mg" → "85/500mg"
    return frozenset(
        _canonical_strength(m["nums"], m["unit"], m["den"], m["dunit"])
        for m in _STRENGTH_RE.finditer(low)
    )


def parse_form(text: str) -> str | None:
    low = text.lower()
    for rx, form in _FORM_RE:
        if rx.search(low):
            return form
    return None


def _expand(text: str) -> str:
    low = f" {text.lower()} "
    for short, full in _ABBREVIATIONS.items():
        low = re.sub(rf"(?<![a-z]){re.escape(short)}(?![a-z])", full, low)
    return low


def normalise_name(text: str) -> str:
    """Lower-case words of `text` without strengths, forms, packs and filler words."""
    low = _expand(text)
    low = _STRENGTH_RE.sub(" ", low)
    low = _PACK_RE.sub(" ", low)
    for rx, _ in _FORM_RE:
        low = rx.sub(" ", low)
    words = re.findall(r"[a-z][a-z'\-]*[a-z]|[a-z]", low.replace("+", " "))
    kept = [w for w in words if w not in _FILLER]
    if not kept:  # "Ferrous sulfate" etc.: keep the salt words rather than nothing
        kept = [w for w in words if w not in {"usp", "bp", "tab", "tabs", "x", "of"}]
    return " ".join(kept)


def parse_pack(text: str) -> tuple[int, ...] | None:
    m = _PACK_RE.search(text.lower())
    if m is None:
        return None
    if m["a"]:
        return tuple(int(x) for x in (m["a"], m["b"], m["c"]) if x)
    for g in ("d", "e", "f"):
        if m[g]:
            return (int(m[g]),)
    return None


def parse_product_text(text: str) -> ParsedText:
    return ParsedText(
        raw=text,
        name=normalise_name(text),
        strengths=parse_strengths(text),
        form=parse_form(text),
        pack=parse_pack(text),
    )


# --------------------------------------------------------------------------- scoring


_PER_UNIT = re.compile(r"/(?:dose|tab|actuation)$")


def strength_agreement(a: frozenset[str], b: frozenset[str]) -> Agreement:
    """Agree when one token set contains the other ("per dose" suffixes ignored)."""
    if not a or not b:
        return "unknown"
    a = frozenset(_PER_UNIT.sub("", t) for t in a)
    b = frozenset(_PER_UNIT.sub("", t) for t in b)
    if a <= b or b <= a:
        return "agree"
    return "agree" if a & b else "disagree"


def form_agreement(a: str | None, b: str | None) -> Agreement:
    if a is None or b is None:
        return "unknown"
    if a == b:
        return "agree"
    # Liquids written loosely on invoices.
    loose = {frozenset({"syrup", "suspension"}), frozenset({"solution", "oral drops"})}
    return "agree" if frozenset({a, b}) in loose else "disagree"


def pack_consistent(pack: tuple[int, ...] | None, item: CatalogItem) -> bool:
    """Whether a pack pattern on the text fits the catalogue's pack: "10x10" fits a pack
    of 10 strips of 10 tablets, of 100 tablets, or of 10 units."""
    if not pack:
        return True
    total = 1
    for x in pack:
        total *= x
    sizes = {item.pack_size, item.pack_size * item.doses_per_unit}
    return pack[0] in sizes or total in sizes


def _prefix_match(text_words: Sequence[str], name_words: Sequence[str]) -> bool:
    """Every text word (≥ 3 letters) is a prefix of the next unused name word, in order,
    and the text covers at least half of the name's words."""
    if not text_words or len(text_words) * 2 < len(name_words):
        return False
    j = 0
    for w in text_words:
        if len(w) < 3:
            return False
        while j < len(name_words) and not name_words[j].startswith(w):
            j += 1
        if j == len(name_words):
            return False
        j += 1
    return True


def name_similarity(text_name: str, names: Iterable[str]) -> float:
    best = 0.0
    tw = text_name.split()
    for n in names:
        if not n:
            continue
        s = float(fuzz.token_sort_ratio(text_name, n))
        if s < 90 and _prefix_match(tw, n.split()):
            s = 90.0
        best = max(best, s)
    return best


@dataclass(frozen=True)
class _Prepared:
    item: CatalogItem
    names: tuple[str, ...]
    strengths: frozenset[str]
    form: str | None


def prepare_catalog(items: Sequence[CatalogItem]) -> list[_Prepared]:
    """Parse every catalogue item once; pass the result to `match_product` in loops."""
    out = []
    for it in items:
        names = {normalise_name(it.generic), normalise_name(it.name)}
        names |= {normalise_name(a) for a in it.aliases}
        out.append(
            _Prepared(
                item=it,
                names=tuple(sorted(n for n in names if n)),
                strengths=parse_strengths(it.strength),
                form=parse_form(it.form) or it.form.lower(),
            )
        )
    return out


def score_item(
    parsed: ParsedText,
    prep: _Prepared,
    ingredient_rxcuis: frozenset[str] | None = None,
) -> Candidate:
    name = name_similarity(parsed.name, prep.names)
    if ingredient_rxcuis and prep.item.ingredient_rxcuis == ingredient_rxcuis:
        name = max(name, 85.0)
    st = strength_agreement(parsed.strengths, prep.strengths)
    fm = form_agreement(parsed.form, prep.form)
    score = 0.7 * name + {"agree": 20, "unknown": 8, "disagree": 0}[st]
    score += {"agree": 10, "unknown": 5, "disagree": 0}[fm]
    return Candidate(prep.item.product_id, score, name, st, fm)


def match_product(
    text: str,
    catalog: Sequence[_Prepared],
    prefer: frozenset[int] = frozenset(),
    ingredient_rxcuis: frozenset[str] | None = None,
    min_score: float = 55.0,
) -> ProductMatch:
    """Best catalogue item for `text` (see the module docstring for the scoring)."""
    parsed = parse_product_text(text)
    scored = []
    for prep in catalog:
        c = score_item(parsed, prep, ingredient_rxcuis)
        bonus = 3.0 if prep.item.product_id in prefer else 0.0
        scored.append((c.score + bonus, c))
    scored.sort(key=lambda sc: (-sc[0], sc[1].product_id))
    if not scored or scored[0][0] < min_score:
        best = scored[0][1] if scored else None
        return ProductMatch(
            text, None, scored[0][0] if scored else 0.0, None,
            best.name_score if best else 0.0,
            best.strength if best else "unknown", best.form if best else "unknown",
            best, "none",
        )  # fmt: skip
    top_score, top = scored[0]
    runner = next((c for s, c in scored[1:] if c.product_id != top.product_id), None)
    runner_score = next((s for s, c in scored[1:] if c.product_id != top.product_id), 0.0)
    confidence: Confidence
    if (
        top.name_score >= 88
        and top.strength == "agree"
        and top.form != "disagree"
        and top_score - runner_score >= 4
    ):
        confidence = "high"
    elif top_score >= 70 and top.name_score >= 75:
        confidence = "medium"
    else:
        confidence = "low"
    method = "rxnorm" if ingredient_rxcuis else "fuzzy"
    return ProductMatch(
        text, top.product_id, top_score, confidence, top.name_score, top.strength, top.form,
        runner, method,
    )  # fmt: skip


# ----------------------------------------------------------------------- ingredients

_INGREDIENT_SYNONYMS: dict[str, str] = {
    "acetaminophen": "paracetamol",
    "albuterol": "salbutamol",
    "epinephrine": "adrenaline",
    "clavulanate": "clavulanic acid",
    "sulfamethoxazole": "cotrimoxazole",
    "trimethoprim": "cotrimoxazole",
    "phytonadione": "vitamin k",
    "phytomenadione": "vitamin k",
    "cyanocobalamin": "vitamin b12",
    "ascorbic acid": "vitamin c",
    "cholecalciferol": "vitamin d3",
    "levothyroxine sodium": "levothyroxine",
    "glyburide": "glibenclamide",
    "cephalexin": "cefalexin",
    "meperidine": "pethidine",
    "lignocaine": "lidocaine",
}
_SALTS = frozenset(
    [
        "hydrochloride",
        "hcl",
        "hyclate",
        "monohydrate",
        "trihydrate",
        "dihydrate",
        "anhydrous",
        "sodium",
        "potassium",
        "maleate",
        "besylate",
        "besilate",
        "mesylate",
        "dimesylate",
        "tartrate",
        "succinate",
        "acetate",
        "citrate",
        "phosphate",
        "bromide",
        "chloride",
    ]
)


def canonical_ingredient(name: str) -> str:
    """Lower-case ingredient name without salt words, with common synonyms unified
    ("Metformin Hydrochloride" → "metformin", "Acetaminophen" → "paracetamol")."""
    low = re.sub(r"\(.*?\)", " ", name.lower())
    words = re.findall(r"[a-z0-9][a-z0-9\-]*", low)
    kept = [w for w in words if w not in _SALTS] or words
    out = " ".join(kept)
    if out in _INGREDIENT_SYNONYMS:
        return _INGREDIENT_SYNONYMS[out]
    return " ".join(_INGREDIENT_SYNONYMS.get(w, w) for w in kept)


def same_ingredient(a: str, b: str) -> bool:
    """Canonical names that name the same ingredient: equal, or one is the other's
    head word with a salt or qualifier the other omits ("salbutamol sulfate" and
    "salbutamol"), but not two different salts ("ferrous sulfate", "ferrous fumarate")."""
    if a == b:
        return True
    wa, wb = a.split(), b.split()
    return bool(wa and wb) and wa[0] == wb[0] and min(len(wa), len(wb)) == 1


def split_ingredients(generic: str) -> frozenset[str]:
    """Ingredient set of a generic name: "Amoxicillin + Clavulanic acid" → {amoxicillin,
    clavulanic acid}; "Sumatriptan and Naproxen Sodium" → {sumatriptan, naproxen}."""
    low = re.sub(r"\(.*?\)", " ", generic.lower())
    parts = re.split(r"\s*(?:\+|/|,|;|\band\b|\bwith\b)\s*", low)
    return frozenset(canonical_ingredient(p) for p in parts if p.strip())
