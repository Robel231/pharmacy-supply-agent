"""Match product names as a supplier wrote them to the lines we asked about.

Only lines of the same RFQ or order are candidates, so the choice is small and a
plain similarity is enough: the best candidate by `difflib` ratio over normalised
text (lower case, punctuation and units spaced out), boosted when every word of a
candidate's name appears in the text. Each candidate is used at most once; a text
that matches nothing well (below `threshold`) is left unmatched for a person.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Sequence

_NON_WORD = re.compile(r"[^a-z0-9.]+")
_UNITS = re.compile(r"(\d)(mg|ml|g|mcg|iu|%)\b")


def normalise(text: str) -> str:
    t = _UNITS.sub(r"\1 \2", text.lower())
    return " ".join(_NON_WORD.sub(" ", t).split())


def similarity(a: str, b: str) -> float:
    na, nb = normalise(a), normalise(b)
    if not na or not nb:
        return 0.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    words_b = set(nb.split())
    if words_b and words_b <= set(na.split()):
        ratio = max(ratio, 0.9)
    return ratio


def _words(text: str) -> list[str]:
    return [w for w in normalise(text).split() if len(w) >= 3 or w[0].isdigit()]


def mention_score(sentence: str, name: str) -> float:
    """How clearly `sentence` (a question) mentions the product `name`, 0 to 1: each of
    the name's words (strengths included) counts 1 when the sentence has it exactly
    and 0.7 when only a close spelling (difflib ratio >= 0.85, e.g. a plural); the
    score is the average, and 0 unless the first word, the drug itself, is there.
    So "amoxicillin 500 mg" prefers Amoxicillin 500 mg over Ampicillin 500 mg."""
    words = _words(name)
    have = _words(sentence)
    if not words or not have:
        return 0.0

    def found(w: str) -> float:
        if w in have:
            return 1.0
        if w[0].isdigit():
            return 0.0
        return 0.7 if difflib.get_close_matches(w, have, n=1, cutoff=0.85) else 0.0

    if not found(words[0]):
        return 0.0
    return sum(found(w) for w in words) / len(words)


def match_names(
    texts: Sequence[str], candidates: Sequence[tuple[int, Sequence[str]]], threshold: float = 0.6
) -> dict[int, int]:
    """Map each text index to a candidate key. `candidates` are (key, names) where names
    are the product's name and aliases. Greedy on the best scores overall."""
    scored: list[tuple[float, int, int]] = []
    for i, text in enumerate(texts):
        for key, names in candidates:
            best = max((similarity(text, n) for n in names), default=0.0)
            if best >= threshold:
                scored.append((best, i, key))
    out: dict[int, int] = {}
    used: set[int] = set()
    for _, i, key in sorted(scored, key=lambda x: (-x[0], x[1], x[2])):
        if i not in out and key not in used:
            out[i] = key
            used.add(key)
    return out
