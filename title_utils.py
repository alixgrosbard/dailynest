"""title_utils.py

Pure helpers for cleaning event titles. Used by:
  - database.add_pending_event (write-time): strips a redundant
    "Name -- " prefix from titles before INSERT, and exposes which
    name matched so the caller can reconcile kid attribution.
  - digest_sender._v2_strip_kid_prefix (render-time backstop): same
    logic for legacy rows that pre-date the write-time strip.

Keeping the regex in ONE place means the two call sites can't drift.
No DB access, no Flask, no side effects — just string in, string out.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional, Tuple

GENERIC_LABELS = ('family', 'unknown', 'both')


def _build_name_pattern(name: str) -> re.Pattern:
    """Build the leading-prefix regex for a single candidate name.

    Anchored at start of title. Allows:
      - optional possessive ("Emmie's --")
      - up to 4 extra capital-leading name tokens between the candidate
        and the separator ("Emmie Senio --", "Mary Jane Watson Jr. --")
      - any of -, –, —, : as the separator, with optional surrounding
        whitespace

    Word-boundary after the optional possessive prevents "Emmietta"
    from being mis-stripped as if it started with "Emmie".

    The inline (?-i:[A-Z]) is critical: without case-sensitive matching
    on intermediate name tokens, the IGNORECASE flag lets lowercase
    content words match too, which causes "Emmie -- Pre-K Picnic" to
    wrongly strip down to "K Picnic" via hyphen-backtracking inside
    "Pre-K". See tests/test_title_utils.py for the regression case.
    """
    esc = re.escape(name)
    return re.compile(
        r'^' + esc + r"(?:['’]?s)?\b(?:\s+(?-i:[A-Z])\S*){0,4}\s*[-–—:]+\s*",
        re.IGNORECASE,
    )


def strip_known_name_prefix(
    title: str,
    candidates: Iterable[str],
) -> Tuple[str, Optional[str]]:
    """Strip a leading "Name -- " prefix from `title` when Name (or its
    multi-word extended form) matches one of the candidates.

    Args:
        title: the raw title, e.g. "Emmie Senio -- Field Day Dismissal"
        candidates: known names to try (registered kid full names + first
            tokens). Order matters: try the most-likely candidate first.
            Generic labels (Family/Unknown/Both) are handled separately
            by strip_generic_label_prefix — pass them in too if you want
            both passes from one call.

    Returns:
        (stripped_title, matched_candidate) — if no candidate matched,
        returns (title_unchanged, None).
    """
    if not title or not candidates:
        return title, None
    for candidate in candidates:
        name = (candidate or '').strip()
        if not name:
            continue
        pattern = _build_name_pattern(name)
        stripped = pattern.sub('', title, count=1)
        if stripped != title and stripped.strip():
            return stripped.strip(), candidate
    return title, None


def strip_generic_label_prefix(title: str) -> Tuple[str, Optional[str]]:
    """Strip a leading "Family -- " / "Unknown -- " / "Both -- " token.

    Runs independently of any roster — these are parser-emitted generic
    labels we want gone regardless of who the row was attributed to.

    A leading "Family BBQ" / "Family Friday" title passes through
    unchanged because the pattern requires a separator after the
    leading word.

    Returns (stripped_title, matched_label) where matched_label is
    the lowercase generic label, or None when no match.
    """
    if not title:
        return title, None
    pattern = re.compile(
        r'^(family|unknown|both)\s*[-–—:]+\s*',
        re.IGNORECASE,
    )
    m = pattern.match(title)
    if not m:
        return title, None
    stripped = title[m.end():].strip()
    if not stripped:
        return title, None
    return stripped, m.group(1).lower()


def clean_event_title(
    title: str,
    roster_names: Iterable[str],
) -> Tuple[str, Optional[str], Optional[str]]:
    """Convenience wrapper: run the name-prefix strip and the generic-
    label strip in sequence. Returns (cleaned_title, matched_name,
    matched_generic_label).

    `matched_name` is the registered-roster candidate that stripped the
    prefix (or None). `matched_generic_label` is 'family' / 'unknown' /
    'both' if the generic-label pass also stripped something. Both can
    be None (no match), one (one pass fired), or both (rare — a name
    prefix followed by a Family prefix; the generic pass runs on the
    result of the name pass).

    The cleaned title is the input with both passes applied. Pass-
    through if neither fires.
    """
    name_stripped, matched_name = strip_known_name_prefix(title, roster_names)
    final, matched_generic = strip_generic_label_prefix(name_stripped)
    return final, matched_name, matched_generic
