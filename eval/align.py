"""Align expected items to actual items.

This is the step the senior review flagged (plan section 9.4): matching expected
to actual is itself a fuzzy entity-resolution problem, because the whole point of
the redesign is that titles change ("Spring Session Concludes" -> "Swim session
ends"). So this module is deliberately:

  * conservative -- it prefers a strong key (kid + date) before falling back to
    title similarity, and the similarity bar is high;
  * honest -- it does NOT silently fold unmatched items into recall/fabrication.
    It returns ``missed`` (expected with no actual) and ``extra`` (actual with no
    expected) as first-class outputs for the scorer to report separately.

The harness must NOT claim determinism for THIS step. The scorer claims
determinism only for metrics computed *after* an alignment is fixed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .schema import DigestItem


# Generic calendar words that must NOT, on their own, make two titles "match".
# This is the eval's matcher -- it mirrors the product lesson (recall-audit
# findings 8/10: generic-token over-match collapses distinct events) so the eval
# does not repeat the very bug it is meant to catch.
_GENERIC_TOKENS = {
    "day", "the", "a", "an", "for", "to", "of", "and", "school", "class",
    "event", "reminder", "update", "this", "week", "at", "on", "in", "with",
}

_WORD_RE = re.compile(r"[a-z0-9]+")

# Default similarity threshold for the title fallback. High on purpose.
TITLE_SIM_THRESHOLD = 0.5


def _content_tokens(title: str) -> set:
    toks = {t for t in _WORD_RE.findall((title or "").lower())}
    return {t for t in toks if t not in _GENERIC_TOKENS and len(t) > 1}


def title_similarity(a: str, b: str) -> float:
    """Jaccard over *content* tokens (generic calendar words removed). 1.0 == same
    content tokens; 0.0 == no shared content. Two titles that share only generic
    words score 0, by design."""
    ta, tb = _content_tokens(a), _content_tokens(b)
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def _same_kid(a: DigestItem, b: DigestItem) -> bool:
    return (a.kid or "").strip().lower() == (b.kid or "").strip().lower()


@dataclass
class Alignment:
    matched: list   # list[tuple[DigestItem expected, DigestItem actual, float score]]
    missed: list    # list[DigestItem]  expected items with no actual match (drops)
    extra: list     # list[DigestItem]  actual items with no expected match (extras)


def align(expected: list, actual: list, title_threshold: float = TITLE_SIM_THRESHOLD) -> Alignment:
    """Greedy, deterministic-given-inputs alignment.

    Pass 1: exact (kid, date) key when both are dated.
    Pass 2: same-kid title-similarity fallback above ``title_threshold`` (best
            available pair first), covering undated items and reworded titles.

    Each item is matched at most once. Leftovers are reported as missed/extra.
    """
    exp = list(expected)
    act = list(actual)
    used_act = set()
    matched = []

    # Pass 1 -- strong key: kid + ISO date.
    for e in exp:
        if not e.is_dated():
            continue
        for j, a in enumerate(act):
            if j in used_act or not a.is_dated():
                continue
            if _same_kid(e, a) and e.date == a.date:
                matched.append((e, a, 1.0))
                used_act.add(j)
                e._matched = True  # type: ignore[attr-defined]
                break

    # Pass 2 -- title-similarity fallback within the same kid. Build all candidate
    # pairs, take the highest-scoring available pair greedily.
    candidates = []
    for ei, e in enumerate(exp):
        if getattr(e, "_matched", False):
            continue
        for j, a in enumerate(act):
            if j in used_act:
                continue
            if not _same_kid(e, a):
                continue
            s = title_similarity(e.title, a.title)
            # If both are dated and dates differ, dampen -- a different date is
            # weak evidence they're the same real item.
            if e.is_dated() and a.is_dated() and e.date != a.date:
                s *= 0.5
            if s >= title_threshold:
                candidates.append((s, ei, j))

    candidates.sort(reverse=True)  # highest similarity first
    used_exp = set()
    for s, ei, j in candidates:
        if ei in used_exp or j in used_act:
            continue
        matched.append((exp[ei], act[j], s))
        used_exp.add(ei)
        used_act.add(j)

    matched_exp_ids = {id(m[0]) for m in matched}
    missed = [e for e in exp if id(e) not in matched_exp_ids]
    extra = [a for j, a in enumerate(act) if j not in used_act]

    # Clean the temporary attribute so items stay plain dataclasses.
    for e in exp:
        if hasattr(e, "_matched"):
            delattr(e, "_matched")

    return Alignment(matched=matched, missed=missed, extra=extra)
