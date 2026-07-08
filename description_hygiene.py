"""Render-time description hygiene for digest item bodies.

Two independent, deterministic, fail-open text transforms applied to a single
item's description/why line at render time in digest_sender._v2_why_subtitle:

  * dedup_repeated_sentences  (FIX 4, PURE-ADDITIVE SAFE, no flag)
        Collapses an EXACT (normalized) repeated sentence in one description to a
        single occurrence. The audiology case shipped "Bring necessary documents
        if new patient or have updates" twice in one line. Can ONLY remove an
        exact repeat — never rewords, never drops a distinct sentence — so it is
        safe to run fleet-wide with no env flag.

  * strip_host_planning  (FIX 2, gated on CONTENT_QUALITY_FIXES by the caller)
        Drops host-side planning fragments that give the RECIPIENT parent no
        action: guest counts ("25 guests attending"), RSVP tallies ("18 have
        RSVP'd"), host-checklist phrasing ("we are expecting 30"). The full text
        always stays one click away via the row's "See email" affordance, so
        this is recoverable. Narrow allowlist of patterns — a legitimate
        actionable instruction like "bring 2 snacks" is never touched.

Both operate on plain text (the description is verbatim extracted email copy,
already unescaped) and return plain text. Neither raises: the caller keeps the
original string on any exception.
"""

import re

__all__ = ['dedup_repeated_sentences', 'strip_host_planning']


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


# Host-side planning fragments the recipient parent can't act on. Each pattern
# matches a WHOLE sentence-ish fragment (we split first, then test each piece)
# so we only ever drop a self-contained clause, never a substring of an
# actionable instruction. Anchored, case-insensitive.
#
# Deliberately narrow — every pattern requires the host-planning shape (a count
# of guests/attendees/RSVPs, or "we are expecting N"), never a bare number, so
# "bring 2 snacks" / "arrive by 3" / "2 chaperones needed from parents" survive.
_HOST_PLANNING_PATTERNS = [
    # "25 guests attending", "30 guests invited", "12 kids attending"
    re.compile(r'^\d+\s+(?:guests?|kids?|children|attendees?|people|adults?)\s+'
               r'(?:are\s+)?(?:attending|invited|confirmed|coming|expected)\b',
               re.IGNORECASE),
    # "attending: 25", "guests invited: 30"
    re.compile(r'^(?:guests?|attendees?|attending|rsvps?|headcount)\s*:?\s*\d+\b',
               re.IGNORECASE),
    # "18 have RSVP'd", "20 people have responded", "12 yes so far"
    re.compile(r'^\d+\s+(?:have\s+)?(?:rsvp|rsvpd|responded|replied)\b',
               re.IGNORECASE),
    re.compile(r'^\d+\s+(?:guests?|people|families)?\s*'
               r'(?:have\s+)?(?:rsvp|rsvpd|responded|confirmed)\b',
               re.IGNORECASE),
    re.compile(r'^\d+\s+(?:yes|no|maybe)\s+so\s+far\b', re.IGNORECASE),
    # "we are expecting 30", "we're expecting about 25 guests", "expecting 40"
    re.compile(r'^we(?:\s+are|\'re)?\s+expecting\s+(?:about\s+|around\s+)?\d+\b',
               re.IGNORECASE),
    re.compile(r'^(?:currently\s+)?expecting\s+(?:about\s+|around\s+)?\d+\s+'
               r'(?:guests?|kids?|children|attendees?|people)\b', re.IGNORECASE),
    # "so far N guests/people have signed up/RSVP'd"
    re.compile(r'^so\s+far\s+\d+\b', re.IGNORECASE),
]


def strip_host_planning(text):
    """Drop host-side planning fragments (guest counts, RSVP tallies, "we are
    expecting N") that give the recipient no action. Sentence-level: splits the
    description, removes any sentence matching a host-planning pattern, re-joins
    the rest. Returns the original text when nothing matches (byte-identical) or
    on any exception. Recoverable — full text remains via "See email"."""
    try:
        if not text or not isinstance(text, str):
            return text
        parts = [p for p in _SENT_SPLIT_RE.split(text) if p and p.strip()]
        if not parts:
            return text
        kept = []
        removed = False
        for p in parts:
            s = p.strip()
            if any(pat.search(s) for pat in _HOST_PLANNING_PATTERNS):
                removed = True
                continue
            kept.append(s)
        if not removed:
            return text
        return ' '.join(kept)
    except Exception:
        return text
