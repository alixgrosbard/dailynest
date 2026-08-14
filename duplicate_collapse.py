"""Render-time duplicate collapse for the to-do bin (DUPLICATE_COLLAPSE_ENABLED).

FOUNDER DIRECTIVE (2026-08-14, verbatim): "GET RID OF DUPLICATES". Anchor case
(user francesmfontaine, 2026-08-14 digest): the same chess tournament rendered
FOUR times as separate to-do rows -- three near-identical "Register (Enter Now)
for the Continental Open ..." phrasings split across Carlin and Florie, plus
matching "Book hotel for Continental Open ..." rows also duplicated per kid.
`_v2_dedup_actions` never touches the cross-kid copies (its loop skips
`prev_kid != kid`), and the same-kid fuzzy pass misses restatements whose
wording drifts past its 60% word-overlap bar.

Two approved collapse rules, both DISPLAY ONLY (DB rows untouched, dismiss /
edit affordances preserved -- the DEDUP_SCOPE_ASYMMETRY_GUARD lesson: an
UNRECOVERABLE loss is the cardinal sin, and this pass can never cause one):

  RULE 1 (same kid, restatement): near-identical phrasings of the same task
    for the same kid and same deadline day render ONCE (keep the most
    informative variant).
  RULE 2 (cross-kid, same task): the same task on the same deadline day
    attributed to DIFFERENT kids renders as ONE row whose kid pill is the
    union (the renderer fans comma-joined kids into side-by-side pills) --
    never two rows.

Pure + dependency-light (the house restatement predicates from
logistics_grouping, the merge-safety rail from reconcile_guard) so it's
unit-testable without the live pipeline. The render wiring lives in
digest_sender._v2_collapse_duplicates.
"""

from __future__ import annotations

import os
import re

from logistics_grouping import (
    instructions_near_identical,
    strip_clock_times,
    title_distinctive_tokens,
)


