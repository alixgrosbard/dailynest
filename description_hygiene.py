"""Render-time description hygiene for digest item bodies.

dedup_repeated_sentences (FIX 4, PURE-ADDITIVE SAFE, no flag) collapses an EXACT
(normalized) repeated sentence in one description to a single occurrence. The
audiology case shipped "Bring necessary documents if new patient or have
updates" twice in one line. Can ONLY remove an exact repeat — never rewords,
never drops a distinct sentence — so it is safe to run fleet-wide with no env
flag.

Operates on plain text (the description is verbatim extracted email copy,
already unescaped) and returns plain text. Never raises: the caller keeps the
original string on any exception.
"""

import re

__all__ = ['dedup_repeated_sentences']


# A sentence splitter that keeps the terminator with the sentence so we can
# re-join without inventing punctuation. Splits on sentence-final .!? followed
# by whitespace, and on hard newlines.
_SENT_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')


def _normalize_sentence(s: str) -> str:
    """Whitespace/case/terminal-punctuation-insensitive key for equality. Used
    ONLY to decide whether two sentences are the same repeated sentence — the
    text actually rendered is always the original, never this normalized form."""
    n = ' '.join((s or '').lower().split())
    return n.rstrip('.!?').strip()


def dedup_repeated_sentences(text):
    """Collapse EXACT repeated sentences within one description to a single
    occurrence, preserving first-seen order and the original casing/punctuation
    of the first occurrence.

    PURE-ADDITIVE SAFE: two sentences are "the same" only when their normalized
    forms (whitespace/case/trailing-.!? folded) are byte-equal. Distinct
    sentences are always kept. Never rewrites a kept sentence. Fail-open.
    """
    try:
        if not text or not isinstance(text, str):
            return text
        parts = [p for p in _SENT_SPLIT_RE.split(text) if p is not None]
        # Rebuild only when there is an actual repeat, so the no-repeat case is
        # byte-identical to the input (no re-spacing, no punctuation shuffle).
        seen = set()
        kept = []
        removed = False
        for p in parts:
            stripped = p.strip()
            if not stripped:
                continue
            key = _normalize_sentence(stripped)
            if not key:
                kept.append(stripped)
                continue
            if key in seen:
                removed = True
                continue
            seen.add(key)
            kept.append(stripped)
        if not removed:
            return text
        return ' '.join(kept)
    except Exception:
        return text
