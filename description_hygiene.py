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

__all__ = ['dedup_repeated_sentences', 'suppress_sentences_present_in']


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


def _token_set(key: str) -> frozenset:
    return frozenset(key.split())


def _high_similarity(a_key: str, b_key: str, threshold: float = 0.85) -> bool:
    """Is `a_key` the SAME sentence as `b_key` up to a trivial trailing variant?
    Used ONLY for cross-field repeat detection ('...or have updates.' vs '...or
    have updated info.'), never to merge two genuinely different sentences.

    Two guards, BOTH required, keep it conservative:
      1. Overlap coefficient (intersection / smaller token set) >= threshold —
         nearly every token of the shorter sentence is in the longer one.
      2. A shared LEADING run of >=3 word tokens — the sentences start the same,
         which is the signature of a truncation/reword variant, not two
         unrelated sentences that happen to share vocabulary.
    Short sentences (<=3 tokens either side) require exact set equality so a
    generic fragment can't clear the bar."""
    ta, tb = _token_set(a_key), _token_set(b_key)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    if len(ta) <= 3 or len(tb) <= 3:
        return False
    inter = len(ta & tb)
    smaller = min(len(ta), len(tb))
    if smaller == 0 or (inter / smaller) < threshold:
        return False
    # Shared leading run — compares ORDER, so token sets that overlap by
    # coincidence (same words, different sentence) don't clear this.
    wa, wb = a_key.split(), b_key.split()
    lead = 0
    for x, y in zip(wa, wb):
        if x == y:
            lead += 1
        else:
            break
    return lead >= 3


def suppress_sentences_present_in(text, others, threshold: float = 0.85):
    """Drop from `text` every sentence that is normalized-equal OR high-similar
    (>= threshold token overlap) to a sentence already present in any string in
    `others`. Purpose: kill a CROSS-FIELD repeat — a sentence rendered once in a
    row's why-subtitle must not render again inside that same row's folded
    description line (the audiology 'Bring necessary documents...' shipped in
    both, differing only by 'updates' vs 'updated info').

    Conservative: only removes a sentence that already appears elsewhere on the
    SAME row, so nothing net-new is lost. Preserves first-seen order and the
    original casing/punctuation of the sentences it keeps. Fail-open: returns the
    original text on any error or if it would remove everything.
    """
    try:
        if not text or not isinstance(text, str):
            return text
        other_keys = []
        for o in (others or []):
            if not isinstance(o, str):
                continue
            for part in _SENT_SPLIT_RE.split(o):
                k = _normalize_sentence((part or '').strip())
                if k:
                    other_keys.append(k)
        if not other_keys:
            return text
        parts = [p for p in _SENT_SPLIT_RE.split(text) if p is not None]
        kept = []
        removed = False
        for p in parts:
            stripped = p.strip()
            if not stripped:
                continue
            key = _normalize_sentence(stripped)
            if key and any(_high_similarity(key, ok) for ok in other_keys):
                removed = True
                continue
            kept.append(stripped)
        if not removed:
            return text
        if not kept:
            # Would empty the field — keep the original rather than blank a row.
            return text
        return ' '.join(kept)
    except Exception:
        return text