def duplicate_collapse_enabled() -> bool:
    """DUPLICATE_COLLAPSE_ENABLED -- DEFAULT OFF, read at call time.

    ON: digest_sender._v2_collapse_duplicates runs right after
    _v2_dedup_actions in _v2_bucket_items and collapses same-task same-day
    to-do rows per RULE 1 / RULE 2 above. Display-only: the collapsed twins'
    DB rows are NOT hidden and NOT dismissed (same safety class as the
    logistics/camp-prep folds); they ride along as `_dc_twins` metadata for
    the audit log. OFF = byte-identical passthrough (pinned by
    tests/test_duplicate_collapse.py).

    Rollback = unset. Sunset: retire (make unconditional, delete the flag)
    once ON two clean weeks with no false-merge report on /admin/digest-audit.
    """
    v = (os.environ.get('DUPLICATE_COLLAPSE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ---- title noise stripping -------------------------------------------------

# Parenthetical asides: availability boilerplate ("(available starting August
# 13)"), location suffixes ("(Woburn, MA)"), CTA echoes ("(Enter Now)").
_PARENTHETICAL_RE = re.compile(r"\([^()]*\)")


def strip_noise(title: str) -> str:
    """Drop parenthetical noise -- "(available starting August 13)",
    "(Woburn, MA)", "(Enter Now)" -- so two phrasings of one task can be
    compared on their real content. Iterates so nested parens go too."""
    s = title or ""
    while True:
        stripped = _PARENTHETICAL_RE.sub(" ", s)
        if stripped == s:
            break
        s = stripped
    return re.sub(r"\s{2,}", " ", s).strip(" .,;:")


# ---- leading action-verb class ----------------------------------------------

# Synonym classes for the verb that LEADS a to-do title. Two titles in the
# same class are doing the same KIND of thing ("Register" == "Enroll";
# "Book" == "Reserve") -- a necessary condition for the token-overlap branch
# of same_task, so "Register for X" and "Book hotel for X" can never read as
# one task however much vocabulary they share.
_VERB_CLASSES = {
    'register': 'register', 'enroll': 'register', 'signup': 'register',
    'enter': 'register',
    'book': 'book', 'reserve': 'book',
    'rsvp': 'rsvp', 'reply': 'rsvp', 'respond': 'rsvp',
    'pay': 'pay',
    'submit': 'submit', 'return': 'submit', 'complete': 'submit',
    'fill': 'submit',
    'sign': 'sign',
    'bring': 'bring', 'pack': 'bring', 'send': 'bring', 'wear': 'bring',
    'label': 'bring',
    'buy': 'buy', 'order': 'buy', 'purchase': 'buy',
    'schedule': 'schedule', 'reschedule': 'schedule',
    'confirm': 'confirm',
    'review': 'review', 'read': 'review', 'watch': 'review',
    'check': 'review',
    'contact': 'contact', 'call': 'contact', 'email': 'contact',
    'attend': 'attend', 'arrive': 'attend', 'join': 'attend',
    'decide': 'decide', 'choose': 'decide',
    'book-travel': 'book',
}

# Polite fillers before the real verb ("Please register...", "Don't forget
# to RSVP...").
_LEAD_FILLER_RE = re.compile(
    r"^\s*(?:please\s+|kindly\s+|don'?t\s+forget\s+(?:to\s+)?|"
    r"remember\s+to\s+)+", re.I)


def leading_verb_class(title: str):
    """The synonym class of the title's leading action verb ("Register (Enter
    Now) for..." -> 'register'; "Reserve a room" -> 'book'), or None when the
    title doesn't lead with a recognized action verb."""
    s = _LEAD_FILLER_RE.sub("", title or "").strip()
    toks = re.findall(r"[a-z']+", s.lower())
    if not toks:
        return None
    first = toks[0].replace("'", "")
    if first == 'sign' and len(toks) > 1 and toks[1] == 'up':
        return _VERB_CLASSES['register']
    return _VERB_CLASSES.get(first)


# ---- distinctive_conflict (the merge-safety rail) ----------------------------

# Imported lazily but ONCE and LOUDLY, exactly the way
# logistics_grouping._get_distinctive_conflict does: if the rail ever fails
# to import we must SEE it -- but same_task then FAILS CLOSED (refuses every
# merge) rather than merging unguarded, because a wrong merge here hides a
# customer row while a missed merge only shows a duplicate.
_distinctive_conflict_fn = None
_distinctive_conflict_import_failed = False


def _get_distinctive_conflict():
    global _distinctive_conflict_fn, _distinctive_conflict_import_failed
    if _distinctive_conflict_fn is not None:
        return _distinctive_conflict_fn
    if _distinctive_conflict_import_failed:
        return None
    try:
        from reconcile_guard import distinctive_conflict
        _distinctive_conflict_fn = distinctive_conflict
        return _distinctive_conflict_fn
    except Exception as e:                    # noqa: BLE001
        _distinctive_conflict_import_failed = True
        print("[duplicate_collapse] CRITICAL: reconcile_guard."
              f"distinctive_conflict import FAILED -- collapse disabled: {e}")
        return None


def _conflicts(a: str, b: str) -> bool:
    """distinctive_conflict on clock-time-stripped titles (the
    _is_bucket_restatement idiom -- a party time must not read as a
    week/session number). Fails CLOSED: an unavailable rail blocks the merge."""
    dc = _get_distinctive_conflict()
    if dc is None:
        return True
    return bool(dc(strip_clock_times(a), strip_clock_times(b)))


# ---- same_task ---------------------------------------------------------------

def _distinctive_overlap(a: str, b: str) -> float:
    """Distinctive-token overlap relative to the SMALLER set (0..1)."""
    ta, tb = title_distinctive_tokens(a), title_distinctive_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _phrasing_match(a: str, b: str) -> bool:
    """The core same-phrasing test: literal restatement per the house
    predicate, OR same leading action-verb class AND >= 0.7 distinctive-token
    overlap relative to the smaller set."""
    if instructions_near_identical(a, b):
        return True
    ca, cb = leading_verb_class(a), leading_verb_class(b)
    if ca is not None and ca == cb:
        return _distinctive_overlap(a, b) >= 0.7
    return False


def same_task(a_title: str, b_title: str) -> bool:
    """True when the two titles describe the same real-world task.

    Hard vetoes first (each alone returns False):
      * either title has NO distinctive tokens (boilerplate can't identify a
        task, so nothing is provably "the same");
      * reconcile_guard.distinctive_conflict fires on the raw OR the
        noise-stripped titles (different week/session numbers, different
        honorees, begins-vs-ends -- markers of DIFFERENT instances);
      * both titles lead with a RECOGNIZED action verb and the verb classes
        DIFFER ("Register for the Continental Open ..." vs "Book hotel for
        the Continental Open ..." share almost all their vocabulary -- the
        event's name and date -- but registering and booking a hotel are two
        different chores a parent must both do; collapsing them loses one).

    Then the phrasing test (`_phrasing_match`) on the raw titles; when raw
    says no, retry on `strip_noise`d titles -- but conservatively: a verdict
    that only becomes True after stripping additionally requires the
    UN-stripped distinctive-token overlap to still be >= 0.5, so stripping
    can never manufacture a merge between two titles that share little."""
    a = (a_title or "").strip()
    b = (b_title or "").strip()
    if not a or not b:
        return False
    if not title_distinctive_tokens(a) or not title_distinctive_tokens(b):
        return False
    ca, cb = leading_verb_class(a), leading_verb_class(b)
    if ca is not None and cb is not None and ca != cb:
        return False
    sa, sb = strip_noise(a), strip_noise(b)
    if _conflicts(a, b) or _conflicts(sa, sb):
        return False
    if _phrasing_match(a, b):
        return True
    if sa and sb and _phrasing_match(sa, sb):
        return _distinctive_overlap(a, b) >= 0.5
    return False


# ---- most_informative ---------------------------------------------------------

def most_informative(titles) -> int:
    """Index of the richest phrasing: largest distinctive-token set wins;
    ties break to the longest string."""
    best_i, best_key = 0, None
    for i, t in enumerate(titles or []):
        key = (len(title_distinctive_tokens(t or "")), len(t or ""))
        if best_key is None or key > best_key:
            best_i, best_key = i, key
    return best_i


# ---- collapse_groups -----------------------------------------------------------

def _field(it, name):
    return it.get(name) if isinstance(it, dict) else getattr(it, name, None)


def collapse_groups(items) -> list:
    """Group same-task, same-deadline-day items. Items are shaped
    {'title', 'date', 'kid', 'id'}. Two items share a group when they fall on
    the same deadline day (`date[:10]`; '' -- undated -- is its OWN day, so
    dated and undated never mix) AND `same_task` holds against at least one
    existing member AND `distinctive_conflict` holds against NO member.

    Same-kid members inside a group are RULE 1 (restatements); cross-kid
    members are RULE 2 (union pill) -- both can apply in one group; the
    caller decides what to render. NEVER drops: returns groups of the
    ORIGINAL items in input order; singletons pass through as 1-item groups."""
    groups: list = []
    by_day: dict = {}
    for it in (items or []):
        title = str(_field(it, "title") or "")
        day = str(_field(it, "date") or "")[:10]
        placed = False
        for gi in by_day.get(day, []):
            g = groups[gi]
            if not any(same_task(title, str(_field(m, "title") or ""))
                       for m in g):
                continue
            if any(_conflicts(title, str(_field(m, "title") or ""))
                   for m in g):
                continue
            g.append(it)
            placed = True
            break
        if not placed:
            groups.append([it])
            by_day.setdefault(day, []).append(len(groups) - 1)
    return groups
