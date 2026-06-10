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


def looks_truncated(text: str) -> bool:
    """True when text is very likely cut off mid-thought."""
    t = (text or "").strip()
    if not t:
        return False
    # 1) trailing dash / em-dash with nothing after it ("...class for Fi —")
    if t.endswith(("-", "—", "–", "--")):
        return True
    # 2) ends on a dangling function word with no terminal punctuation
    if not t.endswith(_TERMINAL):
        words = _WORD.findall(t)
        if words and words[-1].lower() in _DANGLING:
            return True
    # 3) "-- <shortfragment>" tail that never resolves ("offer -- just mak")
    m = re.search(r"--\s+\w+\s+(\w{1,3})$", t)
    if m:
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
