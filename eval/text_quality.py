"""Deterministic text-quality checks for digest items.

Operationalizes the founder Spot-Check flag class A (mid-word / incomplete text):
"Send child to school with a reusable water bottle... and class for Fi —",
"...Children's Place free shipping offer -- just mak". Conservative on purpose —
high-confidence signals only, so it never false-flags a clean sentence. The fuzzy
"reads like a headline / no context" cases stay with the LLM judge.
"""

from __future__ import annotations

import re

# Function words a complete sentence shouldn't END on -> a cut mid-phrase.
_DANGLING = {
    "for", "and", "the", "a", "an", "with", "to", "of", "or", "at", "in", "on",
    "by", "from", "into", "their", "your", "his", "her", "our", "as", "but",
    "class", "named", "labeled", "wearing", "bring", "dressed",
}
_WORD = re.compile(r"[A-Za-z']+")
_TERMINAL = (".", "!", "?", ")", "\"", "'")

# The two rules below are EVIDENCE of a real cut (a dash or a stub left behind by
# the cut itself), as opposed to the dangling-word rule, which is suspicion about
# a text that may well be complete. Named here so looks_truncated() and
# has_hard_truncation_evidence() read the same definition.
_TRAILING_DASH = ("-", "—", "–", "--")
_UNRESOLVED_FRAG_RE = re.compile(r"--\s+\w+\s+(\w{1,3})$")

# A text ENDING on a date / time / $ amount / bare number is COMPLETE, even when
# its last ALPHABETIC word is a preposition ("...Central on 7/14/2026",
# "...pickup in room 12", "...drop-off before 11:00 a.m."). Anchored to the end
# after trailing sentence punctuation is peeled. This was the root cause behind
# the b3813b4 date amputation, and — because this detector also feeds the
# safety-gate 'truncation' alerts — the source of false-positive alert volume.
_TRAILING_FACT_END_RE = re.compile(
    r'(?:'
    r'\$\s?\d[\d,]*(?:\.\d{1,2})?'          # $40, $1,200, $40.00
    r'|\d{1,2}:\d{2}(?:\s?[ap]\.?m\.?)?'    # 11:00, 11:00 a.m.
    r'|\d{1,2}\s?[ap]\.?m\.?'               # 11 a.m., 5pm
    r'|\d{1,2}/\d{1,2}(?:/\d{2,4})?'        # 7/14, 7/14/2026
    r'|\d{1,4}(?:st|nd|rd|th)?'             # bare number / ordinal (room 12, 3rd)
    r')$',
    re.I)


def _ends_on_fact(t: str) -> bool:
    """True when `t` ends on a date/time/amount/bare-number after peeling any
    trailing sentence punctuation or closing quotes. Dashes are NOT peeled —
    a trailing dash is a genuine cut and is handled before this is consulted."""
    stripped = t.rstrip('.,;:!?)"\'…').rstrip()
    return bool(stripped) and bool(_TRAILING_FACT_END_RE.search(stripped))


def looks_truncated(text: str) -> bool:
    """True when text is very likely cut off mid-thought."""
    t = (text or "").strip()
    if not t:
        return False
    # 1) trailing dash / em-dash with nothing after it ("...class for Fi —")
    if t.endswith(_TRAILING_DASH):
        return True
    # A complete ending on a number/date/time/amount is NOT a truncation, even
    # when the last alphabetic word is a dangling preposition. Checked before the
    # dangling-word rule below, which would otherwise false-flag it.
    if _ends_on_fact(t):
        return False
    # 2) ends on a dangling function word with no terminal punctuation
    if not t.endswith(_TERMINAL):
        words = _WORD.findall(t)
        if words and words[-1].lower() in _DANGLING:
            return True
    # 3) "-- <shortfragment>" tail that never resolves ("offer -- just mak")
    if _UNRESOLVED_FRAG_RE.search(t):
        return True
    return False


def has_hard_truncation_evidence(text: str) -> bool:
    """The subset of looks_truncated()'s rules that are EVIDENCE of a real cut,
    for callers that MUTATE text rather than merely flag it.

    Rules 1 (trailing dash) and 3 (unresolved '-- frag' tail) can only be
    produced BY a cut — no complete title ends that way. Rule 2 (the _DANGLING
    function-word list) is suspicion, not evidence: it flags complete titles
    whose last word happens to be on the list, which is how a real digest turned
    'First art class' into 'First art…' and 'PYA Tackle Football Mandatory
    Weigh-In' into '...Mandatory…' (the [A-Za-z']+ tokenizer reads the tail of a
    hyphenated word). Detection may stay suspicious; a REPAIR that deletes a word
    may not.

    Read-only. looks_truncated() is unchanged, so the safety gate and the QA
    checks keep flagging exactly what they flagged before."""
    t = (text or "").strip()
    if not t:
        return False
    if t.endswith(_TRAILING_DASH):
        return True
    return bool(_UNRESOLVED_FRAG_RE.search(t))


# Sibling dangling-word set for looks_truncated_narrative — anchored to real
# QA incidents in the schedule-change banner ("...make sure you", "...camp
# today due", "...so make sure"), NOT a speculative widening of the shared
# _DANGLING set above (which stays untouched so row/hero title checks keep
# their existing, proven-conservative behavior).
_NARRATIVE_DANGLING = _DANGLING | {
    "you", "it", "them", "him", "her", "me", "us", "due", "so", "sure",
}


def looks_truncated_narrative(text: str) -> bool:
    """Sibling of looks_truncated() for LLM-authored full-SENTENCE fields
    (e.g. the schedule-change banner's `change` text) where the text is
    expected to read as a complete sentence, unlike the short label-style
    titles looks_truncated() backs. Wider on purpose: also catches a
    trailing bare comma with no closing clause ("Dress Caroline in a
    wacky/zany,") and a broader dangling-word set (pronouns + connectives).
    Scoped to this function alone — never changes looks_truncated()'s
    behavior for its existing (title/row) callers."""
    t = (text or "").strip()
    if not t:
        return False
    if looks_truncated(t):
        return True
    if _ends_on_fact(t):
        return False
    if t.endswith(','):
        return True
    if not t.endswith(_TERMINAL):
        words = _WORD.findall(t)
        if words and words[-1].lower() in _NARRATIVE_DANGLING:
            return True
    return False


def truncation_flags(items: list) -> list:
    """Return the items whose title OR description looks truncated.
    `items` are dicts (or DigestItem-likes) with .title / .description / .action."""
    out = []
    for it in items:
        title = it.get("title") if isinstance(it, dict) else getattr(it, "title", "")
        desc = (it.get("description") if isinstance(it, dict) else getattr(it, "description", None)) or ""
        action = (it.get("action") if isinstance(it, dict) else getattr(it, "action", None)) or ""
        for field, val in (("title", title), ("description", desc), ("action", action)):
            if looks_truncated(val):
                out.append({"field": field, "text": val,
                            "kid": it.get("kid") if isinstance(it, dict) else getattr(it, "kid", None)})
                break
    return out
