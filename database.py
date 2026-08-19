"""
Database module for DailyNest multi-user platform.
Handles users, OAuth tokens, children, watched senders, and email/event tracking.
Uses SQLite for simplicity - no external database needed.
"""

import os
import re
import secrets
import sqlite3
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional

from entitlement import entitled_sql as _entitled_sql


def _extract_payment_amount(task: str):
    """Return the normalized dollar amount in a payment task as a float
    (e.g. "Pay $35.00 (Extended Day)" -> 35.0, "$1,200 tuition" -> 1200.0), or
    None if the task names no dollar amount. Used by the add_action_item
    amount-signature dedup so the same bill stored with different wording
    collapses. Takes the FIRST amount; a task with no '$' returns None so only
    genuine payment items participate."""
    import re as _re_amt
    if not task:
        return None
    m = _re_amt.search(r'\$\s?(\d[\d,]*(?:\.\d{1,2})?)', task)
    if not m:
        return None
    try:
        return round(float(m.group(1).replace(',', '')), 2)
    except Exception:
        return None


def _kid_scope_set(child_name) -> set:
    """The set of first-name kid tokens named by a child_name value.

    Splits a possibly comma-joined value ('Benjamin,Jonah', 'Jack Smith') on
    commas, lowercases, and keeps each part's FIRST whitespace token (so
    'Jack Smith' and 'Jack' collapse to the same 'jack'). Generic tokens
    ('' / family / unknown / both) contribute nothing, so a generic tag yields
    the EMPTY set — i.e. "no specific kid scope".

    Used by the add_action_item cross-kid dedup guard: two items dedup unless
    BOTH name specific kids AND their scopes are DISJOINT (Aurora vs Anaya).
    Overlapping / subset / superset scopes ('jonah' vs 'benjamin,jonah') share a
    kid, so a prior dismissal on the narrower row still holds against a follow-up.
    """
    out = set()
    for part in str(child_name or '').split(','):
        toks = part.strip().lower().split()
        if not toks:
            continue
        first = toks[0]
        if first and first not in ('family', 'unknown', 'both'):
            out.add(first)
    return out


def _normalize_event_title(title: str) -> str:
    """
    Normalize an event title for deduplication.
    Strips common prefixes (e.g. "EC --", "Jack --"), lowercases,
    collapses whitespace, removes trailing punctuation, and strips
    classroom/grade names that cause false duplicates.
    Also strips leading articles ("the brownstone..." == "brownstone...")
    and trailing 's possessives.
    """
    if not title:
        return ''
    t = title.strip().lower()
    # Remove leading "word -- " prefix (e.g. "EC -- Friday Play Club" or "Jack -- Baseball")
    t = re.sub(r'^[a-z0-9]+\s*--\s*', '', t)
    # Remove leading article (the/a/an) — "The Brownstone Annual..." == "Brownstone Annual..."
    t = re.sub(r'^(the|a|an)\s+', '', t)
    # Remove trailing "start date" — many events repeat as "X start date" + "X"
    t = re.sub(r'\s+start\s+date$', '', t)
    # Remove classroom/grade names that cause near-duplicate events
    # e.g. "Willow Class End of Year" vs "Willow End of Year"
    t = re.sub(r'\b(class|classroom|grade|section|group|room)\b', '', t)
    # Drop possessive 's so "Maggie's bday" == "Maggies bday"
    t = re.sub(r"['']s\b", '', t)
    # Collapse whitespace and strip punctuation
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def _leading_possessor(raw_title: str) -> Optional[str]:
    """If a raw (un-normalized) title starts with 'Name's' return the
    name in lowercase. Returns None for titles without a leading
    possessive. Used by _events_are_similar to block dedup-collapse
    of two distinct possessors who happen to share the rest of the
    title shape — the canonical case is two kids' birthday parties
    on the same date ("Aurora's 7th Birthday Party" vs "Anaya's 7th
    Birthday Party" — Allison Rothbart's 2026-05-28 report).
    """
    if not raw_title:
        return None
    m = re.match(r"^\s*([A-Za-z][A-Za-z'-]*?)['’]s\b", raw_title.strip())
    return m.group(1).lower() if m else None


def _events_are_similar(a: str, b: str, raw_a: str = '', raw_b: str = '') -> bool:
    """Same-date dedup heuristic for pending_events. Two normalized titles
    are 'similar' if one contains the other, or if 60%+ of their meaningful
    words overlap. Mirrors the in-memory _dedupe_events logic in
    claude_parser.py so cross-run insertions get caught the same way as
    within-run extractions.

    raw_a / raw_b: the ORIGINAL (un-normalized) titles. Optional —
    when both are passed, an additional possessor-mismatch guard fires
    that blocks merges where the leading possessive proper noun differs
    ("Aurora's 7th Birthday Party" vs "Anaya's 7th Birthday Party").
    Pre-fix these collided because possessive 's stripping in
    _normalize_event_title left {aurora, 7th, birthday, party} vs
    {anaya, 7th, birthday, party} — 3/4 overlap >= 0.6 threshold.
    """
    if not a or not b:
        return False
    # Possessor-mismatch guard. Different leading "X's ..." titles
    # are different events even when the rest of the wording matches.
    if raw_a and raw_b:
        pa = _leading_possessor(raw_a)
        pb = _leading_possessor(raw_b)
        if pa and pb and pa != pb:
            return False
    if a == b:
        return True
    if a in b or b in a:
        return True
    stop = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}
    wa = set(a.split()) - stop
    wb = set(b.split()) - stop
    if not wa or not wb:
        return False
    shorter = min(len(wa), len(wb))
    overlap = len(wa & wb)
    return overlap >= max(2, shorter * 0.6)


# Bracketed raw-dump prefix: a calendar-feed / raw-export title that leads
# with a bracketed source tag, e.g. "[Rising Ballers-Game Lab] Mon 3:45pm -
# Jack Grosbard". These are parser dumps, not memories — they don't belong on
# the timeline. Anchored at start so a legit title merely containing brackets
# mid-string ("Field Day [rain date]") is NOT matched.
_RAW_DUMP_TITLE_RE = re.compile(r'^\s*\[[^\]]+\]')


def _title_is_raw_dump(title: Optional[str]) -> bool:
    """True when a title leads with a bracketed raw-dump prefix (calendar
    export junk). Used by the history hygiene purge and could gate the write
    path later. Conservative: only start-of-title bracket tags match."""
    if not title:
        return False
    return bool(_RAW_DUMP_TITLE_RE.match(str(title)))


# Catalog-option phrasing: a course-brochure title that leads with an
# enrollment CONDITION ("If enrolling in YMCA Swim ...", "If your child ...",
# "For beginner classes ..."). One after-school catalog email mints one row per
# option; these are menu choices, not commitments. Mirrors the extended
# conditional-fineprint guard in family_filters (the write-path cover for new
# parses); kept here as a standalone so the retro purge has no import
# dependency and can run even if family_filters changes.
_CATALOG_OPTION_TITLE_RE = re.compile(
    r'^\s*(?:if\s+enrolling\b'
    r'|if\s+your\s+child\b'
    r'|if\s+you\s+(?:choose|sign\s*up)\b'
    r'|for\s+.{0,30}?\bclasses\b)',
    re.IGNORECASE,
)


def _title_is_catalog_option(title: Optional[str]) -> bool:
    """True when a title leads with catalog/enrollment CONDITIONAL phrasing —
    an option in a brochure, not a commitment. Used by the catalog-explosion
    purge (item f). Anchored at start; a normal imperative never matches."""
    if not title:
        return False
    return bool(_CATALOG_OPTION_TITLE_RE.match(str(title)))


def _history_action_too_far_future(item_type: Optional[str],
                                   item_date: Optional[str],
                                   now: datetime = None,
                                   months: int = 10) -> bool:
    """True when an ACTION-type history row is dated more than `months` out.
    A to-do dated 2027 is a parse error, not a memory. Only fires for
    item_type='action' with a parseable YYYY-MM-DD date in the far future;
    events (a legit "Camp June 2027") are never flagged. Undated / unparseable
    rows return False (fail-open — never delete on ambiguity)."""
    if (item_type or '').strip().lower() != 'action':
        return False
    d = (item_date or '').strip()[:10]
    if not d:
        return False
    try:
        dt = datetime.strptime(d, '%Y-%m-%d')
    except ValueError:
        return False
    now = now or datetime.now()
    # ~30.4 days/month; 10 months ≈ 304 days. Compare against a hard cutoff.
    cutoff = now + timedelta(days=int(months * 30.44))
    return dt > cutoff


def _refuse_honoree_mismatch_updates(updates: dict, existing_title: str,
                                     existing_desc: str, event_id: str = '') -> dict:
    """Honoree-mismatch guard for add_pending_event's two "richer wins" update
    branches (2026-06-11, beckykatzdavis): refuse a title/description adoption
    that would leave the stored row with a title and description naming
    DIFFERENT party honorees ("Ainsley's 6th Birthday Party" titled row whose
    body says "Bowling party for Max's 6th birthday"). A generic re-extract
    title ("6th Birthday Party") fuzzy-matches the stored row (containment, no
    LEADING possessor so the possessor guard never fires) and the foreign
    description gets adopted as "richer".

    Mutates + returns ``updates``: on conflict the DESCRIPTION adoption is
    dropped first (keep the existing description); if the kept pair still
    conflicts because a foreign TITLE is being adopted over the existing
    description, the title adoption is dropped too. Refusal only loses an
    enrichment — never a row. Fail-open on import error."""
    try:
        from reconcile_guard import description_honoree_conflict
    except Exception:
        return updates
    kept_title = updates.get('title', existing_title)
    kept_desc = updates.get('description', existing_desc)
    if description_honoree_conflict(kept_title, kept_desc):
        if 'description' in updates:
            print(
                f"[honoree-mismatch] add_pending_event refused description "
                f"adoption for event {event_id}: kept title={kept_title!r} "
                f"candidate desc={str(kept_desc)[:120]!r}"
            )
            del updates['description']
            kept_desc = existing_desc
        if ('title' in updates
                and description_honoree_conflict(updates['title'], kept_desc)):
            print(
                f"[honoree-mismatch] add_pending_event refused title "
                f"adoption for event {event_id}: kept desc honoree conflicts "
                f"with candidate title={updates['title']!r}"
            )
            del updates['title']
    return updates


def _action_tasks_are_similar(a: str, b: str, raw_a: str = '', raw_b: str = '') -> bool:
    """Same-deadline action-item dedup. More permissive than
    _events_are_similar (40% word overlap instead of 60%) because the
    caller already constrains by (user_id, deadline, item_type) — three
    exact-match gates that bound false-positive risk.

    Used by add_action_item Stage 2 dedup to catch the Alix 2026-05-29
    case: "Selby bus contract deadline by Jun 1" and "Complete Selby
    bus contract (if using Selby routes)" share only {selby, bus,
    contract} out of 7 words each (~43% overlap) — below the 60%
    threshold _events_are_similar uses but clearly the same task.

    Possessor-mismatch guard is inherited from the same code path
    (raw_a/raw_b are forwarded) — different "X's" possessors still
    block merges even when overlap is high.
    """
    if not a or not b:
        return False
    if raw_a and raw_b:
        pa = _leading_possessor(raw_a)
        pb = _leading_possessor(raw_b)
        if pa and pb and pa != pb:
            return False
    if a == b:
        return True
    if a in b or b in a:
        return True
    stop = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with', 'is'}
    wa = set(a.split()) - stop
    wb = set(b.split()) - stop
    if not wa or not wb:
        return False
    shorter = min(len(wa), len(wb))
    overlap = len(wa & wb)
    return overlap >= max(2, shorter * 0.4)


# Shared SQL normalization expressions for the pending_events fuzzy-dedup
# tuple. The unique index idx_pending_events_dedup AND the recovery SELECT
# inside add_pending_event must reference the same expressions — drift
# silently reintroduces the orphan event_id bug (INSERT OR IGNORE
# suppresses the row, recovery misses, function returns a uuid that
# doesn't resolve to any row). Keep these two helpers as the single
# source of truth.
def _pending_events_date_sql(col: str) -> str:
    """SQL expression for the date part of the dedup tuple. `col` is a
    column name like 'start_time' or a parameter placeholder like '?'."""
    return f"substr(coalesce({col}, ''), 1, 10)"


def _pending_events_title_sql(col: str) -> str:
    """SQL expression for the title part of the dedup tuple. Lowercases,
    strips single + double quotes, collapses one pair of doubled spaces.
    `col` is a column name like 'title' or a parameter placeholder '?'."""
    return f"lower(replace(replace(replace({col}, '''', ''), '\"', ''), '  ', ' '))"


def judge_hide_window_start(days: int = 30) -> str:
    """The `hidden_at` cutoff for a judge-hide lookback of `days`, as the
    'YYYY-MM-DD HH:MM:SS' string the queries compare against.

    Module-level and shared on purpose: the endpoints that REPORT the window
    they covered must not compute it independently from the query that APPLIED
    it. A remediation tool whose stated coverage drifts from its real coverage
    is worse than one with no stated coverage — the reader believes the number.
    Returns '' on bad input (the caller then returns nothing rather than
    silently scanning all of history)."""
    try:
        return (datetime.now() - timedelta(days=max(1, int(days)))
                ).strftime('%Y-%m-%d %H:%M:%S')
    except Exception as e:  # noqa: BLE001 — fail-safe: no window, no scan
        print(f"[DB] judge_hide_window_start failed: {e}")
        return ''


# Program types that count as a "camp" for attribution / the link-reader.
# Only these feed the derived children.camp string; class/sports/other do not.
_CAMP_PROGRAM_TYPES = {'sleepaway', 'day_camp'}


def _derive_camp_from_programs(programs) -> Optional[str]:
    """Comma-joined names of the camp-type rows in a programs list, or None.

    Keeps children.camp in sync with the typed programs list so the existing
    camp link-reader and camp->kid attribution (which read children.camp)
    keep working without change."""
    if not programs:
        return None
    names = [
        (p.get('name') or '').strip()
        for p in programs
        if isinstance(p, dict) and p.get('type') in _CAMP_PROGRAM_TYPES
    ]
    names = [n for n in names if n]
    return ', '.join(names) if names else None


def _grade_int_to_current_grade_text(n) -> Optional[str]:
    """Map an integer grade to the current_grade TEXT token the grade-mismatch
    guard understands. Mirrors the ordinal arm of web_server._admin_grade_to_fields
    (kept here so advance_child_grade is self-contained). Only the post-advance
    range 1..12 (K advances to 1st) is exercised; other values return None."""
    if n is None:
        return None
    if n == 0:
        return 'kindergarten'
    if 1 <= n <= 12:
        suf = 'th' if 10 <= (n % 100) <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
        return f'{n}{suf} grade'
    return None


def _grade_int_to_current_grade_text_full(n) -> Optional[str]:
    """Like _grade_int_to_current_grade_text but covers the pre-K range too, so
    the September auto-advance can write the right guard token when a kid moves
    -2 (daycare/preschool) -> -1 (pre-k) -> 0 (kindergarten). Mirrors the
    negative arm of web_server._admin_grade_to_fields:
      -2 -> 'nursery', -1 -> 'pre-k', 0 -> 'kindergarten', 1..12 -> 'Nth grade'.
    Anything outside -2..12 returns None (no token written)."""
    if n is None:
        return None
    if n == -2:
        return 'nursery'
    if n == -1:
        return 'pre-k'
    return _grade_int_to_current_grade_text(n)


# Human labels for the auto-advance dry-run + announce email (one place, mirrors
# web_server.GRADE_LABELS but usable from database.py without the import cycle).
_GRADE_LABEL_BY_INT = {
    -3: 'Not in school yet', -2: 'Daycare or preschool', -1: 'Pre-K',
    0: 'Kindergarten', 1: '1st grade', 2: '2nd grade', 3: '3rd grade',
    4: '4th grade', 5: '5th grade', 6: '6th grade', 7: '7th grade',
    8: '8th grade', 9: '9th grade', 10: '10th grade', 11: '11th grade',
    12: '12th grade',
}


def grade_label_for(n) -> str:
    """Display label for a grade int (empty string when unknown)."""
    return _GRADE_LABEL_BY_INT.get(n, '') if n is not None else ''


def _named_kid_hide_floor_enabled() -> bool:
    """Default-OFF flag (NAMED_KID_HIDE_FLOOR). On = a recoverable hide under a
    FLOORED reason (grade_mismatch / judge_relevance / critic_cleanup* /
    duplicate / dedup) is REFUSED for an item whose own title/task names EXACTLY
    ONE registered kid. A named kid is the strongest attribution signal; a
    grade/judge/duplicate heuristic must never silently drop a row the parent can
    see is about their child. Read at call time so a Render env flip takes effect
    on the next hide with no redeploy. OFF = byte-identical to today.

    Deliberately does NOT floor 'marketing_sender' or 'family_noise' — those are
    sender/source-class hides; flooring them re-opens the B-13 / 945-incident
    silent-drop class (a school newsletter that names a kid would force-render)."""
    import os as _os
    return (_os.environ.get('NAMED_KID_HIDE_FLOOR', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


# The two provenances written into pending_events/action_items
# .user_unhidden_source. NULL (a row stamped before that column existed) is
# read as USER everywhere, so the column is additive and never re-judges
# history.
KEEP_SOURCE_USER = 'user'
KEEP_SOURCE_MACHINE = 'machine'


def _keep_source(source) -> str:
    """Normalise a caller-supplied provenance to one of the two known values.
    Anything unrecognised is recorded as 'machine' — the conservative direction,
    because the failure this column exists to stop is a non-parent write being
    read as a parent's keep."""
    s = (source or '').strip().lower()
    return KEEP_SOURCE_USER if s == KEEP_SOURCE_USER else KEEP_SOURCE_MACHINE


def _keep_provenance_veto_enabled() -> bool:
    """Default-OFF flag (KEEP_PROVENANCE_VETO_ENABLED). ON =
    `get_user_unhidden_topics` — the RECOVERED-VETO for the born-hide pass,
    which permanently instructs the pipeline never to bury anything resembling
    those titles again — counts only keeps whose provenance is a real parent
    (`user_unhidden_source` = 'user' or NULL). A stamp written by an admin bulk
    sweep ('machine') stops speaking for the parent.

    OFF = today's behaviour exactly: every row with user_unhidden_at set feeds
    the veto regardless of who wrote it. Because pre-existing rows carry a NULL
    source and NULL reads as 'user', ON and OFF are also byte-identical on the
    rows that exist at deploy time; they diverge only as new machine un-hides
    accumulate.

    Read at call time so a Render env flip lands on the next digest with no
    redeploy."""
    import os as _os
    return (_os.environ.get('KEEP_PROVENANCE_VETO_ENABLED', '') or ''
            ).strip().lower() in ('1', 'true', 'yes', 'on')


def _reason_is_floored(reason: str) -> bool:
    """A hide reason is FLOORED (subject to the named-kid floor) when it is a
    grade/judge/duplicate/critic heuristic. EXCLUDES sender/source-class hides
    ('marketing_sender', 'family_noise') by construction — those are never
    floored. Mandatory exclusion per the foundation design."""
    r = (reason or '').strip().lower()
    if not r:
        return False
    if r in ('marketing_sender', 'family_noise'):
        return False
    if r == 'grade_mismatch':
        return True
    # 'camp_week_mismatch' (Aug 1 punch list Fix 2 — camp_week_authority.py):
    # a cross-item heuristic comparing one stored event's date/claim against
    # another's, same class of "we inferred this, not the parent" hide as
    # grade_mismatch/judge_relevance/duplicate — never silently drops a row
    # the parent can see is about their named child.
    if r == 'camp_week_mismatch':
        return True
    # 'judge_relevance' AND its ':topic_rematch' child (durable-judgment
    # content-following hide) stay under the named-kid floor.
    if r.startswith('judge_relevance'):
        return True
    # 'editor:<class>' — the digest-editor hide (qc_quality_review). Same
    # class of heuristic content hide as the judge, so it gets the same
    # named-kid floor at the DB layer (belt-and-suspenders: the editor's
    # apply already floor-checks, but a hide that reaches mark_*_hidden by
    # any path must still respect the floor).
    if r.startswith('editor:'):
        return True
    if r.startswith('critic_cleanup'):
        return True
    if 'duplicate' in r or 'dedup' in r:
        return True
    return False


def _marketing_events_in_hidden_footer_enabled() -> bool:
    """Default-OFF flag (MARKETING_EVENTS_IN_HIDDEN_FOOTER).

    get_hidden_items_for_user_since excludes hidden_reason='marketing_sender'
    from the recoverable Hidden footer for BOTH events and actions. The B-19
    rationale (see the resurrect table below) is "bulk mail re-sends by nature;
    repetition is the medium" — a retailer promo re-arrives daily and would
    spam the footer. That reasoning still holds for TO-DOS.

    It does not hold for EVENTS. Measured 2026-08-02: 226 events across 26
    users were hidden marketing_sender in 60 days; a 50% hand-read says 12.4%
    of them are real (rain-make-up deadlines on paid camp registrations, a
    birthday party, camp week starts). Those ~28 real events are hidden with NO
    customer-visible recovery path at all, which on the event path is a silent
    loss — the cardinal sin. The dual-use sender is why no sender rule can fix
    it upstream: the same address (`offers@centralparktenniscenter.com`) sends
    both the promos and the operational deadline.

    ON = the EVENTS query drops that one predicate, so a marketing_sender-
    hidden event appears in the collapsed "we hid the following" footer with
    its reason and is recoverable via the existing signed-unhide link. The
    ACTIONS query keeps the exclusion in BOTH flag states — the founder's own
    asymmetry ("to-dos are less important than events; filter to-dos tighter,
    events need to be perfect") applied to an existing predicate.

    NOTHING enters the digest body either way. The footer is a count plus a
    Review link; the body gains a number, not a row. Measured cost: 226 rows /
    60 days / 26 users = 0.14 footer rows per user per day.

    Read at call time so a Render env flip takes effect on the next digest with
    no redeploy. OFF = today's behavior exactly."""
    import os as _os
    return (_os.environ.get('MARKETING_EVENTS_IN_HIDDEN_FOOTER', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


def _hidden_footer_marketing_sql(kind: str) -> str:
    """The marketing_sender exclusion fragment for get_hidden_items_for_user_since,
    shared by the SQLite and Postgres backends so they cannot drift on which
    hides are recoverable. Returns '' only for kind='event' with the flag ON.

    Fail-open to today's behavior (keep the exclusion) if the flag read raises."""
    try:
        if kind == 'event' and _marketing_events_in_hidden_footer_enabled():
            return ''
    except Exception as e:
        print(f"[DB] hidden-footer marketing flag read failed: {e}")
    return "AND (hidden_reason IS NULL OR hidden_reason != 'marketing_sender')"


def _dedup_resurrect_machine_hides_enabled() -> bool:
    """Default-OFF flag (DEDUP_RESURRECT_MACHINE_HIDES). The Aug 14 tombstone
    incident (2026-07-30): storage-time dedup in add_pending_event /
    add_action_item matches new arrivals against existing rows REGARDLESS of
    hidden_at, so a machine-hidden row (e.g. hidden_reason='judge_relevance')
    permanently swallows every future arrival of the same item — one wrong
    machine guess is irreversible, on every email ("Last Day of Camp Aug 14"
    re-sent three times, swallowed three times).

    ON = a dedup hit against a MACHINE-hidden row (hidden_at set,
    dismissed_at NULL, user_unhidden_at NULL, hidden_reason in the
    resurrectable set below) RESURRECTS the row: hidden_at/hidden_reason are
    cleared, the prior reason is recorded in `resurrected_from` for audit, and
    the normal dedup merge/return continues. Rationale: a re-arrival (the
    school reminding again, the parent re-texting the flyer) is evidence the
    machine hide was wrong.

    A row DISMISSED by the parent keeps suppressing re-adds in BOTH flag
    states — a dismissal is the parent's own decision. A row the parent
    explicitly unhid (user_unhidden_at set) is already visible; normal dedup.

    Read at call time so a Render env flip takes effect on the next scan with
    no redeploy. OFF = byte-identical to today (the swallow)."""
    import os as _os
    return (_os.environ.get('DEDUP_RESURRECT_MACHINE_HIDES', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


def _dedup_scope_asymmetry_guard_enabled() -> bool:
    """Default-OFF flag (DEDUP_SCOPE_ASYMMETRY_GUARD). Closes the one
    UNRECOVERABLE loss path in add_action_item's kid-scope dedup.

    `_kid_scope_set` returns the EMPTY set for a generic label (blank /
    Family / Unknown / Both), and every stage's cross-kid guard reads
    `if _new_set and _row_set and _new_set.isdisjoint(_row_set): continue`.
    With `_new_set` empty that guard CANNOT fire, so an unattributed incoming
    row folds into any same-task/same-date row that names a specific kid.
    The fold returns the EXISTING id, so the incoming row is never stored.
    When the existing row is DISMISSED that is terminal:
    `_maybe_resurrect_hidden_row` no-ops on `dismissed_at`, and the Hidden
    footer query filters `dismissed_at IS NULL` — the item is never stored,
    never hidden, never in the footer, never rendered. An unattributed row
    silently inherits a specific kid's dismissal.

    ON = skip the fold when ALL THREE hold: the incoming row has NO kid scope,
    the existing row HAS one, and the existing row is dismissed. Both-generic
    still folds (the genuine reminder-spam re-arrival case), kid-named into
    kid-named is untouched, and a non-dismissed row still folds. Trades a
    possible duplicate to-do for a possible disappearance; the North Star says
    the loss is worse.

    Read at call time so a Render env flip needs no redeploy. OFF =
    byte-identical. Sunset: pure correctness floor — retire (make
    unconditional, delete the flag) once ON two clean weeks with no rise in
    duplicate-to-do reports."""
    import os as _os
    return (_os.environ.get('DEDUP_SCOPE_ASYMMETRY_GUARD', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


def _dedup_scope_asymmetry_blocks(new_set, row_set, row_dismissed_at) -> bool:
    """True when the fold must be SKIPPED under DEDUP_SCOPE_ASYMMETRY_GUARD.

    One predicate, shared by all three add_action_item dedup stages in BOTH
    backends (database.py + database_pg.py), so the two can never drift on an
    invariant whose entire failure mode is invisibility. Fully fail-open: any
    error returns False (today's behavior, the fold proceeds)."""
    try:
        if not _dedup_scope_asymmetry_guard_enabled():
            return False
        return bool(not new_set and row_set and row_dismissed_at is not None)
    except Exception as e:      # noqa: BLE001
        print(f"[dedup] scope-asymmetry guard check failed (non-fatal, "
              f"folding as before): exc_type={type(e).__name__} exc={e!r}")
        return False


def _dedup_revive_blank_visible_enabled() -> bool:
    """Default-OFF flag (DEDUP_REVIVE_BLANK_VISIBLE). The VISIBLE half of the
    blank-vs-named-twin problem — the sibling of DEDUP_SCOPE_ASYMMETRY_GUARD
    (which owns the DISMISSED twin and must not be reused or changed).

    Today: a door-blank arrival ("we now know this item should carry no kid
    name") folds into a VISIBLE twin that carries a GUESSED kid name, and the
    guess survives. The honest unlabeled version is eaten; the parent keeps
    seeing the wrong name.

    ON = still fold (one row, no duplicate trip), then UNCONFIRM the
    survivor: child_name='', door_kid_source='blank', and
    kid_write_source='machine' when that column exists. A parent's own edit
    (kid_write_source='user') and a real clue (door_kid_source in
    _DOOR_REAL_CLUE_SOURCES) are never cleared. Dismissed twins are not this
    flag's job.

    Read at call time so a Render env flip needs no redeploy. OFF =
    byte-identical (today's fold, name stays). Sunset: after two clean weeks
    ON with no rise in "a name I knew disappeared" reports, delete the flag
    and make the unconfirm unconditional."""
    import os as _os
    return (_os.environ.get('DEDUP_REVIVE_BLANK_VISIBLE', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


# door_kid_source values that mean a REAL clue put the name there
# (clue_attribution's vocabulary, plus the two the spec reserves for typed
# program / class clues). Anything else — NULL, empty, 'blank', promoter
# leftovers — is a guess and may be unconfirmed. A parent write is protected
# separately via kid_write_source='user'.
_DOOR_REAL_CLUE_SOURCES = frozenset({
    'clue_title_names',
    'clue_title_contradiction',
    'clue_grade',
    'clue_class',
    'clue_typed_program',
    'clue_sender_memory',
})


def _dedup_revive_blank_unconfirms(incoming_scope, incoming_door,
                                   row_child_name, row_dismissed_at,
                                   row_door_kid_source,
                                   row_kid_write_source) -> bool:
    """True when the fold's SURVIVOR must lose its guessed kid name under
    DEDUP_REVIVE_BLANK_VISIBLE.

    One predicate, shared by every fold in BOTH backends (database.py +
    database_pg.py imports it by name), so the two can never drift. All six
    conditions must hold:

      1. flag ON
      2. incoming door says blank (door_kid_source='blank') AND the incoming
         kid scope is empty — the new email affirmatively did not support a
         name
      3. existing row is VISIBLE (dismissed_at IS NULL; a dismissed twin
         belongs to DEDUP_SCOPE_ASYMMETRY_GUARD, not here)
      4. existing row names a specific kid (_kid_scope_set non-empty)
      5. existing row is not a parent write (kid_write_source != 'user';
         a missing column reads as None = not a user write)
      6. existing door_kid_source is not a real clue
         (_DOOR_REAL_CLUE_SOURCES; NULL/empty/promoter leftovers are guesses)

    Fully fail-open: any error returns False (today's behavior — the fold
    proceeds and the name stays)."""
    try:
        if not _dedup_revive_blank_visible_enabled():
            return False
        if (str(incoming_door or '').strip().lower()) != 'blank':
            return False
        if incoming_scope:
            return False
        if row_dismissed_at is not None:
            return False
        if not _kid_scope_set(row_child_name):
            return False
        if (str(row_kid_write_source or '').strip().lower()) == 'user':
            return False
        if (str(row_door_kid_source or '').strip().lower()) \
                in _DOOR_REAL_CLUE_SOURCES:
            return False
        return True
    except Exception as e:      # noqa: BLE001
        print(f"[dedup] blank-unconfirm predicate failed (non-fatal, "
              f"name stays): exc_type={type(e).__name__} exc={e!r}")
        return False


def _maybe_unconfirm_blank_survivor(cursor, table: str, id_col: str,
                                    row_id: str, incoming_scope,
                                    incoming_door, placeholder: str = '?'
                                    ) -> bool:
    """Called at a dedup fold, right before the existing row's id is
    returned, when the INCOMING row may be door-blank. When
    DEDUP_REVIVE_BLANK_VISIBLE is ON and _dedup_revive_blank_unconfirms says
    so, clear the survivor's guessed kid name: child_name='',
    door_kid_source='blank', and kid_write_source='machine' when that column
    exists (it ships with the restamp PR; until then it simply isn't
    stamped).

    Re-SELECTs the survivor itself (SELECT *) so the fold SELECTs don't have
    to carry extra columns and a not-yet-migrated kid_write_source column
    can't break anything — the row dict just won't have the key, which the
    predicate reads as "not a user write" per the spec.

    Shared verbatim by database_pg (imported by name; pass placeholder='%s').
    Fully fail-open: any error keeps today's behavior (fold proceeds, name
    stays). Returns True iff an unconfirm happened."""
    if not _dedup_revive_blank_visible_enabled():
        return False
    try:
        cursor.execute(
            f"SELECT * FROM {table} WHERE {id_col} = {placeholder}",
            (row_id,),
        )
        r = cursor.fetchone()
        if not r:
            return False
        row = dict(r)
        if not _dedup_revive_blank_unconfirms(
                incoming_scope, incoming_door,
                row.get('child_name'), row.get('dismissed_at'),
                row.get('door_kid_source'), row.get('kid_write_source')):
            return False
        set_parts = [f"child_name = {placeholder}",
                     f"door_kid_source = {placeholder}"]
        params = ['', 'blank']
        if 'kid_write_source' in row:
            set_parts.append(f"kid_write_source = {placeholder}")
            params.append('machine')
        cursor.execute(
            f"UPDATE {table} SET {', '.join(set_parts)} "
            f"WHERE {id_col} = {placeholder}",
            params + [row_id],
        )
        cursor.connection.commit()
        print(f"[dedup] blank-unconfirm existing_id={row_id} "
              f"before_kid={row.get('child_name')!r} table={table} "
              f"(door-blank arrival did not support the guessed name)")
        return True
    except Exception as e:      # noqa: BLE001
        print(f"[dedup] blank-unconfirm failed for {table}.{row_id} "
              f"(non-fatal, name stays): "
              f"exc_type={type(e).__name__} exc={e!r}")
        return False


def undated_event_persist_enabled() -> bool:
    """UNDATED_EVENT_PERSIST (default OFF). The one gate for the "shown once,
    then gone" class: when a guard cannot trust an event's date it strips the
    date and marks `_date_stripped`, the digest renders it ONCE under "Date to
    confirm" (digest_sender._v2_render_undated_block), and then main.py's
    persist loop SKIPS it because the date is empty. No pending_events row is
    ever created, so the item has no event_id, cannot reach the Hidden footer,
    cannot be un-hidden, and can never re-enter a later digest — the source
    email is already in processed_emails and is never re-parsed. A parent who
    doesn't open that one digest never sees the item again.

    ON, the persist loops keep the row with start_time='' (the shape
    forward_in.py:575-586 already ships for the forward/SMS path), stamp
    pending_events.date_stripped=1, and the row keeps resurfacing under "Date
    to confirm" for 30 days -- matching cleanup_old_records' own 30-day
    tombstone cutoff exactly, so there is no gap between "still carried in
    the digest" and "tombstoned into the recoverable Hidden footer" (redteam
    finding: a 21-day carry against a 30-day tombstone left days 21-30
    invisible in every surface).

    Read at call time so a Render env flip needs no redeploy. OFF = no
    date_stripped rows are written, every gate below is inert, and rendered
    output is byte-identical."""
    import os as _os
    return (_os.environ.get('UNDATED_EVENT_PERSIST', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


# Which hidden_reason values a fresh dedup hit may resurrect. EXPLICIT
# ALLOWLIST on purpose: an unknown/future reason defaults to today's behavior
# (keep suppressing) — the conservative direction. Full live vocabulary as of
# 2026-07-30, with the classification decision per reason:
#
#   reason                          writer                       class      resurrect?
#   ------------------------------  ---------------------------  ---------  ----------
#   judge_relevance                 judge_consumer/judge_sweep   MACHINE    YES — AI relevance guess; re-arrival is the counter-signal (the incident)
#   judge_relevance:topic_rematch   main.py born-hide pass       MACHINE    YES — derived purely from judge hides (get_hidden_topics seeds ONLY from judge_relevance*)
#   grade_mismatch                  pipeline filter (B-9)        MACHINE    no — deterministic; the filter re-fires on the same content, re-arrival isn't counter-evidence
#   marketing_sender                attribution_rules + admin    MACHINE    no — bulk mail re-sends by nature; repetition is the medium, not a relevance signal (also footer-excluded)
#   marketing_content               family_filters               MACHINE    no — same bulk/commercial class
#   marketing_cleanup               admin cleanup endpoint       MACHINE    no — same
#   transactional_cleanup           admin cleanup endpoint       MACHINE    no — same
#   sender_cleanup                  admin cleanup endpoint       MACHINE    no — same
#   legal_boilerplate               family_filters / main.py     MACHINE    no — boilerplate repeats inherently
#   boilerplate_fineprint           family_filters               MACHINE    no — same
#   out_of_season                   date_sanity                  MACHINE    no — deterministic date rule, re-fires on same content
#   family_noise                    membership_org_filter et al  MACHINE    no — conservative flag-gated filter; re-runs per arrival
#   other_group                     group_scope                  MACHINE    no — deterministic group-scope rule
#   expired_moment                  todo_hygiene                 MACHINE    no — deterministic time-based; hygiene re-applies anyway
#   superseded_by_fresher           event_reconcile              MACHINE    no — a fresher-source row EXISTS and is visible; resurrecting the loser would duplicate
#   source_overextraction           admin repair endpoint        HUMAN-ADJ  no — founder-triggered repair decision
#   render_sanity                   digest_sender render guard   MACHINE    no — row is defective at render; a re-arrival merge doesn't prove it renders now
#   editor:<class>                  qc_quality_review            MACHINE    no (for now) — AI editor; 'editor:duplicate' especially must never resurrect. Candidate for later inclusion of non-duplicate classes.
#   critic_cleanup:<reason>         radar_critic_sweep           MACHINE    no (for now) — same posture as editor:*
#   user_undo                       db.undo_sms_source           PARENT     NEVER — the parent's own UNDO of an SMS-minted item
#   unknown                         main.py fallback             ?          no — unclassifiable, stay suppressive
#   (LUP learned patterns)          digest_sender render-time    PARENT     n/a — LUP hides at RENDER time and never writes hidden_reason; derived from the parent's own dismiss history, so if it ever gains a stored reason it must stay suppressive
RESURRECTABLE_HIDE_REASONS = frozenset({'judge_relevance'})
RESURRECTABLE_HIDE_REASON_PREFIXES = ('judge_relevance:',)


def _hide_reason_is_resurrectable(reason) -> bool:
    """True iff a dedup hit against a row hidden under `reason` may resurrect
    it. Explicit allowlist (see the classification table above): unknown or
    empty reasons stay suppressive."""
    r = (reason or '').strip().lower()
    if not r:
        return False
    if r in RESURRECTABLE_HIDE_REASONS:
        return True
    return any(r.startswith(p) for p in RESURRECTABLE_HIDE_REASON_PREFIXES)


def _maybe_resurrect_hidden_row(cursor, table: str, id_col: str,
                                row_id: str) -> bool:
    """Called at every storage-time dedup hit, right before the existing row's
    id is returned. When DEDUP_RESURRECT_MACHINE_HIDES is ON and the matched
    row is MACHINE-hidden under a resurrectable reason (see table above),
    clear the hide so the re-arrival makes the item visible again. Records
    the prior reason in `resurrected_from` for audit.

    Guards, in order:
      * flag OFF                      -> no-op (byte-identical pinned)
      * row visible (hidden_at NULL)  -> no-op (normal dedup)
      * dismissed_at set              -> no-op (parent decision, pinned)
      * user_unhidden_at set          -> no-op (parent already recovered it;
                                        belt-and-braces — such a row is
                                        normally visible anyway)
      * reason not in allowlist       -> no-op (stays suppressive)

    Fully fail-open: any error keeps today's behavior (the swallow) and never
    raises into the dedup path. Returns True iff a resurrection happened."""
    if not _dedup_resurrect_machine_hides_enabled():
        return False
    try:
        cursor.execute(
            f"SELECT hidden_at, hidden_reason, dismissed_at, user_unhidden_at "
            f"FROM {table} WHERE {id_col} = ?",
            (row_id,),
        )
        r = cursor.fetchone()
        if not r:
            return False
        hidden_at, hidden_reason = r[0], r[1]
        dismissed_at, user_unhidden_at = r[2], r[3]
        if hidden_at is None:
            return False
        if dismissed_at is not None:
            return False
        if user_unhidden_at is not None:
            return False
        if not _hide_reason_is_resurrectable(hidden_reason):
            return False
        cursor.execute(
            f"UPDATE {table} SET hidden_at = NULL, hidden_reason = NULL, "
            f"resurrected_from = ? WHERE {id_col} = ?",
            (hidden_reason, row_id),
        )
        cursor.connection.commit()
        print(f"[dedup] resurrected hidden row {row_id} "
              f"(was hidden_reason={hidden_reason}) on re-arrival")
        return True
    except Exception as e:
        # Fail-open: an error must keep the item exactly as it was (the
        # existing swallow), never break storage.
        print(f"[dedup] resurrect check failed for {table}.{row_id} "
              f"(non-fatal, keeping current state): "
              f"exc_type={type(e).__name__} exc={e!r}")
        return False


def _names_exactly_one_registered_kid(text: str, children) -> bool:
    """True iff `text` (a title/task) names EXACTLY ONE registered first name.
    Reuses attribution_rules' word-boundary + common-word-possessive detector so
    'Ari' never matches 'Maria' and an unregistered sibling (not on roster) never
    matches. Pure; fail-open is the caller's job."""
    from attribution_rules import (
        _registered_first_names, _registered_names_in_text)
    first_names = _registered_first_names(children)
    if not first_names:
        return False
    return len(_registered_names_in_text(text or '', first_names)) == 1


def _row_signals(row) -> str:
    """`signals` off a detected_camps row, tolerating a stub/dict row in tests
    that predates the column. Never raises."""
    try:
        v = row['signals']
    except Exception:
        try:
            v = row.get('signals')
        except Exception:
            v = ''
    return v if isinstance(v, str) else ('' if v is None else str(v))


def _camp_row_protected(domain, camp_name, signals='') -> bool:
    """ONE test, both detected_camps hygiene sweeps: never dismiss a row that
    CURRENT rules say is keepable (camp_detection.is_camp_row_keepable). A
    denylisted domain and a person-named row are NOT keepable, so genuine
    hygiene still runs — but an obvious camp, or one whose only flaw is an ugly
    derived name ('Sldc'), can no longer be swept away.

    Incident 2026-07-24: a sweep dismissed 13 rows including Spring Lake
    (sldc.com, 20 emails) and four domains with 'camp' in the name; those
    families had camp mail filtered as noise for two weeks. Module-level (not a
    method) so the sweeps stay callable with a stub db in tests. Fail-SAFE: any
    error returns True (protect the row) — the destructive direction must never
    win on an error.
    """
    try:
        from camp_detection import is_camp_row_keepable
        return is_camp_row_keepable(domain, camp_name or '', signals or '')
    except Exception:
        return True


class Database:
    _initialized_dbs = set()  # Track which DB files have been initialized

    def __init__(self, db_path: str = None):
        if db_path is None:
            # Use DATABASE_PATH env var for production (Render persistent disk),
            # fall back to local data/ directory for development.
            db_path = os.environ.get('DATABASE_PATH', str(Path(__file__).parent / "data" / "dailynest.db"))
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Only run _init_db once per DB path per process to avoid lock contention
        db_key = str(self.db_path.resolve())
        if db_key not in Database._initialized_dbs:
            self._init_db()
            Database._initialized_dbs.add(db_key)

    def _get_connection(self):
        """Get a database connection. Always use inside a `with` block to ensure it is closed."""
        conn = sqlite3.connect(self.db_path, timeout=10)
        return conn

    @contextmanager
    def _connection(self):
        """Context manager that commits on success, rolls back on error, and always closes."""
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # Class fix (2026-07-17, surfaced by CI runs 1 and 2): _init_db's inline
    # migrations use probe-then-ALTER, which is not atomic — two threads
    # constructing Database() concurrently can both pass a probe and the
    # second ALTER dies with "duplicate column name" (first household_id,
    # then org — one lock ends the class instead of patching per column).
    # Process-wide: gunicorn runs one worker, and cross-process init is a
    # deploy-time one-off. Retires when the Alembic versioned migrations
    # (Postgres project, in flight) replace this whole block.
    _INIT_DB_LOCK = __import__('threading').Lock()

    def _init_db(self):
        """Initialize database tables. Serialized process-wide (see lock)."""
        with Database._INIT_DB_LOCK, self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            cursor = conn.cursor()

            # ============ NEW MULTI-USER TABLES ============

            # Users table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    google_id TEXT UNIQUE NOT NULL,
                    display_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_login TIMESTAMP,
                    digest_time TEXT DEFAULT '07:00',
                    timezone TEXT DEFAULT 'America/New_York',
                    onboarding_complete INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1
                )
            """)

            # User OAuth tokens (stored encrypted)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_tokens (
                    user_id TEXT PRIMARY KEY REFERENCES users(id),
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    token_expiry TIMESTAMP,
                    scopes TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Migration: make refresh_token nullable on existing databases
            try:
                cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='user_tokens'")
                row = cursor.fetchone()
                if row and 'refresh_token TEXT NOT NULL' in (row[0] or ''):
                    cursor.execute("ALTER TABLE user_tokens RENAME TO user_tokens_old")
                    cursor.execute("""
                        CREATE TABLE user_tokens (
                            user_id TEXT PRIMARY KEY REFERENCES users(id),
                            access_token TEXT NOT NULL,
                            refresh_token TEXT,
                            token_expiry TIMESTAMP,
                            scopes TEXT,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    """)
                    cursor.execute("""
                        INSERT INTO user_tokens SELECT * FROM user_tokens_old
                    """)
                    cursor.execute("DROP TABLE user_tokens_old")
                    conn.commit()
            except Exception as e:
                print(f"[DB Migration] Warning: {e}")

            # Migration: marketing cohort tag (Mother's Day campaign + future)
            try:
                # Acquisition attribution columns — captured at landing-page
                # time so paid-acquisition cohorts (Meta, Google, etc.) can
                # be tracked without external analytics. utm_content was
                # already in use via signup_cohort + session for the
                # Mother's Day campaign; the rest are new 2026-05-06.
                for _col in ('utm_source', 'utm_medium', 'utm_campaign',
                             'utm_content', 'landing_path', 'referer_url'):
                    try:
                        cursor.execute(f"SELECT {_col} FROM users LIMIT 1")
                    except sqlite3.OperationalError:
                        try:
                            cursor.execute(f"ALTER TABLE users ADD COLUMN {_col} TEXT")
                            print(f"[DB Migration] Added {_col} column to users")
                        except sqlite3.OperationalError as e:
                            print(f"[DB Migration] Warning ({_col}): {e}")

                cursor.execute("SELECT signup_cohort FROM users LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE users ADD COLUMN signup_cohort TEXT")
                    conn.commit()
                except Exception as e:
                    print(f"[DB Migration] Warning (signup_cohort): {e}")

            # Migration: add billing columns to users table
            try:
                cursor.execute("SELECT stripe_customer_id FROM users LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE users ADD COLUMN stripe_customer_id TEXT")
                    cursor.execute("ALTER TABLE users ADD COLUMN stripe_subscription_id TEXT")
                    cursor.execute("ALTER TABLE users ADD COLUMN trial_ends_at TIMESTAMP")
                    cursor.execute("ALTER TABLE users ADD COLUMN digest_frequency TEXT DEFAULT 'daily'")
                    cursor.execute("ALTER TABLE users ADD COLUMN digest_days TEXT DEFAULT 'everyday'")
                    conn.commit()
                    print("[DB Migration] Added billing columns to users table")
                except Exception as e:
                    print(f"[DB Migration] Billing columns warning: {e}")

            # Children (per user)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS children (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    name TEXT NOT NULL,
                    school TEXT,
                    class_identifier TEXT,
                    keywords TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Watched senders (per user)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS watched_senders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    sender_pattern TEXT NOT NULL,
                    label TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # blocked_senders / blocked_domains — user-driven prune list.
            # Smart_scanner consults both BEFORE classifying so a removed
            # sender never comes back via auto-detection. Two tables so
            # the same user can block one sender on a domain ("alumni@")
            # without blocking the rest of the domain (teachers, admin).
            # Domain block beats sender row — see is_sender_blocked.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS blocked_senders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    sender_email TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, sender_email)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS blocked_domains (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    domain TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, domain)
                )
            """)

            # demo_funnel_leads — top-of-funnel email captures from the
            # /mothers-day demo flow. Each lead receives 3 sample digest
            # briefings over 3 days with embedded "Connect Gmail" CTAs.
            # If they convert via OAuth before all 3 send, the remaining
            # sends are skipped. status flips: demo_funnel → converted_oauth
            # → trial_signup (handled by user record once OAuth completes),
            # OR demo_funnel → nurture (3 sends, no convert).
            #
            # Attribution captured: which briefing they clicked from
            # (clicked_oauth_from_briefing) and which one led to the
            # actual OAuth completion (conversion_briefing). The two can
            # diverge: a lead clicks the briefing #2 CTA but bails before
            # consent, then re-clicks briefing #3 and converts.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS demo_funnel_leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'demo_funnel',
                    signup_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    briefing_1_sent_at TIMESTAMP,
                    briefing_2_sent_at TIMESTAMP,
                    briefing_3_sent_at TIMESTAMP,
                    briefing_1_error TEXT,
                    briefing_2_error TEXT,
                    briefing_3_error TEXT,
                    clicked_oauth_from_briefing INTEGER,
                    clicked_oauth_at TIMESTAMP,
                    conversion_briefing INTEGER,
                    converted_at TIMESTAMP,
                    converted_user_id TEXT,
                    utm_source TEXT,
                    utm_medium TEXT,
                    utm_campaign TEXT,
                    utm_content TEXT
                )
            """)

            # ============ EXISTING TABLES (with user_id added) ============

            # Table for tracking processed emails
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS processed_emails (
                    email_id TEXT,
                    user_id TEXT REFERENCES users(id),
                    subject TEXT,
                    sender TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (email_id, user_id)
                )
            """)

            # S1b: emails whose PDF attachment failed to fetch/read after the
            # in-call retries. Re-fetched on later scans (beyond the 24h window)
            # until the PDF succeeds (dequeued) or `attempts` hits the cap.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pdf_retry_queue (
                    user_id TEXT REFERENCES users(id),
                    gmail_id TEXT,
                    attempts INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_attempt_at TIMESTAMP,
                    PRIMARY KEY (user_id, gmail_id)
                )
            """)

            # Resumable fleet camp backfill work queue. Built once from all camp
            # users' camp emails, then drained in small chunks so a deploy/restart
            # just resumes from the remaining 'pending' rows.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS camp_backfill_queue (
                    user_id TEXT,
                    gmail_id TEXT,
                    status TEXT DEFAULT 'pending',
                    attempts INTEGER DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, gmail_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_camp_backfill_status "
                "ON camp_backfill_queue(status, attempts)")

            # Table for pending calendar events (awaiting user confirmation)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pending_events (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    title TEXT NOT NULL,
                    description TEXT,
                    start_time TEXT NOT NULL,
                    end_time TEXT,
                    all_day INTEGER DEFAULT 0,
                    child_name TEXT,
                    source_email_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    confirmed INTEGER DEFAULT 0,
                    confirmed_at TIMESTAMP,
                    calendar_event_id TEXT
                )
            """)

            # Table for action items (tasks, RSVPs, permission slips, etc.)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS action_items (
                    item_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    task TEXT NOT NULL,
                    deadline TEXT,
                    urgency TEXT DEFAULT 'low',
                    child_name TEXT,
                    source_email_id TEXT,
                    source_subject TEXT,
                    item_type TEXT DEFAULT 'action',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    done INTEGER DEFAULT 0,
                    done_at TIMESTAMP
                )
            """)

            # Table for digest history
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT REFERENCES users(id),
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    email_count INTEGER,
                    items_extracted INTEGER,
                    digest_content TEXT
                )
            """)

            # Digest recipients (per user)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_recipients (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    email TEXT NOT NULL,
                    name TEXT,
                    relationship TEXT,
                    is_active INTEGER DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # digest_recipients opt-out provenance (2026-07-29). WHEN a
            # recipient row went inactive and WHO turned it off:
            #   'self'  -> the recipient followed their own tokenized
            #              /unsubscribe/recipient link
            #   'admin' -> support ran /admin/recipient/unsubscribe on their
            #              behalf
            # The distinction is load-bearing, not decorative: the account
            # holder gets a notification for a SELF removal only. Telling a
            # holder "they removed themselves" when support actually did it on
            # a phoned-in request would be a lie about a person's action.
            # Additive + nullable; every existing row keeps NULL, which reads
            # as "we don't know" and notifies nobody.
            for _col in ('unsubscribed_at', 'unsubscribe_source'):
                try:
                    cursor.execute(f"SELECT {_col} FROM digest_recipients LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE digest_recipients ADD COLUMN {_col} TEXT"
                        )
                        print(f"[DB Migration] Added {_col} to digest_recipients")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] digest_recipients.{_col}: {e}")

            # Content categories (per user)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS content_categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    category TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1
                )
            """)

            # Add new columns to users table (safe migration)
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN digest_frequency TEXT DEFAULT 'daily'")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN digest_days TEXT DEFAULT 'everyday'")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Add grandfathered column
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN grandfathered INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Priority preferences (user-defined things to flag/skip in digests)
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN priorities TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN watch_keywords TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN skip_topics TEXT")
            except sqlite3.OperationalError:
                pass

            # Track when the "you set up an account but didn't finish billing"
            # follow-up email was sent so we don't double-send.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN abandoned_billing_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Track when the "you signed in but didn't pick a digest time"
            # follow-up email was sent — for users who Google-OAuth'd but
            # never submitted /onboard/schedule. Parallel to the
            # abandoned-billing column above, separate one-shot tracker.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN incomplete_onboarding_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # One-shot tracker for the FOUNDER alert about a signup stalled at
            # Gmail CONNECT (2026-08-17): onboarding complete, 24h+, no Stripe,
            # no mailbox. The abandoned-billing processor holds the customer's
            # card email for these users (it would be false), so this alert
            # cannot ride abandoned_billing_email_sent_at — that column must
            # stay NULL so the card email fires once they connect.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN connect_stall_alerted_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # TRIAL-ENDING NOTICE (2026-07-31). Separate one-shot trackers for
            # the pre-cutoff emails, same idiom as the two columns above:
            #   trial_ending_email_sent_at       — the 4-days-out WARNING
            #                                      (no_card variant only)
            #   trial_ending_final_email_sent_at — the 1-day-out final nudge
            #                                      (no-card variant only)
            #   trial_ending_courtesy_sent_at    — the 4-days-out card_on_file
            #                                      COURTESY notice (2026-08-07)
            #
            # The third column exists because the first two are now READ AS
            # EVIDENCE by the entitlement warning interlock, and the
            # card_on_file variant is not evidence — its copy says the
            # opposite: "your digest keeps arriving exactly as it has been"
            # (email_service.py). Sharing a column meant a customer promised
            # continuity, whose subscription later failed, read as
            # "properly warned" and was cut off silently: the exact shape of
            # the incident the interlock exists to prevent. Not stamping at
            # all was the zero-schema alternative and it breaks the hourly
            # one-shot dedup (she would get the courtesy note every hour).
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN trial_ending_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN trial_ending_final_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN trial_ending_courtesy_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # SIGNUP CONFIRMATION (2026-07-31). One-shot stamp for the
            # post-payment "you're all set, here's when your digest arrives"
            # email. Same idiom as the columns above, but claimed with an
            # atomic UPDATE ... WHERE IS NULL (see claim_signup_confirmation_
            # email) because its trigger is a page load the customer can
            # refresh, not a once-nightly sweep.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN signup_confirmation_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # GRADE ASK (2026-08-03, roadmap item 3). Two one-shot trackers,
            # same idiom as the rescue-email columns above:
            #   grade_ask_sent_at — the one-tap "what grade is X in this
            #     school year" email went out; a parent is never asked twice
            #     (checked by /admin/send-grade-ask before ANY send).
            #   grade_prompt_dismissed_at — the parent dismissed the
            #     dashboard grade prompt card (GRADE_PROMPT_CARD_ENABLED);
            #     permanent dismiss, mirrors kids_nudge_dismissed_at.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN grade_ask_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN grade_prompt_dismissed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # QUIET START (2026-08-01). One-shot stamp for the email that
            # REPLACES an empty first briefing. Claimed atomically (see
            # claim_quiet_start_email) because the digest pipeline can be
            # re-driven by catch-up, a manual admin send, and the scheduler
            # within the same first day, and every one of those would look
            # like "still no digest history" and re-send this.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN quiet_start_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # RE-AUTH RESCUE (2026-07-06, jsedlis revoked-token incident). When
            # a user's Google tokens are revoked/expired, the digest pipeline
            # PAUSES that user (stamps reauth_required_at) instead of failing +
            # alerting every 30 min. reauth_email_sent_at gates the one-per-
            # episode branded reconnect email (both cleared on a successful
            # re-auth so a future episode can re-pause + re-send).
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN reauth_required_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN reauth_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN reconnect_episode_id TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN payment_dunning_episode_id TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN payment_dunning_started_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN onboarding_completed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass

            # Marketing/announcement opt-out. Set by the one-click /unsubscribe
            # route. Governs announcement blasts ONLY — never the paid daily
            # digest, which is the product the customer pays for.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN email_unsubscribed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # VACATION PAUSE (/settings/pause). ISO date 'YYYY-MM-DD' the digest
            # resumes ON — while pause_until is a future date the household's
            # scheduled + catch-up sends are skipped (see scheduler.py). NULL =
            # not paused. Stored on the household's state-owner (primary) row so
            # a paired household shares one pause. Pausing NEVER touches
            # is_active, billing, or any subscription/unsubscribe flag — Resume
            # simply clears this column.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN pause_until TEXT")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # DIGESTS STOPPED BY USER CHOICE (HOLDER_UNSUBSCRIBE_FIX ladder,
            # 2026-07-30). Timestamp of when the ACCOUNT HOLDER pressed "stop
            # my digests"; NULL = not stopped. Deliberately SEPARATE from
            # is_active: is_active=0 means "account deactivated" (admin pause,
            # Stripe cancel webhook) and the remember-cookie session restore
            # refuses deactivated accounts — reusing it for a user-choice stop
            # trapped customers out of the one-click undo (they couldn't get a
            # session back to press "Start digests again"). Stored on the
            # household's state-owner (primary) row, same as pause_until.
            # Send paths skip when set; auth paths never consult it.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN digests_stopped_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # PREVIEW MODE (2026-07-25, founder-ordered). A family in preview
            # mode has their digest built exactly as normal, but DELIVERED to
            # the review address instead of to them — so we find errors in
            # their real mail before their first impression. preview_until
            # holds an ISO date (or 'always'); cleared when they go live.
            # Founding-member waves land here by default: preview first, live
            # on the date the founder opens their wave.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN preview_until TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN preview_started_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN wave_start_date TEXT")
            except sqlite3.OperationalError:
                pass

            # One-shot guard for the summer "tell us your camps" blast, so the
            # hourly per-timezone processor never sends the same user twice.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN summer_camp_email_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Onboarding kid-roster confirmation. Set when the parent
            # ticks "I've added all my kids" on /onboard/children and
            # clicks Continue. The confirmation is an explicit signal
            # the parent considers the roster complete — used by the
            # Discovery / discovered_kids machinery to treat any
            # post-onboarding name surfacing as a higher-confidence
            # "is this your kid?" candidate. Backstory: a chunk of
            # users add 1 kid and continue when they actually have
            # more. The checkbox makes the commitment explicit.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN roster_confirmed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Survey: school weekly recap cadence. Powers the in-digest
            # survey card + the dashboard backfill prompt + the signup-flow
            # questions. Once a user answers OR dismisses, both surfaces
            # suppress the prompt forever (one-shot per user).
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN receives_school_weekly_recap TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN school_recap_days_per_kid TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN survey_answered_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN survey_dismissed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass

            # One-shot rollout announcement (May 1, 2026 — v2 layout
            # rollout). Set when a user receives the announcement email
            # so we don't double-send if the admin endpoint is triggered
            # twice. Single-use; remove this column once the rollout
            # window closes (or just leave it — minimal cost).
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN rollout_announce_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass

            # Saturday weekly recap (May 2, 2026 launch). Two columns:
            #   - saturday_recap_enabled: master toggle, default ON.
            #     Surfaces in /settings as "Saturday weekly recap" toggle.
            #   - seen_first_saturday_recap: tracks whether the user has
            #     ever received a Saturday recap. Used to render the
            #     one-time "new feature" banner at the top of their
            #     first Saturday recap email; suppressed thereafter.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN saturday_recap_enabled INTEGER DEFAULT 1")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN seen_first_saturday_recap INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass

            # Digest 2.0 fleet cutover (2026-08-19). Per-person promote /
            # park so we can move families onto 2.0 without editing the
            # Python allowlist. Park beats allowlist AND the fleet flag.
            # See oneshot_cutover.py.
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN oneshot_live_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN oneshot_blocked_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN oneshot_blocked_reason TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN oneshot_graded_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN oneshot_grade TEXT")
            except sqlite3.OperationalError:
                pass
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS oneshot_cutover_grades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    email TEXT,
                    graded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    verdict TEXT NOT NULL,
                    pipeline_events INTEGER DEFAULT 0,
                    oneshot_events INTEGER DEFAULT 0,
                    missed_kid_titles TEXT,
                    check_classes TEXT,
                    error TEXT,
                    detail TEXT,
                    promoted INTEGER DEFAULT 0
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_oneshot_cutover_user "
                "ON oneshot_cutover_grades(user_id, graded_at DESC)"
            )
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS oneshot_cutover_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    halted_at TEXT,
                    halt_reason TEXT,
                    last_wave_at TEXT,
                    last_report_at TEXT,
                    updated_at TEXT
                )
            """)

            # Grandfather all users who signed up before April 28, 2026.
            # Bumped from April 17 -> April 28 when the policy changed to
            # require a credit card at signup; everyone who signed up under
            # the no-card-required policy keeps using DailyNest free forever.
            # Anyone signing up after this date goes through Stripe Checkout
            # before they can complete onboarding.
            cursor.execute("""
                UPDATE users SET grandfathered = 1
                WHERE created_at < '2026-04-28' AND grandfathered = 0
            """)

            # Fix any users with bad digest_days values.
            # Valid values: 'everyday', 'weekdays', or a single day for weekly users
            # ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
            cursor.execute("""
                UPDATE users SET digest_days = 'everyday'
                WHERE digest_days IS NULL OR digest_days NOT IN
                    ('everyday', 'weekdays', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
            """)

            # Scan jobs table (for inbox scan preview)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS scan_jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    status TEXT NOT NULL DEFAULT 'pending',
                    results TEXT,
                    error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP
                )
            """)

            # Add override_type and source columns to watched_senders (safe migration)
            try:
                cursor.execute("ALTER TABLE watched_senders ADD COLUMN override_type TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE watched_senders ADD COLUMN source TEXT DEFAULT 'manual'")
            except sqlite3.OperationalError:
                pass

            # Add allergies + activities columns to children (safe migration).
            # Stored as JSON arrays of strings — same shape as keywords.
            # Used by claude_parser.py to flag allergy/activity context to Claude.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN allergies TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN activities TEXT")
            except sqlite3.OperationalError:
                pass

            # Add camp column to children (safe migration). Free text,
            # parallel to `school` — the camp(s) a kid attends this summer,
            # captured in Settings (Kid Info) + onboarding so the scanner
            # can auto-include that camp's emails. NULL on rows predating it.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN camp TEXT")
            except sqlite3.OperationalError:
                pass

            # Typed programs list — JSON array of {name, type} where type is one
            # of sleepaway / day_camp / class / sports_league_team / other.
            # Superset of `camp`: the `camp` column above is DERIVED from the
            # sleepaway+day_camp rows on write (so the camp link-reader +
            # camp->kid attribution keep reading `camp` unchanged), while
            # `programs` carries the richer per-activity type signal for the
            # summer cohort-aware digest work. NULL on rows predating it.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN programs TEXT")
            except sqlite3.OperationalError:
                pass

            # When the typed programs list was last written (add/edit). Lets us
            # measure response to the camp nudge ("who added a camp, and when").
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN programs_updated_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass

            # Add nicknames column to children (safe migration). Stored as a
            # JSON array of strings — same shape as keywords/allergies/
            # activities. Captured by the onboarding "Other names your kid
            # goes by" field and the equivalent settings field. Kept distinct
            # from `keywords` (which holds teacher names, room codes, other
            # institutional identifiers) because nicknames are identity
            # information that belongs visually adjacent to the kid's name
            # in the UI. Both columns feed the resolver's tier 3 keyword
            # match and Discovery's _build_known_kid_aliases — see those
            # functions for the read-side coupling.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN nicknames TEXT")
            except sqlite3.OperationalError:
                pass

            # grade column on children — fuels the LUP grade-distance
            # feature (deprioritize events whose grade is far from the
            # user's kids' grades). Existing rows stay NULL; populated
            # via the /settings/children inline nudge.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN grade INTEGER")
                print("[DB Migration] Added grade column to children")
            except sqlite3.OperationalError:
                pass

            # current_grade (TEXT) — the canonical grade the grade-mismatch
            # guard reads FIRST (falling back to the `grade` INTEGER above),
            # and the field the /settings/children inline-grades UI writes
            # ("1st", "nursery", "pre-k"). It was added to the CREATE TABLE
            # but never given an ALTER, so every pre-existing DB (i.e. prod)
            # lacked the column: writes were silently dropped (current_grade
            # also wasn't in update_child's allowed_fields) and the guard
            # always fell through to the legacy INTEGER. Backfilling it here
            # makes Settings grade edits actually persist.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN current_grade TEXT")
                print("[DB Migration] Added current_grade column to children")
            except sqlite3.OperationalError:
                pass

            # grade_confirmed_at (TIMESTAMP) — the per-kid, per-season gate for
            # the September grade-advance prompt (GRADE_ADVANCE_PROMPT). Stamped
            # to NOW when the parent affirmatively answers the "Is <kid> starting
            # <grade+1>?" dashboard prompt (either "Yes, advance" or "No, edit"),
            # so the prompt shows at most once per fall window per kid. NULL =
            # never prompted/confirmed. Grade is NEVER advanced silently — this
            # column only ever moves as a side effect of a parent action.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN grade_confirmed_at TIMESTAMP")
                print("[DB Migration] Added grade_confirmed_at column to children")
            except sqlite3.OperationalError:
                pass

            # grade_advanced_at (TIMESTAMP) — stamped when the September
            # AUTO-ADVANCE batch (admin /admin/grade-advance-batch) bumps a kid
            # +1 grade for the new school year. Distinct from grade_confirmed_at
            # (which a parent stamps by fixing the grade in Settings): this one
            # records the automatic bump, and its within-~10-months recency is
            # the idempotence gate so a re-run of the batch never double-advances.
            # NULL = never auto-advanced.
            try:
                cursor.execute("ALTER TABLE children ADD COLUMN grade_advanced_at TIMESTAMP")
                print("[DB Migration] Added grade_advanced_at column to children")
            except sqlite3.OperationalError:
                pass

            # Two-pass migration on class_identifier / grade.
            # Pass 1: backfill children.grade from existing class_identifier
            # values like "3rd Grade", "Kindergarten", "Pre-K", "daycare".
            # Pass 2: clear class_identifier for rows where it's a pure
            # grade string (so the renamed "Teacher" field doesn't
            # pre-fill with grade text). Mixed content like
            # "3rd grade - Mrs. Lee" keeps class_identifier intact
            # because removing "3rd grade" leaves real teacher content.
            # Both passes idempotent — Pass 1 skips rows where grade is
            # already set; Pass 2 only acts on pure-grade strings, which
            # by definition have been cleared after the first run.
            try:
                import re as _re
                _PRE_K_RE = _re.compile(r'pre.?k|prek\b', _re.IGNORECASE)
                _NURSERY_RE = _re.compile(r'\bnursery\b', _re.IGNORECASE)
                _DAYCARE_RE = _re.compile(
                    r'\b(daycare|pre.?school|preschool)\b', _re.IGNORECASE
                )
                _K_RE = _re.compile(
                    r'\bkindergarten\b|^\s*k\s*$', _re.IGNORECASE
                )
                _GRADE_NUM_RE = _re.compile(
                    r'\b(\d{1,2})(?:st|nd|rd|th)?\s*grade\b', _re.IGNORECASE
                )
                _PURE_GRADE_PATTERNS = (
                    _PRE_K_RE, _NURSERY_RE, _DAYCARE_RE, _K_RE, _GRADE_NUM_RE
                )

                def _parse_grade(ci):
                    if not ci:
                        return None
                    s = ci.strip()
                    if _PRE_K_RE.search(s):
                        return -1
                    if _NURSERY_RE.search(s) or _DAYCARE_RE.search(s):
                        return -2
                    if _K_RE.search(s):
                        return 0
                    m = _GRADE_NUM_RE.search(s)
                    if m:
                        n = int(m.group(1))
                        if 1 <= n <= 12:
                            return n
                    return None

                def _is_pure_grade_string(ci):
                    """True if ci is entirely a grade-shaped string
                    (only whitespace / punctuation remains after
                    removing the matched grade token)."""
                    if not ci:
                        return False
                    s = ci.strip()
                    for pat in _PURE_GRADE_PATTERNS:
                        m = pat.search(s)
                        if m:
                            leftover = (s[:m.start()] + s[m.end():]).strip(
                                ' .,-_/\t'
                            )
                            if not leftover:
                                return True
                    return False

                # Pass 1 — parse class_identifier → grade for rows
                # where grade is still NULL.
                cursor.execute(
                    "SELECT id, class_identifier FROM children "
                    "WHERE grade IS NULL AND class_identifier IS NOT NULL"
                )
                _parsed = 0
                for _row in cursor.fetchall():
                    _g = _parse_grade(_row[1])
                    if _g is not None:
                        cursor.execute(
                            "UPDATE children SET grade = ? "
                            "WHERE id = ? AND grade IS NULL",
                            (_g, _row[0]),
                        )
                        _parsed += 1
                if _parsed > 0:
                    conn.commit()
                    print(
                        f"[DB Migration] Parsed {_parsed} children.class_identifier "
                        "values into grade column"
                    )

                # Pass 2 — clear class_identifier for rows where it's a
                # pure-grade string and grade is now set. Avoids the
                # "Teacher field pre-fills with '3rd Grade'" UX bug.
                cursor.execute(
                    "SELECT id, class_identifier FROM children "
                    "WHERE grade IS NOT NULL AND class_identifier IS NOT NULL"
                )
                _cleared = 0
                for _row in cursor.fetchall():
                    if _is_pure_grade_string(_row[1]):
                        cursor.execute(
                            "UPDATE children SET class_identifier = NULL "
                            "WHERE id = ?",
                            (_row[0],),
                        )
                        _cleared += 1
                if _cleared > 0:
                    conn.commit()
                    print(
                        f"[DB Migration] Cleared {_cleared} pure-grade "
                        "class_identifier values"
                    )
            except Exception as e:
                print(f"[DB Migration] class_identifier→grade parse warning: {e}")

            # Add source_subject + source_sender columns to pending_events.
            # Without these, the school-routing validator can't run on the
            # Coming Up section because we'd have no idea which school sent
            # the original email. Newly-saved events will populate these;
            # historical rows stay NULL and are routed conservatively at
            # display time (left as-is rather than retroactively demoted).
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN source_subject TEXT")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN source_sender TEXT")
            except sqlite3.OperationalError:
                pass

            # Learned senders — persistent per-user mapping from email
            # sender DOMAIN to a classification. Lets the system stop
            # re-deriving the same answer every digest run.
            #
            # classification values:
            #   'school:<School Name>'  e.g. 'school:Brownstone School'
            #   'skip'                  this domain has been classified as
            #                            not-kid-related N+ times; future
            #                            emails skip the AI classifier
            #
            # The same domain can have only ONE classification per user
            # (UNIQUE constraint). Confidence increments on repeat
            # observations and crosses thresholds to start being trusted.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS learned_senders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    domain TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    confidence INTEGER DEFAULT 1,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, domain)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_learned_senders_user_domain "
                "ON learned_senders(user_id, domain)"
            )

            # Learned marketing senders — base-wide, auto-discovered replacement
            # for the hand-edited attribution_rules._MARKETING_DOMAINS list. The
            # nightly learner aggregates per-sender stats across all users, applies
            # the enrolled-program interlock, an AI double-check, and writes the
            # confirmed senders here. is_marketing_sender() unions ACTIVE rows.
            # status: 'active' (suppressed) | 'cleared' (exonerated; sticky, never
            # re-flagged). See the 2026-06-05 spec.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS learned_marketing_senders (
                    domain TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'active',
                    score INTEGER DEFAULT 0,
                    reason TEXT,
                    sample_subjects TEXT,
                    user_count INTEGER DEFAULT 0,
                    family_events INTEGER DEFAULT 0,
                    first_flagged_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_learned_marketing_status "
                "ON learned_marketing_senders(status)"
            )

            # Discovered kids — auto-detected from email patterns.
            # The parser scans school/activity emails for first names that
            # appear in kid-context ("Daniel's class", "Daniel was great").
            # We store these as suggestions; the user confirms or dismisses
            # in Settings. Once confirmed, future emails route correctly via
            # the school-mapping logic in claude_parser.py.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS discovered_kids (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    name TEXT NOT NULL,
                    inferred_school TEXT,
                    mention_count INTEGER DEFAULT 1,
                    sample_subjects TEXT,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    status TEXT DEFAULT 'pending',
                    UNIQUE(user_id, name)
                )
            """)

            # discovery_telemetry — per-candidate log of what each Discovery
            # path considered on each digest. Lets us answer "why didn't we
            # surface kid X for user Y" without re-running the pipeline.
            # Motivating case (2026-05-18): Allison Rothbart / Daniel sat at
            # mention_count=2 for two weeks, never crossed the >=5 loud-banner
            # threshold, and her case was invisible in aggregate stats because
            # silent failures look identical to "no unregistered kids exist."
            #
            # path_version lets us cleanly partition rows written under the
            # current threshold logic from rows written after a later change
            # (Commit B lowers mc>=5 to mc>=2). Bump the constant in the
            # writer site when the path logic materially changes.
            #
            # noticed_name (not candidate_name) — column name chosen so the
            # eventual customer-facing surface ("Names we've noticed in your
            # inbox") maps cleanly to the schema if/when this data is exposed.
            #
            # purged_at — nullable timestamp set by the nightly TTL cleanup
            # (Commit A.5) so soft-purged rows can still be audited briefly
            # before deletion. Indefinite retention of inbox-derived third-
            # party names is a privacy posture drift we want to avoid (panel
            # flag, 2026-05-18).
            #
            # No code writes to this table in this commit — that wiring lands
            # in the subsequent commits that adjust the threshold (Commit B)
            # and the resolver dictionary (Commit C). Schema-only addition
            # lets the migration run ahead of behavior changes.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS discovery_telemetry (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    digest_job_id TEXT,
                    path TEXT NOT NULL,
                    path_version INTEGER DEFAULT 1,
                    noticed_name TEXT,
                    mention_count_after INTEGER,
                    distinct_email_count INTEGER,
                    distinct_sender_count INTEGER,
                    surfaced INTEGER DEFAULT 0,
                    surface_type TEXT,
                    skip_reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    purged_at TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_discovery_telemetry_user_created "
                "ON discovery_telemetry(user_id, created_at)"
            )

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_scan_jobs_user ON scan_jobs(user_id)")

            # Create indexes for user_id lookups
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_processed_emails_user ON processed_emails(user_id)")
            # Speeds up Layer 3 sender-history routing
            # (claude_parser._enforce_sender_history_routing): the join from
            # extracted_entities.source_email_id -> processed_emails.email_id
            # needs a fast (user_id, sender) lookup, and the entity-side
            # lookup needs source_email_id covered too.
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_processed_emails_user_sender ON processed_emails(user_id, sender)")

            # C1 source disposition ledger (Amendment C1, 2026-07-19). Annotate
            # each processed_emails row with WHY it landed here. processed_emails
            # only ever holds CAPTURED emails (the scanner writes a row solely
            # for kept mail — dropped mail is recorded in capture_log, not here,
            # so that recall_review / camp_lookback can re-examine it on a later
            # scan). These columns therefore describe the capture, not the drop:
            # disposition is 'captured' with the winning tier in
            # disposition_reason. Pure annotation of rows that already exist — no
            # new rows, so dedupe semantics are byte-identical. Population is
            # gated OFF by default via SOURCE_LEDGER_ENABLED (see smart_scanner).
            for _c1_col, _c1_type in (
                ('disposition', 'TEXT'),
                ('disposition_reason', 'TEXT'),
                ('disposition_at', 'TIMESTAMP'),
            ):
                try:
                    cursor.execute(
                        f"ALTER TABLE processed_emails ADD COLUMN {_c1_col} {_c1_type}")
                except sqlite3.OperationalError:
                    pass  # Column already exists

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pending_events_user ON pending_events(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_history_user ON digest_history(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_children_user ON children(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_watched_senders_user ON watched_senders(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_blocked_senders_user ON blocked_senders(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_blocked_domains_user ON blocked_domains(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_recipients_user ON digest_recipients(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_content_categories_user ON content_categories(user_id)")

            # Drip emails table (trial nurture sequence)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_drips (
                    user_id TEXT NOT NULL REFERENCES users(id),
                    drip_number INTEGER NOT NULL,
                    scheduled_at TIMESTAMP NOT NULL,
                    sent_at TIMESTAMP,
                    status TEXT DEFAULT 'pending',
                    PRIMARY KEY (user_id, drip_number)
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_user_drips_pending ON user_drips(status, scheduled_at)")

            # Digest jobs table (tracks manual + scheduled digest attempts)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    status TEXT NOT NULL DEFAULT 'running',
                    trigger_source TEXT DEFAULT 'manual',
                    error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_digest_jobs_user ON digest_jobs(user_id, created_at)")

            # Watchdog auto-retry — distinguishes deploy-killed orphans
            # from real failures. retry_count caps loops so a chronically
            # failing job doesn't retry forever. parent_job_id links a
            # retry back to the orphan it's recovering for so the audit
            # trail is preserved. Both default-NULL/0 for legacy rows.
            try:
                cursor.execute("ALTER TABLE digest_jobs ADD COLUMN retry_count INTEGER DEFAULT 0")
                print("[DB Migration] Added retry_count column to digest_jobs")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE digest_jobs ADD COLUMN parent_job_id TEXT")
                print("[DB Migration] Added parent_job_id column to digest_jobs")
            except sqlite3.OperationalError:
                pass

            # Referrals table
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS referrals (
                    id TEXT PRIMARY KEY,
                    referrer_user_id TEXT NOT NULL REFERENCES users(id),
                    referred_user_id TEXT NOT NULL REFERENCES users(id),
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    status TEXT DEFAULT 'pending'
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referred ON referrals(referred_user_id)")

            # Child history timeline (permanent — not cleaned up)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS child_history (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT,
                    item_type TEXT,
                    title TEXT NOT NULL,
                    detail TEXT,
                    item_date TEXT,
                    source_email_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_child_history_user_child ON child_history(user_id, child_name)")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS waitlist (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    source TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Stripe webhook idempotency. Stripe retries on timeout, so the
            # same event_id can arrive multiple times. Recording each
            # processed event lets handle_webhook short-circuit duplicates.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS processed_stripe_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT,
                    processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Pending events fuzzy-dedup index. The (user_id, date,
            # normalized_title) tuple is what add_pending_event already
            # checks before inserting; making it a UNIQUE INDEX turns the
            # check-then-insert into an atomic "INSERT OR IGNORE" so two
            # concurrent digests can't both insert the same row.
            # Expressions come from the shared helpers above so the
            # recovery SELECT in add_pending_event uses the same SQL.
            try:
                cursor.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_events_dedup "
                    "ON pending_events(user_id, "
                    f"  {_pending_events_date_sql('start_time')}, "
                    f"  {_pending_events_title_sql('title')})"
                )
            except Exception as e:
                print(f"[DB Migration] pending_events dedup index warning: {e}")

            # Migration: add source column on pre-existing waitlist tables
            try:
                cursor.execute("SELECT source FROM waitlist LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE waitlist ADD COLUMN source TEXT")
                    print("[DB Migration] Added source column to waitlist table")
                except Exception as e:
                    print(f"[DB Migration] waitlist.source warning: {e}")

            # === Memory product wiring (Apr 2026) ============================
            # The North Star reframe: DailyNest is a memory product, not a
            # digest tool. Events live forever in a per-kid timeline; actions
            # expire when complete. These three migrations capture that
            # distinction in the data model.
            #
            # 1. memory_type column on items that flow into the timeline.
            # 2. extracted_entities — people/places/activities/seasons. The
            #    parser pulls these out of email bodies. They power "People
            #    in your world" and the per-kid sidebar.
            # 3. kid_profiles — auto-updating snapshot of each kid's current
            #    school/teacher/grade/classroom. Latest signal wins.

            # 1. memory_type on pending_events and child_history.
            # Values: 'transactional' (expires), 'durable' (timeline),
            # 'milestone' (durable + extra weight at year-end).
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN memory_type TEXT DEFAULT 'durable'")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE child_history ADD COLUMN memory_type TEXT DEFAULT 'durable'")
            except sqlite3.OperationalError:
                pass

            # source_sender on child_history: lets the retro marketing purge
            # (admin/history-hygiene) check is_marketing_sender directly on a
            # history row instead of joining back to pending_events. Populated
            # going forward by save_history_items. Rows written before this
            # migration have NULL — the purge falls back to a pending_events
            # join by (user_id, source_email_id) for those, and the title
            # junk-regex catches raw-dump rows regardless of sender.
            try:
                cursor.execute("ALTER TABLE child_history ADD COLUMN source_sender TEXT")
            except sqlite3.OperationalError:
                pass

            # source_subject on child_history (2026-08-03): the pending_events
            # backfill (script + nightly cron) could not carry provenance
            # forward because this table stored the sender but not the
            # subject — the subject drives the "See email" affordance and the
            # subject-derived org name. Additive; pre-migration rows stay NULL
            # and fall back to add_pending_event's processed_emails stitcher
            # exactly as before. No backfill: the subject for those rows is
            # not recoverable from any table. Populated going forward by
            # save_history_items.
            try:
                cursor.execute("ALTER TABLE child_history ADD COLUMN source_subject TEXT")
            except sqlite3.OperationalError:
                pass

            # One-time backfill: rows inserted before this migration came in
            # with the 'durable' default. Action items and items_to_bring
            # should be 'transactional' — they don't belong on the
            # permanent timeline. Idempotent: subsequent runs hit zero rows
            # because the new save path tags them correctly going forward.
            try:
                cursor.execute(
                    """UPDATE child_history
                       SET memory_type = 'transactional'
                       WHERE memory_type = 'durable'
                         AND item_type IN ('action', 'bring')"""
                )
            except sqlite3.OperationalError:
                pass

            # 2. extracted_entities: per-user, per-kid mentions of people,
            # places, activities, and season periods. Auto-deduped by
            # (user_id, child_name, entity_type, lowercased name). Mention
            # count increments on every digest where the entity recurs.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS extracted_entities (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT,
                    entity_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    name_normalized TEXT NOT NULL,
                    role_hint TEXT,
                    source_email_id TEXT,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    mention_count INTEGER DEFAULT 1,
                    UNIQUE(user_id, child_name, entity_type, name_normalized)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_entities_user_child "
                "ON extracted_entities(user_id, child_name)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_entities_user_type "
                "ON extracted_entities(user_id, entity_type)"
            )
            # Layer 3 sender-history routing joins on source_email_id.
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_entities_user_source_email "
                "ON extracted_entities(user_id, source_email_id)"
            )

            # email_events — Resend webhook stream. Every email.delivered /
            # email.opened / email.bounced / email.complained event lands
            # here (idempotent on resend_event_id). Match back to digest_history
            # via resend_message_id (preferred) or recipient_email + send window.
            # Source of truth for open rate, deliverability, complaint signals.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS email_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resend_event_id TEXT UNIQUE,
                    resend_message_id TEXT,
                    event_type TEXT NOT NULL,
                    recipient_email TEXT,
                    digest_history_id TEXT,
                    user_id TEXT,
                    user_agent TEXT,
                    occurred_at TIMESTAMP,
                    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    raw_payload TEXT
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_email_events_message "
                "ON email_events(resend_message_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_email_events_recipient "
                "ON email_events(recipient_email, event_type, occurred_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_email_events_user "
                "ON email_events(user_id, event_type, occurred_at)"
            )

            # Money-protection / CRM lifecycle send log (2026-08-13). Unique
            # on (user_id, campaign, step, episode_id) so a re-run of the
            # hourly job cannot duplicate a send. episode_id is the Gmail
            # disconnect episode, the trial-end date, or the Stripe
            # subscription id.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lifecycle_sends (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    household_id TEXT,
                    campaign TEXT NOT NULL,
                    step TEXT NOT NULL,
                    trigger TEXT,
                    template_version TEXT,
                    eligibility TEXT,
                    suppression_reason TEXT,
                    send_status TEXT NOT NULL,
                    provider_message_id TEXT,
                    episode_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """)
            cursor.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_lifecycle_sends_idempotency "
                "ON lifecycle_sends(user_id, campaign, step, episode_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_lifecycle_sends_user "
                "ON lifecycle_sends(user_id, campaign, created_at)"
            )

            # Affordance click telemetry — every Dismiss / Edit / Who's
            # got it? / See email / + Calendar click on a digest row,
            # dashboard On Deck row, or kid timeline row writes a
            # record here. Powers the "what's actually noise vs signal
            # to this user?" learning loop the Dismiss + Edit links
            # were shipped to feed. + Calendar now wraps through /track
            # as 'add_to_calendar' before redirecting to calendar.google.com,
            # so the click is logged before the user leaves to Google.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS affordance_clicks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT,
                    item_kind TEXT,
                    item_id TEXT,
                    affordance TEXT,
                    source TEXT,
                    user_agent TEXT,
                    clicked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_aff_clicks_user "
                "ON affordance_clicks(user_id, clicked_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_aff_clicks_item "
                "ON affordance_clicks(item_kind, item_id, affordance)"
            )

            # Anthropic API spend telemetry — one row per .messages.create
            # call across the whole codebase. Stores raw input + output
            # token counts + the model name; cost is computed at read-time
            # in /admin (so price-list changes are a one-line update in
            # the view, not a migration over historical rows).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS claude_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    caller TEXT,
                    model TEXT,
                    input_tokens INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    user_id TEXT,
                    called_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_claude_calls_called_at "
                "ON claude_calls(called_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_claude_calls_caller "
                "ON claude_calls(caller, called_at)"
            )

            # 3. kid_profiles: one row per (user_id, child_name). Stores the
            # latest known school/teacher/grade/classroom + an activities
            # JSON array. Updated_at on every parser pass that surfaces a
            # signal. Latest signal wins; we keep last_source_email_id so
            # a wrong value can be back-traced.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS kid_profiles (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT NOT NULL,
                    current_school TEXT,
                    current_teacher TEXT,
                    current_grade TEXT,
                    current_classroom TEXT,
                    current_activities TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_source_email_id TEXT,
                    UNIQUE(user_id, child_name)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_kid_profiles_user "
                "ON kid_profiles(user_id)"
            )

            # kid_profiles provenance (Sept class audit GAP 1a, 2026-07-29):
            # HOW the kid on the most recent write was determined --
            # 'kid_named' (the email named the kid) or one of the resolution
            # sources in attribution_rules.PROFILE_RESOLUTION_SOURCES when the
            # email did not. last_resolution_detail records what matched
            # (domain / school), so a wrong binding is auditable + revocable.
            # Additive + nullable; existing rows keep NULL.
            for _col in ('last_resolution_source', 'last_resolution_detail'):
                try:
                    cursor.execute(f"SELECT {_col} FROM kid_profiles LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE kid_profiles ADD COLUMN {_col} TEXT"
                        )
                        print(f"[DB Migration] Added {_col} to kid_profiles")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] kid_profiles.{_col}: {e}")

            # 4. class_life_history: persisted per-kid narrative recaps
            # extracted from school newsletters. Powers the Saturday
            # recap (which needs to look back 7 days for class_life
            # narratives — beyond the daily 24h scan window). Each row
            # is one narrative paragraph from one newsletter, attributed
            # to one kid. Dedup key is (user, kid, gmail_id) — a
            # newsletter can mention multiple kids but only one
            # narrative per kid per source email.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS class_life_history (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id),
                    child_name TEXT NOT NULL,
                    narrative TEXT NOT NULL,
                    headline_phrase TEXT,
                    source_email_id TEXT,
                    source_subject TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, child_name, source_email_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_class_life_user_child "
                "ON class_life_history(user_id, child_name)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_class_life_user_created "
                "ON class_life_history(user_id, created_at DESC)"
            )

            # === End memory product wiring ====================================

            # === On Deck wiring (May 2026) ====================================
            # On Deck is the per-item ownership layer in the briefing.
            # Two tables capture it:
            #
            # 1. digest_parents — one row per "parent" who can own work.
            #    Owner (account holder, kind='owner'), each digest_recipient
            #    (kind='recipient'), and Phase 1.5 custom labels (kind='label').
            #    Auto-backfilled below.
            #
            # 2. item_assignments — polymorphic assignment record across
            #    actions and events. PRIMARY KEY (item_id, item_kind) makes
            #    last-writer-wins atomic via INSERT OR REPLACE.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_parents (
                    parent_id        TEXT PRIMARY KEY,
                    user_id          TEXT NOT NULL REFERENCES users(id),
                    user_account_id  TEXT REFERENCES users(id),
                    recipient_id     TEXT REFERENCES digest_recipients(id),
                    display_name     TEXT NOT NULL,
                    email            TEXT,
                    kind             TEXT NOT NULL DEFAULT 'recipient',
                    created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_digest_parents_user "
                "ON digest_parents(user_id)"
            )
            # Dedup index: prevents a user from having two owners, two
            # recipient rows for the same email, or two labels with the
            # same display name. Expression in a UNIQUE INDEX is allowed
            # (vs. inline UNIQUE constraint which SQLite rejects).
            cursor.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_digest_parents_dedup "
                "ON digest_parents(user_id, kind, COALESCE(email, LOWER(display_name)))"
            )

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS item_assignments (
                    item_id        TEXT NOT NULL,
                    item_kind      TEXT NOT NULL CHECK(item_kind IN ('action','event')),
                    user_id        TEXT NOT NULL REFERENCES users(id),
                    parent_id      TEXT REFERENCES digest_parents(parent_id),
                    assigned_by    TEXT REFERENCES digest_parents(parent_id),
                    assigned_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (item_id, item_kind)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_item_assignments_user "
                "ON item_assignments(user_id)"
            )

            # Backfill: ensure every existing user has a digest_parents
            # 'owner' row, plus one 'recipient' row per existing
            # digest_recipients entry. Idempotent via the UNIQUE
            # constraint above.
            try:
                cursor.execute(
                    "SELECT id, display_name, email FROM users "
                    "WHERE id NOT IN (SELECT user_id FROM digest_parents WHERE kind='owner')"
                )
                pending_owners = cursor.fetchall()
                for u in pending_owners:
                    uid = u[0] if isinstance(u, tuple) else u['id']
                    name = (u[1] if isinstance(u, tuple) else u['display_name']) or ''
                    email = (u[2] if isinstance(u, tuple) else u['email']) or ''
                    first = name.split()[0] if name else (email.split('@')[0] if email else 'You')
                    parent_uuid = str(uuid.uuid4())
                    cursor.execute(
                        "INSERT OR IGNORE INTO digest_parents "
                        "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                        "VALUES (?, ?, ?, NULL, ?, ?, 'owner')",
                        (parent_uuid, uid, uid, first, email)
                    )
                if pending_owners:
                    print(f"[DB Migration] Backfilled {len(pending_owners)} digest_parents owner rows")
            except Exception as e:
                print(f"[DB Migration] digest_parents owner backfill warning: {e}")

            try:
                cursor.execute(
                    "SELECT r.id, r.user_id, r.email, r.name, r.relationship "
                    "FROM digest_recipients r "
                    "WHERE r.is_active = 1 "
                    "AND r.id NOT IN (SELECT recipient_id FROM digest_parents WHERE recipient_id IS NOT NULL)"
                )
                pending_recips = cursor.fetchall()
                for r in pending_recips:
                    rid = r[0] if isinstance(r, tuple) else r['id']
                    uid = r[1] if isinstance(r, tuple) else r['user_id']
                    email = (r[2] if isinstance(r, tuple) else r['email']) or ''
                    rname = (r[3] if isinstance(r, tuple) else r['name']) or ''
                    if not rname:
                        rname = email.split('@')[0] if email else 'Recipient'
                    first = rname.split()[0]
                    parent_uuid = str(uuid.uuid4())
                    cursor.execute(
                        "INSERT OR IGNORE INTO digest_parents "
                        "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                        "VALUES (?, ?, NULL, ?, ?, ?, 'recipient')",
                        (parent_uuid, uid, rid, first, email)
                    )
                if pending_recips:
                    print(f"[DB Migration] Backfilled {len(pending_recips)} digest_parents recipient rows")
            except Exception as e:
                print(f"[DB Migration] digest_parents recipient backfill warning: {e}")

            # On Deck nudge state. Two timestamp columns on users:
            #   first_assign_nudge_seen_at — set after the user makes their
            #     first-ever assignment. Gates the one-shot post-assignment
            #     "want to add a partner?" prompt.
            #   partner_nudge_dismissed_at — set when the user dismisses the
            #     top-strip "share the load" nudge. 14-day cooldown before
            #     it re-appears.
            try:
                cursor.execute("SELECT first_assign_nudge_seen_at FROM users LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE users ADD COLUMN first_assign_nudge_seen_at TIMESTAMP")
                    cursor.execute("ALTER TABLE users ADD COLUMN partner_nudge_dismissed_at TIMESTAMP")
                    conn.commit()
                    print("[DB Migration] Added On Deck nudge state columns to users")
                except Exception as e:
                    print(f"[DB Migration] On Deck nudge columns warning: {e}")

            # Dashboard explainer dismissal. One column. Set when the user
            # taps Dismiss on the explainer card OR clicks into any of the
            # tracked dashboard actions (kid timeline, recipients, test
            # digest, schedule). Either source hides the explainer
            # permanently for that user.
            try:
                cursor.execute("SELECT explainer_dismissed_at FROM users LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE users ADD COLUMN explainer_dismissed_at TIMESTAMP")
                    conn.commit()
                    print("[DB Migration] Added explainer_dismissed_at column to users")
                except Exception as e:
                    print(f"[DB Migration] explainer_dismissed_at warning: {e}")

            # First-digest single-fire guard + zero-kids digest nudge state.
            #   first_digest_started_at — atomic claim stamped by
            #     claim_first_digest() so the post-onboarding first digest
            #     can never double-fire (OAuth double, onboarding double-submit,
            #     onboarding+billing overlap). Released back to NULL on a
            #     permanent send failure so a retry / manual send can re-run.
            #   kids_nudge_dismissed_at — set when the user dismisses the
            #     "add your kids for sharper digests" digest callout. 14-day
            #     cooldown before it re-appears (mirrors partner_nudge).
            try:
                cursor.execute("SELECT first_digest_started_at FROM users LIMIT 1")
            except Exception:
                try:
                    cursor.execute("ALTER TABLE users ADD COLUMN first_digest_started_at TIMESTAMP")
                    cursor.execute("ALTER TABLE users ADD COLUMN kids_nudge_dismissed_at TIMESTAMP")
                    conn.commit()
                    print("[DB Migration] Added first_digest_started_at + kids_nudge_dismissed_at columns to users")
                except Exception as e:
                    print(f"[DB Migration] first-digest/kids-nudge columns warning: {e}")

            # Dismiss tracker for the top-of-digest "add your camps" nudge.
            # Parallel to kids_nudge_dismissed_at; snoozes the banner 14 days.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN camp_nudge_dismissed_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Multi-account household membership columns (Phase 1).
            # household_id is backfilled by Task 1.5; for now, new users start
            # NULL and acquire one either via the backfill or via invite-accept.
            # role defaults to 'primary' so legacy single-account users keep
            # behaving as primaries once they're attached to a household.
            try:
                cursor.execute("SELECT household_id FROM users LIMIT 1")
            except sqlite3.OperationalError:
                # Probe-then-ALTER is not atomic: two threads creating
                # Database() concurrently can both pass the probe and the
                # second ALTER dies with "duplicate column name" (first
                # surfaced by the CI runner's slower machines, 2026-07-17).
                # Make the ALTERs themselves idempotent under the race.
                for _ddl in (
                    "ALTER TABLE users ADD COLUMN household_id TEXT",
                    "ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'primary'",
                    "ALTER TABLE users ADD COLUMN invited_by_user_id TEXT",
                    "ALTER TABLE users ADD COLUMN invite_accepted_at TIMESTAMP",
                ):
                    try:
                        cursor.execute(_ddl)
                    except sqlite3.OperationalError as _dup:
                        if 'duplicate column' not in str(_dup).lower():
                            raise
                conn.commit()
                print("[DB Migration] Added household membership columns to users")

            # Phase 5.4: one-time dismiss for the post-deploy "Add another
            # inbox" announcement banner shown on the dashboard. NULL = not
            # yet dismissed; a TIMESTAMP value hides the banner forever.
            try:
                cursor.execute("SELECT partner_announcement_dismissed_at FROM users LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE users ADD COLUMN partner_announcement_dismissed_at TIMESTAMP")
                conn.commit()
                print("[DB Migration] Added partner_announcement_dismissed_at column to users")

            # Multi-account household: add household_id to every per-user state
            # table so future reads can filter by household. Backfill from user_id
            # is Task 1.5; for now the column is NULL on existing rows.
            _STATE_TABLES_FOR_HOUSEHOLD = [
                'children', 'pending_events', 'action_items', 'digest_history',
                'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
                'digest_recipients', 'digest_parents', 'item_assignments',
                'kid_profiles', 'extracted_entities', 'learned_senders',
            ]
            for _table in _STATE_TABLES_FOR_HOUSEHOLD:
                try:
                    cursor.execute(f"SELECT household_id FROM {_table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {_table} ADD COLUMN household_id TEXT")
                    except sqlite3.OperationalError as _dup:
                        # Concurrent _init_db race (see users guard above).
                        if 'duplicate column' not in str(_dup).lower():
                            raise
                # idempotent index for the new lookup column
                try:
                    cursor.execute(
                        f"CREATE INDEX IF NOT EXISTS idx_{_table}_household ON {_table}(household_id)"
                    )
                except sqlite3.OperationalError:
                    pass

            # Index the new users.household_id from Task 1.3 (folded in per code-review nit)
            try:
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS idx_users_household ON users(household_id)"
                )
            except sqlite3.OperationalError:
                pass

            # === End On Deck wiring ===========================================

            # Chief of Staff: hourly briefing snapshots
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS briefing_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    signups_today INTEGER DEFAULT 0,
                    signups_this_week INTEGER DEFAULT 0,
                    signups_last_week INTEGER DEFAULT 0,
                    mrr_cents INTEGER DEFAULT 0,
                    active_subscribers INTEGER DEFAULT 0,
                    digests_sent_24h INTEGER DEFAULT 0,
                    digests_failed_24h INTEGER DEFAULT 0,
                    customers_needing_attention INTEGER DEFAULT 0,
                    summary_text TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_briefing_snapshots_created ON briefing_snapshots(created_at DESC)")

            # THE WEEKLY NUMBER (docs/CONVERGENCE_PLAN.md Phase 1). One row per
            # weekly instrument run, so the Monday report can show a real trend
            # instead of a single-week point estimate. The row is INSERTed at
            # run START with run_status='running' and UPDATEd to 'complete' at
            # the end: manual overnight deploys are the standing deploy policy,
            # so a restart inside the Monday 05:30 UTC slot would otherwise
            # leave no row, no email, and no signal that a run was ever
            # attempted. No UNIQUE on week_of — a re-run is a new row, and
            # "last week" is the newest COMPLETE row for the same window_label.
            #
            # OPS NOTE for whoever writes this feature's Notion Production Log
            # row: a Recurrence-check SQL of the natural shape ("SELECT count(*)
            # FROM weekly_number_snapshots WHERE run_status='complete' AND
            # quotable=0" or similar "alert on unhealthy state") returns 0 rows
            # on an EMPTY table, which the regression-checks runner reads as
            # healthy — except the inverse polarity ("alert if no complete row
            # exists yet") returns 1 on an empty table and will fire a false
            # alert every day of the proving week, before WEEKLY_NUMBER_ENABLED
            # is even flipped on and before the first snapshot exists. DO NOT
            # publish that check to the regression-checks system until the
            # first complete snapshot row actually exists — verify with
            # `SELECT count(*) FROM weekly_number_snapshots WHERE
            # run_status='complete'` first.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS weekly_number_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    run_status TEXT,
                    completed_at TIMESTAMP,
                    week_of TEXT,
                    window_label TEXT,
                    window_start TEXT,
                    window_end TEXT,
                    accounts_requested INTEGER,
                    accounts_ok INTEGER,
                    accounts_failed INTEGER,
                    accounts_insufficient INTEGER,
                    accounts_truncated INTEGER,
                    accounts_skipped INTEGER,
                    should_have_items INTEGER,
                    recall_numerator REAL,
                    recall REAL,
                    precision_ REAL,
                    item_hits INTEGER,
                    surfaced_items INTEGER,
                    tray_items INTEGER,
                    tray_rate REAL,
                    tray_rate_exceeded INTEGER,
                    missed_event INTEGER,
                    wrong_date INTEGER,
                    wrong_kid INTEGER,
                    missed_task INTEGER,
                    extra_item INTEGER,
                    demoted_to_tray INTEGER,
                    unplaceable_items INTEGER,
                    emails_in_window INTEGER,
                    emails_examined INTEGER,
                    emails_captured INTEGER,
                    emails_graded INTEGER,
                    bodies_truncated INTEGER,
                    capture_sampled INTEGER,
                    capture_with_items INTEGER,
                    capture_est_lost INTEGER,
                    quotable INTEGER,
                    shadow INTEGER,
                    runs_per_account INTEGER,
                    max_emails INTEGER,
                    grader_model TEXT,
                    grader_fallback INTEGER,
                    grader_tokens_in INTEGER,
                    grader_tokens_out INTEGER,
                    grading_cost_cents INTEGER,
                    basis TEXT,
                    extra_items_downgraded INTEGER,
                    detail_json TEXT
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_weekly_number_week "
                "ON weekly_number_snapshots(window_label, created_at DESC)")
            # Which grader produced the row ('sim', 'resend', or both), and how
            # many EXTRA_ITEM findings the resend basis downgraded because our
            # own evidence was incomplete. Next week's report reads BOTH back
            # to render last week's precision: on the resend basis that figure
            # is a ceiling, and a ceiling rendered bare is a number quoted as
            # something it is not.
            for _col, _type in (('basis', 'TEXT'),
                                ('extra_items_downgraded', 'INTEGER')):
                try:
                    cursor.execute(
                        f"SELECT {_col} FROM weekly_number_snapshots LIMIT 1")
                except Exception:
                    cursor.execute(
                        f"ALTER TABLE weekly_number_snapshots "
                        f"ADD COLUMN {_col} {_type}")

            # Chief of Staff: content pipeline event log (drafted / approved / scheduled / etc.)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS draft_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    blog_page_id TEXT NOT NULL,
                    blog_title TEXT,
                    event_type TEXT NOT NULL,
                    event_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    notes TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_draft_events_blog ON draft_events(blog_page_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_draft_events_date ON draft_events(event_date DESC)")

            # Onboarding step funnel: one row per screen a signup reaches, so a
            # drop-off can be pinned to a step instead of just "never finished
            # onboarding" (founder ask 2026-08-03, after 2 signups dropped and
            # nobody could say where).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS onboarding_step_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    step TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_onboarding_step_events_user ON onboarding_step_events(user_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_onboarding_step_events_step_date ON onboarding_step_events(step, created_at DESC)")

            # Social posts log: manual entries for last-post-per-channel display
            # on /admin. No API integrations yet (Twitter, Meta, etc.) — Alix
            # logs each post by hand for now.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS social_posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    posted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    content_summary TEXT,
                    url TEXT,
                    related_blog_slug TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_social_posts_channel_date ON social_posts(channel, posted_at DESC)")

            # Smart Dismiss — soft-delete column on pending_events + a
            # signals table for the learning loop. Idempotent migration.
            try:
                cursor.execute("SELECT dismissed_at FROM pending_events LIMIT 1")
            except sqlite3.OperationalError:
                try:
                    cursor.execute("ALTER TABLE pending_events ADD COLUMN dismissed_at TIMESTAMP")
                    print("[DB Migration] Added dismissed_at column to pending_events")
                except sqlite3.OperationalError as e:
                    print(f"[DB Migration] dismissed_at column warning: {e}")

            # Same soft-delete column on action_items so the user can
            # dismiss an RSVP / signup / permission slip they don't
            # need to deal with (semantically distinct from "Mark done"
            # which means "I did it"). Idempotent.
            try:
                cursor.execute("SELECT dismissed_at FROM action_items LIMIT 1")
            except sqlite3.OperationalError:
                try:
                    cursor.execute("ALTER TABLE action_items ADD COLUMN dismissed_at TIMESTAMP")
                    print("[DB Migration] Added dismissed_at column to action_items")
                except sqlite3.OperationalError as e:
                    print(f"[DB Migration] action_items.dismissed_at column warning: {e}")

            # B-9 transparency: hidden_at + hidden_reason columns let us
            # PERSIST filtered items (grade mismatch, etc.) instead of
            # dropping them silently, then render them in the digest's
            # "We hid the following items..." footer with an Add button
            # per row. The Add endpoint clears hidden_at so the item
            # joins the normal dashboard going forward.
            #
            # Two columns: hidden_at TIMESTAMP (when it was hidden) and
            # hidden_reason TEXT (which filter dropped it — grade_mismatch
            # today, others later). Both NULL = item is visible normally.
            for table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"SELECT hidden_at FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN hidden_at TIMESTAMP")
                        print(f"[DB Migration] Added hidden_at column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.hidden_at warning: {e}")
                try:
                    cursor.execute(f"SELECT hidden_reason FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN hidden_reason TEXT")
                        print(f"[DB Migration] Added hidden_reason column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.hidden_reason warning: {e}")
                # V5 (2026-05-29 audit): user-kept lock. When a parent clicks
                # "Add" in the hidden footer to recover a wrongly-hidden item,
                # unhide stamps user_unhidden_at. mark_*_hidden then refuses to
                # re-hide it on the next scan, so the explicit correction
                # sticks (mirrors the dismissed_at guard). NULL = never kept.
                try:
                    cursor.execute(f"SELECT user_unhidden_at FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN user_unhidden_at TIMESTAMP")
                        print(f"[DB Migration] Added user_unhidden_at column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.user_unhidden_at warning: {e}")
                # KEEP-STAMP PROVENANCE (2026-08-07). user_unhidden_at above is
                # read as "the parent explicitly chose to keep this" at a
                # dozen-plus call sites — GREP for the field, every short list
                # of them written so far has been wrong. Among them:
                # mark_*_hidden refuse it, the legal-boilerplate READ-FILTERS
                # in get_week_ahead_events (~:8086) and get_open_action_items
                # (~:8717) exempt it, DEDUP_RESURRECT_MACHINE_HIDES no-ops,
                # re-tombstoning and the dateless demotes are blocked, and
                # get_user_unhidden_topics is the recovered-veto for the
                # born-hide pass. The problem: BULK
                # ADMIN UN-HIDE SWEEPS stamp the same column a real parent click
                # does, so the two are indistinguishable forever — 1,049 events
                # + 697 actions across 47 accounts were forged that way in three
                # seconds on 2026-08-03. This column records WHICH wrote it:
                #   'user'    — a parent tapped Add in the Hidden footer.
                #   'machine' — an admin sweep / remediation write.
                # NULL = written before this column existed; treated as 'user'
                # by every reader, so adding the column changes nothing for the
                # rows already in the table.
                try:
                    cursor.execute(f"SELECT user_unhidden_source FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN user_unhidden_source TEXT")
                        print(f"[DB Migration] Added user_unhidden_source column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.user_unhidden_source warning: {e}")
                # DEDUP_RESURRECT_MACHINE_HIDES (2026-07-30 Aug 14 tombstone):
                # when a dedup hit resurrects a machine-hidden row, the prior
                # hidden_reason is preserved here for audit. NULL = the row was
                # never resurrected.
                try:
                    cursor.execute(f"SELECT resurrected_from FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN resurrected_from TEXT")
                        print(f"[DB Migration] Added resurrected_from column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.resurrected_from warning: {e}")

            # PILL_EVIDENCE_BAR (2026-07-08): attribution_evidence records WHY a
            # row is attributed to its kid, stamped at parse time after all
            # attribution passes settle. One of:
            #   'named_in_source'    — the tagged kid's first name literally
            #                          appears in the source subject/body.
            #   'single_kid_household' — the family has exactly one registered
            #                          kid, so the pill is trivially correct.
            #   'enrolled_program'   — the source sender/subject distinctively
            #                          names a camp/school on THAT kid's profile
            #                          (incl. the camp-wide multi-kid fanout).
            #   'user_binding'       — a user-CORRECTED sender_kid_binding routes
            #                          this sender to this kid.
            #   'inferred'           — everything else (a guess). The render bar
            #                          demotes these to pill-less when its flag
            #                          is on: a pill is a claim requiring evidence.
            # NULL = legacy/unknown (rows parsed before this shipped) — the bar
            # grandfathers them (renders unchanged) so quality converges as mail
            # flows, never a retroactive change to already-sent attributions.
            for table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"SELECT attribution_evidence FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(f"ALTER TABLE {table} ADD COLUMN attribution_evidence TEXT")
                        print(f"[DB Migration] Added attribution_evidence column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.attribution_evidence warning: {e}")

            # Door provenance (2026-08-13, Alembic 0031). How the clue door
            # decided this row's kid. NOT kid_resolution_source (that name
            # is taken by kid_profiles). NOT attribution_evidence.
            # NULL = written before the column existed.
            for table in ('pending_events', 'action_items'):
                for col, decl in (
                    ('door_kid_source', 'TEXT'),
                    ('date_resolved', 'TEXT'),
                    ('date_span_ok', 'INTEGER'),
                ):
                    try:
                        cursor.execute(f"SELECT {col} FROM {table} LIMIT 1")
                    except sqlite3.OperationalError:
                        try:
                            cursor.execute(
                                f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
                            print(f"[DB Migration] Added {col} column to {table}")
                        except sqlite3.OperationalError as e:
                            print(f"[DB Migration] {table}.{col} warning: {e}")

            # Kid-pill write provenance (2026-08-16, Alembic 0034). WHO last
            # wrote child_name: 'user' = a parent set it herself (Coming Up
            # edit, tap-to-correct, SMS kid reply, admin hand-fix);
            # 'machine' = an automated sweep. NULL = written before the
            # column existed and is ELIGIBLE for the door-kid restamp
            # cleanup — the opposite of 0027's unhide column, which reads
            # NULL as user on purpose.
            for table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"SELECT kid_write_source FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE {table} ADD COLUMN kid_write_source TEXT")
                        print(f"[DB Migration] Added kid_write_source column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.kid_write_source warning: {e}")

            # Critic historical-cleanup sweep (2026-06-13): a lightweight
            # per-row marker so the sweep reviews each renderable item ONCE
            # and the backlog drains across days. NULL = never reviewed by the
            # critic sweep; a timestamp = reviewed (KEEP/DROP/DEMOTE applied).
            # The sweep prioritizes NULL rows; a capped batch per run means the
            # whole backlog is covered over a few days without re-reviewing.
            for table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"SELECT critic_reviewed_at FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE {table} ADD COLUMN critic_reviewed_at TIMESTAMP")
                        print(f"[DB Migration] Added critic_reviewed_at column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.critic_reviewed_at warning: {e}")

            # Durable-judgment sweep (2026-07-06): a per-row judge_reviewed_at
            # marker, mirroring critic_reviewed_at, so the after-send judge sweep
            # (judge_sweep.py) reviews each renderable row ONCE and the backlog
            # drains across days. NULL = never judged by the sweep. Independent of
            # critic_reviewed_at so the two sweeps drain their own backlogs.
            for table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"SELECT judge_reviewed_at FROM {table} LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE {table} ADD COLUMN judge_reviewed_at TIMESTAMP")
                        print(f"[DB Migration] Added judge_reviewed_at column to {table}")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] {table}.judge_reviewed_at warning: {e}")

            # Reversible DEMOTE (2026-06-13, never-destroy fix): the critic
            # sweep's DEMOTE nulled a row's date with no way back — destruction,
            # violating the "removal is a status change, never destroy"
            # invariant. We now stash the pre-demote date BEFORE nulling it, so
            # a demote is a RECOVERABLE status change (restore_event_date /
            # restore_action_date put it back). NULL/'' stash = not demoted.
            for table, cols in (
                    ('pending_events', ('demoted_start_time', 'demoted_end_time')),
                    ('action_items', ('demoted_deadline',))):
                for col in cols:
                    try:
                        cursor.execute(f"SELECT {col} FROM {table} LIMIT 1")
                    except sqlite3.OperationalError:
                        try:
                            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                            print(f"[DB Migration] Added {col} column to {table}")
                        except sqlite3.OperationalError as e:
                            print(f"[DB Migration] {table}.{col} warning: {e}")

            # B-16 (infra hardening): composite indexes on (user_id, hidden_at)
            # so the digest's get_hidden_items_for_user_since query stays
            # sub-linear at scale. Every digest render hits this query.
            # Without these indexes, scanning becomes O(rows-per-user) at
            # 10k users. CREATE INDEX IF NOT EXISTS is idempotent so safe
            # to ship on every boot.
            try:
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS idx_events_user_hidden "
                    "ON pending_events(user_id, hidden_at)"
                )
            except sqlite3.OperationalError as e:
                print(f"[DB Migration] idx_events_user_hidden warning: {e}")
            try:
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS idx_actions_user_hidden "
                    "ON action_items(user_id, hidden_at)"
                )
            except sqlite3.OperationalError as e:
                print(f"[DB Migration] idx_actions_user_hidden warning: {e}")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS dismiss_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    item_kind TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    sender_domain TEXT,
                    sender_normalized TEXT,
                    title_hash TEXT,
                    dismissed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dismiss_signals_user ON dismiss_signals(user_id, dismissed_at DESC)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_dismiss_signals_sender ON dismiss_signals(user_id, sender_domain)")

            # Tag dismiss source — 'row' (default, in-digest Dismiss link)
            # vs 'edit_page' (Remove from digest link inside the Fix It
            # picker). Same destination, different deliberation level —
            # later analysis can weight them differently.
            try:
                cursor.execute("SELECT source FROM dismiss_signals LIMIT 1")
            except sqlite3.OperationalError:
                try:
                    cursor.execute("ALTER TABLE dismiss_signals ADD COLUMN source TEXT DEFAULT 'row'")
                    print("[DB Migration] Added source column to dismiss_signals")
                except sqlite3.OperationalError as e:
                    print(f"[DB Migration] dismiss_signals.source column warning: {e}")

            # ============ LEARNING FOUNDATION (gate-1 approved) ============
            # editor_actions — a DURABLE, append-only audit trail of every
            # digest-editor mutation that was APPLIED (not shadow). Deliberately
            # SEPARATE from attribution_corrections: that table is a LEARNING
            # dataset the parser/router reads; the editor must never feed
            # learning (red-team CM1), so its reattributions are recorded HERE
            # only, purely for after-the-fact audit ("why did the editor move
            # this row"). Never read back into any routing decision.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS editor_actions (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id             TEXT,
                    user_email          TEXT,
                    digest_history_id   INTEGER,
                    item_kind           TEXT,
                    item_id             TEXT,
                    action              TEXT NOT NULL,
                    from_value          TEXT,
                    to_value            TEXT,
                    reason_class        TEXT,
                    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_editor_actions_user "
                "ON editor_actions(user_id, created_at DESC)")

            # C2 — attribution_corrections: one row per field changed via
            # the Fix It picker. The dataset that tells us which routing
            # layer is failing and how often.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS attribution_corrections (
                    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id                     TEXT NOT NULL,
                    item_id                     TEXT NOT NULL,
                    item_kind                   TEXT NOT NULL,
                    source_email_id             TEXT,
                    sender_domain               TEXT,
                    field_changed               TEXT NOT NULL,
                    from_value                  TEXT,
                    to_value                    TEXT,
                    parser_confidence_at_time   REAL,
                    sender_lock_applied         INTEGER DEFAULT 0,
                    created_at                  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_attr_corr_user ON attribution_corrections(user_id, created_at DESC)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_attr_corr_sender ON attribution_corrections(user_id, sender_domain)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_attr_corr_field ON attribution_corrections(user_id, field_changed)")

            # C1 — classification_outcomes: every email the Smart Scanner
            # sees gets one row. A nightly resolver fills in user_action 7
            # days after observation by joining against pending_events,
            # action_items, dismiss_signals, attribution_corrections.
            # Writer is dormant until A1 ships (gate 2).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS classification_outcomes (
                    id                              INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id                         TEXT NOT NULL,
                    source_email_id                 TEXT NOT NULL,
                    sender_domain                   TEXT,
                    classifier_decision             TEXT NOT NULL,
                    classifier_confidence           REAL,
                    items_extracted_count           INTEGER DEFAULT 0,
                    user_action                     TEXT,
                    user_action_at                  TIMESTAMP,
                    observation_window_closed_at    TIMESTAMP,
                    created_at                      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_class_out_dedup ON classification_outcomes(user_id, source_email_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_class_out_resolver ON classification_outcomes(observation_window_closed_at, created_at)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_class_out_sender ON classification_outcomes(user_id, sender_domain)")

            # Sender-kid binding (Ship 1, May 7 2026 — sender→kid routing
            # prior). Reads at parse time, writes from
            # propagate_kid_correction. Closes the loop that A3's
            # learned_senders write currently can't because
            # learned_senders has no kid-binding column.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sender_kid_bindings (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id             TEXT NOT NULL,
                    domain              TEXT NOT NULL,
                    kid_name            TEXT NOT NULL,
                    correction_count    INTEGER DEFAULT 1,
                    last_corrected_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, domain, kid_name)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_skb_lookup "
                "ON sender_kid_bindings(user_id, domain, last_corrected_at DESC)"
            )

            # sender_kid_bindings.source — 'correction' (user manually flipped
            # an attribution, propagate_kid_correction wrote the binding) or
            # 'auto' (the signals aggregator inferred it from email-history
            # patterns). The aggregator must NEVER overwrite a 'correction'
            # row — user-flipped wins. Migration is additive.
            try:
                cursor.execute("SELECT source FROM sender_kid_bindings LIMIT 1")
            except sqlite3.OperationalError:
                try:
                    cursor.execute(
                        "ALTER TABLE sender_kid_bindings "
                        "ADD COLUMN source TEXT DEFAULT 'correction'"
                    )
                    print("[DB Migration] Added source column to sender_kid_bindings")
                except sqlite3.OperationalError as e:
                    print(f"[DB Migration] sender_kid_bindings.source: {e}")

            # sender_kid_signals — pre-binding signal table populated by the
            # smart_scanner during its existing body-read pass (no extra
            # Gmail or Claude calls). The signals aggregator reads from
            # here to build sender_kid_bindings entries automatically
            # instead of waiting for the user to manually correct
            # misattributions.
            #
            # signal_kind: 'kid_name' (body contains kid first name),
            #              'class_id' (body contains kid's class identifier),
            #              'grade' (body contains grade keyword),
            #              'salutation' ("Dear Pre-K Parents" pattern).
            # signal_value: the matched text in canonical form (e.g. 'Pre-K',
            #              '1S', 'Charles').
            # kid_match: the registered kid this signal resolves to, or NULL
            #              when ambiguous (e.g. salutation for a grade no
            #              registered kid is in).
            # UNIQUE on (user_id, email_id, sender_domain, signal_kind,
            #              signal_value) so re-scans don't double-count.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sender_kid_signals (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id           TEXT NOT NULL,
                    sender_domain     TEXT NOT NULL,
                    email_id          TEXT NOT NULL,
                    signal_kind       TEXT NOT NULL,
                    signal_value      TEXT NOT NULL,
                    kid_match         TEXT,
                    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, email_id, sender_domain, signal_kind, signal_value)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sks_user_sender "
                "ON sender_kid_signals(user_id, sender_domain, kid_match)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sks_recent "
                "ON sender_kid_signals(user_id, created_at DESC)"
            )

            # family_ledger — THE RELATIONSHIP LEDGER (2026-08-03). One row per
            # PIECE OF EVIDENCE that this family has a real relationship with an
            # organization. Not a rollup: membership is EXISTS(unrevoked
            # enrollment-grade row), so one receipt outweighs fifty newsletters
            # by construction, with no threshold, no decay, and no aggregator.
            #
            # evidence_kind:
            #   payment      money moved from the family to the org
            #   registration the org confirms the family/child holds a spot
            #   waiver       the family signed something (waiver, policy, forms)
            #   assignment   the org placed the child in a unit (class/bunk/team)
            #   mention      NOT enrollment-grade; only completes kid binding
            # The first four are ENROLLMENT-GRADE: any ONE proves the family tie.
            #
            # kid_name NULL is the DEFAULT and is meaningful: the family uses
            # this org, but no email has ever named which child. Program mail
            # then SHOWS UNLABELED. A name is only ever written from a literal
            # registered-name match — never from a model's guess.
            #
            # user_id = the inbox the evidence arrived in (audit + revoke).
            # household_id = the read key: a co-parent's receipt must inform
            # both digests. Reads union the household; writes stamp both.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS family_ledger (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id           TEXT NOT NULL,
                    household_id      TEXT,
                    org_key           TEXT NOT NULL,
                    org_domain        TEXT,
                    org_name          TEXT,
                    evidence_kind     TEXT NOT NULL,
                    evidence_email_id TEXT,
                    evidence_subject  TEXT,
                    evidence_sender   TEXT,
                    evidence_date     TIMESTAMP,
                    kid_name          TEXT,
                    strength          REAL NOT NULL DEFAULT 1.0,
                    source            TEXT NOT NULL DEFAULT 'scan',
                    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    revoked_at        TIMESTAMP,
                    revoked_reason    TEXT
                )
            """)
            # Idempotency. SQLite treats NULLs as DISTINCT in a UNIQUE
            # constraint, so a table-level UNIQUE would let a re-run duplicate
            # every kid_name-NULL row (the common case). COALESCE in an
            # expression index closes that. Precedent: idx_pending_events_dedup
            # uses the same technique.
            try:
                cursor.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_family_ledger_dedup "
                    "ON family_ledger(user_id, org_key, evidence_kind, "
                    "  COALESCE(evidence_email_id,''), COALESCE(kid_name,''))"
                )
            except Exception as e:
                print(f"[DB Migration] family_ledger dedup index warning: {e}")
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_family_ledger_read "
                "ON family_ledger(household_id, revoked_at)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_family_ledger_user "
                "ON family_ledger(user_id, org_key, revoked_at)"
            )

            # admin_actions audit trail. Every call to a tightly-scoped
            # admin endpoint logs here so we have forensic visibility
            # into who-touched-what when scope expands beyond the
            # founder's own account. Idempotent migration.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS admin_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    action_type TEXT NOT NULL,
                    target_user_id TEXT,
                    target_user_email TEXT,
                    parameters TEXT,
                    result_summary TEXT,
                    rows_affected INTEGER,
                    ip_address TEXT,
                    actor_note TEXT
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_admin_actions_created ON admin_actions(created_at DESC)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_admin_actions_target ON admin_actions(target_user_id, created_at DESC)")

            # ============ LUP (LEARNED USER PATTERNS) ============
            # Replacement for A1 (dismiss-count auto-suppression, killed
            # 2026-05-13 via the dismiss_filter experiment flag). LUP
            # learns the USER, not the SENDER. Architectural rules baked
            # into this table:
            #   - No sender_domain column — patterns operate on item
            #     features only. This is the firewall against A1's
            #     failure mode of silently blocking school senders.
            #   - Promotion is rate-based, not count-based. A pattern
            #     only advances when dismiss rate within the pattern is
            #     meaningfully above the user's overall baseline.
            #   - Default silence: sparse-engagement users get no active
            #     patterns until they have enough click history.
            # See memory/lup_rate_based_promotion.md for the math.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS learned_patterns (
                    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id                  TEXT NOT NULL,
                    feature_type             TEXT NOT NULL,
                    feature_value            TEXT NOT NULL,
                    state                    TEXT NOT NULL DEFAULT 'observed',
                    exposure_count           INTEGER DEFAULT 0,
                    dismiss_count            INTEGER DEFAULT 0,
                    positive_count           INTEGER DEFAULT 0,
                    baseline_dismiss_rate    REAL,
                    net_signal               REAL,
                    first_observed_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    became_candidate_at      TIMESTAMP,
                    became_active_at         TIMESTAMP,
                    revoked_at               TIMESTAMP,
                    revoked_reason           TEXT,
                    last_computed_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, feature_type, feature_value)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_learned_patterns_user_state "
                "ON learned_patterns(user_id, state)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_learned_patterns_recompute "
                "ON learned_patterns(last_computed_at)"
            )

            # learned_score on pending_events / action_items — set at
            # parse time by learned_patterns.score_item(). Renderer uses
            # it to choose visibility tier (≥0.5 above the fold,
            # 0.2-0.5 collapsed, <0.2 behind "Show all today"). Default
            # 0.5 = no pattern effect on this item, rendered normally.
            # activity_type — fixed parser-side taxonomy
            # (chess/sports/fundraising/commerce/medical/etc) enabling
            # cross-user activity-type patterns. Per-user free-text
            # activity keywords stay separate on children.activities.
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN learned_score REAL DEFAULT 0.5")
                print("[DB Migration] Added learned_score column to pending_events")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN activity_type TEXT")
                print("[DB Migration] Added activity_type column to pending_events")
            except sqlite3.OperationalError:
                pass
            # date_authority (2026-06-22): the provenance tier of the row's DATE
            # (3=parent-guide-grounded, 2=confirmation/reschedule, 1=original).
            # Stamped at persist time from the parse breadcrumbs so the entity
            # date-reconciliation can pick the authoritative date when sources
            # disagree. Additive + customer-invisible. Existing rows stay NULL ->
            # read as original(1), NEVER mis-tagged as guide.
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN date_authority INTEGER")
                print("[DB Migration] Added date_authority column to pending_events")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE action_items ADD COLUMN date_authority INTEGER")
                print("[DB Migration] Added date_authority column to action_items")
            except sqlite3.OperationalError:
                pass
            # date_stripped (2026-08-03, UNDATED_EVENT_PERSIST): 1 iff this row
            # was persisted with an EMPTY start_time because a guard stripped a
            # date it could not trust (date_provenance.strip_guessed_dates /
            # demote_implausible_session_dates / claude_parser
            # ._mark_event_date_to_confirm). It is the DISCRIMINATOR that keeps
            # this class apart from the OTHER empty-start_time population:
            # demote_event_dateless() also writes start_time='' and those rows
            # are deliberately out of the week-ahead set. Additive; existing
            # rows read 0, so every gate below is inert until the flag writes a 1.
            try:
                cursor.execute(
                    "ALTER TABLE pending_events ADD COLUMN date_stripped INTEGER DEFAULT 0")
                print("[DB Migration] Added date_stripped column to pending_events")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE action_items ADD COLUMN learned_score REAL DEFAULT 0.5")
                print("[DB Migration] Added learned_score column to action_items")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE action_items ADD COLUMN activity_type TEXT")
                print("[DB Migration] Added activity_type column to action_items")
            except sqlite3.OperationalError:
                pass
            # parent_actionable (2026-07-01, TODO_SURFACE): parser-emitted
            # 1/0 flag. 1 = the recipient parent is the actor and it's a
            # concrete task; 0 = FYI/note/shopping/someone-else's task.
            # NULL on all existing rows (backfilled by
            # /admin/todo/classify-undated). Nothing reads it unless the
            # TODO_SURFACE gate is on for the user, so it populates fleet-wide
            # harmlessly.
            try:
                cursor.execute("ALTER TABLE action_items ADD COLUMN parent_actionable INTEGER")
                print("[DB Migration] Added parent_actionable column to action_items")
            except sqlite3.OperationalError:
                pass

            # priority column on pending_events / action_items — mirrors
            # the parser-emitted `priority: true/false` flag through
            # persistence so the LUP renderer's math protection #1 reads
            # a reliable value on items pulled from pending_events
            # (week-ahead view) where parser dicts were lost. Triple-
            # source protection in score_item already covers urgency=high
            # and deadline-imminent; this is the third path.
            try:
                cursor.execute("ALTER TABLE pending_events ADD COLUMN priority INTEGER DEFAULT 0")
                print("[DB Migration] Added priority column to pending_events")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE action_items ADD COLUMN priority INTEGER DEFAULT 0")
                print("[DB Migration] Added priority column to action_items")
            except sqlite3.OperationalError:
                pass

            # Canonical-item layer (Phase 1, 2026-05-30) — additive identity
            # columns on pending_events + action_items. thread_id (the Gmail
            # thread) + the parser-emitted event_group_id (Phase 2) seed a
            # durable cross-facet identity; canonical_key + canonical_id are
            # written by a later phase. All NULL on existing rows; nothing
            # reads them yet (ships nothing to render).
            for _canon_table in ('pending_events', 'action_items'):
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN thread_id TEXT")
                    print(f"[DB Migration] Added thread_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN event_group_id INTEGER")
                    print(f"[DB Migration] Added event_group_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN canonical_key TEXT")
                    print(f"[DB Migration] Added canonical_key column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass
                try:
                    cursor.execute(f"ALTER TABLE {_canon_table} ADD COLUMN canonical_id TEXT")
                    print(f"[DB Migration] Added canonical_id column to {_canon_table}")
                except sqlite3.OperationalError:
                    pass

            # ============ LUP Phase B.0 — aggregator schema prep ============
            # Six columns added to learned_patterns so Phase B can persist
            # frozen human-readable labels + the evidence triplet that
            # Phase D's Settings copy reads verbatim ("6 dismisses out of
            # 8 events over 21 days") and the two activation timestamps
            # that gate the one-time digest footer.
            #
            # Phase B is capped at Candidate state per the 2026-05-16
            # 3-agent panel review — Active promotion waits for Phase C
            # to land the positive signals (assign, +Calendar). So
            # activated_at + activation_footer_sent_at stay NULL through
            # Phase B; they wire up in Phase C/D.
            #
            # See memory/lup_phase_b_reentry_checkpoint.md.
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN display_label TEXT")
                print("[DB Migration] Added display_label column to learned_patterns")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN evidence_dismisses INTEGER")
                print("[DB Migration] Added evidence_dismisses column to learned_patterns")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN evidence_exposures INTEGER")
                print("[DB Migration] Added evidence_exposures column to learned_patterns")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN evidence_window_days INTEGER")
                print("[DB Migration] Added evidence_window_days column to learned_patterns")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN activated_at TIMESTAMP")
                print("[DB Migration] Added activated_at column to learned_patterns")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE learned_patterns ADD COLUMN activation_footer_sent_at TIMESTAMP")
                print("[DB Migration] Added activation_footer_sent_at column to learned_patterns")
            except sqlite3.OperationalError:
                pass

            # Indexes the Phase B aggregator needs. The exposure JOIN
            # spans pending_events + action_items + dismiss_signals +
            # attribution_corrections per user over a 180-day window.
            # Without these, a power user with thousands of items takes
            # seconds per feature bucket. Engineer panel review flagged.
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_pending_events_user_created "
                "ON pending_events(user_id, created_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_action_items_user_created "
                "ON action_items(user_id, created_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_pending_events_user_activity "
                "ON pending_events(user_id, activity_type)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_action_items_user_activity "
                "ON action_items(user_id, activity_type)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_dismiss_signals_item "
                "ON dismiss_signals(item_kind, item_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_attribution_corrections_item "
                "ON attribution_corrections(item_kind, item_id)"
            )

            # lup_aggregator_runs — Phase B.4 resumability + observability.
            # One row per (run_id, user_id) the nightly aggregator touches.
            # Engineer panel review: without this, partial cron runs either
            # redo work or silently skip the tail. The (user_id,
            # completed_at DESC) index supports the "did this user already
            # complete today?" gate that the paginated B.5 endpoint uses.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS lup_aggregator_runs (
                    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id               TEXT NOT NULL,
                    user_id              TEXT NOT NULL,
                    started_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at         TIMESTAMP,
                    status               TEXT NOT NULL DEFAULT 'in_progress',
                    patterns_observed    INTEGER DEFAULT 0,
                    patterns_candidate   INTEGER DEFAULT 0,
                    patterns_active      INTEGER DEFAULT 0,
                    patterns_revoked     INTEGER DEFAULT 0,
                    items_in_window      INTEGER DEFAULT 0,
                    duration_ms          INTEGER,
                    error                TEXT,
                    UNIQUE(run_id, user_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_lup_runs_user_completed "
                "ON lup_aggregator_runs(user_id, completed_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_lup_runs_run_id "
                "ON lup_aggregator_runs(run_id)"
            )

            # engagement_events — Phase C positive-signal log. Separate
            # from attribution_corrections (which is parser-correction
            # events) because Assign and +Calendar are deliberate user
            # engagement actions, not corrections of parser output. The
            # B.2 aggregator UNIONs this table into the positive-signal
            # set so the same row supports the state machine's "no
            # positive counter-signal" rule.
            #
            # event_type ∈ {'assigned', 'calendar_added', 'email_viewed', 'item_edited'}.
            # 'assigned': user handed an item to a co-parent / caretaker
            #   / grandparent / etc via /on-deck/.../assign. target_value
            #   is the parent_id of the recipient.
            # 'calendar_added': user confirmed an event to their calendar.
            # 'email_viewed': user viewed a referenced email thread.
            # 'item_edited': user edited an action item or event.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS engagement_events (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id      TEXT NOT NULL,
                    item_kind    TEXT NOT NULL,
                    item_id      TEXT NOT NULL,
                    event_type   TEXT NOT NULL,
                    target_value TEXT,
                    source       TEXT,
                    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_engagement_events_item "
                "ON engagement_events(item_kind, item_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_engagement_events_user "
                "ON engagement_events(user_id, created_at DESC)"
            )

            # filtered_items — Phase D.1 audit log. One row per item the
            # LUP renderer dropped from a digest. Phase D.2's Settings
            # "What DailyNest filtered for you this week" surface reads
            # this table. Without it, silent hiding is genuinely silent
            # — which violates the design principle that the user must
            # ALWAYS be able to see what was filtered.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS filtered_items (
                    id                INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id           TEXT NOT NULL,
                    item_kind         TEXT NOT NULL,
                    item_id           TEXT NOT NULL,
                    matched_patterns  TEXT,
                    final_score       REAL,
                    digest_send_id    INTEGER,
                    filtered_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_filtered_items_user "
                "ON filtered_items(user_id, filtered_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_filtered_items_item "
                "ON filtered_items(item_kind, item_id)"
            )
            # Snapshot columns on filtered_items — capture the item's
            # title + source sender at filter time so D.2's Settings
            # audit page can render "we hid X from Y" even if the
            # underlying pending_events/action_items row is later
            # edited or deleted. PM panel review flagged this gap.
            try:
                cursor.execute("ALTER TABLE filtered_items ADD COLUMN item_title_snapshot TEXT")
                print("[DB Migration] Added item_title_snapshot column to filtered_items")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE filtered_items ADD COLUMN source_sender_snapshot TEXT")
                print("[DB Migration] Added source_sender_snapshot column to filtered_items")
            except sqlite3.OperationalError:
                pass

            # digest_state column on digest_history — records WHICH of
            # the 7 framing states a digest was rendered in, so open
            # rates can later be sliced by state ("did Tomorrow-focused
            # PM digests get higher engagement than Today-focused?").
            # Older rows pre-dating the two-state framing have NULL.
            try:
                cursor.execute("ALTER TABLE digest_history ADD COLUMN digest_state TEXT")
                print("[DB Migration] Added digest_state column to digest_history")
            except sqlite3.OperationalError:
                pass  # already exists
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_digest_history_state "
                "ON digest_history(digest_state, sent_at DESC)"
            )

            # resend_message_id on digest_history — captured at send time
            # from the Resend API response. Lets the /webhooks/resend
            # handler match an opened/bounced/complained event to the
            # exact digest it was for. Prior rows are NULL; webhook
            # handler falls back to recipient_email matching for those.
            try:
                cursor.execute("ALTER TABLE digest_history ADD COLUMN resend_message_id TEXT")
                print("[DB Migration] Added resend_message_id column to digest_history")
            except sqlite3.OperationalError:
                pass
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_digest_history_resend "
                "ON digest_history(resend_message_id)"
            )

            # opened_at + opens_count on digest_history — denormalized
            # for fast per-customer last-opened lookup on /admin without
            # joining email_events every render. Webhook handler updates
            # both; first email.opened sets opened_at, subsequent ones
            # bump opens_count.
            try:
                cursor.execute("ALTER TABLE digest_history ADD COLUMN opened_at TIMESTAMP")
                print("[DB Migration] Added opened_at column to digest_history")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE digest_history ADD COLUMN opens_count INTEGER DEFAULT 0")
                print("[DB Migration] Added opens_count column to digest_history")
            except sqlite3.OperationalError:
                pass

            # subject on digest_history — the BASE (unstamped) subject line
            # sent with each digest. Read by _thread_unique_subject's
            # stamp-only-on-repeat logic (founder 2026-07-17: the
            # unconditional "· Jul 17" date stamp read as part of the
            # sentence). Older rows are NULL and simply never match.
            try:
                cursor.execute("ALTER TABLE digest_history ADD COLUMN subject TEXT")
                print("[DB Migration] Added subject column to digest_history")
            except sqlite3.OperationalError:
                pass

            # pending_form_submissions — POST-data preservation across
            # auth re-bounce. When @login_required catches a POST without
            # a valid session, the form data is stashed here keyed by a
            # one-time UUID token. After re-auth, /_replay/<token> reads
            # and replays the POST so the user doesn't lose their form
            # work. 15-minute TTL; auto-cleanup on every successful read.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pending_form_submissions (
                    token TEXT PRIMARY KEY,
                    target_url TEXT NOT NULL,
                    form_data_json TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pending_form_created ON pending_form_submissions(created_at)")

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS households (
                    id TEXT PRIMARY KEY,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    primary_user_id TEXT NOT NULL,
                    billing_tier TEXT NOT NULL DEFAULT 'individual',
                    stripe_subscription_id TEXT,
                    timezone TEXT NOT NULL DEFAULT 'America/New_York',
                    digest_time TEXT NOT NULL DEFAULT '07:00',
                    digest_frequency TEXT NOT NULL DEFAULT 'daily',
                    digest_days TEXT NOT NULL DEFAULT 'everyday',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (primary_user_id) REFERENCES users(id)
                )
            """)

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS household_invites (
                    id TEXT PRIMARY KEY,
                    household_id TEXT NOT NULL,
                    inviter_user_id TEXT NOT NULL,
                    partner_email TEXT NOT NULL,
                    partner_first_name TEXT,
                    token TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    expires_at TIMESTAMP NOT NULL,
                    accepted_at TIMESTAMP,
                    accepted_user_id TEXT,
                    cancelled_at TIMESTAMP,
                    FOREIGN KEY (household_id) REFERENCES households(id),
                    FOREIGN KEY (inviter_user_id) REFERENCES users(id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_household_invites_token ON household_invites(token)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_household_invites_household ON household_invites(household_id)"
            )

            # ============ RADAR ENTITY STORE (Phase 0 rebuild) ============

            # radar_items — one row per real-world thing (event, deadline,
            # dateless to-do). Durable; status tracks lifecycle.
            # kind: 'dated' | 'deadline' | 'dateless'
            # status: 'active' | 'done' | 'dismissed' | 'hidden'
            # kids / facets: JSON lists serialised on write, deserialised on read.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS radar_items (
                    item_id TEXT PRIMARY KEY,
                    household_id TEXT,
                    user_id TEXT REFERENCES users(id),
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    date TEXT,
                    time TEXT,
                    end_date TEXT,
                    kids TEXT,
                    facets TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    status_reason TEXT,
                    category TEXT,
                    description TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_radar_items_user_status "
                "ON radar_items(user_id, status)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_radar_items_household "
                "ON radar_items(household_id)"
            )

            # Migration: radar_items.description (resolver stores the richest
            # parsed description per item — review fix, 2026-06-10).
            try:
                cursor.execute("SELECT description FROM radar_items LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE radar_items ADD COLUMN description TEXT")

            # Migration: radar_items.change_log (supersession + change-surfacing,
            # 2026-06-13). Append-only JSON list of change-trail entries
            # ({field, from, to, source_obs, at}) — never overwritten, history
            # preserved. The brief surfaces recent entries as change flags so a
            # date move / new detail is VISIBLE to the parent.
            try:
                cursor.execute("SELECT change_log FROM radar_items LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE radar_items ADD COLUMN change_log TEXT")

            # Migration: radar_items.org (the school/camp/studio behind the item,
            # 2026-06-21). The match key that lets a dateless context note nest
            # under its real event (org + compatible kid) instead of becoming a
            # standalone "on your plate" row. A strong key is required precisely
            # because the no-match path DROPS (recoverably) — a fuzzy match on a
            # content-dropping path is exactly the failure mode this avoids.
            try:
                cursor.execute("SELECT org FROM radar_items LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute("ALTER TABLE radar_items ADD COLUMN org TEXT")

            # observations — immutable provenance record for a single parsed
            # document (email body, attachment, fetched URL). No UPDATE method
            # — immutability is the contract.
            # doc_ref: 'body' | attachment filename | fetched URL
            # extracted: raw item JSON from the parser
            # spans: verbatim source-text snippets that ground dates/facts
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS observations (
                    obs_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    source_email_id TEXT,
                    doc_ref TEXT,
                    extracted TEXT,
                    spans TEXT,
                    parse_version INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_observations_user "
                "ON observations(user_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_observations_email "
                "ON observations(source_email_id)"
            )

            # obs_links — join table linking an observation to a radar_item,
            # recording how the resolver decided to handle the observation.
            # decision: 'new_item' | 'attach' | 'nest'
            # decided_by: 'deterministic' | 'llm'
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS obs_links (
                    link_id TEXT PRIMARY KEY,
                    obs_id TEXT NOT NULL REFERENCES observations(obs_id),
                    item_id TEXT NOT NULL REFERENCES radar_items(item_id),
                    decision TEXT NOT NULL,
                    confidence REAL,
                    decided_by TEXT,
                    guard_verdict TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_obs_links_item "
                "ON obs_links(item_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_obs_links_obs "
                "ON obs_links(obs_id)"
            )

            # capture_log — one row per email seen by the scanner, recording
            # whether it was captured or dropped and why.
            # verdict: 'captured' | 'dropped'
            #   plus fetch-honesty verdicts (B4, 2026-07-29 — same table, no
            #   schema change): 'metadata_failed' (metadata-fetch loop loss,
            #   exception class in reason), 'body_failed' (body-fetch loop
            #   loss of a classified-kid-related email), 'list_truncated'
            #   (ONE summary row per scan whose listing overran the fetch
            #   cap; gmail_id NULL, reason='listed=N fetched=M'). The
            #   drop-review net queries verdict='dropped' only, so these
            #   never pollute it.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS capture_log (
                    log_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    gmail_id TEXT,
                    sender TEXT,
                    subject TEXT,
                    verdict TEXT NOT NULL,
                    tier TEXT,
                    reason TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_capture_log_user "
                "ON capture_log(user_id, created_at DESC)"
            )

            # scan_dispositions — B1 phase 0 drop-side disposition ledger
            # (2026-08-04). One row per email verdict the scanner reached,
            # INCLUDING drops, for the accounts in
            # weekly_number.CONSENTED_ACCOUNTS only, behind
            # SCAN_DISPOSITIONS_ENABLED (default OFF). APPEND-ONLY by design
            # (B1 amendment B): no upsert, no unique constraint on
            # (user_id, gmail_id) — the scanner's _capture_verdicts is rebuilt
            # per scan, so an upsert would overwrite the ORIGINAL drop reason;
            # query-time takes newest/oldest as needed. 90-day prune rides the
            # write path (log_scan_dispositions_batch).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS scan_dispositions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    gmail_id TEXT,
                    scanned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    disposition TEXT NOT NULL,
                    reason TEXT,
                    tier TEXT,
                    sender TEXT,
                    subject TEXT
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_scan_dispositions_user "
                "ON scan_dispositions(user_id, scanned_at)"
            )

            # render_manifests — B1 phase 1 render manifest (2026-08-04). One
            # row per digest send attempt when RENDER_MANIFEST_ENABLED is on:
            # the operational rows the FINAL html actually carried (rows_json,
            # joined by stable marker key), the conservation counts
            # (dropped_after_emit = emitted-then-legitimately-removed,
            # untraced_rows = html rows nobody recorded — the defect class),
            # and a state_json snapshot (kids, category toggles, tz, household
            # member ids) as the render saw them. status 'sent' rows link to
            # digest_history via digest_history_id; 'held' rows (safety-gate
            # holds) and quiet-start zero-row sends carry NULL there.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS render_manifests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    digest_history_id INTEGER,
                    user_id TEXT NOT NULL,
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    local_date TEXT,
                    rows_json TEXT,
                    state_json TEXT,
                    html_row_count INTEGER DEFAULT 0,
                    manifest_row_count INTEGER DEFAULT 0,
                    dropped_after_emit INTEGER DEFAULT 0,
                    untraced_rows INTEGER DEFAULT 0,
                    conservation_ok INTEGER,
                    status TEXT NOT NULL DEFAULT 'sent'
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_render_manifests_user "
                "ON render_manifests(user_id, local_date)"
            )

            # B1 phase 2a (2026-08-07), two additive columns.
            #   op_row_count — the renderer's OWN body-true operational row
            #     count (_v2_rendered_op_row_count), computed by
            #     _distinct_surviving_row_count after every fold, trim and
            #     re-render. Persisting it turns "did anybody forget to mark a
            #     row producer?" into a STANDING AUTOMATIC ASSERTION:
            #     op_row_count != manifest_row_count means an operational row
            #     producer exists that nobody stamped. That is how the NEXT
            #     unmarked producer gets caught without anyone remembering to
            #     look — schedule-change rows were the last one and they went
            #     unmarked for the whole of phase 1.
            #   tray_json — the hidden-items footer's dict as the send saw it.
            #     The tray is a DB FACT, NOT AN HTML FACT: the footer renders
            #     ONE collapsed summary line plus a signed link, so the
            #     individual hidden items are not in the html at all and
            #     per-item markers would yield exactly zero rows. Stored
            #     OUTSIDE the conservation ledger — a tray entry is not an
            #     html row and must never enter R, F, manifest_row_count or
            #     op_row_count.
            for _col, _decl in (('op_row_count', 'INTEGER'),
                                ('tray_json', 'TEXT')):
                try:
                    cursor.execute(
                        f"SELECT {_col} FROM render_manifests LIMIT 1")
                except sqlite3.OperationalError:
                    try:
                        cursor.execute(
                            f"ALTER TABLE render_manifests ADD COLUMN "
                            f"{_col} {_decl}")
                        print(f"[DB Migration] Added {_col} column to "
                              f"render_manifests")
                    except sqlite3.OperationalError as e:
                        print(f"[DB Migration] Warning ({_col}): {e}")

            # census_bodies — B1 phase 2 corpus (2026-08-07). The parser-ready
            # body of each CAPTURED email, for the accounts in
            # weekly_number.CONSENTED_ACCOUNTS only, behind
            # CENSUS_BODY_CAPTURE_ENABLED (default OFF).
            #
            # Why stored rather than re-fetched: the parser read a SPECIFIC
            # byte string and its failure to extract has to be judged against
            # THAT string. link_fetcher splices live-fetched URL text into the
            # body at scan time, and a re-fetch can return different bytes (or
            # a 404) on exactly the camp-guide mail carrying the densest
            # schedules. Grading different bytes is the mirror error.
            #
            # This stores CUSTOMER EMAIL CONTENT at rest, so the guards are
            # part of the schema contract, not optional: 12,000-char per-row
            # cap (the parser's own max_body_length), 42-day retention pruned
            # on the write path, a total byte budget that REFUSES writes
            # loudly rather than filling the 1 GB Render disk, and
            # UNIQUE(user_id, gmail_id) so a re-scan replaces rather than
            # accumulates. Joins render_manifests / scan_dispositions in the
            # account-deletion cleanup list below.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS census_bodies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    gmail_id TEXT NOT NULL,
                    captured_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    sent_at TEXT,
                    subject TEXT,
                    sender TEXT,
                    body TEXT,
                    body_chars INTEGER,
                    parser_truncated INTEGER DEFAULT 0,
                    UNIQUE(user_id, gmail_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_census_bodies_user "
                "ON census_bodies(user_id, captured_at)"
            )

            # detected_camps — INBOX-BASED camp detection (2026-06-13). One row
            # per (user, sender-domain) we've inferred to be a camp the family is
            # ENROLLED in, derived from their own scanner-seen mail
            # (processed_emails + capture_log), NOT the sparse children.camp
            # settings field. Drives the scanner force-include tier (every future
            # mail from a detected domain is captured) + recall coverage. Never
            # deleted — dismissable via dismissed_at (so a false positive can be
            # parked without losing the audit trail). See camp_detection.py.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS detected_camps (
                    user_id TEXT REFERENCES users(id),
                    domain TEXT NOT NULL,
                    camp_name TEXT,
                    confidence REAL,
                    signals TEXT,
                    first_seen TIMESTAMP,
                    last_seen TIMESTAMP,
                    email_count INTEGER DEFAULT 0,
                    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    dismissed_at TIMESTAMP,
                    PRIMARY KEY (user_id, domain)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_detected_camps_user "
                "ON detected_camps(user_id, dismissed_at)"
            )

            # radar_run_snapshots — one row per digest run, holding the
            # structured JSON export (eval Digest shape, see radar_export.py)
            # of the items that went into that send. Founder-inspectable via
            # GET /admin/radar/snapshot. Pruned to the newest 30 per user on
            # every insert.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS radar_run_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    user_id TEXT REFERENCES users(id),
                    user_email TEXT,
                    digest_json TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_radar_run_snapshots_email "
                "ON radar_run_snapshots(user_email, created_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_radar_run_snapshots_user "
                "ON radar_run_snapshots(user_id, created_at DESC)"
            )

            # code_test_sends — durable exactly-once claims for the
            # code-queued founder/test-bed validation sends
            # (code_test_sends.py). One row per processed send_key.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS code_test_sends (
                    send_key TEXT PRIMARY KEY,
                    email TEXT,
                    done_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # radar_compare_results — one row per account per daily
            # old-vs-new comparator run (radar_comparator.py, joins the
            # Spot-Check QA email). result_json is the per-account result
            # dict (matched/missing/extra/... + titles) so week-over-week
            # trend is queryable. Tiny by design (~5 rows/day).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS radar_compare_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    user_email TEXT NOT NULL,
                    result_json TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_radar_compare_results_email "
                "ON radar_compare_results(user_email, created_at DESC)"
            )

            # Pre-send digest safety gate (digest_safety_gate.py,
            # 2026-06-11). One row per held digest (status='held' ->
            # 'released' | 'released_auto' | 'expired') PLUS throttle-marker
            # rows for send+alert verdicts (status='alerted', no html).
            # html/subject/text_body snapshot the EXACT base render so the
            # founder's one-click RELEASE sends what was held, byte for byte.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS held_digests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT REFERENCES users(id),
                    user_email TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    reasons TEXT,
                    html TEXT,
                    subject TEXT,
                    text_body TEXT,
                    recipients TEXT,
                    status TEXT DEFAULT 'held',
                    rerun_attempted_at TIMESTAMP,
                    rerun_attempted_commit TEXT,
                    reminder_sent_at TIMESTAMP,
                    released_at TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_held_digests_status "
                "ON held_digests(status, created_at DESC)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_held_digests_user "
                "ON held_digests(user_id, status, created_at DESC)"
            )

            # Pre-send quality events (presend-quality system, 2026-06-19): one
            # row per quality event so the daily 'digest health' section can
            # aggregate a week-over-week trend (sent / held / auto_fixed /
            # hidden / flagged) instead of firing per-incident alerts. kind is
            # the event class; detail is the fix name / finding type / reason;
            # severity is set for flagged/held. Append-only; never user-facing.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS digest_quality_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT,
                    user_email TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    kind TEXT NOT NULL,
                    detail TEXT,
                    severity TEXT
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_quality_events_day "
                "ON digest_quality_events(created_at, kind)"
            )

            # qa_findings — durable per-digest QA findings (digest_qa.py,
            # 2026-07-07). run_digest_qa computes findings in memory, emails a
            # capped display (_SECTION_CAP), and USED to discard the rest — the
            # '...and N more' beyond the cap existed only in the sent email and
            # the overnight fixer agent had no durable worklist. Every finding
            # from every run is INSERTed here (all, not just the rendered ones)
            # so agents can pull the full list via /admin/qa/findings. Additive
            # telemetry: append-only, never user-facing, never blocks a send.
            # bucket: 'novel' | 'known' | 'most_important'. digest_date is the
            # sampled digest's sent-date label ('Jun 10'); severity may be NULL.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS qa_findings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_date TEXT NOT NULL,
                    user_email TEXT,
                    bucket TEXT,
                    severity TEXT,
                    check_id TEXT,
                    message TEXT,
                    digest_date TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_qa_findings_run_date "
                "ON qa_findings(run_date, bucket)"
            )

            # Migration: record WHICH build attempted a hold's auto-rerun, so
            # the stale-hold sweep can re-arm ONE more rerun after a new
            # deploy (loop-safe per commit). 2026-06-11: 3 held digests sat
            # dead until 48h expiry because the rerun was one-shot forever.
            try:
                cursor.execute(
                    "SELECT rerun_attempted_commit FROM held_digests LIMIT 1")
            except Exception:
                try:
                    cursor.execute(
                        "ALTER TABLE held_digests "
                        "ADD COLUMN rerun_attempted_commit TEXT")
                    conn.commit()
                    print("[DB Migration] Added rerun_attempted_commit "
                          "column to held_digests")
                except Exception as e:
                    print(f"[DB Migration] Warning (rerun_attempted_commit): {e}")

            # Resolved-follow-up tracker (2026-07-07, hold-alert race): stamps
            # when the ONE 'Resolved itself' founder follow-up went out for a
            # hold that released within ~30 min after its STILL-HELD reminder,
            # so it sends at most once. Idempotent add.
            try:
                cursor.execute(
                    "SELECT resolved_followup_sent_at FROM held_digests LIMIT 1")
            except Exception:
                try:
                    cursor.execute(
                        "ALTER TABLE held_digests "
                        "ADD COLUMN resolved_followup_sent_at TIMESTAMP")
                    conn.commit()
                    print("[DB Migration] Added resolved_followup_sent_at "
                          "column to held_digests")
                except Exception as e:
                    print(f"[DB Migration] Warning (resolved_followup_sent_at): {e}")

            # ============ Persistent entity store (foundation slice) ============
            # SHADOW build for the 2026-06-21 design review. One row per
            # real-world event/task that ACCUMULATES facts across the many
            # emails that mention it, with a STABLE id that outlives a single
            # parse run. The root cause of the recurring digest defects is that
            # the live pipeline resolves/attributes/judges at RENDER time, in
            # memory, per-email, and throws it away nightly (see
            # docs/DIGEST_QUALITY_MACRO_2026-06-07.md Part 2/3). This table is
            # the persistent layer that fixes that — but ONLY populated in
            # shadow for now (gated by ENTITY_STORE_SHADOW, default OFF). The
            # live render still reads pending_events/action_items unchanged;
            # nothing reads event_entities yet.
            #
            # Linkage back to the per-email rows reuses the canonical_id /
            # canonical_key columns that were provisioned on pending_events +
            # action_items on 2026-05-30 ("written by a later phase ... nothing
            # reads them yet") — this IS that later phase. canonical_id holds
            # the FK to event_entities.entity_id; canonical_key holds the
            # human-readable deterministic block key for audit.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS event_entities (
                    entity_id        TEXT PRIMARY KEY,
                    user_id          TEXT NOT NULL,
                    household_id     TEXT,
                    -- Accumulated facts. These are the union/consensus across
                    -- every mention; a later phase layers attribution +
                    -- judgment on top. For the foundation slice we store the
                    -- best-known value (richest title, resolved date, unioned
                    -- kids) and the provenance to recompute it.
                    title            TEXT,
                    entity_kind      TEXT NOT NULL DEFAULT 'event',  -- 'event' | 'task'
                    event_date       TEXT,          -- resolved YYYY-MM-DD (or NULL/undated)
                    org_domain       TEXT,          -- sender domain = org/venue proxy
                    kids             TEXT,          -- JSON array of kid labels seen
                    activity_type    TEXT,
                    block_key        TEXT,          -- deterministic linkage key (date|org|kidset)
                    source_email_ids TEXT,          -- JSON array — provenance
                    mention_count    INTEGER NOT NULL DEFAULT 0,
                    first_seen       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_seen        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_event_entities_user "
                "ON event_entities(user_id, entity_kind)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_event_entities_blockkey "
                "ON event_entities(user_id, entity_kind, block_key)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_event_entities_date "
                "ON event_entities(user_id, event_date)"
            )
            # Link table: one row per (per-email row -> entity) edge. We keep an
            # explicit link table IN ADDITION to the canonical_id back-pointer so
            # the comparison tool can show the full many-to-one mapping (which
            # rows collapsed into which entity) without mutating any live row if
            # we ever want to. canonical_id on the source row is the fast path;
            # this table is the auditable ledger.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS entity_links (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_id     TEXT NOT NULL,
                    user_id       TEXT NOT NULL,
                    item_kind     TEXT NOT NULL,   -- 'event' | 'action'
                    item_id       TEXT NOT NULL,   -- pending_events.event_id / action_items.item_id
                    linked_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(item_kind, item_id)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_entity_links_entity "
                "ON entity_links(entity_id)"
            )

            # ============ SMS (right-moment text channel) ============
            # All SMS behavior ships dark behind SMS_ENABLED (default OFF).
            # These tables exist so the setup/opt-out/logging machinery is
            # ready when the founder-phone pilot flips on. No rows are written
            # until an admin endpoint or the inbound webhook is actually hit.

            # Per-phone opt-out ledger. STOP/UNSUBSCRIBE inbound writes here;
            # send_sms consults it before every send (fail-closed on opt-out).
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sms_optouts (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone      TEXT NOT NULL,
                    user_id    TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(phone)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sms_optouts_phone "
                "ON sms_optouts(phone)"
            )

            # Message log. PRIVACY: we store only the last 4 digits of the
            # phone and a 40-char body preview, never the full number or body.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sms_log (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    direction    TEXT NOT NULL,   -- 'outbound' | 'inbound'
                    phone_last4  TEXT,
                    body_preview TEXT,
                    status       TEXT,
                    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sms_log_created "
                "ON sms_log(created_at)"
            )

            # Right-moment SMS idempotency (SMS PRD 3.3). One row per
            # (user, user-local date, purpose): the tick INSERTs a claim
            # BEFORE sending, so a catch-up/second tick the same evening
            # finds the row and no-ops. This table IS the one-per-day cap.
            # sms_log stays privacy-scoped and is NOT the idempotency
            # mechanism. status: 'claimed' -> 'sent' (or 'failed').
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sms_moments (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    TEXT NOT NULL REFERENCES users(id),
                    local_date TEXT NOT NULL,   -- YYYY-MM-DD in the user's tz
                    purpose    TEXT NOT NULL,   -- 'right_moment'
                    item_keys  TEXT,            -- JSON list of item ids sent about
                    status     TEXT NOT NULL DEFAULT 'claimed',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    sent_at    TIMESTAMP,
                    UNIQUE(user_id, local_date, purpose)
                )
            """)

            # Inbound-SMS confirm-before-add hold (SMS inbound Phase 1). When a
            # parent texts us something we're NOT confident enough to auto-add
            # (dateless items, a question, thin OCR), we persist NOTHING to the
            # digest and instead park the parsed payload here keyed by the
            # Twilio MessageSid, then ask "Want me to add this? Reply YES". A
            # plain YES from that number commits the newest un-consumed pending
            # payload via the same ingest path. Rows expire 48h after creation
            # (checked at read time; a daily sweep is nice-to-have, not needed
            # for correctness). status: 'pending' -> 'consumed'. No wrong-date
            # risk: the held payload is committed verbatim, dates never re-inferred.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sms_pending_confirms (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_sid TEXT NOT NULL,
                    user_id     TEXT NOT NULL,
                    owner_uid   TEXT NOT NULL,
                    payload     TEXT NOT NULL,   -- JSON: the parsed events/actions to commit
                    status      TEXT NOT NULL DEFAULT 'pending',  -- 'pending' | 'consumed'
                    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    consumed_at TIMESTAMP,
                    UNIQUE(message_sid)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_sms_pending_user_status "
                "ON sms_pending_confirms(user_id, status, created_at)"
            )

            # Future pilot columns on users. Nullable; unused until the
            # per-user pilot ships. phone is E.164; sms_opted_in_at records
            # explicit web-form consent for toll-free verification records.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN phone TEXT")
            except sqlite3.OperationalError:
                pass  # Column already exists
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN sms_opted_in_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists
            # Dedupe mark for the one-shot 'Join the SMS Beta' announcement
            # (scripts/send_sms_beta_announcement.py) — re-runs never
            # double-send.
            try:
                cursor.execute("ALTER TABLE users ADD COLUMN sms_beta_announce_sent_at TIMESTAMP")
            except sqlite3.OperationalError:
                pass  # Column already exists

            # Judge VERDICT CACHE (2026-07-30, cost lever). Exact-input reuse
            # of the judgment layer's raw model response — key is a sha256 of
            # (schema | model | prompt-version | full user message), so any
            # prompt edit or item/roster change is a different key. Behind the
            # default-OFF JUDGE_VERDICT_CACHE_ENABLED env flag; the table
            # existing changes nothing on its own.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS judge_verdict_cache (
                    input_hash     TEXT PRIMARY KEY,
                    model          TEXT NOT NULL DEFAULT '',
                    prompt_version TEXT NOT NULL DEFAULT '',
                    raw_response   TEXT NOT NULL,
                    verdict_json   TEXT,
                    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_judge_verdict_cache_created "
                "ON judge_verdict_cache(created_at)"
            )
            # Judge HAIKU SHADOW results (2026-07-30, measurement only). One
            # row per sampled shadow comparison: the Sonnet verdict that was
            # ACTUALLY used vs what the shadow model would have said. Read by
            # /admin/judge-shadow/report; written only when the default-OFF
            # JUDGE_HAIKU_SHADOW_ENABLED env flag is on. Never consulted by
            # the render path.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS judge_shadow_results (
                    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                    input_hash          TEXT NOT NULL,
                    user_id             TEXT,
                    sonnet_model        TEXT,
                    shadow_model        TEXT,
                    sonnet_verdict      TEXT,
                    shadow_verdict      TEXT,
                    agree               INTEGER,
                    disagreement_detail TEXT,
                    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_judge_shadow_created "
                "ON judge_shadow_results(created_at)"
            )

            # CONNECT TOKENS (2026-07-31, email-first signup foundation). One
            # row per "connect your Gmail" link we mail to a parent. The raw
            # token is returned to the caller ONCE at mint time and never
            # stored: this table holds only its sha256, so a DB dump, a
            # backup, or an admin page can never yield a working link.
            #
            # consumed_at is stamped by the ATTACH (the OAuth callback), not
            # by the GET — Gmail and Apple Mail prefetch links to build
            # previews, and a one-shot GET would be burned before the parent
            # ever taps it. revoked_at is stamped for every prior token when a
            # new one is minted, so only the newest link works.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS connect_tokens (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id     TEXT NOT NULL,
                    token_hash  TEXT NOT NULL UNIQUE,
                    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    expires_at  TIMESTAMP,
                    consumed_at TIMESTAMP,
                    revoked_at  TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_connect_tokens_user "
                "ON connect_tokens(user_id, created_at)"
            )

            # School calendar spine (2026-08-15). School-scoped, shared
            # across every family at that school. SQLite source of truth;
            # Alembic 0032 mirrors this into Postgres.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS school_calendars (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    school_key TEXT NOT NULL UNIQUE,
                    school_name TEXT,
                    feed_url TEXT,
                    source TEXT,
                    status TEXT,
                    last_fetched_at TIMESTAMP,
                    last_error TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS school_calendar_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    calendar_id INTEGER NOT NULL,
                    date TEXT NOT NULL,
                    end_date TEXT,
                    title TEXT NOT NULL,
                    kind TEXT,
                    raw_uid TEXT,
                    UNIQUE(calendar_id, date, title)
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_cal_events_cal_date "
                "ON school_calendar_events(calendar_id, date)"
            )
            # Gap D (2026-08-15 addendum): once-per-user-per-school
            # announcement stamp + change history so refresh can diff
            # instead of blind-upserting. Alembic 0033 mirrors Postgres.
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS school_calendar_announcements (
                    user_id TEXT NOT NULL,
                    calendar_id INTEGER NOT NULL,
                    announced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(user_id, calendar_id)
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS school_calendar_changes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    calendar_id INTEGER NOT NULL,
                    date TEXT,
                    old_date TEXT,
                    title TEXT,
                    change TEXT,
                    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    reported_at TIMESTAMP
                )
            """)
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_school_cal_changes_cal "
                "ON school_calendar_changes(calendar_id, reported_at)"
            )

            conn.commit()

        # One-shot backfill — idempotent, only acts on rows with NULL
        # household_id. Runs every boot so existing deployments pick it up
        # automatically; on an empty db it's a no-op.
        self.backfill_households()

        # One-shot school-name normalization — idempotent, rewrites every
        # children.school cell through normalize_school_name(). Rows already
        # canonical are no-ops; variant strings (Neha Ruch 2026-05-28:
        # "ECFS" / "Ethical Culture" / "ethical culture fieldston" all map
        # to "Ethical Culture Fieldston School") get rewritten so the
        # multi-kid-same-school logic works.
        self.normalize_school_names()

        # Repair households whose schedule drifted from their primary user's
        # (timezone/time set in onboarding but never propagated to the
        # household row the scheduler reads). Idempotent; no-op once synced.
        self.backfill_household_schedules()

        # One-shot: convert legacy children.camp (set before typed programs
        # existed) into program rows so the new Settings/Onboarding UI shows
        # them and an edit-save can't silently wipe the camp. Idempotent.
        self.backfill_child_programs_from_camp()

    # ============ USER MANAGEMENT ============

    def create_user(self, email: str, google_id: str, display_name: str = None,
                    signup_cohort: str = None,
                    utm_source: str = None, utm_medium: str = None,
                    utm_campaign: str = None, utm_content: str = None,
                    landing_path: str = None, referer_url: str = None) -> str:
        """Create a new user and return their ID.

        Acquisition attribution params (utm_*, landing_path, referer_url)
        captured at landing-page time and passed through here so paid
        cohorts can be tracked without external analytics. All optional;
        organic signups get NULLs.
        """
        user_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO users
                   (id, email, google_id, display_name, signup_cohort,
                    utm_source, utm_medium, utm_campaign, utm_content,
                    landing_path, referer_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, email, google_id, display_name, signup_cohort,
                 utm_source, utm_medium, utm_campaign, utm_content,
                 landing_path, referer_url)
            )

        # Auto-create a 1-person household so the post-deploy signup path
        # has correct household state from day one (mirrors backfill_households
        # for existing users). Without this, new signups land with
        # household_id = NULL and the "Add another inbox" flow returns
        # {'error': 'no_household'} as a raw JSON page until the next process
        # restart re-runs the auto-backfill.
        try:
            hh_id = self.insert_household(
                primary_user_id=user_id,
                billing_tier='individual',
                stripe_subscription_id=None,
                timezone='America/New_York',
                digest_time='07:00',
                digest_frequency='daily',
                digest_days='everyday',
            )
            with self._connection() as conn:
                conn.execute(
                    "UPDATE users SET household_id = ?, role = 'primary' WHERE id = ?",
                    (hh_id, user_id),
                )
        except Exception as e:
            # Defensive: if household creation fails, the user row still
            # exists and the next _init_db() backfill will catch them.
            import logging
            logging.exception(
                "create_user: failed to auto-create household for %s: %s",
                user_id, e,
            )

        return user_id

    def get_user(self, user_id: str) -> Optional[Dict]:
        """Get a user by ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get a user by email."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE email = ?", (email,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_phone(self, phone: str) -> Optional[Dict]:
        """Get a user by their verified E.164 phone (exact match). Feeds inbound
        SMS sender-matching: only a number stored on a users row can be a known
        sender. Does NOT check the consent stamp — the caller enforces
        sms_opted_in_at so an unknown-but-stored number still can't be texted
        back without consent. Returns None on empty input or no match."""
        phone = (phone or '').strip()
        if not phone:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE phone = ?", (phone,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_google_id(self, google_id: str) -> Optional[Dict]:
        """Get a user by Google ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE google_id = ?", (google_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_user(self, user_id: str, **kwargs) -> bool:
        """Update user fields. Returns True if a row was actually updated."""
        allowed_fields = ['display_name', 'digest_time', 'timezone', 'onboarding_complete', 'is_active', 'last_login', 'digest_frequency', 'digest_days', 'grandfathered', 'trial_ends_at', 'saturday_recap_enabled', 'seen_first_saturday_recap', 'first_assign_nudge_seen_at', 'partner_nudge_dismissed_at', 'explainer_dismissed_at', 'household_id', 'role', 'invited_by_user_id', 'invite_accepted_at', 'partner_announcement_dismissed_at', 'kids_nudge_dismissed_at', 'camp_nudge_dismissed_at', 'phone', 'sms_opted_in_at', 'onboarding_completed_at']
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return False

        set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
        values = list(updates.values()) + [user_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = ?", values)
            return cursor.rowcount > 0

    def set_oneshot_live(self, user_id: str) -> bool:
        """Promote this account onto Digest 2.0. Next send uses the new engine."""
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET oneshot_live_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def clear_oneshot_live(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET oneshot_live_at = NULL WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def set_oneshot_blocked(self, user_id: str, reason: str = None) -> bool:
        """Park this account on the old briefing. Beats allowlist and fleet."""
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET oneshot_blocked_at = CURRENT_TIMESTAMP, "
                "oneshot_blocked_reason = ?, oneshot_live_at = NULL "
                "WHERE id = ?",
                ((reason or '')[:500], user_id),
            )
            return cursor.rowcount > 0

    def clear_oneshot_blocked(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET oneshot_blocked_at = NULL, "
                "oneshot_blocked_reason = NULL WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def record_oneshot_grade(self, user_id: str, email: str, verdict: str,
                             grade: dict = None) -> int:
        """Append a cutover grade and stamp the latest verdict on users."""
        grade = grade or {}
        missed = grade.get('missed') or []
        titles = [m.get('title') for m in missed if isinstance(m, dict)]
        classes = grade.get('check_classes') or {}
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO oneshot_cutover_grades "
                "(user_id, email, verdict, pipeline_events, oneshot_events, "
                " missed_kid_titles, check_classes, error, detail, promoted) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                (
                    user_id, email, verdict,
                    int(grade.get('pipeline_events') or 0),
                    int(grade.get('oneshot_events') or 0),
                    json.dumps(titles)[:4000],
                    json.dumps(classes)[:1000],
                    (grade.get('error') or '')[:500] or None,
                    json.dumps(grade, default=str)[:8000],
                ),
            )
            row_id = cursor.lastrowid
            cursor.execute(
                "UPDATE users SET oneshot_graded_at = CURRENT_TIMESTAMP, "
                "oneshot_grade = ? WHERE id = ?",
                (verdict, user_id),
            )
            return row_id

    def mark_oneshot_grade_promoted(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE oneshot_cutover_grades SET promoted = 1 "
                "WHERE id = ("
                "  SELECT id FROM oneshot_cutover_grades "
                "   WHERE user_id = ? ORDER BY graded_at DESC, id DESC "
                "   LIMIT 1)",
                (user_id,),
            )
            return cursor.rowcount > 0

    def get_latest_oneshot_grade(self, user_id: str) -> Optional[Dict]:
        if not user_id:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM oneshot_cutover_grades "
                "WHERE user_id = ? ORDER BY graded_at DESC, id DESC LIMIT 1",
                (user_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_oneshot_cutover_state(self) -> Optional[Dict]:
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM oneshot_cutover_state WHERE id = 1")
            row = cursor.fetchone()
            return dict(row) if row else {}

    def _upsert_oneshot_cutover_state(self, **fields) -> bool:
        from datetime import timezone
        cols = {k: v for k, v in fields.items() if k in (
            'halted_at', 'halt_reason', 'last_wave_at', 'last_report_at')}
        cols['updated_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO oneshot_cutover_state (id) VALUES (1)")
            sets = ', '.join(f'{k} = ?' for k in cols)
            cursor.execute(
                f"UPDATE oneshot_cutover_state SET {sets} WHERE id = 1",
                list(cols.values()),
            )
            return cursor.rowcount > 0

    def set_oneshot_cutover_halt(self, reason: str = None) -> bool:
        from datetime import timezone
        return self._upsert_oneshot_cutover_state(
            halted_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
            halt_reason=(reason or '')[:500],
        )

    def clear_oneshot_cutover_halt(self) -> bool:
        return self._upsert_oneshot_cutover_state(
            halted_at=None, halt_reason=None)

    def stamp_oneshot_cutover_wave(self) -> bool:
        from datetime import timezone
        now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        return self._upsert_oneshot_cutover_state(
            last_wave_at=now, last_report_at=now)

    def attach_google_identity(self, user_id: str, google_id: str) -> bool:
        """Bind a Google account to a DailyNest account that doesn't have one.

        Deliberately NOT part of update_user's allowed_fields: identity is not
        an ordinary editable column, and a general-purpose setter would let any
        future caller repoint an account at a different Google account by
        accident. This is the one door, and it is guarded twice.

        The WHERE clause refuses to overwrite a real, DIFFERENT google_id, so
        even a caller that skipped the callback's guards cannot move an
        account's identity. Re-attaching the SAME google_id succeeds (a
        reconnect is idempotent). The column's UNIQUE constraint is the second
        guard: attaching a google_id that already belongs to another account
        raises, and is reported here as a refusal rather than a crash.

        Returns True only if the account now carries this google_id.
        """
        if not user_id or not google_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users "
                    "   SET google_id = ?, last_login = CURRENT_TIMESTAMP "
                    " WHERE id = ? "
                    "   AND (google_id IS NULL OR google_id = '' "
                    "        OR google_id LIKE 'pending:%' OR google_id = ?)",
                    (google_id, user_id, google_id),
                )
                return cursor.rowcount > 0
        except sqlite3.IntegrityError as e:
            # UNIQUE(google_id): another account claimed it between the
            # callback's guard and this write.
            print(f"[DB] attach_google_identity refused for {user_id}: {e}")
            return False

    def claim_first_digest(self, user_id: str) -> bool:
        """Atomically claim the one-time post-onboarding first-digest fire.

        Returns True for exactly ONE caller per user: the UPDATE only matches
        a row whose first_digest_started_at is still NULL, and SQLite executes
        it atomically, so simultaneous fires (OAuth double-callback, onboarding
        double-submit, onboarding+billing overlap) can never both win. Every
        automatic first-digest path must gate on this; a False return means
        someone else already claimed it — skip silently.

        What the claim covers depends on FIRST_DIGEST_ON_SCHEDULE_ENABLED
        (first-touch redesign, 2026-08-04): flag OFF, it claims one backfill
        + one founder new-signup alert + one instant first-digest send; flag
        ON, there is no instant send, so it claims exactly one 30-day
        backfill + one founder alert (the first real digest then goes out
        with the next scheduled run, gated on backfill completion in
        main.run_digest_for_household).

        Manual / admin "Send Digest Now" does NOT go through this — it's a
        deliberate re-send and must always be allowed.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET first_digest_started_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND first_digest_started_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    def release_first_digest(self, user_id: str) -> bool:
        """Release a first-digest claim (set first_digest_started_at back to
        NULL) after a permanent send failure, so a later trigger or a manual
        re-send can re-attempt. Returns True if a row was updated.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET first_digest_started_at = NULL WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def claim_signup_confirmation_email(self, user_id: str) -> bool:
        """Atomically claim the one-time post-payment confirmation email.

        Returns True for exactly ONE caller per user, same mechanism as
        claim_first_digest: the UPDATE only matches a row whose
        signup_confirmation_email_sent_at is still NULL. A read-then-write
        check would not be enough here, because the trigger is a page the
        customer can refresh and a Stripe webhook can re-drive.

        Claim-before-send, deliberately: a duplicate purchase confirmation is
        worse than a missed one, and every send path is best-effort anyway.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET signup_confirmation_email_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND signup_confirmation_email_sent_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    def claim_quiet_start_email(self, user_id: str) -> bool:
        """Atomically claim the one-time quiet-start email (the one that
        replaces an EMPTY first briefing).

        Same mechanism as claim_signup_confirmation_email. This one matters
        more than most: the quiet-start path deliberately writes no
        digest_history row, so "has she had a digest yet" stays False until a
        real one ships. Without this claim, every empty run for the next
        several days would re-send it.

        Claim-before-send: a second copy of "nothing needs you yet" is worse
        than none, and the fallback when the claim is already taken is the
        ordinary quiet digest, which is a perfectly good email.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET quiet_start_email_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND quiet_start_email_sent_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    def mark_roster_confirmed(self, user_id: str) -> bool:
        """Stamp users.roster_confirmed_at to NOW when the parent
        explicitly confirms their kid roster is complete during
        onboarding.

        Semantic (after the 2026-05-18 v2 iteration):
          - NULL  = unconfirmed. User hasn't visited /onboard/children
            yet, OR clicked the skip link, OR somehow POSTed without
            the checkbox. Discovery / discovered_kids prompts should
            stay liberal because we genuinely don't know the parent's
            roster state.
          - timestamp = confirmed. The parent affirmatively ticked
            "I've added all my kids" and clicked Continue. Covers
            BOTH non-empty rosters (the common case) AND explicitly
            empty rosters (a parent setting up for someone else, or a
            household with no school-age kids on this account).
            Either way, the signal is "the parent has actively told
            us this is their roster state." Downstream Discovery can
            treat any post-confirmation new-name surfacing as a
            higher-confidence "is this your kid?" candidate.

        Idempotent — repeat calls overwrite with a fresh timestamp
        (refreshing during a re-onboard is semantically correct).
        Returns True when a row was updated.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET roster_confirmed_at = CURRENT_TIMESTAMP WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def unmark_roster_confirmed(self, user_id: str) -> bool:
        """Clear users.roster_confirmed_at — used when a parent clicks
        "Mark incomplete" in Settings → Children to re-open the louder
        discovery state (e.g. they had a new baby and want the system
        to prompt them again). Inverse of mark_roster_confirmed.
        """
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET roster_confirmed_at = NULL WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def _promote_household_member(self, cursor, household_id: str,
                                   new_primary_user_id: str):
        """Repoint households.primary_user_id + flip role after the incumbent
        primary leaves a paired household (via delete_user) or is found
        missing entirely (via repair_orphaned_household). One code path for
        "a household's primary changes hands" so delete_user and the
        orphan-repair tool can't drift — see CLAUDE.md's household model and
        docs/handoffs/POSTGRES_MIGRATION_PLAN.md's MUST-FIX-BEFORE-CUTOVER
        household writeup for the product decision behind this shape.
        """
        cursor.execute(
            "UPDATE households SET primary_user_id = ? WHERE id = ?",
            (new_primary_user_id, household_id))
        cursor.execute(
            "UPDATE users SET role = 'primary' WHERE id = ?",
            (new_primary_user_id,))

    # Tables with a plain `user_id` column — single source of truth shared
    # by delete_user() (sweeps by user_id on account deletion) and
    # find_orphaned_user_refs() / cleanup_orphaned_user_refs() (the
    # backfill scan for rows left behind by the incomplete pre-2026-08-03
    # version of delete_user). A table with a user_id column belongs in
    # this ONE list — don't add it separately to either method.
    USER_ID_CLEANUP_TABLES = [
        'watched_senders',
        'digest_recipients',
        'children',
        'digest_jobs',
        'digest_history',
        'pending_events',
        'action_items',
        'processed_emails',
        'child_history',
        'scan_jobs',
        'content_categories',
        'user_drips',
        'user_tokens',
        'learned_senders',
        'discovered_kids',
        'extracted_entities',
        'kid_profiles',
        'class_life_history',
        # --- added 2026-08-03 orphan-cleanup completeness pass ---
        'blocked_senders',
        'blocked_domains',
        'pdf_retry_queue',
        'camp_backfill_queue',
        'discovery_telemetry',
        'email_events',
        'affordance_clicks',
        'claude_calls',
        'digest_parents',
        'item_assignments',
        'onboarding_step_events',
        'dismiss_signals',
        'editor_actions',
        'attribution_corrections',
        'classification_outcomes',
        'sender_kid_bindings',
        'sender_kid_signals',
        'family_ledger',
        'learned_patterns',
        'lup_aggregator_runs',
        'engagement_events',
        'filtered_items',
        'radar_items',
        'observations',
        'capture_log',
        'detected_camps',
        'radar_run_snapshots',
        'held_digests',
        'event_entities',
        'entity_links',
        'sms_optouts',
        'sms_moments',
        'connect_tokens',
        'judge_shadow_results',
        # --- added 2026-08-04 B1 pre-flip cleanup gap (render_manifest rows
        # persist title/child/source_email_id per row; scan_dispositions
        # persists sender/subject) ---
        'render_manifests',
        # School-calendar assurance stamps (0033). The CALENDAR itself is
        # school-scoped and shared, so it must survive — only this
        # per-user "already announced" row belongs to the deleted user.
        'school_calendar_announcements',
        'scan_dispositions',
        # --- added 2026-08-07 B1 phase 2a. census_bodies stores the parser-
        # ready BODY of captured mail, which is the most sensitive thing this
        # product retains; it must leave with the account. ---
        'census_bodies',
        # --- added 2026-08-13 CRM money-protection send log ---
        'lifecycle_sends',
    ]

    def delete_user(self, user_id: str) -> bool:
        """Delete a user and all associated data across every table, in a single transaction.

        Returns True if the user row was deleted. Skips tables that don't exist
        (logs a warning) so this is safe across schema drift.

        Household handling (2026-07-26 fix — see docs/handoffs/
        POSTGRES_MIGRATION_PLAN.md's MUST-FIX-BEFORE-CUTOVER writeup for the
        incident this closes): households.primary_user_id is NOT NULL
        REFERENCES users(id) with no ON DELETE clause, and every signed-up
        user has a household.

        Handles every household row where THIS user is the recorded
        primary — not just their current households.household_id — because
        _handle_pair_callback (auth.py) calls create_user() for a new
        partner (auto-creating a solo household with them as primary) and
        THEN immediately repoints their household_id into the inviter's
        shared household, abandoning that solo household as a still-extant,
        never-cleaned-up row. Every invited partner in production carries
        one of these today. Iterating "every household I'm primary of"
        catches both their real current household AND any such abandoned
        one in a single pass, without needing a separate fix to the pairing
        flow.

        Per household: if another ACTIVE member still points their
        household_id at it, that's a live paired household — NEVER delete
        it, promote that member to primary so households.primary_user_id
        stays valid. Otherwise (solo, or an abandoned orphan with no real
        members) — delete the household row; it's an empty container
        either way. Billing is DELIBERATELY untouched here —
        cancel_subscription_on_account_delete (billing.py) already alerts
        the founder to review the tier by hand when a paired household
        loses a member; auto-reverting billing_tier here would race ahead
        of that manual review.

        Also cancels any still-open household_invites this user sent as
        inviter (2026-07-31 — see admin_delete_user / repair_orphaned_household
        for the sibling fix to the SAME class: this route WAS already the
        canonical delete path via /account/delete, but /admin/delete-user
        had its own separate, hand-rolled deletion block that never called
        this method at all — the actual production gap this closes).

        ORPHAN-CLEANUP COMPLETENESS (2026-08-03): this list was 18 tables
        against a schema of 74+; an exhaustive pass over every
        CREATE TABLE in _init_db (cross-checked with
        `grep "user_id.*REFERENCES users" database.py` plus a manual read of
        every table body for non-obvious columns) found dozens more with a
        genuine per-user column that were silently never cleaned up.
        IMPORTANT: keep this list complete going forward — a new table with
        a user_id column belongs here the same day it's added, not whenever
        someone next audits.
        """
        # Tables with a plain `user_id` column — deleted by user_id. Blind
        # delete is safe for all of these: none of them has a documented
        # reason a row must outlive the user it belongs to. See
        # USER_ID_CLEANUP_TABLES (class attribute above) for the list —
        # shared with find_orphaned_user_refs / cleanup_orphaned_user_refs
        # so the two can't drift apart the way delete_user's old 18-table
        # list drifted from the schema.
        user_id_tables = self.USER_ID_CLEANUP_TABLES

        with self._connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                "SELECT id FROM households WHERE primary_user_id = ?", (user_id,))
            owned_household_ids = [row[0] for row in cursor.fetchall()]
            for household_id in owned_household_ids:
                cursor.execute(
                    "SELECT id FROM users WHERE household_id = ? AND id != ? "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (household_id, user_id))
                other_member = cursor.fetchone()
                if other_member:
                    self._promote_household_member(cursor, household_id, other_member[0])
                else:
                    cursor.execute(
                        "DELETE FROM households WHERE id = ?", (household_id,))

            # household_invites this user sent as inviter and that are still
            # OPEN (not yet accepted, not yet cancelled) would otherwise be a
            # live, clickable link into a household context that just lost
            # its inviter. Cancel them (2026-07-31 fix — see admin_delete_user
            # / repair_orphaned_household). Invites this user ACCEPTED
            # (accepted_user_id = user_id) are left alone: they're resolved
            # historical audit trail, same as how household merge marks the
            # loser household is_active=0 instead of deleting it — there is
            # no live pointer left dangling by an already-accepted invite.
            cursor.execute(
                """UPDATE household_invites
                      SET cancelled_at = CURRENT_TIMESTAMP
                    WHERE inviter_user_id = ?
                      AND accepted_at IS NULL
                      AND cancelled_at IS NULL""",
                (user_id,))

            # Check which of the expected tables actually exist
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            existing = {row[0] for row in cursor.fetchall()}

            for table in user_id_tables:
                if table not in existing:
                    print(f"[delete_user] Warning: table '{table}' does not exist, skipping")
                    continue
                cursor.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

            # Referrals uses referrer_user_id + referred_user_id, not user_id
            if 'referrals' in existing:
                cursor.execute(
                    "DELETE FROM referrals WHERE referrer_user_id = ? OR referred_user_id = ?",
                    (user_id, user_id)
                )

            # sms_pending_confirms has TWO user columns that can legitimately
            # differ: user_id is whoever texted, owner_uid is the household's
            # state-owner resolved by _resolve_state_owner (a paired partner
            # can text in and have their hold recorded against the primary's
            # owner_uid). Either one matching this user means the row is
            # about them.
            if 'sms_pending_confirms' in existing:
                cursor.execute(
                    "DELETE FROM sms_pending_confirms WHERE user_id = ? OR owner_uid = ?",
                    (user_id, user_id)
                )

            # admin_actions.target_user_id (not `user_id`) is who an admin
            # tool acted ON. Included in the sweep for privacy completeness
            # (this whole fix is framed around "a deleted user's data
            # lingering is a real problem") — NOTE this trades away the
            # audit-trail argument for keeping admin-action history past
            # account deletion; flagged for founder sign-off, not a unilateral
            # call.
            if 'admin_actions' in existing:
                cursor.execute(
                    "DELETE FROM admin_actions WHERE target_user_id = ?",
                    (user_id,)
                )

            # digest_quality_events is NOT a blind-user_id table: it's a
            # shared, multi-purpose event log, and two of its `kind` values
            # are DELIBERATELY written to survive account deletion —
            # 'deletion_reason' and 'retention_offer_accepted' from
            # deletion_flow.py / the /account/delete-flow churn-reason
            # capture. That survival is load-bearing (see
            # tests/test_deletion_flow.py::test_reason_survives_user_deletion,
            # whose whole point is "the reason must be logged BEFORE any
            # wipe, so it survives the deletion of the user row itself").
            # Every OTHER kind on this table (digest-health telemetry, QA
            # findings, admin edits, etc.) is safe to remove for this user —
            # it's diagnostic exhaust, not something anyone reads back after
            # the account is gone.
            if 'digest_quality_events' in existing:
                cursor.execute(
                    "DELETE FROM digest_quality_events WHERE user_id = ? "
                    "AND kind NOT IN ('deletion_reason', 'retention_offer_accepted')",
                    (user_id,)
                )

            # demo_funnel_leads.converted_user_id: severs the dangling
            # pointer without deleting the lead row itself — the row's own
            # content (the funnel/marketing history) predates and is not
            # equivalent to the resulting account, and the founder's
            # constraints call out this table's OTHER hygiene issue
            # (placeholder user_ids) as separately-owned, so this is
            # deliberately the minimal touch: null the FK, keep the lead.
            if 'demo_funnel_leads' in existing:
                cursor.execute(
                    "UPDATE demo_funnel_leads SET converted_user_id = NULL "
                    "WHERE converted_user_id = ?",
                    (user_id,)
                )

            # users.invited_by_user_id is a SELF-reference: it survives on
            # the INVITED partner's own still-existing row after the
            # inviter is deleted. Null it rather than leaving a dangling
            # pointer to a row that no longer exists — this does not touch
            # the invited user's own account, household membership, or role.
            cursor.execute(
                "UPDATE users SET invited_by_user_id = NULL "
                "WHERE invited_by_user_id = ?",
                (user_id,)
            )

            # Finally, the users row itself
            cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
            deleted = cursor.rowcount > 0

        return deleted

    # ---- One-time backfill for delete_user()'s pre-2026-08-03 gap ----
    #
    # find_orphaned_user_refs (read-only) and cleanup_orphaned_user_refs
    # (applies it) exist because delete_user() only just became complete —
    # real accounts were deleted through the OLD, incomplete version for
    # some unknown window before today, and those deletions left real
    # orphan rows sitting in prod right now (20 old user_tokens rows were
    # found live 2026-08-03, from before user_tokens was even added to the
    # original 18-table list). This is a manual repair tool, not a
    # recurring job — once prod is clean, delete_user() being complete
    # keeps it clean.
    #
    # Mirrors delete_user()'s own table list + special cases exactly, so
    # "what would get deleted if this user were deleted today" and "what's
    # already orphaned from before the fix" never disagree:
    #   - USER_ID_CLEANUP_TABLES, swept by a plain `user_id`
    #   - referrals (referrer_user_id OR referred_user_id)
    #   - sms_pending_confirms (user_id OR owner_uid)
    #   - admin_actions (target_user_id)
    #   - digest_quality_events (user_id), EXCLUDING the kinds
    #     deletion_flow.py deliberately preserves past account deletion
    #   - demo_funnel_leads (converted_user_id) — a value to null, not a
    #     row to delete
    #   - users.invited_by_user_id — a self-reference on an otherwise-valid
    #     user row, also a value to null, not a row to delete

    def _orphan_scan_specs(self, existing: set) -> List[Dict]:
        """Build the list of (table, orphan predicate, action) specs this
        pass actually covers on THIS database (schema-drift-safe: a table
        missing from `existing` is just skipped, same as delete_user)."""
        specs = []
        for table in self.USER_ID_CLEANUP_TABLES:
            if table not in existing:
                continue
            specs.append({
                'table': table,
                'where': 'user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)',
                'action': 'delete',
            })
        if 'referrals' in existing:
            specs.append({
                'table': 'referrals',
                'where': (
                    "(referrer_user_id IS NOT NULL AND referrer_user_id NOT IN (SELECT id FROM users)) "
                    "OR (referred_user_id IS NOT NULL AND referred_user_id NOT IN (SELECT id FROM users))"
                ),
                'action': 'delete',
            })
        if 'sms_pending_confirms' in existing:
            specs.append({
                'table': 'sms_pending_confirms',
                'where': (
                    "(user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)) "
                    "OR (owner_uid IS NOT NULL AND owner_uid NOT IN (SELECT id FROM users))"
                ),
                'action': 'delete',
            })
        if 'admin_actions' in existing:
            specs.append({
                'table': 'admin_actions',
                'where': 'target_user_id IS NOT NULL AND target_user_id NOT IN (SELECT id FROM users)',
                'action': 'delete',
            })
        if 'digest_quality_events' in existing:
            specs.append({
                'table': 'digest_quality_events',
                'where': (
                    "user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users) "
                    "AND kind NOT IN ('deletion_reason', 'retention_offer_accepted')"
                ),
                'action': 'delete',
            })
        if 'demo_funnel_leads' in existing:
            specs.append({
                'table': 'demo_funnel_leads',
                'where': 'converted_user_id IS NOT NULL AND converted_user_id NOT IN (SELECT id FROM users)',
                'action': 'null_converted_user_id',
            })
        # users.invited_by_user_id: a real, still-existing user row whose
        # SELF-referencing column points at a deleted inviter. Always
        # checked (the users table always exists).
        specs.append({
            'table': 'users',
            'where': 'invited_by_user_id IS NOT NULL AND invited_by_user_id NOT IN (SELECT id FROM users)',
            'action': 'null_invited_by_user_id',
        })
        return specs

    def find_orphaned_user_refs(self, sample_cap: int = 10) -> Dict:
        """READ-ONLY scan. For every table delete_user() is supposed to
        keep clean, count rows whose user-reference column no longer
        resolves to a real user, plus a small sample for spot-checking.
        Zero writes.

        Returns {table_name: {count, action, sample: [...]}} — only tables
        with count > 0 are included. `sample` rows are full `SELECT *`
        dicts (column names vary per table, so this is the only generic
        shape); capped at `sample_cap` per table. `count` is always exact,
        never capped.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            existing = {row[0] for row in cursor.fetchall()}

            out = {}
            for spec in self._orphan_scan_specs(existing):
                table = spec['table']
                where = spec['where']
                count = cursor.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE {where}"
                ).fetchone()[0]
                if not count:
                    continue
                sample_rows = cursor.execute(
                    f"SELECT * FROM {table} WHERE {where} LIMIT ?",
                    (int(sample_cap),)
                ).fetchall()
                out[table] = {
                    'count': count,
                    'action': spec['action'],
                    'sample': [dict(r) for r in sample_rows],
                }
        return out

    def cleanup_orphaned_user_refs(self) -> Dict:
        """Apply find_orphaned_user_refs()'s plan, in one transaction.
        DELETEs orphaned rows on 'delete'-action tables; NULLs the single
        dangling column on 'null_*'-action tables (demo_funnel_leads,
        users) rather than removing the row. Returns {table: rows_affected}
        for every table actually touched. Safe to re-run — a second call
        finds nothing left to do."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
            existing = {row[0] for row in cursor.fetchall()}

            results = {}
            for spec in self._orphan_scan_specs(existing):
                table = spec['table']
                where = spec['where']
                action = spec['action']
                if action == 'delete':
                    cursor.execute(f"DELETE FROM {table} WHERE {where}")
                elif action == 'null_converted_user_id':
                    cursor.execute(
                        f"UPDATE demo_funnel_leads SET converted_user_id = NULL WHERE {where}"
                    )
                elif action == 'null_invited_by_user_id':
                    cursor.execute(
                        f"UPDATE users SET invited_by_user_id = NULL WHERE {where}"
                    )
                else:
                    continue
                if cursor.rowcount:
                    results[table] = cursor.rowcount
        return results

    def get_active_users(self) -> List[Dict]:
        """Get all active users."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE is_active = 1")
            return [dict(row) for row in cursor.fetchall()]

    def get_active_households(self) -> List[Dict]:
        """Return all active households (is_active=1 or NULL).

        Used by the scheduler to iterate by household — ONE digest job per
        household, not per user. For solo households the run still shortcuts
        to run_digest_for_user via run_digest_for_household, so the digest
        output is byte-identical to the legacy per-user path.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT * FROM households
                 WHERE (is_active IS NULL OR is_active = 1)
            """).fetchall()
        return [dict(r) for r in rows]

    def find_orphaned_households(self, cap: int = None) -> List[Dict]:
        """READ-ONLY scan (2026-07-31 repair tool): active households whose
        primary_user_id no longer resolves to a row in users. This is the
        class of row admin_delete_user used to leave behind before it was
        fixed to call delete_user() (which now cleans up households itself
        — see that method's docstring); this scan finds any that already
        exist from before the fix.

        Zero writes. Returns a list of dicts, one per orphaned household:
            {household_id, primary_user_id, other_members: [{id, email}, ...],
             planned_action: 'promote_member' | 'deactivate'}
        other_members lists any OTHER active user still pointing
        household_id at this household (a live paired household missing
        only its primary row). planned_action mirrors exactly what
        repair_orphaned_household would do, so a dry run can be trusted at
        face value.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            query = """
                SELECT id, primary_user_id
                  FROM households
                 WHERE (is_active IS NULL OR is_active = 1)
                   AND primary_user_id NOT IN (SELECT id FROM users)
                 ORDER BY id
            """
            if cap:
                rows = cursor.execute(query + " LIMIT ?", (int(cap),)).fetchall()
            else:
                rows = cursor.execute(query).fetchall()

            out = []
            for row in rows:
                hh_id = row['id']
                members = cursor.execute(
                    "SELECT id, email FROM users WHERE household_id = ? "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (hh_id,)).fetchall()
                other_members = [{'id': m['id'], 'email': m['email']} for m in members]
                out.append({
                    'household_id': hh_id,
                    'primary_user_id': row['primary_user_id'],
                    'other_members': other_members,
                    'planned_action': 'promote_member' if other_members else 'deactivate',
                })
        return out

    def repair_orphaned_household(self, household_id: str) -> Optional[Dict]:
        """Apply find_orphaned_households()'s plan for ONE household:
        promote a remaining active member to primary (reusing the same
        _promote_household_member helper delete_user uses — one code path
        for "a household's primary changes hands"), or deactivate
        (is_active=0) if there's no other member.

        NEVER hard-deletes. This is a one-time repair over rows that
        predate the delete_user household-cleanup fix, and it must stay
        reversible — flip is_active back to 1 by hand if a deactivation
        ever turns out to be wrong.

        Defensive no-op (returns None) if the household isn't actually
        orphaned by the time this runs — already repaired by an earlier
        call, or the primary_user_id row turned out to exist after all —
        so a caller can safely re-run execute against a stale dry-run read.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            hh = cursor.execute(
                "SELECT id, primary_user_id, is_active FROM households WHERE id = ?",
                (household_id,)).fetchone()
            if not hh:
                return None
            if hh['is_active'] is not None and not hh['is_active']:
                return None  # already inactive — nothing to repair

            primary_row = cursor.execute(
                "SELECT 1 FROM users WHERE id = ?", (hh['primary_user_id'],)
            ).fetchone()
            if primary_row:
                return None  # not orphaned after all

            other = cursor.execute(
                "SELECT id FROM users WHERE household_id = ? AND id != ? "
                "AND (is_active IS NULL OR is_active = 1)",
                (household_id, hh['primary_user_id'])).fetchone()
            if other:
                self._promote_household_member(cursor, household_id, other['id'])
                return {'household_id': household_id, 'action': 'promote_member',
                        'new_primary_user_id': other['id']}
            else:
                cursor.execute(
                    "UPDATE households SET is_active = 0 WHERE id = ?",
                    (household_id,))
                return {'household_id': household_id, 'action': 'deactivate'}

    # ============ SURVEY (school weekly recap cadence) ============

    def mark_survey_answered(self, user_id: str, answer: str,
                             days_per_kid: dict = None) -> bool:
        """Persist a survey answer. answer is one of 'yes', 'no', 'sometimes'.
        days_per_kid is a dict like {kid_id: ['mon','wed']} or
        {'family': ['fri']} when no kids are stored. Sets
        survey_answered_at to now so future digests / dashboard prompts
        suppress the survey for this user.
        """
        import json as _json
        ans = (answer or '').strip().lower()
        if ans not in ('yes', 'no', 'sometimes'):
            return False
        days_json = _json.dumps(days_per_kid) if days_per_kid else None
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE users
                   SET receives_school_weekly_recap = ?,
                       school_recap_days_per_kid = ?,
                       survey_answered_at = CURRENT_TIMESTAMP
                   WHERE id = ?""",
                (ans, days_json, user_id),
            )
            return cursor.rowcount > 0

    def mark_survey_dismissed(self, user_id: str) -> bool:
        """One-shot dismiss. Sets survey_dismissed_at to now so future
        digests / dashboard prompts suppress the survey forever.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET survey_dismissed_at = CURRENT_TIMESTAMP WHERE id = ?",
                (user_id,),
            )
            return cursor.rowcount > 0

    def get_survey_state(self, user_id: str) -> dict:
        """Return {answered_at, dismissed_at, answer, days_per_kid} for a
        user. Used by digest_sender to decide whether to render the
        in-digest survey card, and by /dashboard to decide the inline
        backfill prompt.
        """
        import json as _json
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT receives_school_weekly_recap, school_recap_days_per_kid,
                          survey_answered_at, survey_dismissed_at
                   FROM users WHERE id = ?""",
                (user_id,),
            )
            row = cursor.fetchone()
            if not row:
                return {'answered_at': None, 'dismissed_at': None, 'answer': None, 'days_per_kid': None}
            d = dict(row)
            days = None
            if d.get('school_recap_days_per_kid'):
                try:
                    days = _json.loads(d['school_recap_days_per_kid'])
                except Exception:
                    days = None
            return {
                'answered_at': d.get('survey_answered_at'),
                'dismissed_at': d.get('survey_dismissed_at'),
                'answer': d.get('receives_school_weekly_recap'),
                'days_per_kid': days,
            }

    # ============ BILLING ============

    def update_user_billing(self, user_id: str, **kwargs):
        """Update billing-related fields on a user."""
        allowed = ['stripe_customer_id', 'stripe_subscription_id', 'trial_ends_at']
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
        values = list(updates.values()) + [user_id]
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = ?", values)

    def get_user_by_stripe_customer(self, stripe_customer_id: str) -> Optional[Dict]:
        """Find a user by their Stripe customer ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE stripe_customer_id = ?", (stripe_customer_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ TOKEN MANAGEMENT ============

    def upsert_user_tokens(self, user_id: str, access_token: str, refresh_token: str,
                          token_expiry: datetime = None, scopes: str = None):
        """Store or update OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO user_tokens (user_id, access_token, refresh_token, token_expiry, scopes, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                   access_token = excluded.access_token,
                   refresh_token = COALESCE(excluded.refresh_token, user_tokens.refresh_token),
                   token_expiry = excluded.token_expiry,
                   scopes = excluded.scopes,
                   updated_at = excluded.updated_at""",
                (user_id, access_token, refresh_token, token_expiry, scopes, datetime.now())
            )
            conn.commit()

    def get_user_tokens(self, user_id: str) -> Optional[Dict]:
        """Get OAuth tokens for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM user_tokens WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ STRIPE WEBHOOK IDEMPOTENCY ============

    def is_stripe_event_processed(self, event_id: str) -> bool:
        """True if we've already processed this Stripe event_id."""
        if not event_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM processed_stripe_events WHERE event_id = ?",
                (event_id,)
            )
            return cursor.fetchone() is not None

    def mark_stripe_event_processed(self, event_id: str, event_type: str = None):
        """Record that we processed this Stripe event_id so retries can
        be detected and skipped."""
        if not event_id:
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO processed_stripe_events "
                "(event_id, event_type) VALUES (?, ?)",
                (event_id, event_type or '')
            )

    def delete_user_tokens(self, user_id: str):
        """Delete OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_tokens WHERE user_id = ?", (user_id,))
            conn.commit()

    # ============ CONNECT TOKENS (mailed "connect your Gmail" links) ============
    #
    # The raw token exists in exactly two places: the URL in the email we send,
    # and the return value of mint_connect_token. It is NEVER written to this
    # database — only its sha256 is — so nothing recoverable from a dump, a
    # backup, or an admin screen can be replayed as a working link.
    #
    # TTL is 7 days (CONNECT_TOKEN_TTL_DAYS). Fifteen minutes would be hostile
    # to a parent who signs up on her phone and finishes after bedtime.

    CONNECT_TOKEN_TTL_DAYS = 7

    @staticmethod
    def _hash_connect_token(raw_token: str) -> str:
        """sha256 of the raw token. Plain digest, no salt on purpose: the token
        is 32 bytes of CSPRNG output, so there is no dictionary to defend
        against and the lookup has to be a single indexed equality match."""
        import hashlib
        return hashlib.sha256((raw_token or '').encode('utf-8')).hexdigest()

    def mint_connect_token(self, user_id: str, ttl_days: int = None) -> str:
        """Create a connect link for `user_id` and return the RAW token, once.

        A new mint does NOT revoke prior live tokens. It used to (2026-07-31
        through 2026-08-03), and that built an endless loop the founder hit
        live: two sends seconds apart land as identical emails in one Gmail
        thread, only the newest link works, tapping any older one shows
        "expired" with a resend button, and every resend adds another
        identical email while killing all the ones before it. Every link in
        the pile looks the same, so a parent on a phone loops forever.

        The revoke-on-mint bought nothing real: all of a user's live links
        attach the SAME account, each is single-use at attach, and the 7-day
        TTL bounds the exposure. The attach itself revokes every remaining
        live token (see auth._handle_connect_callback), so the moment one
        link is used the rest die -- which is the property that matters.

        There is no way to read this value back later; a caller that loses it
        must mint a new one.
        """
        if not user_id:
            raise ValueError("mint_connect_token requires a user_id")
        ttl = self.CONNECT_TOKEN_TTL_DAYS if ttl_days is None else ttl_days
        raw = secrets.token_urlsafe(32)
        token_hash = self._hash_connect_token(raw)
        expires_at = (datetime.utcnow() + timedelta(days=ttl)).strftime(
            '%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO connect_tokens (user_id, token_hash, expires_at) "
                "VALUES (?, ?, ?)",
                (user_id, token_hash, expires_at),
            )
        return raw

    def fetch_connect_token(self, raw_token: str):
        """The row for a raw token, whatever its state (expired, revoked,
        consumed), or None if no such token was ever minted. For callers that
        need to tell 'expired' from 'never existed' when choosing what to show
        a parent. Use verify_connect_token to decide whether it GRANTS."""
        if not raw_token:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM connect_tokens WHERE token_hash = ?",
                (self._hash_connect_token(raw_token),),
            ).fetchone()
        return dict(row) if row else None

    def verify_connect_token(self, raw_token: str):
        """Return the user_id this token grants a Gmail connection for, or None.

        None for: unknown token, expired, revoked, already consumed. This is a
        pure read — it consumes nothing, because the GET that calls it is
        routinely fired by mail-client link prefetchers before the parent has
        touched anything.
        """
        row = self.fetch_connect_token(raw_token)
        if not row:
            return None
        if row.get('consumed_at') or row.get('revoked_at'):
            return None
        expires_at = row.get('expires_at')
        if expires_at:
            try:
                if datetime.strptime(str(expires_at)[:19],
                                     '%Y-%m-%d %H:%M:%S') < datetime.utcnow():
                    return None
            except (ValueError, TypeError):
                # Unparseable expiry: treat as EXPIRED. A token whose lifetime
                # we can't read is one we can't vouch for.
                return None
        return row.get('user_id')

    def consume_connect_token(self, raw_token: str) -> bool:
        """Stamp consumed_at. Called at ATTACH time (the OAuth callback), never
        on the GET. Returns True only if this call is the one that consumed it,
        so two racing callbacks can't both claim the same link."""
        if not raw_token:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE connect_tokens SET consumed_at = CURRENT_TIMESTAMP "
                " WHERE token_hash = ? AND consumed_at IS NULL AND revoked_at IS NULL",
                (self._hash_connect_token(raw_token),),
            )
            return cursor.rowcount > 0

    def revoke_connect_tokens_for_user(self, user_id: str) -> int:
        """Revoke every live (unconsumed, unrevoked) connect token for a user.
        Returns how many were revoked. Idempotent."""
        if not user_id:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE connect_tokens SET revoked_at = CURRENT_TIMESTAMP "
                " WHERE user_id = ? AND consumed_at IS NULL AND revoked_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount

    # ============ CHILDREN MANAGEMENT ============

    def _resolve_to_existing_child(self, user_id: str, raw_name: str):
        """Find the existing children row that should represent an incoming
        kid name, or None if no row matches.

        Resolution order, first match wins:
          1. Exact case-insensitive match against children.name
          2. First-token match against children.name (most-recently-created
             tiebreaker, then longest name, then alphabetical)
          3. Keyword match: raw_name (lowercased) appears in any
             children.keywords entry for this user
          4. Nickname dictionary (Phase B). Curated equivalence classes
             of common nicknames in kid_nicknames.NICKNAME_CLASSES.
             Two safety guards:
               (a) Single-user-match: tier only fires when exactly one
                   of the user's registered children matches the class
                   (by name OR first-token). Naturally catches the
                   both-halves-registered case (count >= 2 abstains).
               (b) Pending+dismissed: abstains if any class member is
                   in discovered_kids for this user with status pending
                   OR dismissed. Dismissal is the parent's explicit
                   "not the same kid" answer and must be respected.

        Tier 4 is intentionally narrow at MVP (2 classes). Anything
        ambiguous belongs in Settings nicknames (parent's explicit
        consent) or Discovery (system asks). See kid_nicknames.py
        for the philosophy + exclusion list.

        Parallel implementation: main.py:_build_known_kid_aliases +
        main.py:_is_known_kid_name. Same children + keywords source,
        same first 3 tiers, different output shape (this returns a
        row dict for write-time canonicalization; Discovery returns a
        boolean for filter-time gate). Discovery does NOT read the
        nickname dictionary — that's a documented divergence in the
        parity test. Equivalence for tiers 1-3 enforced by
        tests/test_resolver_discovery_parity.py — if you change either
        side, that test is your tripwire.
        """
        if not user_id or not raw_name:
            return None
        raw = raw_name.strip()
        if not raw:
            return None
        raw_lower = raw.lower()
        raw_tokens = raw_lower.split()
        raw_first_token = raw_tokens[0] if raw_tokens else ''

        children = self.get_user_children(user_id)
        if not children:
            return None

        # 1. Exact (case-insensitive) name match.
        for c in children:
            if (c.get('name') or '').strip().lower() == raw_lower:
                return c

        # 2. First-token match. Multi-match tiebreaker is deterministic:
        # most-recently-created, then longest name, then alphabetical.
        # Multi-match arises pre-cleanup when both "Sawyer" and
        # "Sawyer Fleck" exist for the same household — picking one
        # deterministically beats picking nondeterministically.
        ft_matches = []
        for c in children:
            n = (c.get('name') or '').strip().lower()
            n_first = n.split()[0] if n else ''
            if n_first and raw_first_token and n_first == raw_first_token:
                ft_matches.append(c)
        if ft_matches:
            # Stable sort, applied least-significant first so the final
            # primary key is created_at DESC. Effective ordering:
            # (created_at DESC, len(name) DESC, name ASC).
            ft_matches.sort(key=lambda c: (c.get('name') or '').lower())
            ft_matches.sort(key=lambda c: -(len(c.get('name') or '')))
            ft_matches.sort(key=lambda c: c.get('created_at') or '',
                            reverse=True)
            return ft_matches[0]

        # 3. Keyword + nickname match. Both children.keywords AND
        # children.nicknames are JSON-decoded by get_user_children into
        # lists (legacy comma-string defensive on the keywords side —
        # nicknames was always JSON since it's a post-Phase-B column).
        # Same iteration shape across both columns so the order of
        # registered children determines tiebreaker (deterministic).
        for c in children:
            for column in ('keywords', 'nicknames'):
                kws = c.get(column) or []
                if isinstance(kws, list):
                    for k in kws:
                        if isinstance(k, str) and k.strip().lower() == raw_lower:
                            return c
                elif isinstance(kws, str):
                    for k in kws.split(','):
                        if k.strip().lower() == raw_lower:
                            return c

        # 4. Nickname dictionary (Phase B). Curated equivalence classes
        # of common nicknames. See kid_nicknames.py for philosophy +
        # exclusion list. Two guards: single-user-match and
        # pending-or-dismissed. See method docstring for the rules.
        try:
            from kid_nicknames import find_class
            equiv_class = find_class(raw_lower)
        except Exception as e:
            print(f"[resolver] dictionary lookup failed (continuing): {e}")
            equiv_class = None
        if equiv_class:
            matched_children = []
            for c in children:
                n = (c.get('name') or '').strip().lower()
                if not n:
                    continue
                n_first = n.split()[0] if n else ''
                if n in equiv_class or n_first in equiv_class:
                    matched_children.append(c)
            # Guard 1: single-user-match. Catches both-halves-registered
            # (count >= 2 abstains naturally).
            if len(matched_children) == 1:
                # Guard 2: pending+dismissed check. Set intersection on
                # lowercased names — if any class member appears in
                # discovered_kids for this user with status pending OR
                # dismissed, the parent has either not decided or has
                # explicitly rejected the equivalence. Either way the
                # dictionary abstains.
                pending_or_dismissed = self.get_pending_or_dismissed_discovered_kid_names(user_id)
                pending_lower_set = set(pending_or_dismissed)
                if not (equiv_class & pending_lower_set):
                    return matched_children[0]

        return None

    def _resolve_canonical_kid_name(self, user_id: str, raw_name: str) -> str:
        """Map an incoming kid name to the canonical name registered for
        that kid in the children table. children is registration ground
        truth; kid_profiles derives from it. Passthrough (returns
        raw_name unchanged) when no children row matches — preserves
        existing behavior for kids not yet registered.

        Used by update_kid_profile so parser-extracted variants
        ("Vivienne Davis") upsert the registered kid's existing profile
        ("Vivienne") instead of forking a new row.

        See _resolve_to_existing_child for match rules and the documented
        nickname gap.
        """
        matched = self._resolve_to_existing_child(user_id, raw_name)
        if matched and matched.get('name'):
            return matched['name']
        return raw_name

    def _canonicalize_for_write(self, user_id: str, raw_name: str,
                                 log_prefix: str = 'resolver') -> str:
        """Thin wrapper around _resolve_canonical_kid_name for batch
        write paths. Short-circuits on sentinel attributions
        (Family/Both/Unknown/empty) to skip the children-table query
        for every parser-routed item — those sentinels are correct
        routing outputs, not fragmentation.

        Used by save_history_items, add_pending_event, add_action_item,
        and the extracted_entities / class_life_history writers. Each
        caller passes its function name as log_prefix so post-deploy
        log greps can isolate which write path canonicalized which row.
        """
        if not raw_name:
            return raw_name
        if raw_name.strip().lower() in ('family', 'both', 'unknown', ''):
            return raw_name
        # Multi-kid comma value ("Lucie,Jack") -> canonicalize EACH name and
        # rejoin, so a two-kid event persists with both names (and renders as
        # side-by-side pills) instead of being mangled by single-name resolution.
        if ',' in raw_name:
            seen = []
            for p in (x.strip() for x in raw_name.split(',') if x.strip()):
                c = self._resolve_canonical_kid_name(user_id, p) or p
                if c and c not in seen:
                    seen.append(c)
            return ','.join(seen) if seen else raw_name
        canonical = self._resolve_canonical_kid_name(user_id, raw_name)
        if canonical and canonical != raw_name:
            print(f"[{log_prefix}] canonicalize: raw={raw_name!r} -> "
                  f"{canonical!r} (user={user_id})")
        return canonical

    def add_child(self, user_id: str, name: str, school: str = None,
                  class_identifier: str = None, keywords: List[str] = None,
                  allergies: List[str] = None, activities: List[str] = None,
                  nicknames: List[str] = None, grade: int = None,
                  camp: str = None, programs: List[Dict] = None) -> str:
        """Add a child for a user.

        Write-time dedup: if an existing children row already represents
        this kid (per _resolve_to_existing_child), returns that row's id
        without inserting. Incoming field data (school/keywords/etc.) is
        ignored on dedup — the existing row wins. Use update_child to
        amend.

        Also auto-dismisses any pending discovered_kid suggestion with the
        same name (case-insensitive). Without this, a kid who was first
        surfaced as a suggestion and then registered would keep re-appearing
        in the discovery card of every future digest.

        nicknames is a separate column from keywords. Nicknames are
        identity information (Benji for Benjamin, Juju for Julian);
        keywords are context (Mrs. Lee, Oak Room, Room 12). Both feed
        the resolver's tier 3 keyword match — kept distinct so the
        settings UI can edit them as visually separate fields.
        """
        # Write-time dedup. Prevents the children-table fragmentation
        # that produced Josh / Laura / Rachel's duplicate rows during
        # the May 11 bulk-migration incident.
        existing = self._resolve_to_existing_child(user_id, name)
        if existing:
            print(f"[add_child] dedup: incoming name={name!r} maps to "
                  f"existing child id={existing['id']} "
                  f"name={existing.get('name')!r}; returning existing id "
                  f"without insert")
            # Still sweep discovered_kids for the incoming raw name —
            # user may have clicked "yes that's my kid" on a pending
            # suggestion for "Benji" while children already has
            # "Benjamin Gold"; the suggestion should still auto-dismiss.
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE discovered_kids
                       SET status = 'added'
                       WHERE user_id = ? AND status = 'pending' AND LOWER(name) = LOWER(?)""",
                    (user_id, name),
                )
                conn.commit()
            return existing['id']

        child_id = str(uuid.uuid4())
        # Normalize school name at write time so all multi-kid-same-school
        # logic groups Bodie+Lyla under one canonical string even if the
        # parent typed "ECFS" for one and "Ethical Culture" for the other.
        try:
            from school_aliases import normalize_school_name
            school = normalize_school_name(school) if school else school
        except Exception as _e:
            print(f"[add_child] school normalize failed (non-fatal): {_e}")
        keywords_json = json.dumps(keywords) if keywords else None
        allergies_json = json.dumps(allergies) if allergies else None
        activities_json = json.dumps(activities) if activities else None
        nicknames_json = json.dumps(nicknames) if nicknames else None
        # Typed programs are the source of truth when supplied; derive `camp`
        # from their camp-type rows so attribution/link-reader stay in sync.
        programs_json = json.dumps(programs) if programs else None
        programs_updated_at = datetime.now().isoformat() if programs else None
        if programs:
            camp = _derive_camp_from_programs(programs)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO children
                       (id, user_id, name, school, class_identifier,
                        keywords, allergies, activities, nicknames, grade,
                        camp, programs, programs_updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (child_id, user_id, name, school, class_identifier,
                 keywords_json, allergies_json, activities_json,
                 nicknames_json, grade, camp, programs_json, programs_updated_at)
            )
            # Sweep any pending suggestion for this name so it doesn't
            # re-surface in the digest's discovery card.
            cursor.execute(
                """UPDATE discovered_kids
                   SET status = 'added'
                   WHERE user_id = ? AND status = 'pending' AND LOWER(name) = LOWER(?)""",
                (user_id, name),
            )
            conn.commit()
        return child_id

    def get_user_children(self, user_id: str) -> List[Dict]:
        """Get all children for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM children WHERE user_id = ? ORDER BY name", (user_id,))
            children = []
            for row in cursor.fetchall():
                child = dict(row)
                # Decode JSON-encoded list fields. Each is optional and may be
                # missing on rows that pre-date the migration.
                for json_field in ('keywords', 'allergies', 'activities', 'nicknames', 'programs'):
                    if child.get(json_field):
                        try:
                            child[json_field] = json.loads(child[json_field])
                        except (TypeError, ValueError):
                            child[json_field] = []
                children.append(child)
            return children

    def backfill_child_programs_from_camp(self) -> int:
        """One-time migration: kids registered before typed programs existed
        have camp set but programs NULL. Convert each comma-split camp name
        into a program row, defaulting to type 'day_camp' — a camp type, so
        the derived children.camp string is unchanged and attribution keeps
        working. Idempotent: only touches rows where programs IS NULL and camp
        is non-empty. Founders/parents can re-tag (e.g. Sleepaway) afterward."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, camp FROM children "
                "WHERE programs IS NULL AND camp IS NOT NULL AND camp != ''"
            )
            rows = cursor.fetchall()
            n = 0
            for r in rows:
                names = [c.strip() for c in (r['camp'] or '').split(',') if c.strip()]
                if not names:
                    continue
                progs = [{'name': nm, 'type': 'day_camp'} for nm in names]
                cursor.execute(
                    "UPDATE children SET programs = ? WHERE id = ?",
                    (json.dumps(progs), r['id'])
                )
                n += 1
            if n:
                conn.commit()
                print(f"[DB Migration] Backfilled programs from camp for {n} child row(s)")
            return n

    def update_child(self, child_id: str, stamp_grade_confirmed: bool = False,
                     **kwargs):
        """Update a child's information.

        stamp_grade_confirmed: when True AND this update actually CHANGES the
        kid's grade (grade or current_grade to a different value), also stamp
        children.grade_confirmed_at = now. This is the double-advance guard:
        a parent who sets a kid's FALL grade before the September auto-advance
        batch runs is treated as having confirmed it for the season, so
        plan_grade_advance_for_child skips them (it honors grade_confirmed_at
        within GRADE_ADVANCE_IDEMPOTENCE_DAYS).

        Parent-facing routes (Settings edit form, inline grade picker,
        onboarding kid-edit) pass stamp_grade_confirmed=True. Admin/batch
        paths MUST NOT — the batch stamps grade_advanced_at instead. A
        name-only or unchanged-grade update never stamps even when the flag
        is True, so we don't over-confirm on a no-op edit.
        """
        allowed_fields = ['name', 'school', 'class_identifier', 'keywords',
                          'allergies', 'activities', 'nicknames', 'grade',
                          'current_grade', 'camp', 'programs', 'programs_updated_at']
        list_fields = {'keywords', 'allergies', 'activities', 'nicknames', 'programs'}
        # When the typed programs list is updated, keep the derived `camp`
        # string in sync (camp-type rows only) and stamp the edit time.
        if 'programs' in kwargs and isinstance(kwargs['programs'], list):
            kwargs['camp'] = _derive_camp_from_programs(kwargs['programs'])
            kwargs['programs_updated_at'] = datetime.now().isoformat()
        # Normalize school at write time (same rationale as add_child).
        if 'school' in kwargs and kwargs['school']:
            try:
                from school_aliases import normalize_school_name
                kwargs['school'] = normalize_school_name(kwargs['school'])
            except Exception as _e:
                print(f"[update_child] school normalize failed (non-fatal): {_e}")
        updates = {}
        for k, v in kwargs.items():
            if k in allowed_fields:
                if k in list_fields and isinstance(v, list):
                    updates[k] = json.dumps(v)
                else:
                    updates[k] = v
        if not updates:
            return

        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Decide whether to also stamp grade_confirmed_at. Only when the
            # caller opted in AND this update genuinely changes the grade to a
            # different value — read the current row so a no-op or name-only
            # edit never over-stamps.
            stamp = False
            if stamp_grade_confirmed and (
                    'grade' in updates or 'current_grade' in updates):
                cursor.execute(
                    "SELECT grade, current_grade FROM children WHERE id = ?",
                    (child_id,),
                )
                row = cursor.fetchone()
                if row is not None:
                    if 'grade' in updates and updates['grade'] != row['grade']:
                        stamp = True
                    if ('current_grade' in updates
                            and updates['current_grade'] != row['current_grade']):
                        stamp = True

            set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
            values = list(updates.values())
            if stamp:
                set_clause += ', grade_confirmed_at = CURRENT_TIMESTAMP'
            values.append(child_id)
            cursor.execute(f"UPDATE children SET {set_clause} WHERE id = ?", values)
            conn.commit()

    def delete_child(self, child_id: str):
        """Delete a child."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM children WHERE id = ?", (child_id,))
            conn.commit()

    def advance_child_grade(self, child_id: str) -> Optional[int]:
        """Advance a child one grade and stamp grade_confirmed_at (fall
        grade-advance prompt, GRADE_ADVANCE_PROMPT).

        Only ever called after a parent explicitly answers "Yes, advance" —
        never silent. Writes BOTH children.grade (INTEGER, the Settings
        display + legacy guard fallback) AND children.current_grade (TEXT,
        the token the grade-mismatch guard reads FIRST) so the advanced
        grade both displays and filters. Mirrors _admin_grade_to_fields.

        Refuses to advance sentinel grades (<= -1 pre-K/nursery/not-in-school,
        or >= 12 already the top grade) — those are excluded by the prompt
        builder too, but the guard here makes the DB method safe on its own.

        Returns the new integer grade on success, None if the row was missing
        or the current grade was ineligible.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT grade FROM children WHERE id = ?", (child_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            cur = row['grade']
            if cur is None or cur < 0 or cur >= 12:
                return None
            new_grade = cur + 1
            new_text = _grade_int_to_current_grade_text(new_grade)
            cursor.execute(
                "UPDATE children SET grade = ?, current_grade = ?, "
                "grade_confirmed_at = CURRENT_TIMESTAMP WHERE id = ?",
                (new_grade, new_text, child_id),
            )
            conn.commit()
            return new_grade

    def record_texting_beta_request(self, email: str, phone: str) -> bool:
        """Store a texting-beta opt-in request from the public /texting page.

        Deliberately does NOT flip the user into the SMS pilot: sends are
        allowlist-gated, and opting someone in who then gets no texts is the
        failure the pilot guard exists to prevent. This is a request queue
        Alix approves from. Re-submitting the same phone refreshes the row
        rather than duplicating (parents resubmit when unsure it worked).
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS texting_beta_requests (
                    phone TEXT PRIMARY KEY,
                    email TEXT,
                    requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    approved_at TIMESTAMP
                )
            """)
            cursor.execute(
                "INSERT INTO texting_beta_requests (phone, email) VALUES (?, ?) "
                "ON CONFLICT(phone) DO UPDATE SET "
                "email = excluded.email, requested_at = CURRENT_TIMESTAMP",
                (phone, (email or '').strip().lower()),
            )
            conn.commit()
            return True

    def has_texting_beta_request(self, email: str) -> bool:
        """True if this email has an unapproved texting-beta request.

        Used to decide whether to show the "save us to your contacts" card.
        Reading the durable row rather than a session flag matters because the
        opt-in happens BEFORE the Stripe round-trip and the card renders
        after it; iOS Safari can evict session state in between, and a
        session-only flag would silently never show. Worst case here is the
        card appearing twice, which is harmless; the session-only version
        fails by never appearing at all.
        """
        if not (email or '').strip():
            return False
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT 1 FROM texting_beta_requests "
                    "WHERE email = ? AND approved_at IS NULL LIMIT 1",
                    ((email or '').strip().lower(),),
                )
                return cur.fetchone() is not None
        except Exception:
            # Table may not exist yet on a fresh DB; absence is not an error.
            return False

    def dismiss_grade_prompt(self, child_id: str) -> bool:
        """Stamp children.grade_confirmed_at without changing the grade —
        used when a parent answers "No, edit" on the fall grade-advance
        prompt. Records that the parent addressed the prompt this season so
        it doesn't re-surface, while leaving the grade untouched (the parent
        fixes it themselves on the kid-edit surface). Returns True if a row
        was updated.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE children SET grade_confirmed_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (child_id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    # ---- GRADE ASK one-shot trackers (2026-08-03, roadmap item 3) ----

    def mark_grade_ask_sent(self, user_id: str) -> bool:
        """Stamp users.grade_ask_sent_at — claimed atomically (WHERE IS
        NULL) so a double-fired admin execute can't send twice. Returns
        True only when THIS call claimed the send."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET grade_ask_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND grade_ask_sent_at IS NULL",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    def mark_grade_prompt_dismissed(self, user_id: str) -> bool:
        """Stamp users.grade_prompt_dismissed_at — the dashboard grade
        prompt card's permanent dismiss."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET grade_prompt_dismissed_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    # ---- September grade AUTO-ADVANCE (admin batch) ----

    # How recently a grade_advanced_at stamp counts as "already advanced this
    # season" — the idempotence gate so a re-run of the batch never bumps a kid
    # twice. ~10 months: comfortably longer than a summer re-run window, shorter
    # than a year, so next year's batch is free to advance again.
    GRADE_ADVANCE_IDEMPOTENCE_DAYS = 305

    def plan_grade_advance_for_child(self, child: Dict, now=None) -> Optional[Dict]:
        """PURE planner (no DB write): decide whether this child should
        auto-advance and to what. Returns a dict describing the change, or None
        when the kid is skipped. Shared by the dry-run preview and the executor
        so they can never disagree.

        Rules (founder design 2026-08 September auto-advance):
          - Advance a kid whose grade is in [-2 .. 11] by +1 (so daycare/preschool
            -2 -> pre-k -1 -> kindergarten 0 -> 1st ...). Cap at 12 (already the
            top: an 11 -> 12 advance is the last; 12 stays put).
          - SKIP grade None (unknown — never guess) and grade <= -3 ('not in
            school yet' — bumping it into daycare would be a false claim).
          - SKIP a kid already auto-advanced within GRADE_ADVANCE_IDEMPOTENCE_DAYS
            (idempotence: a re-run of the batch is a no-op for them).
        Return shape:
          {'child_id','name','first_name','old_grade','new_grade',
           'old_label','new_label','new_grade_text','school','skipped':bool,
           'skip_reason': str|None}
        A skipped kid still returns a dict (skipped=True) so the email/dry-run can
        mention pre-school kids to update in Settings; callers filter on
        skipped."""
        from datetime import datetime, timedelta
        now = now or datetime.now()
        name = (child.get('name') or '').strip()
        first = name.split()[0] if name else ''
        grade = child.get('grade')
        school = (child.get('school') or '').strip()
        base = {
            'child_id': child.get('id'),
            'name': name,
            'first_name': first,
            'old_grade': grade,
            'old_label': grade_label_for(grade),
            'school': school,
        }

        def _skip(reason):
            d = dict(base)
            d.update({'new_grade': grade, 'new_grade_text': None,
                      'new_label': grade_label_for(grade),
                      'skipped': True, 'skip_reason': reason})
            return d

        def _recent(stamp):
            s = (stamp or '').strip()
            if not s:
                return False
            dt = None
            try:
                dt = datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                try:
                    dt = datetime.strptime(s[:10], '%Y-%m-%d')
                except ValueError:
                    dt = None
            return dt is not None and (now - dt) < timedelta(
                days=self.GRADE_ADVANCE_IDEMPOTENCE_DAYS)

        if not name:
            return None  # nameless row — nothing to advance or announce
        if grade is None:
            return _skip('grade_unknown')
        if grade <= -3:
            return _skip('not_in_school_yet')
        # Idempotence: already auto-advanced recently -> skip (re-run no-op).
        if _recent(child.get('grade_advanced_at')):
            return _skip('already_advanced_this_season')
        # A parent who set the grade in Settings this season already put it at the
        # correct current-year value — advancing +1 would over-shoot. Skip.
        if _recent(child.get('grade_confirmed_at')):
            return _skip('parent_confirmed_this_season')
        if grade >= 12:
            return _skip('at_top_grade')
        if not (-2 <= grade <= 11):
            return _skip('out_of_range')

        new_grade = grade + 1
        d = dict(base)
        d.update({
            'new_grade': new_grade,
            'new_grade_text': _grade_int_to_current_grade_text_full(new_grade),
            'new_label': grade_label_for(new_grade),
            'skipped': False,
            'skip_reason': None,
        })
        return d

    def execute_grade_advance_for_child(self, plan: Dict) -> bool:
        """Apply ONE planned advance (from plan_grade_advance_for_child) and
        stamp grade_advanced_at. No-op (returns False) for a skipped/None plan.
        Writes grade (INTEGER, display) + current_grade (TEXT, guard token) +
        grade_advanced_at, mirroring advance_child_grade's dual-field write."""
        if not plan or plan.get('skipped') or not plan.get('child_id'):
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE children SET grade = ?, current_grade = ?, "
                "grade_advanced_at = CURRENT_TIMESTAMP WHERE id = ?",
                (plan['new_grade'], plan.get('new_grade_text'),
                 plan['child_id']),
            )
            conn.commit()
            return cursor.rowcount > 0

    # ============ DISCOVERED KIDS (auto-detected from email patterns) ============

    def upsert_discovered_kid(self, user_id: str, name: str,
                              inferred_school: str = None,
                              sample_subjects: List[str] = None) -> str:
        """
        Upsert a discovered kid suggestion.

        - If (user_id, name) already exists with status='pending':
          - increment mention_count
          - update last_seen
          - merge sample_subjects (cap at 5)
          - upgrade inferred_school if it's now non-empty and was empty before
        - If status='dismissed' or 'added': leave alone (don't re-suggest dismissed names)
        - Otherwise insert a new row.
        """
        name = (name or '').strip()
        if not name:
            return ''
        norm_name = name.lower()
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM discovered_kids WHERE user_id = ? AND LOWER(name) = ?",
                (user_id, norm_name),
            )
            row = cursor.fetchone()
            if row:
                row = dict(row)
                if row['status'] != 'pending':
                    # Don't reopen a dismissed/added suggestion
                    return row['id']
                # Merge sample_subjects (cap at 5 to keep the row small)
                existing_samples = []
                if row.get('sample_subjects'):
                    try:
                        existing_samples = json.loads(row['sample_subjects'])
                    except (TypeError, ValueError):
                        existing_samples = []
                merged = list(dict.fromkeys(existing_samples + (sample_subjects or [])))[:5]
                # Upgrade school if we now have one and didn't before
                new_school = row.get('inferred_school')
                if not new_school and inferred_school:
                    new_school = inferred_school
                cursor.execute(
                    """UPDATE discovered_kids
                       SET mention_count = mention_count + 1,
                           last_seen = CURRENT_TIMESTAMP,
                           sample_subjects = ?,
                           inferred_school = ?
                       WHERE id = ?""",
                    (json.dumps(merged) if merged else None, new_school, row['id']),
                )
                conn.commit()
                return row['id']
            else:
                new_id = str(uuid.uuid4())
                cursor.execute(
                    """INSERT INTO discovered_kids
                          (id, user_id, name, inferred_school, mention_count, sample_subjects)
                       VALUES (?, ?, ?, ?, 1, ?)""",
                    (new_id, user_id, name, inferred_school,
                     json.dumps(sample_subjects[:5]) if sample_subjects else None),
                )
                conn.commit()
                return new_id

    def count_pending_events_per_child(self, user_id: str) -> Dict[str, int]:
        """Return {lowercased_name: event_count} for distinct kid names
        in pending_events for this user. Used by Path 3 of kid discovery
        to weight historical evidence proportionally instead of treating
        every historical kid as a single-mention default. Skips generic
        labels (family / unknown / both)."""
        out: Dict[str, int] = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT LOWER(TRIM(child_name)) AS name_lower,
                              COUNT(*) AS cnt
                       FROM pending_events
                       WHERE user_id = ?
                         AND child_name IS NOT NULL
                         AND TRIM(child_name) != ''
                         AND LOWER(TRIM(child_name)) NOT IN ('family','unknown','both')
                       GROUP BY LOWER(TRIM(child_name))""",
                    (user_id,),
                )
                for row in cursor.fetchall():
                    nl, cnt = row[0], row[1]
                    if nl and cnt:
                        out[nl] = int(cnt)
        except Exception as e:
            print(f"[DB] count_pending_events_per_child failed: {e}")
        return out

    def update_discovered_kid_mention_count(self, user_id: str, name: str, count: int) -> None:
        """Set mention_count to MAX(existing, count) for the discovered_kids
        row matching (user_id, name) where status='pending'. Used by
        Path 3 of discovery to reflect actual pending_events frequency
        instead of the upsert default of 1. Never decreases the count."""
        if not name or not count or count <= 0:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE discovered_kids
                       SET mention_count = MAX(mention_count, ?)
                       WHERE user_id = ? AND LOWER(name) = LOWER(?) AND status = 'pending'""",
                    (int(count), user_id, name.strip()),
                )
                conn.commit()
        except Exception as e:
            print(f"[DB] update_discovered_kid_mention_count failed for {name!r}: {e}")

    def get_discovery_signal_counts(self, user_id: str, name: str) -> Dict[str, int]:
        """Compute distinct-email + distinct-sender counts for a discovered
        kid name from pending_events rows attributed to them.

        Used by the discovery surfacing gate to suppress single-source /
        single-email mentions (e.g. a memorial newsletter mentioning a
        non-customer kid 12 times in one email from one organization).

        Returns:
            {'distinct_email_count': int, 'distinct_sender_count': int}

        Edge cases:
        - Empty / unknown name -> both counts 0.
        - Older pending_events rows pre-date the source_sender migration
          (Apr 2026). Those rows still contribute to distinct_email_count
          via source_email_id; their missing sender data just doesn't
          contribute to distinct_sender_count. The surfacing gate's OR
          clause means multi-email signals still pass through cleanly
          even when sender data is missing entirely.
        - PDF-uploaded rows (source_sender='upload@dailynest.io') always
          have source_email_id='' because there was no source email. We
          count each distinct event_id as if it were a distinct email so
          a kid with 10 PDF events can still cross the surfacing gate.
          Without this, PDF-only kids are structurally invisible to the
          gate.
        """
        name_clean = (name or '').strip()
        if not name_clean:
            return {'distinct_email_count': 0, 'distinct_sender_count': 0}
        name_lower = name_clean.lower()
        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = None
        email_ids = set()
        sender_domains = set()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT event_id, source_email_id, source_sender
                       FROM pending_events
                       WHERE user_id = ? AND LOWER(child_name) = ?""",
                    (user_id, name_lower),
                )
                for row in cursor.fetchall():
                    event_id, eid, sender = row[0], row[1], row[2]
                    sender_lower = (sender or '').strip().lower()
                    if sender_lower == 'upload@dailynest.io':
                        # PDF upload: event_id stands in for source_email_id
                        # so distinct events count as distinct emails.
                        if event_id:
                            email_ids.add(event_id)
                    elif eid:
                        email_ids.add(eid)
                    if sender and extract_domain:
                        d = (extract_domain(sender) or '').strip().lower()
                        if d:
                            sender_domains.add(d)
        except Exception as e:
            print(f"[DB] get_discovery_signal_counts failed for {name!r}: {e}")
        return {
            'distinct_email_count': len(email_ids),
            'distinct_sender_count': len(sender_domains),
        }

    def get_pending_or_dismissed_discovered_kid_names(self, user_id: str) -> List[str]:
        """Return lowercased names of this user's discovered_kids whose
        status is pending OR dismissed.

        Used by _resolve_to_existing_child's tier 4 (nickname dictionary)
        as guard 2: if any equivalence-class member appears here, the
        parent has either not yet decided about the suggestion (pending)
        or explicitly rejected it (dismissed). Either way, the dictionary
        must abstain — silently auto-merging after the parent dismissed
        would erode trust in a memory product where "Not Mine" needs to
        mean something durable.

        Returns lowercased strings so the caller can do set-intersection
        against an equivalence class (also lowercased) without per-name
        normalization.
        """
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT name FROM discovered_kids
                       WHERE user_id = ?
                         AND status IN ('pending', 'dismissed')
                         AND name IS NOT NULL
                         AND TRIM(name) != ''""",
                    (user_id,),
                )
                return [
                    (r[0] or '').strip().lower()
                    for r in cursor.fetchall()
                    if r[0] and r[0].strip()
                ]
        except Exception as e:
            print(f"[DB] get_pending_or_dismissed_discovered_kid_names "
                  f"failed for user_id={user_id!r}: {e}")
            return []

    def list_pending_discovered_kids(self, user_id: str,
                                       apply_threshold: bool = False) -> List[Dict]:
        """Return pending suggestions sorted by mention_count descending.

        Filters out any suggestion whose name shares ANY word (lowercase)
        with a registered kid's name. This catches:
        - direct matches (registered "Oliver" vs discovered "Oliver")
        - full-name variants (registered "Oliver" vs discovered "Oliver
          Davis"; registered "Mary Jane" vs discovered "Mary")
        - the rare case where a pending row pre-dates registration and
          add_child's auto-dismiss didn't catch it (e.g., registered via
          a code path that bypassed add_child, or registered with extra
          whitespace, etc.)

        Without this guard, parents would see kids they've already
        registered re-surface in the discovery card.

        apply_threshold (default False): when True, apply the hybrid
        Surface A threshold — a row only passes when
            mention_count >= 5
          OR
            mention_count >= 20% of the user's total non-Family pending
            kid-attributed mentions.
        Used by the digest "Heads up" card to suppress one-off cousin /
        classmate mentions once recall improves. Surface B (the slim
        banner) and other callers leave this False to preserve the
        existing surfacing gate semantics.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Build the set of words used in any registered kid's name
            cursor.execute(
                "SELECT name FROM children WHERE user_id = ?", (user_id,)
            )
            registered_word_sets = []
            for row in cursor.fetchall():
                name = (row['name'] or '').strip().lower()
                if name:
                    registered_word_sets.append(set(name.split()))

            cursor.execute(
                """SELECT * FROM discovered_kids
                   WHERE user_id = ? AND status = 'pending'
                   ORDER BY mention_count DESC, last_seen DESC""",
                (user_id,),
            )
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                disc_name = (d.get('name') or '').strip().lower()
                if not disc_name:
                    continue
                disc_words = set(disc_name.split())
                # Skip if this discovery shares any word with a registered
                # kid's name.
                if any(reg_words & disc_words for reg_words in registered_word_sets):
                    continue
                if d.get('sample_subjects'):
                    try:
                        d['sample_subjects'] = json.loads(d['sample_subjects'])
                    except (TypeError, ValueError):
                        d['sample_subjects'] = []
                results.append(d)

            if apply_threshold and results:
                # Hybrid: mention_count >= 5 OR >= 20% of the user's
                # total non-Family pending mentions. Denominator excludes
                # Family/Both/Unknown variants and empty/null child_name.
                per_kid = self.count_pending_events_per_child(user_id) or {}
                total_mentions = sum(per_kid.values())
                filtered = []
                for d in results:
                    mc = int(d.get('mention_count') or 0)
                    if mc >= 5:
                        filtered.append(d)
                        continue
                    if total_mentions > 0 and (mc / total_mentions) >= 0.20:
                        filtered.append(d)
                        continue
                results = filtered

            return results

    def mark_discovered_kid(self, suggestion_id: str, status: str):
        """Mark a discovered kid suggestion as 'added' or 'dismissed'."""
        if status not in ('added', 'dismissed', 'pending'):
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE discovered_kids SET status = ? WHERE id = ?",
                (status, suggestion_id),
            )
            conn.commit()

    def dismiss_all_discovered_kids(self, user_id: str) -> int:
        """Bulk-mark every pending discovered-kid suggestion for this
        user as dismissed. Used by the "Ignore all" / "None of these
        are mine" button on Settings → Children. Returns the row count
        for the caller's logging.
        """
        if not user_id:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE discovered_kids SET status = 'dismissed' "
                "WHERE user_id = ? AND status = 'pending'",
                (user_id,),
            )
            conn.commit()
            return cursor.rowcount

    def get_discovered_kid(self, suggestion_id: str) -> Optional[Dict]:
        """Get a single discovered_kid row by id (any status)."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM discovered_kids WHERE id = ?", (suggestion_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ LEARNED SENDERS (sender domain -> classification) ============

    def upsert_learned_sender(self, user_id: str, domain: str,
                              classification: str) -> None:
        """Bind a sender domain to a classification, or increment its
        confidence if the same binding already exists.

        classification examples:
          'school:Ethical Culture Fieldston School'
          'skip'

        If a different classification already exists for this domain
        (e.g. switching from 'skip' to 'school:Foo'), the existing row's
        classification is REPLACED and confidence reset to 1. This keeps
        bindings adaptable when the system or user updates their mind.
        """
        domain = (domain or '').strip().lower()
        if not domain or not classification:
            return
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, classification FROM learned_senders WHERE user_id = ? AND domain = ?",
                (user_id, domain),
            )
            row = cursor.fetchone()
            if row:
                if row['classification'] == classification:
                    cursor.execute(
                        "UPDATE learned_senders SET confidence = confidence + 1, "
                        "last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                        (row['id'],),
                    )
                else:
                    cursor.execute(
                        "UPDATE learned_senders SET classification = ?, confidence = 1, "
                        "last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                        (classification, row['id']),
                    )
            else:
                cursor.execute(
                    "INSERT INTO learned_senders (user_id, domain, classification) "
                    "VALUES (?, ?, ?)",
                    (user_id, domain, classification),
                )
            conn.commit()

    def get_learned_sender(self, user_id: str, domain: str) -> Optional[Dict]:
        """Look up a binding by exact domain (case-insensitive)."""
        domain = (domain or '').strip().lower()
        if not domain:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM learned_senders WHERE user_id = ? AND domain = ?",
                (user_id, domain),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_learned_senders(self, user_id: str) -> List[Dict]:
        """Return every learned sender binding for a user, newest first."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM learned_senders WHERE user_id = ? "
                "ORDER BY last_seen DESC",
                (user_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_sender_kid_bindings_grouped(
        self, user_id: str, limit: int = 30
    ) -> List[Dict]:
        """Fetch sender-kid bindings for a user, grouped by domain, with
        binding-strength logic applied (Ship 1 gate-2 approved May 7 2026).

        Returns a list of dicts, most-recent senders first:
            {
                'domain': str,
                'mode': 'single' | 'multi',
                'default_kid': str | None,   # set when mode='single'
                'kids': List[str],           # all kid_names bound to domain
                'last_corrected_at': str,
            }

        Binding strength rules:
          - 0 rows for a domain: domain not returned.
          - 1 row: mode='single', default_kid = that row's kid_name.
          - 2+ rows: mode='multi', default_kid=None. The kids list is
                    surfaced to the parser as routing priors but no
                    default is applied; the parser routes each email
                    by its content.

        Why the threshold is 2 (changed 2026-05-12): the modal
        DailyNest customer has two kids at the same school, so a
        single school sender naturally gets corrected to both kids
        over time. At the previous 3+ threshold a two-kid family
        could not reach multi mode structurally (a household with N
        registered kids can produce at most N distinct kid_name rows
        per domain), so the parser kept defaulting to one kid via a
        count + age tiebreaker and silently misrouted the other
        kid's emails. Two distinct corrected kids on one sender is
        a strong signal that attribution should be content-driven,
        not prior-driven.

        Caps returned domains at `limit`, ordered by most-recent
        correction across any of that domain's rows. Eviction via cap
        is what does the work of decay logic in V1: stale bindings
        sit in the table without polluting the prompt.
        """
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT domain, kid_name, correction_count,
                              created_at, last_corrected_at
                       FROM sender_kid_bindings
                       WHERE user_id = ?
                       ORDER BY domain ASC, last_corrected_at DESC""",
                    (user_id,),
                )
                rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[Bindings] list_sender_kid_bindings_grouped failed: {e}")
            return []

        by_domain: Dict[str, List[Dict]] = {}
        for row in rows:
            d = (row.get('domain') or '').strip().lower()
            if not d:
                continue
            by_domain.setdefault(d, []).append(row)

        results = []
        for domain, group in by_domain.items():
            kids = [(r.get('kid_name') or '').strip() for r in group]
            most_recent = max((r.get('last_corrected_at') or '') for r in group)

            if len(group) >= 2:
                mode = 'multi'
                default_kid = None
            else:
                # Exactly 1 row: single-kid binding. The sort below is
                # a no-op when there is only one row, but kept as a
                # defensive default-picker so the branch is robust to
                # any future threshold change.
                sorted_group = sorted(
                    group,
                    key=lambda r: (
                        -(r.get('correction_count') or 0),
                        r.get('created_at') or '',
                    ),
                )
                mode = 'single'
                default_kid = (sorted_group[0].get('kid_name') or '').strip() or None

            results.append({
                'domain': domain,
                'mode': mode,
                'default_kid': default_kid,
                'kids': kids,
                'last_corrected_at': most_recent,
            })

        results.sort(key=lambda r: r['last_corrected_at'], reverse=True)
        return results[:limit]

    def get_user_corrected_bindings(self, user_id: str) -> Dict[str, set]:
        """Map of {domain_lower: {kid_name, ...}} for USER-CORRECTED bindings
        only (source='correction'). Powers the PILL_EVIDENCE_BAR 'user_binding'
        evidence class: a sender the parent has explicitly re-attributed to a
        kid is authoritative, so a row from that sender to that kid keeps its
        pill even when the email itself never names the kid.

        Auto-inferred bindings (source='auto') are DELIBERATELY EXCLUDED — they
        are themselves guesses, so they can't count as evidence against the bar.
        Fail-open: any error returns {} (every affected item falls back to
        'inferred', the safe/conservative class). Read-only."""
        out: Dict[str, set] = {}
        if not user_id:
            return out
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                # source defaults to 'correction' (schema DEFAULT), so a NULL
                # source is treated as a correction too — matches the aggregator's
                # "never overwrite a correction" contract.
                cursor.execute(
                    """SELECT domain, kid_name FROM sender_kid_bindings
                       WHERE user_id = ?
                         AND (source = 'correction' OR source IS NULL)""",
                    (user_id,),
                )
                for domain, kid_name in cursor.fetchall():
                    d = (domain or '').strip().lower()
                    k = (kid_name or '').strip()
                    if d and k:
                        out.setdefault(d, set()).add(k)
        except Exception as e:
            print(f"[Bindings] get_user_corrected_bindings failed: {e}")
            return {}
        return out

    def delete_learned_sender(self, user_id: str, domain: str) -> int:
        """Remove a single binding (admin tool). Returns rows deleted."""
        domain = (domain or '').strip().lower()
        if not domain:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM learned_senders WHERE user_id = ? AND domain = ?",
                (user_id, domain),
            )
            count = cursor.rowcount
            conn.commit()
            return count

    # -------- Learned marketing senders (base-wide auto-suppression) --------

    def get_active_marketing_domains(self) -> set:
        """Set of domains the learner has confirmed as marketing (suppressed).
        Unioned with the hardcoded list by is_marketing_sender()."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT domain FROM learned_marketing_senders WHERE status = 'active'"
            ).fetchall()
            return {r[0] for r in rows}

    def get_cleared_marketing_domains(self) -> set:
        """Domains manually/AI exonerated — sticky, never re-flag."""
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT domain FROM learned_marketing_senders WHERE status = 'cleared'"
            ).fetchall()
            return {r[0] for r in rows}

    def upsert_learned_marketing_sender(self, domain: str, *, status: str,
                                        score: int = 0, reason: str = '',
                                        sample_subjects: str = '',
                                        user_count: int = 0,
                                        family_events: int = 0) -> None:
        """Insert/update a learned marketing sender. A 'cleared' row is sticky —
        never downgrade it back to 'active' here (the caller filters cleared out
        before the AI step, so this only writes new verdicts)."""
        domain = (domain or '').strip().lower()
        if not domain:
            return
        with self._connection() as conn:
            conn.execute(
                """INSERT INTO learned_marketing_senders
                       (domain, status, score, reason, sample_subjects,
                        user_count, family_events, first_flagged_at, last_evaluated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                   ON CONFLICT(domain) DO UPDATE SET
                       status = excluded.status,
                       score = excluded.score,
                       reason = excluded.reason,
                       sample_subjects = excluded.sample_subjects,
                       user_count = excluded.user_count,
                       family_events = excluded.family_events,
                       last_evaluated_at = CURRENT_TIMESTAMP""",
                (domain, status, score, reason, sample_subjects,
                 user_count, family_events),
            )
            conn.commit()

    def clear_marketing_sender(self, domain: str, reason: str = 'manual') -> int:
        """Exonerate a domain (set status='cleared', sticky). Returns rows touched."""
        domain = (domain or '').strip().lower()
        if not domain:
            return 0
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO learned_marketing_senders (domain, status, reason)
                   VALUES (?, 'cleared', ?)
                   ON CONFLICT(domain) DO UPDATE SET
                       status = 'cleared', reason = excluded.reason,
                       last_evaluated_at = CURRENT_TIMESTAMP""",
                (domain, f'cleared: {reason}'[:80]),
            )
            n = cur.rowcount
            conn.commit()
            return n

    def activate_marketing_sender(self, domain: str, reason: str = 'manual') -> int:
        """Promote a reviewed SHADOW suspect to enforced status='active' WITHOUT
        clobbering its accrued stats (score/samples/counts). Returns rows touched.
        Only updates an existing NON-cleared row — a domain must have been surfaced
        (shadow) first; never invents an active row from nothing, and NEVER
        resurrects a 'cleared' (exonerated, sticky) sender — a stray activate link
        or typo must not un-clear a deliberately-kept school/foundation sender."""
        domain = (domain or '').strip().lower()
        if not domain:
            return 0
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """UPDATE learned_marketing_senders
                       SET status = 'active', reason = ?,
                           last_evaluated_at = CURRENT_TIMESTAMP
                   WHERE domain = ? AND status != 'cleared'""",
                (f'activated: {reason}'[:80], domain),
            )
            n = cur.rowcount
            conn.commit()
            return n

    def list_learned_marketing_senders(self) -> List[Dict]:
        """All rows for the audit endpoint."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM learned_marketing_senders "
                "ORDER BY status, score DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def purge_old_discovery_telemetry(self, days: int = 90) -> int:
        """Hard-delete discovery_telemetry rows older than `days` days.

        Inbox-derived third-party names (the noticed_name column) deserve
        a finite retention window — coaches, classmates, teachers, and
        random capitalized email tokens shouldn't accumulate indefinitely
        in a debug log. Runs system-wide (no user_id filter) from the
        nightly scheduler job. Plain DELETE — no VACUUM — to sidestep the
        VACUUM lock at this volume.

        Returns the count of rows deleted.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM discovery_telemetry "
                "WHERE created_at < datetime('now', ?)",
                (f'-{int(days)} days',),
            )
            count = cursor.rowcount
            conn.commit()
            return count

    def expire_old_discovered_kids(self, user_id: str, days: int = 14) -> int:
        """Auto-dismiss pending discovered_kid suggestions whose last mention
        is older than N days.

        Uses last_seen as the anchor — only expires names we haven't
        seen in N days. As long as the name keeps re-appearing (Path 3
        re-upserts on every digest run, which updates last_seen), the
        row stays alive. This prevents the system from sealing an
        actively-mentioned kid just because a busy parent never clicked
        within their first 14 days of seeing the prompt.

        If a row is dismissed by this method, upsert_discovered_kid will
        not reopen it (it respects the dismissed status). The user can
        still manually add the kid via Settings -> Children at any time.

        Returns the number of rows expired.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE discovered_kids
                   SET status = 'dismissed'
                   WHERE user_id = ?
                     AND status = 'pending'
                     AND last_seen <= datetime('now', ?)""",
                (user_id, f'-{int(days)} days'),
            )
            count = cursor.rowcount
            conn.commit()
            return count

    # ============ WATCHED SENDERS MANAGEMENT ============

    def add_watched_sender(self, user_id: str, sender_pattern: str, label: str = None) -> int:
        """Add a watched sender for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO watched_senders (user_id, sender_pattern, label)
                   VALUES (?, ?, ?)""",
                (user_id, sender_pattern, label)
            )
            conn.commit()
            return cursor.lastrowid

    def get_user_watched_senders(self, user_id: str) -> List[Dict]:
        """Get all watched senders for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM watched_senders WHERE user_id = ? ORDER BY label, sender_pattern",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def delete_watched_sender(self, sender_id: int):
        """Delete a watched sender."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM watched_senders WHERE id = ?", (sender_id,))
            conn.commit()

    # ============ BLOCKED SENDERS / DOMAINS ============
    # User-driven prune list. Smart_scanner consults both BEFORE
    # classifying so a removed sender stays gone.

    def block_sender(self, user_id: str, sender_email: str) -> int:
        """Block a single sender email for a user. Idempotent — INSERT
        OR IGNORE on the (user_id, sender_email) unique key. Returns
        the row id (existing if already blocked)."""
        normalized = (sender_email or '').strip().lower()
        if not normalized:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO blocked_senders (user_id, sender_email) VALUES (?, ?)",
                (user_id, normalized),
            )
            conn.commit()
            cursor.execute(
                "SELECT id FROM blocked_senders WHERE user_id = ? AND sender_email = ?",
                (user_id, normalized),
            )
            row = cursor.fetchone()
            return row[0] if row else 0

    def block_domain(self, user_id: str, domain: str) -> int:
        """Block a whole email domain for a user (e.g., '@fieldston.org'
        or 'fieldston.org' — both forms accepted, stored without @)."""
        normalized = (domain or '').strip().lower().lstrip('@')
        if not normalized:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT OR IGNORE INTO blocked_domains (user_id, domain) VALUES (?, ?)",
                (user_id, normalized),
            )
            conn.commit()
            cursor.execute(
                "SELECT id FROM blocked_domains WHERE user_id = ? AND domain = ?",
                (user_id, normalized),
            )
            row = cursor.fetchone()
            return row[0] if row else 0

    def unblock_sender(self, user_id: str, block_id: int):
        """Remove a blocked_senders row. user_id check enforces ownership."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM blocked_senders WHERE id = ? AND user_id = ?",
                (block_id, user_id),
            )
            conn.commit()

    def unblock_domain(self, user_id: str, block_id: int):
        """Remove a blocked_domains row. user_id check enforces ownership."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM blocked_domains WHERE id = ? AND user_id = ?",
                (block_id, user_id),
            )
            conn.commit()

    def get_blocked_senders(self, user_id: str) -> List[Dict]:
        """List all blocked single senders for a user (for the Blocked
        panel on /settings/senders)."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM blocked_senders WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_blocked_domains(self, user_id: str) -> List[Dict]:
        """List all blocked whole-domain entries for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM blocked_domains WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ DEMO-FUNNEL LEADS ============
    # Top-of-funnel email captures from /mothers-day. See _init_db
    # docstring for the full lifecycle.

    def upsert_demo_funnel_lead(self, email: str,
                                 utm_source: str = None, utm_medium: str = None,
                                 utm_campaign: str = None, utm_content: str = None) -> int:
        """Insert a new demo-funnel lead, or return the existing row's id
        if this email has already entered the funnel. Idempotent — same
        email re-submitting the form doesn't create duplicates and
        doesn't reset the briefing schedule. Returns the lead id."""
        normalized = (email or '').strip().lower()
        if not normalized:
            raise ValueError('email required')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM demo_funnel_leads WHERE email = ?",
                (normalized,),
            )
            row = cursor.fetchone()
            if row:
                # Existing lead — don't reset briefing schedule. We could
                # update UTM params if the new submission has them and the
                # old one was bare, but keep it simple for now.
                return row[0]
            cursor.execute(
                """INSERT INTO demo_funnel_leads
                       (email, utm_source, utm_medium, utm_campaign, utm_content)
                   VALUES (?, ?, ?, ?, ?)""",
                (normalized, utm_source, utm_medium, utm_campaign, utm_content),
            )
            conn.commit()
            return cursor.lastrowid

    def get_demo_funnel_lead(self, lead_id: int) -> Dict:
        """Fetch a single demo-funnel lead by id. Returns None if absent."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM demo_funnel_leads WHERE id = ?", (lead_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_demo_funnel_lead_by_email(self, email: str) -> Dict:
        """Fetch a lead by email. Used by the OAuth-completion hook to
        link a converting user back to the lead row for attribution."""
        normalized = (email or '').strip().lower()
        if not normalized:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM demo_funnel_leads WHERE email = ?", (normalized,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def mark_demo_funnel_briefing_sent(self, lead_id: int, briefing_num: int,
                                        error: str = None):
        """Mark a briefing as sent (or failed) on the lead row. Sets
        briefing_N_sent_at to now, or briefing_N_error to the error msg."""
        if briefing_num not in (1, 2, 3):
            raise ValueError('briefing_num must be 1, 2, or 3')
        with self._connection() as conn:
            cursor = conn.cursor()
            if error:
                cursor.execute(
                    f"UPDATE demo_funnel_leads "
                    f"SET briefing_{briefing_num}_error = ? "
                    f"WHERE id = ?",
                    (error[:500], lead_id),
                )
            else:
                cursor.execute(
                    f"UPDATE demo_funnel_leads "
                    f"SET briefing_{briefing_num}_sent_at = CURRENT_TIMESTAMP, "
                    f"    briefing_{briefing_num}_error = NULL "
                    f"WHERE id = ?",
                    (lead_id,),
                )
            conn.commit()

    def mark_demo_funnel_lead_click(self, lead_id: int, briefing_num: int = None):
        """Mark that the lead clicked the OAuth CTA from a briefing.
        Doesn't overwrite an earlier click — the FIRST click is what we
        attribute to (so a lead who clicks #1 then #2 stays attributed
        to #1 for click-through, but conversion attribution flows
        separately on the actual OAuth completion)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT clicked_oauth_at FROM demo_funnel_leads WHERE id = ?",
                (lead_id,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                return  # already marked
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET clicked_oauth_from_briefing = ?,
                       clicked_oauth_at = CURRENT_TIMESTAMP
                   WHERE id = ?""",
                (briefing_num, lead_id),
            )
            conn.commit()

    def mark_demo_funnel_lead_unsubscribed(self, lead_id: int):
        """Lead clicked 'Skip the rest of the samples'. Flips status
        so the scheduler tick (which filters status='demo_funnel')
        skips them on the next pass. Idempotent and only fires for
        active demo leads — won't re-flip a converted lead."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET status = 'unsubscribed_demo'
                   WHERE id = ? AND status = 'demo_funnel'""",
                (lead_id,),
            )
            conn.commit()

    def mark_demo_funnel_lead_converted(self, lead_id: int, user_id: str,
                                         conversion_briefing: int = None):
        """Lead has completed OAuth → real account. Flips status, links
        to the user record, and stamps the conversion briefing for
        attribution. Idempotent — re-converting (rare; user re-runs
        OAuth) preserves the original conversion data."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT converted_at FROM demo_funnel_leads WHERE id = ?",
                (lead_id,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                return  # already converted
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET status = 'converted_oauth',
                       converted_at = CURRENT_TIMESTAMP,
                       converted_user_id = ?,
                       conversion_briefing = COALESCE(?, conversion_briefing)
                   WHERE id = ?""",
                (user_id, conversion_briefing, lead_id),
            )
            conn.commit()

    def get_demo_funnel_leads_due(self, briefing_num: int) -> List[Dict]:
        """Fetch leads who are due for briefing N. Used by the scheduler
        every ~15 min. Filter logic:

          - briefing 2: signed up >= 24h ago, briefing_1 sent, briefing_2 NOT sent,
            still in 'demo_funnel' status (not converted), and current ET
            time is at-or-after 06:47 ET on the day-after-signup.
          - briefing 3: same shape, +24h further out.

        SQL handles the "due time has passed" half via CURRENT_TIMESTAMP
        comparisons; the caller filters to ET 06:47+ before sending so
        we don't deliver at midnight UTC. Keeps SQL straightforward."""
        if briefing_num not in (2, 3):
            raise ValueError('briefing_num must be 2 or 3 for due query')
        prev_num = briefing_num - 1
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT * FROM demo_funnel_leads
                    WHERE status = 'demo_funnel'
                      AND briefing_{prev_num}_sent_at IS NOT NULL
                      AND briefing_{briefing_num}_sent_at IS NULL
                      AND briefing_{prev_num}_sent_at <= datetime('now', '-20 hours')
                """,
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_demo_funnel_leads(self, limit: int = 200) -> List[Dict]:
        """For the /admin/demo-funnel page. Most-recent first."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM demo_funnel_leads ORDER BY signup_at DESC LIMIT ?",
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def is_sender_blocked(self, user_id: str, sender: str) -> bool:
        """Is this sender (raw Gmail-style 'Name <email@domain>' OR
        bare email) blocked for this user? Returns True if either:
          - the exact email address is in blocked_senders, OR
          - the email's domain is in blocked_domains.
        Domain block beats sender — overrides any add to watched_senders.
        Tolerant of malformed sender strings (returns False)."""
        if not sender:
            return False
        # Extract bare email from sender string
        import re as _re
        m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', sender)
        if not m:
            return False
        email_addr = m.group(1).strip().lower()
        # Pull domain via existing helper for consistent normalization
        try:
            from sender_utils import extract_domain
            domain = (extract_domain(sender) or '').strip().lower()
        except Exception:
            domain = email_addr.rsplit('@', 1)[-1] if '@' in email_addr else ''
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM blocked_senders WHERE user_id = ? AND sender_email = ? LIMIT 1",
                    (user_id, email_addr),
                )
                if cursor.fetchone():
                    return True
                if domain:
                    cursor.execute(
                        "SELECT 1 FROM blocked_domains WHERE user_id = ? AND domain = ? LIMIT 1",
                        (user_id, domain),
                    )
                    if cursor.fetchone():
                        return True
        except Exception as e:
            print(f"[DB] is_sender_blocked failed for {sender!r}: {e}")
            return False
        return False

    def get_active_senders_for_user(self, user_id: str, days_back: int = 30, limit: int = 100) -> List[Dict]:
        """Pull the deduped list of senders that have ACTUALLY been
        feeding this user's digest from processed_emails over the
        recent window. Used by the redesigned /settings/senders page
        to show the user what DailyNest is currently watching, not
        just the manually-added watched_senders subset.

        Filters out blocked senders/domains so the page reflects
        current state. Returns a list of {sender_email, domain,
        display_name, count, last_seen} dicts sorted by recency."""
        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = lambda s: ''
        import re as _re
        out = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT sender, MAX(processed_at) AS last_seen, COUNT(*) AS n
                        FROM processed_emails
                        WHERE user_id = ?
                          AND processed_at >= datetime('now', '-{int(days_back)} days')
                        GROUP BY sender
                        ORDER BY last_seen DESC
                        LIMIT ?""",
                    (user_id, limit),
                )
                for row in cursor.fetchall():
                    raw_sender, last_seen, n = row[0], row[1], row[2]
                    if not raw_sender:
                        continue
                    m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', raw_sender)
                    if not m:
                        continue
                    email_addr = m.group(1).strip().lower()
                    if email_addr in out:
                        out[email_addr]['count'] += n
                        if last_seen and (not out[email_addr]['last_seen']
                                          or last_seen > out[email_addr]['last_seen']):
                            out[email_addr]['last_seen'] = last_seen
                        continue
                    name_match = _re.match(r'^\s*"?([^<"]+?)"?\s*<', raw_sender)
                    display = name_match.group(1).strip() if name_match else email_addr
                    domain = (extract_domain(raw_sender) or '').strip().lower()
                    out[email_addr] = {
                        'sender_email': email_addr,
                        'display_name': display,
                        'domain': domain,
                        'count': n,
                        'last_seen': last_seen,
                    }
        except Exception as e:
            print(f"[DB] get_active_senders_for_user failed: {e}")
            return []
        # Filter out blocked senders/domains
        blocked_emails = {b['sender_email'] for b in self.get_blocked_senders(user_id)}
        blocked_doms = {b['domain'] for b in self.get_blocked_domains(user_id)}
        filtered = [
            v for v in out.values()
            if v['sender_email'] not in blocked_emails
            and v['domain'] not in blocked_doms
        ]
        filtered.sort(key=lambda x: (x['last_seen'] or ''), reverse=True)
        return filtered

    # ============ EMAIL PROCESSING (now user-aware) ============

    def is_email_processed(self, email_id: str, user_id: str = None) -> bool:
        """Check if an email has already been processed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT 1 FROM processed_emails WHERE email_id = ? AND user_id = ?",
                    (email_id, user_id)
                )
            else:
                # Legacy single-user mode
                cursor.execute(
                    "SELECT 1 FROM processed_emails WHERE email_id = ?",
                    (email_id,)
                )
            return cursor.fetchone() is not None

    def mark_email_processed(self, email_id: str, subject: str, sender: str,
                             user_id: str = None, disposition: str = None,
                             disposition_reason: str = None):
        """Mark an email as processed (i.e. CAPTURED into the digest pipeline).

        C1 source disposition ledger (Amendment C1): when `disposition` is
        passed (scanner does so behind SOURCE_LEDGER_ENABLED), also record the
        terminal disposition + reason + timestamp. This is pure annotation of
        a captured row — it never changes which emails get a row, so dedupe
        semantics (is_email_processed) are unaffected.

        Uses ON CONFLICT DO UPDATE (not INSERT OR REPLACE) so a re-mark
        preserves the existing ledger columns when the caller passes no
        disposition — INSERT OR REPLACE deletes-and-reinserts, which would null
        a disposition written on an earlier scan (e.g. after the flag is turned
        off). When disposition IS passed, it overwrites the prior value."""
        with self._connection() as conn:
            cursor = conn.cursor()
            _now = datetime.now()
            if disposition is None:
                # Insert the row if new; on re-mark refresh subject/sender/
                # processed_at but LEAVE the ledger columns as they were.
                cursor.execute(
                    """INSERT INTO processed_emails
                       (email_id, user_id, subject, sender, processed_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(email_id, user_id) DO UPDATE SET
                         subject=excluded.subject,
                         sender=excluded.sender,
                         processed_at=excluded.processed_at""",
                    (email_id, user_id, subject, sender, _now)
                )
            else:
                cursor.execute(
                    """INSERT INTO processed_emails
                       (email_id, user_id, subject, sender, processed_at,
                        disposition, disposition_reason, disposition_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(email_id, user_id) DO UPDATE SET
                         subject=excluded.subject,
                         sender=excluded.sender,
                         processed_at=excluded.processed_at,
                         disposition=excluded.disposition,
                         disposition_reason=excluded.disposition_reason,
                         disposition_at=excluded.disposition_at""",
                    (email_id, user_id, subject, sender, _now,
                     disposition, disposition_reason, _now)
                )
            conn.commit()

    def add_pending_event(self, event_id: str, title: str, start_time: str,
                          end_time: str = None, description: str = None,
                          all_day: bool = False, child_name: str = None,
                          source_email_id: str = None, user_id: str = None,
                          source_subject: str = None, source_sender: str = None,
                          memory_type: str = 'durable',
                          activity_type: str = None,
                          priority: bool = False,
                          thread_id: str = '',
                          event_group_id: int = None,
                          date_authority: int = None,
                          attribution_evidence: str = None,
                          date_stripped: bool = False,
                          door_kid_source: str = None,
                          date_resolved: str = None,
                          date_span_ok: int = None) -> str:
        """
        Add a calendar event pending user confirmation.
        Skips inserting if a similar event (same user, same date, similar title)
        already exists — prevents duplicates when the same event is mentioned
        in multiple emails.

        Phase A.3: child_name is canonicalized through the resolver before
        the INSERT so parser-extracted variants ("Vivienne Davis") land
        under the registered kid's canonical name ("Vivienne"). Prevents
        the Kid Timeline and On Deck picker from fragmenting across name
        variants of the same kid.

        date_stripped (UNDATED_EVENT_PERSIST, 2026-08-03): pass True ONLY when
        start_time is '' because a guard stripped a date it could not trust.
        Stamps pending_events.date_stripped=1, which is what separates this row
        from the OTHER empty-start_time population (demote_event_dateless), so
        get_week_ahead_events can resurface it without dragging demoted rows
        back in. Default False = today's behavior exactly.

        door_kid_source / date_resolved / date_span_ok (Alembic 0031):
        persist-time clue-door decision. NULL = door did not run or the
        row predates the column. Dedup hits do not overwrite these.
        """
        if user_id and child_name:
            child_name = self._canonicalize_for_write(
                user_id, child_name, log_prefix='add_pending_event'
            )

        # Source stitcher: when source_email_id is present but the caller
        # didn't pass subject/sender, fill them from processed_emails.
        # Originally built as a workaround for the child_history ->
        # pending_events backfill when that table stored NEITHER column.
        # That is no longer true: child_history gained source_sender
        # (mid-2026 migration) and source_subject (2026-08-03), and the
        # backfill callers carry both forward under BACKFILL_PROVENANCE_CARRY
        # (see scripts/backfill_pending_events_from_child_history.py:
        # orphan_event_kwargs). This stitcher is now a FALLBACK for
        # pre-migration history rows and for any caller that passes nothing.
        # Makes downstream source-aware logic (dedup, "See email" links,
        # school routing validator) work uniformly regardless of which
        # caller path produced the row.
        if user_id and source_email_id and (not source_subject or not source_sender):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT subject, sender FROM processed_emails "
                        "WHERE email_id = ? AND user_id = ? LIMIT 1",
                        (source_email_id, user_id)
                    )
                    row = cur.fetchone()
                if row:
                    fetched_subject, fetched_sender = row[0], row[1]
                    if not source_subject and fetched_subject:
                        source_subject = fetched_subject
                    if not source_sender and fetched_sender:
                        source_sender = fetched_sender
            except sqlite3.Error as e:
                # Graceful degradation on SQLite-level errors only
                # (table missing, column drift, locked DB, etc.) — the
                # stitcher must not block the INSERT. Anything outside
                # sqlite3.Error (TypeError, KeyError on bad arg shape,
                # etc.) is a real bug and should propagate so we notice
                # fast instead of silently masking. Logged so a sudden
                # spike in stitcher failures is greppable in Render.
                print(
                    f"[add_pending_event source-stitcher] lookup failed "
                    f"for email_id={source_email_id!r} user={user_id!r}: "
                    f"exc_type={type(e).__name__} exc={e!r}"
                )

        # Write-time title cleaner + kid resolver. Two effects:
        #   1. Strip a leading "Name -- " / "Family -- " prefix from the
        #      title so the stored row is clean — every downstream
        #      surface (digest render, calendar export, edit dialog,
        #      kid timeline) reads the cleaned form without each having
        #      to re-strip.
        #   2. When the stripped prefix names a REGISTERED kid that
        #      disagrees with the incoming child_name, override
        #      child_name with the registered kid's canonical form.
        #      Fixes the upstream attribution bug where parser-produced
        #      "Myla -- Field Day & Family Picnic" was stored with
        #      child_name=Emmie. The title is the more reliable signal
        #      (it came directly from the email body); kid_name was a
        #      downstream guess that can be wrong.
        # The strip allowlist is registered kid names + first tokens +
        # generic labels — NOT any-capitalized-word, so legitimate
        # prefixes like "Boston -- field trip" stay intact.
        if user_id and title:
            try:
                from title_utils import clean_event_title
                children = self.get_user_children(user_id) or []
                roster: list = []
                seen_lower: set = set()
                for c in children:
                    n = (c.get('name') or '').strip()
                    if not n:
                        continue
                    if n.lower() not in seen_lower:
                        seen_lower.add(n.lower())
                        roster.append(n)
                    first = n.split()[0]
                    if first and first.lower() not in seen_lower:
                        seen_lower.add(first.lower())
                        roster.append(first)
                new_title, matched_name, matched_generic = clean_event_title(
                    title, roster
                )
                if new_title != title:
                    print(
                        f"[add_pending_event title-cleaner] "
                        f"matched_name={matched_name!r} "
                        f"matched_generic={matched_generic!r} "
                        f"old_title={title!r} new_title={new_title!r}"
                    )
                    title = new_title
                if matched_name:
                    # Map the matched candidate back to the registered
                    # kid's full name so child_name uses the canonical
                    # form (matched candidate may be a first token).
                    # Collect ALL registered kids whose first-token
                    # matches — if more than one, we can't safely pick
                    # (e.g. cousin / blended family with two kids sharing
                    # a first name). In that case keep the title strip
                    # but skip the override and log a WARN; silent
                    # wrong-attribution would be harder to debug than
                    # the original bug.
                    matched_first = matched_name.split()[0].lower()
                    canonical_matches: list = []
                    for c in children:
                        cname = (c.get('name') or '').strip()
                        if not cname:
                            continue
                        if (cname.lower() == matched_name.lower()
                                or cname.split()[0].lower() == matched_first):
                            if cname not in canonical_matches:
                                canonical_matches.append(cname)
                    if len(canonical_matches) > 1:
                        print(
                            f"[add_pending_event kid-resolver WARN] "
                            f"prefix {matched_name!r} matches multiple "
                            f"registered kids {canonical_matches!r} — "
                            f"keeping title-strip but skipping child_name "
                            f"override (was={child_name!r})"
                        )
                    elif canonical_matches:
                        canonical = canonical_matches[0]
                        kid_first = ((child_name or '').strip().split() or [''])[0].lower()
                        if kid_first != canonical.split()[0].lower():
                            print(
                                f"[add_pending_event kid-resolver] "
                                f"override child_name {child_name!r} -> "
                                f"{canonical!r} (title prefix said "
                                f"{matched_name!r})"
                            )
                            child_name = canonical
            except Exception as e:
                # Graceful degradation — title-cleaner failure must not
                # block the INSERT. Logged so we can spot persistent
                # failures (e.g. title_utils import error, schema drift).
                print(
                    f"[add_pending_event title-cleaner] failed for "
                    f"user={user_id!r} title={title!r}: "
                    f"exc_type={type(e).__name__} exc={e!r}"
                )

        date_part = (start_time or '')[:10]

        # Re-scan drift dedup (2026-06-05): the SAME email re-parsed in a LATER
        # scan can drift the parsed date, which escapes the same-DATE check below
        # and manufactures a duplicate (the Ramapo "Jun 22 / duplicate bus" bug).
        # If this email already produced a SIMILAR-titled event on a DIFFERENT day
        # in an EARLIER scan run, treat the new copy as drift: keep the first-seen
        # row (closest to source = correct date), enrich it if the new copy is
        # richer, and drop the drifted duplicate. Scoped to ONE source_email_id so
        # a genuine reschedule (which arrives as a NEW email) is untouched; gated
        # on an earlier created_at (> 5 min) so same-run multi-date events (one
        # email listing recurring dates, emitted in a single parse) both survive.
        if user_id and source_email_id and date_part:
            normalized_new = _normalize_event_title(title)
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT event_id, title, description, start_time,
                              source_subject, source_sender
                       FROM pending_events
                       WHERE user_id = ? AND source_email_id = ?
                         AND substr(start_time, 1, 10) != ?
                         AND created_at < datetime('now', '-5 minutes')
                       ORDER BY created_at ASC""",
                    (user_id, source_email_id, date_part),
                )
                for row in cursor.fetchall():
                    if _events_are_similar(
                        _normalize_event_title(row['title']),
                        normalized_new,
                        raw_a=row['title'] or '',
                        raw_b=title or '',
                    ):
                        updates = {}
                        if len(description or '') > len(row['description'] or ''):
                            updates['description'] = description
                        if len(title or '') > len(row['title'] or ''):
                            updates['title'] = title
                        try:
                            if source_subject and not row['source_subject']:
                                updates['source_subject'] = source_subject
                            if source_sender and not row['source_sender']:
                                updates['source_sender'] = source_sender
                        except (KeyError, IndexError):
                            pass
                        updates = _refuse_honoree_mismatch_updates(
                            updates, row['title'], row['description'],
                            event_id=row['event_id'])
                        if updates:
                            set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
                            cursor.execute(
                                f"UPDATE pending_events SET {set_clause} WHERE event_id = ?",
                                list(updates.values()) + [row['event_id']],
                            )
                            conn.commit()
                        print(
                            f"[add_pending_event rescan-drift] kept first-seen "
                            f"{(row['start_time'] or '')[:10]} title={row['title']!r}; "
                            f"dropped drifted copy dated {date_part} "
                            f"(email={source_email_id})"
                        )
                        # Tombstone fix: a machine-hidden survivor is
                        # resurrected by the re-arrival (flag-gated, fail-open).
                        _maybe_resurrect_hidden_row(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE (default OFF) — the same
                        # email re-parsed with the door now saying blank must
                        # not keep a guessed name on the first-seen survivor
                        # (flag-gated, fail-open).
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'], _kid_scope_set(child_name),
                            door_kid_source)
                        return row['event_id']

        # Dedupe: check if this user already has a similar event on the same date.
        # Uses fuzzy similarity (substring match + 60% word overlap) instead of
        # strict equality, so "The Brownstone Annual Benefit and Auction" and
        # "Brownstone Annual Benefit and Auction" collapse to one row.
        if user_id and date_part:
            normalized_new = _normalize_event_title(title)
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT event_id, title, description, date_authority
                       FROM pending_events
                       WHERE user_id = ? AND substr(start_time, 1, 10) = ?""",
                    (user_id, date_part)
                )
                for row in cursor.fetchall():
                    if _events_are_similar(
                        _normalize_event_title(row['title']),
                        normalized_new,
                        raw_a=row['title'] or '',
                        raw_b=title or '',
                    ):
                        # Duplicate found — if the new version has a longer/better description
                        # OR a longer/more descriptive title, update the existing row.
                        # Also backfill source_subject / source_sender if the new
                        # version has them and the existing row doesn't (helps
                        # the school-routing validator at display time).
                        existing_desc = row['description'] or ''
                        new_desc = description or ''
                        updates = {}
                        if len(new_desc) > len(existing_desc):
                            updates['description'] = new_desc
                        if len(title or '') > len(row['title'] or ''):
                            updates['title'] = title
                        try:
                            if source_subject and not row['source_subject']:
                                updates['source_subject'] = source_subject
                            if source_sender and not row['source_sender']:
                                updates['source_sender'] = source_sender
                        except (KeyError, IndexError):
                            # Old schema (pre-migration) — those columns
                            # don't exist yet. Skip the backfill.
                            pass
                        # Upgrade date_authority when a HIGHER-authority re-mention
                        # arrives (a guide-grounded re-parse should raise an
                        # existing NULL/original row's date trust). Monotonic — never
                        # lowers it — so the entity date-reconciliation sees the
                        # authoritative tier even on a row first stored before the
                        # column existed.
                        try:
                            _ex_auth = row['date_authority']
                        except (KeyError, IndexError):
                            _ex_auth = None
                        if date_authority is not None and (
                                _ex_auth is None or date_authority > _ex_auth):
                            updates['date_authority'] = date_authority
                        updates = _refuse_honoree_mismatch_updates(
                            updates, row['title'], row['description'],
                            event_id=row['event_id'])
                        if updates:
                            set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
                            cursor.execute(
                                f"UPDATE pending_events SET {set_clause} WHERE event_id = ?",
                                list(updates.values()) + [row['event_id']]
                            )
                            conn.commit()
                        # Tombstone fix (Aug 14 incident): if the matched row
                        # was machine-hidden, this re-arrival is evidence the
                        # hide was wrong — resurrect it (flag-gated, fail-open).
                        _maybe_resurrect_hidden_row(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE (default OFF) — a
                        # door-blank arrival about the same event still folds,
                        # but a GUESSED kid name on the visible survivor is
                        # cleared (flag-gated, fail-open).
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'], _kid_scope_set(child_name),
                            door_kid_source)
                        return row['event_id']

        # Fix #2 (2026-06-04): demote an obvious activity_type='camp' OVER-tag
        # ('Community Conversation about AI', 'All School Shabbat Dinner') at store
        # time so it never earns camp protection downstream. High-precision +
        # camp-sender-exempt (activity_normalize.demote_overtagged_camp). This runs
        # ONLY on the fresh-INSERT path below (the dedup early-return above never
        # reaches here), so existing rows are never retro-mutated. Fail-open.
        try:
            from activity_normalize import demote_overtagged_camp
            activity_type = demote_overtagged_camp(title, activity_type, source_sender)
        except Exception:
            pass

        with self._connection() as conn:
            cursor = conn.cursor()
            # INSERT OR IGNORE: the unique index on
            # (user_id, date, normalized_title) prevents racy duplicate
            # inserts from two concurrent digest runs. The pre-INSERT
            # SELECT above is still a useful fast-path (it returns the
            # existing event_id so callers get a stable identifier),
            # but the index is the actual correctness guarantee.
            _door = (door_kid_source or '').strip() or None
            _date_res = (date_resolved or '').strip() or None
            _span = None if date_span_ok is None else (1 if date_span_ok else 0)
            cursor.execute(
                """INSERT OR IGNORE INTO pending_events
                   (event_id, user_id, title, description, start_time, end_time,
                    all_day, child_name, source_email_id, source_subject,
                    source_sender, memory_type, activity_type, priority,
                    thread_id, event_group_id, date_authority,
                    attribution_evidence, date_stripped,
                    door_kid_source, date_resolved, date_span_ok)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (event_id, user_id, title, description, start_time, end_time,
                 1 if all_day else 0, child_name, source_email_id,
                 source_subject, source_sender,
                 memory_type if memory_type in ('transactional', 'durable', 'milestone', 'schedule_change') else 'durable',
                 activity_type, 1 if priority else 0,
                 thread_id, event_group_id, date_authority,
                 attribution_evidence, 1 if date_stripped else 0,
                 _door, _date_res, _span)
            )
            if cursor.rowcount == 0:
                # Unique index suppressed the insert and Stage A's Python
                # similarity check (above) missed the duplicate. Recover
                # the existing row's event_id using the SAME SQL
                # expressions the index is built on — without this we'd
                # return the fresh uuid, which doesn't resolve to any
                # row, and any affordance the renderer emits pointing at
                # it 404s (the orphan event_id bug).
                recovery_sql = (
                    "SELECT event_id FROM pending_events "
                    "WHERE user_id = ? "
                    f"  AND {_pending_events_date_sql('start_time')} "
                    f"      = {_pending_events_date_sql('?')} "
                    f"  AND {_pending_events_title_sql('title')} "
                    f"      = {_pending_events_title_sql('?')} "
                    "LIMIT 1"
                )
                cursor.execute(recovery_sql, (user_id, start_time, title))
                existing = cursor.fetchone()
                print(
                    f"[add_pending_event] dedup recovery: user={user_id} "
                    f"date={(start_time or '')[:10]} title={(title or '')!r}"
                )
                if existing and existing[0]:
                    conn.commit()
                    # Tombstone fix: the index-level dedup can also swallow a
                    # re-arrival against a machine-hidden row (flag-gated).
                    _maybe_resurrect_hidden_row(
                        cursor, 'pending_events', 'event_id', existing[0])
                    return existing[0]
                # Index says a row exists but the SELECT couldn't find
                # it. Should be unreachable; the log above flags it.
            conn.commit()
            return event_id

    # ============ Persistent entity store (foundation slice, SHADOW) ============
    # CRUD only. The resolver (entity_store.py) decides WHICH entity a row links
    # to; these methods just read/write event_entities + entity_links. Nothing
    # here touches the live render path. All scoped per user_id.

    def get_entities_for_user(self, user_id: str, entity_kind: str = None,
                              block_key: str = None) -> List[Dict]:
        """Return entity rows for a user, optionally filtered by kind and/or the
        deterministic block_key (the resolver's candidate-narrowing query)."""
        sql = "SELECT * FROM event_entities WHERE user_id = ?"
        params: list = [user_id]
        if entity_kind:
            sql += " AND entity_kind = ?"
            params.append(entity_kind)
        if block_key is not None:
            sql += " AND block_key = ?"
            params.append(block_key)
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]

    def create_entity(self, user_id: str, title: str, entity_kind: str,
                      event_date: str = None, org_domain: str = None,
                      kids: List[str] = None, activity_type: str = None,
                      block_key: str = None, source_email_ids: List[str] = None,
                      household_id: str = None) -> str:
        """Create one entity row and return its stable entity_id."""
        entity_id = str(uuid.uuid4())
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """INSERT INTO event_entities
                   (entity_id, user_id, household_id, title, entity_kind,
                    event_date, org_domain, kids, activity_type, block_key,
                    source_email_ids, mention_count, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1,
                           CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
                (entity_id, user_id, household_id, title, entity_kind,
                 (event_date or None), (org_domain or None),
                 json.dumps(sorted(set(kids or []))),
                 (activity_type or None), (block_key or None),
                 json.dumps(sorted(set(source_email_ids or [])))),
            )
            conn.commit()
        return entity_id

    def accumulate_entity(self, entity_id: str, *, title: str = None,
                          event_date: str = None, org_domain: str = None,
                          kids: List[str] = None, activity_type: str = None,
                          source_email_ids: List[str] = None) -> None:
        """Fold a new mention's facts INTO an existing entity. This is the
        accumulation that the per-email rows can't do: union the kid set + the
        provenance ids, keep the richest title, fill a missing date/org/type,
        bump mention_count, advance last_seen. Conservative — never overwrites a
        known date with a different one (the resolver already blocked on date),
        only fills NULLs and unions sets."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM event_entities WHERE entity_id = ?",
                        (entity_id,))
            row = cur.fetchone()
            if not row:
                return
            row = dict(row)
            new_title = row.get('title') or ''
            if title and len(title) > len(new_title):
                new_title = title
            cur_kids = set(json.loads(row.get('kids') or '[]'))
            for k in (kids or []):
                if k and k.strip().lower() not in ('family', 'unknown', ''):
                    cur_kids.add(k.strip())
            cur_srcs = set(json.loads(row.get('source_email_ids') or '[]'))
            for s in (source_email_ids or []):
                if s:
                    cur_srcs.add(s)
            cur.execute(
                """UPDATE event_entities SET
                       title = ?,
                       event_date = COALESCE(event_date, ?),
                       org_domain = COALESCE(org_domain, ?),
                       activity_type = COALESCE(activity_type, ?),
                       kids = ?,
                       source_email_ids = ?,
                       mention_count = mention_count + 1,
                       last_seen = CURRENT_TIMESTAMP
                   WHERE entity_id = ?""",
                (new_title, (event_date or None), (org_domain or None),
                 (activity_type or None),
                 json.dumps(sorted(cur_kids)),
                 json.dumps(sorted(cur_srcs)), entity_id),
            )
            conn.commit()

    def update_entity_date(self, entity_id: str, new_date: str,
                           source_email_id: str = None) -> None:
        """Move an entity to a NEW event_date (the reschedule moved-to re-link,
        entity_store Fix 2). Unlike accumulate_entity's COALESCE-fill, this
        explicitly OVERWRITES the date because the incoming row carried a
        high-precision moved-to signal. Also re-derives the date component of the
        stored block_key so future rows on the new date land on this entity, and
        records the moving email in source_email_ids for provenance. No-op if the
        entity is gone."""
        new_day = (new_date or '')[:10]
        if not new_day:
            return
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM event_entities WHERE entity_id = ?",
                        (entity_id,))
            row = cur.fetchone()
            if not row:
                return
            row = dict(row)
            # Re-block on the new day, preserving the kind|...|org tail.
            bk = row.get('block_key') or ''
            new_bk = bk
            parts = bk.split('|')
            if len(parts) >= 3:
                parts[1] = new_day
                new_bk = '|'.join(parts)
            srcs = set(json.loads(row.get('source_email_ids') or '[]'))
            if source_email_id:
                srcs.add(source_email_id)
            cur.execute(
                """UPDATE event_entities SET
                       event_date = ?,
                       block_key = ?,
                       source_email_ids = ?,
                       last_seen = CURRENT_TIMESTAMP
                   WHERE entity_id = ?""",
                (new_day, new_bk, json.dumps(sorted(srcs)), entity_id))
            conn.commit()

    def link_item_to_entity(self, entity_id: str, user_id: str,
                            item_kind: str, item_id: str) -> bool:
        """Record the (per-email row -> entity) edge in entity_links AND write
        the canonical_id back-pointer onto the source row (the dead column
        provisioned 2026-05-30). Idempotent on (item_kind, item_id). Returns
        True if a NEW link was created, False if the row was already linked.

        SHADOW SAFETY: canonical_id is read by NOTHING on the live render path
        (verified: grep finds no reader). Writing it changes no digest output.
        The entity_links row is the auditable ledger the comparison tool reads."""
        src_table = 'pending_events' if item_kind == 'event' else 'action_items'
        src_pk = 'event_id' if item_kind == 'event' else 'item_id'
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT 1 FROM entity_links WHERE item_kind = ? AND item_id = ?",
                (item_kind, item_id))
            already = cur.fetchone() is not None
            cur.execute(
                """INSERT OR IGNORE INTO entity_links
                   (entity_id, user_id, item_kind, item_id)
                   VALUES (?, ?, ?, ?)""",
                (entity_id, user_id, item_kind, item_id))
            # If the row was previously linked to a different entity (re-resolve),
            # re-point it. Keeps the ledger consistent with canonical_id.
            cur.execute(
                "UPDATE entity_links SET entity_id = ?, linked_at = CURRENT_TIMESTAMP "
                "WHERE item_kind = ? AND item_id = ?",
                (entity_id, item_kind, item_id))
            try:
                cur.execute(
                    f"UPDATE {src_table} SET canonical_id = ? WHERE {src_pk} = ?",
                    (entity_id, item_id))
            except sqlite3.OperationalError:
                pass  # column absent on a very old schema — ledger still written
            conn.commit()
        return not already

    def set_entity_block_key(self, entity_id: str, block_key: str) -> None:
        """Persist the deterministic block_key on an entity (audit/debug only)."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE event_entities SET block_key = ? WHERE entity_id = ?",
                (block_key, entity_id))
            conn.commit()

    def get_links_for_entity(self, entity_id: str) -> List[Dict]:
        """Every per-email row currently linked to an entity (comparison tool)."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM entity_links WHERE entity_id = ?",
                        (entity_id,))
            return [dict(r) for r in cur.fetchall()]

    def get_distinct_pending_child_names(self, user_id: str) -> List[str]:
        """
        Return every distinct non-empty child_name across this user's
        pending_events. Used by auto-discovery so kids who have
        historical events in pending_events but no current 24h-window
        mentions still surface as suggestions.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT DISTINCT child_name FROM pending_events
                   WHERE user_id = ? AND child_name IS NOT NULL AND child_name != ''""",
                (user_id,),
            )
            results = []
            for row in cursor.fetchall():
                name = (row[0] or '').strip()
                if name and name.lower() not in ('family', 'both', 'unknown'):
                    results.append(name)
            return results

    def find_pending_event_id(self, user_id: str, title: str, date_iso: str) -> Optional[str]:
        """Reverse lookup an event_id by (user_id, fuzzy title, date).

        Mirrors the dedup query inside add_pending_event so the renderer
        can recover an event_id when one didn't propagate via the dict.
        Returns None if no match.
        """
        if not user_id or not title or not date_iso:
            return None
        date_part = (date_iso or '')[:10]
        normalized_new = _normalize_event_title(title)
        if not normalized_new or not date_part:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT event_id, title FROM pending_events
                   WHERE user_id = ? AND substr(start_time, 1, 10) = ?""",
                (user_id, date_part),
            )
            for row in cursor.fetchall():
                if _events_are_similar(
                    _normalize_event_title(row['title']),
                    normalized_new,
                    raw_a=row['title'] or '',
                    raw_b=title or '',
                ):
                    return row['event_id']
        return None

    def get_pending_event(self, event_id: str) -> dict:
        """Get a pending event by ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM pending_events WHERE event_id = ?",
                (event_id,)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None

    def get_unconfirmed_events(self, user_id: str, limit: int = 10) -> List[dict]:
        """Get pending events that haven't been added to calendar yet."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = ? AND confirmed = 0
                   AND start_time >= date('now')
                   AND dismissed_at IS NULL
                   ORDER BY start_time ASC LIMIT ?""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_dismissed_titles(self, user_id: str, limit: int = 400) -> list:
        """Durable-dismiss support: titles/tasks of the user's recently
        DISMISSED items from BOTH pending_events and action_items, so a
        re-worded weekly re-send of the same recurring thing can be recognized
        by its topic core (canonical_assembly.matches_dismissed_topic) and stay
        dismissed. Bounded per table."""
        out = []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT title FROM pending_events
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT ?""", (user_id, limit))
            out.extend((r['title'] or '') for r in cur.fetchall())
            cur.execute(
                """SELECT task FROM action_items
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT ?""", (user_id, limit))
            out.extend((r['task'] or '') for r in cur.fetchall())
        return [t for t in out if t]

    def get_dismissed_items(self, user_id: str, limit: int = 400) -> list:
        """Like get_dismissed_titles but carries kid + kind so the durable-
        dismiss match can be KID-SCOPED and TYPE-AWARE (a dismiss for one kid
        must not bury a different kid's same-named item; an action dismiss must
        not bury a different trip's event). See
        canonical_assembly.matches_dismissed_scoped."""
        out = []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT title, child_name FROM pending_events
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT ?""", (user_id, limit))
            out.extend({'title': r['title'] or '', 'kid': r['child_name'], 'kind': 'event'}
                       for r in cur.fetchall())
            cur.execute(
                """SELECT task, child_name FROM action_items
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT ?""", (user_id, limit))
            out.extend({'title': r['task'] or '', 'kid': r['child_name'], 'kind': 'action'}
                       for r in cur.fetchall())
        return [d for d in out if d['title']]

    def get_dismissed_items_detailed(self, user_id: str, days: int = 60,
                                     limit: int = 400) -> list:
        """Dismissed events + action items for the user-facing "Dismissed
        items" restore page. Carries the row id, kind, title, kid, the item's
        own date, and when it was dismissed so each row can render a Restore
        button. Scoped to the last `days` of dismissals (default 60). Newest
        dismiss first across both kinds.

        Distinct from get_dismissed_items (which the durable-dismiss matcher
        uses and which carries no ids/dates)."""
        out = []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT event_id AS id, title, child_name, start_time,
                          dismissed_at
                   FROM pending_events
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                     AND dismissed_at >= datetime('now', ?)
                   ORDER BY dismissed_at DESC LIMIT ?""",
                (user_id, f'-{int(days)} days', limit))
            for r in cur.fetchall():
                out.append({
                    'id': r['id'], 'kind': 'event',
                    'title': (r['title'] or '').strip(),
                    'kid': r['child_name'],
                    'item_date': (r['start_time'] or '')[:10] or None,
                    'dismissed_at': r['dismissed_at'],
                })
            cur.execute(
                """SELECT item_id AS id, task, child_name, deadline,
                          dismissed_at
                   FROM action_items
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                     AND dismissed_at >= datetime('now', ?)
                   ORDER BY dismissed_at DESC LIMIT ?""",
                (user_id, f'-{int(days)} days', limit))
            for r in cur.fetchall():
                out.append({
                    'id': r['id'], 'kind': 'action',
                    'title': (r['task'] or '').strip(),
                    'kid': r['child_name'],
                    'item_date': (r['deadline'] or '')[:10] or None,
                    'dismissed_at': r['dismissed_at'],
                })
        # Newest dismiss first across both kinds; drop title-less rows.
        out = [d for d in out if d['title']]
        out.sort(key=lambda d: d.get('dismissed_at') or '', reverse=True)
        return out

    def get_imminent_dismissed_events(self, user_id: str,
                                      start_date: str, end_date: str) -> list:
        """Imminence override: DISMISSED pending_events whose date falls in
        [start_date, end_date] (today..tomorrow). Returned so the digest can
        RESURFACE the significant ones (milestones / registered activities) —
        an old dismiss must never silently bury a recital happening tomorrow.
        The caller decides which qualify; this just fetches the candidates."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = ? AND dismissed_at IS NOT NULL
                     AND substr(start_time, 1, 10) >= ?
                     AND substr(start_time, 1, 10) <= ?""",
                (user_id, start_date, end_date))
            return [dict(r) for r in cur.fetchall()]

    def get_week_ahead_events(self, user_id: str, as_of: str = None,
                              horizon_days: int = None) -> list:
        """
        Get all upcoming pending events for a user (next 60 days by default;
        `horizon_days` widens/narrows the window — the adaptive Coming Up
        window passes 90 so the quiet-day walk-out has candidates past 60.
        None keeps the legacy 60-day window byte-identically).
        Deduplicates events with similar titles on the same date, and filters
        out events for children the user has not added (unless they've added
        no children at all, in which case everything is kept).

        `as_of` ('YYYY-MM-DD', optional): the day this window is anchored on.
        Defaults to `date('now')` — the SERVER clock, UTC on Render — which is
        what every caller got before this parameter existed. That default is
        wrong for an evening digest: UTC is never behind a US timezone, so
        between the UTC rollover in the parent's zone and her local midnight
        `date('now')` is already tomorrow and every event dated TODAY is
        dropped here, before the renderer's (correct, per-user) bucketing can
        see it — a silent loss with no Hidden-footer entry, because the row is
        never selected. Digest callers pass the parent's local day. Anything
        that isn't a valid ISO day is ignored (see time_utils.normalize_as_of):
        a bad value must never turn into a NULL comparison that drops
        everything.

        UNDATED_EVENT_PERSIST (default OFF) adds ONE more arm: a row whose date
        a guard stripped (start_time='' AND date_stripped=1) keeps coming back
        for 30 days -- the same cutoff cleanup_old_records tombstones it at, so
        it renders under "Date to confirm" on every digest up to the day it is
        tombstoned into the Hidden footer, with no dead zone in between. Same
        idiom get_open_action_items already ships for undated ACTIONS
        (undated_recent_days). The date_stripped=1 predicate is load-bearing:
        demote_event_dateless() also writes start_time='', and those rows are
        deliberately OUT of this set. A confirmed (calendar-added) row is
        excluded too -- once she's added it, it should stop nagging her to
        confirm a date. This arm's created_at check is a real wall-clock age,
        not the digest's as_of day, so it is left on datetime('now') on purpose.
        OFF, no row carries date_stripped=1 and the arm is not even in the SQL.
        """
        from time_utils import normalize_as_of as _norm_as_of
        _as_of = _norm_as_of(as_of)
        _undated_arm = ''
        if undated_event_persist_enabled():
            _undated_arm = (
                " OR (COALESCE(start_time, '') = ''"
                "     AND COALESCE(date_stripped, 0) = 1"
                "     AND COALESCE(confirmed, 0) = 0"
                "     AND created_at >= datetime('now', '-30 days'))")
        # Window width: legacy '+61 days' (60-day horizon, exclusive upper
        # bound) unless a caller passes horizon_days. Validated int from
        # CODE, never user input — interpolating it keeps as_of the only
        # bound value (see the comment below).
        _days = 61
        try:
            if horizon_days:
                _days = max(1, int(horizon_days)) + 1
        except (TypeError, ValueError):
            _days = 61
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            # Plain string concatenation, not an f-string -- _as_of is bound
            # ONLY via the `?` placeholders below. _undated_arm is a static,
            # flag-selected literal with no interpolated value of its own
            # (test_as_of_is_not_interpolated_into_the_sql_text guards this),
            # and _days is a code-validated integer, never request data.
            query = ("""SELECT * FROM pending_events
                   WHERE user_id = ?
                   AND ((start_time >= date(COALESCE(?, 'now'))
                         OR end_time >= date(COALESCE(?, 'now')))""" + _undated_arm + """)
                   AND (start_time IS NULL
                        OR start_time < date(COALESCE(?, 'now'), '+""" + str(_days) + """ days'))
                   AND dismissed_at IS NULL
                   AND hidden_at IS NULL
                   ORDER BY start_time ASC""")
            cursor.execute(query, (user_id, _as_of, _as_of, _as_of))
            rows = [dict(row) for row in cursor.fetchall()]

        # Dedupe by (date, normalized_title) — keep the row with the longest description
        grouped = {}
        for row in rows:
            date_part = (row.get('start_time') or '')[:10]
            key = (date_part, _normalize_event_title(row.get('title', '')))
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = row
            else:
                existing_desc_len = len(existing.get('description') or '')
                new_desc_len = len(row.get('description') or '')
                if new_desc_len > existing_desc_len:
                    grouped[key] = row

        deduped = sorted(grouped.values(), key=lambda r: r.get('start_time') or '')

        # Filter by user's known children (if any). If the user hasn't added any
        # children yet, don't filter — show everything.
        known_children = self.get_user_children(user_id)
        if known_children:
            known_names = {c['name'].strip().lower() for c in known_children if c.get('name')}

            def _name_known(one: str) -> bool:
                one = (one or '').strip()
                if not one:
                    return False
                if one in known_names:
                    return True
                # The stored name may carry a last name ("Charlie B.", "Charlie
                # Anfang") that the parser wrote before the kid was registered
                # with a first name only — match on the FIRST token so the
                # child's OWN event isn't dropped forever (audit #12). Still
                # precise: a different kid ("Maya Jones", Maya not registered)
                # drops as before.
                first = (one.split() or [''])[0]
                return bool(first) and first in known_names

            def keep_event(event):
                child = (event.get('child_name') or '').strip().lower()
                # Keep if no child specified, "family", or matches a known child
                if not child or child in ('family', 'both', 'unknown'):
                    return True
                # A multi-kid event carries a COMMA-separated child ("lucie,jack",
                # which the renderer shows as side-by-side pills). Keep it if ANY
                # named kid is known — otherwise a two-kid event silently vanished
                # on reload because "lucie,jack" matched no single registered name.
                return any(_name_known(p) for p in child.split(','))

            deduped = [e for e in deduped if keep_event(e)]

        # Legal/ToS boilerplate (2026-06-12, jpkafenbaum SchoolDoc defect):
        # the parser stored a vendor's terms-of-service clauses as
        # pending_events too ("Abide by all copyright notices, trademark
        # rules..." dated the profile deadline). Same durable read-filter as
        # get_open_action_items so committed rows stop rendering fleet-wide;
        # rows remain in the store and the next pipeline run marks them
        # hidden_reason='legal_boilerplate' (recoverable via the Hidden box).
        try:
            from family_filters import is_legal_boilerplate_task as _legal
            deduped = [e for e in deduped
                       if e.get('user_unhidden_at')  # user's explicit recovery wins
                       or not _legal(e.get('title') or '')]
        except Exception as _le:
            print(f"[DB] legal-boilerplate event filter skipped: {_le}")

        return deduped

    def confirm_event(self, event_id: str, calendar_event_id: str):
        """Mark an event as confirmed and store the Google Calendar event ID."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE pending_events
                   SET confirmed = 1, confirmed_at = ?, calendar_event_id = ?
                   WHERE event_id = ?""",
                (datetime.now(), calendar_event_id, event_id)
            )
            conn.commit()

    def is_event_confirmed(self, event_id: str) -> bool:
        """Check if an event has already been confirmed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT confirmed FROM pending_events WHERE event_id = ?",
                (event_id,)
            )
            row = cursor.fetchone()
            return row is not None and row[0] == 1

    # ── Action Items (mark-as-done) ──────────────────────────────

    def add_action_item(self, item_id: str, task: str, user_id: str,
                        deadline: str = None, urgency: str = 'low',
                        child_name: str = None, source_email_id: str = None,
                        source_subject: str = None, item_type: str = 'action',
                        activity_type: str = None,
                        priority: bool = False,
                        thread_id: str = '', event_group_id: int = None,
                        parent_actionable: int = None,
                        attribution_evidence: str = None,
                        door_kid_source: str = None,
                        date_resolved: str = None,
                        date_span_ok: int = None) -> str:
        """
        Persist an action item. Deduplicates by (user_id, source_email_id, child_name).
        Returns the item_id (existing if dedup match, new if inserted).

        Phase A.3: child_name canonicalized through the resolver before
        the dedup lookup + INSERT. Prevents action_items from fragmenting
        across name variants of the same kid (e.g., "Vivienne Davis" +
        "Vivienne" producing two separate action rows for what's actually
        the same task).
        """
        if user_id and child_name:
            child_name = self._canonicalize_for_write(
                user_id, child_name, log_prefix='add_action_item'
            )

        # B-16 infra hardening: Stage 1 dedup + Stage 2 fuzzy dedup +
        # INSERT are now wrapped in a single connection. The previous
        # shape opened three sequential connections, which is both a
        # contention risk (SQLite "database is locked" under concurrent
        # writes) and a correctness risk (another writer can insert
        # between the dedup SELECT and our INSERT).
        #
        # Stage 1 — exact email dedup. Same source email shouldn't
        # create two action_items for the same item_type.
        #
        # Stage 2 — fuzzy task dedup (Alix 2026-05-29 report). When a
        # FOLLOW-UP email arrives about the same task ("Complete Selby
        # bus contract (if using Selby routes)" vs the original "Selby
        # bus contract deadline by Jun 1"), source_email_id differs so
        # Stage 1 doesn't fire, but the task is semantically identical.
        # Without this fallback a new item_id is created and any prior
        # Dismiss on the original is silently bypassed.
        #
        # Match window: same user, same deadline date (substr 1-10), same
        # item_type. Threshold is 40% word overlap (LOWER than the 60%
        # _events_are_similar uses) because the date+type+user constraints
        # already make the search space tight, AND because action tasks
        # frequently include deadline phrasing ("by Jun 1", "deadline")
        # that dilutes the overlap percentage even when the core task is
        # identical. False positives are bounded by the three-way exact
        # match on date+type+user.
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Stage 1 — scoped 2026-07-27: the old key (user, source email,
            # item_type) treated ANY second action item from one email as a
            # duplicate of the first, so an email or texted photo carrying
            # two real tasks silently dropped the second (founder bake-sale
            # note: "Monday - cupcakes / Tuesday - brownies" persisted only
            # cupcakes; same collapse applies to multi-deadline school
            # newsletters). The key now includes the normalized task text:
            # a re-parse of the same email still dedupes (same strings),
            # while distinct tasks from one source both persist. Reworded
            # re-parse drift is caught downstream by Stage 2 (fuzzy,
            # date+type-scoped) and Stage 2b (exact-text twins).
            if source_email_id:
                _stage1_norm = _normalize_event_title(task or '')
                cursor.execute(
                    """SELECT item_id, task FROM action_items
                       WHERE user_id = ? AND source_email_id = ? AND item_type = ?""",
                    (user_id, source_email_id, item_type)
                )
                for _row in cursor.fetchall():
                    if _normalize_event_title(_row['task'] or '') == _stage1_norm:
                        # Tombstone fix (Aug 14 incident): a machine-hidden
                        # match is resurrected by the re-arrival (flag-gated,
                        # fail-open). Applies at every dedup stage.
                        _maybe_resurrect_hidden_row(
                            cursor, 'action_items', 'item_id', _row['item_id'])
                        return _row['item_id']

            # Stage 2b — EXACT-text twin dedup across source emails
            # (2026-06-12 spot-check, karina.rousou: five daily reminder
            # emails each re-stored 'Bring: Water shoes (if possible)' /
            # 'Dress child in bathing suit for school tomorrow' verbatim,
            # rendering x5). Stage 2 below requires a deadline AND the same
            # item_type, so dateless twins and action-vs-bring twins slipped
            # through. This stage matches on normalized-EXACT task text +
            # same kid + same deadline date (both-empty counts as same),
            # regardless of source email AND item_type. Exact text + kid +
            # date is a strong enough key that cross-type false merges are
            # not a real risk. The FIRST row wins (provenance = first email);
            # a prior Dismiss on it stays honored.
            if user_id and task:
                normalized_exact = _normalize_event_title(task)
                if normalized_exact:
                    date_part = (deadline or '')[:10]
                    # Set-based kid-scope (2026-07-06): the old SQL keyed on an
                    # EXACT child_name string, so a comma value ('benjamin,jonah')
                    # could never match a single-kid 'jonah' twin. Fetch all
                    # same-date rows and gate on kid-scope in Python: same scope =
                    # overlapping sets OR either side generic; disjoint = skip.
                    _new_set = _kid_scope_set(child_name)
                    cursor.execute(
                        """SELECT item_id, task, child_name, dismissed_at
                             FROM action_items
                           WHERE user_id = ?
                             AND substr(coalesce(deadline, ''), 1, 10) = ?""",
                        (user_id, date_part),
                    )
                    for row in cursor.fetchall():
                        if _normalize_event_title(row['task'] or '') != normalized_exact:
                            continue
                        _row_set = _kid_scope_set(row['child_name'])
                        if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                            continue
                        # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — an
                        # unattributed incoming row must never inherit a
                        # specific kid's dismissal by folding into it. The
                        # fold returns the existing id, so the incoming row
                        # would never be stored, never hidden, and never
                        # reach the Hidden footer (which filters
                        # dismissed_at IS NULL): a silent, unrecoverable loss.
                        if _dedup_scope_asymmetry_blocks(
                                _new_set, _row_set, row['dismissed_at']):
                            print(
                                f"[add_action_item] scope-asymmetry guard: "
                                f"NOT folding unattributed task={task!r} into "
                                f"DISMISSED kid-named item_id={row['item_id']} "
                                f"(kid_scope={sorted(_row_set)!r}) - storing "
                                f"separately (exact-twin stage)"
                            )
                            continue
                        print(
                            f"[add_action_item] exact-twin dedup: "
                            f"new task={task!r} (kid_scope={sorted(_new_set)!r}, "
                            f"deadline={date_part!r}) -> existing "
                            f"item_id={row['item_id']} - returning "
                            f"existing to prevent reminder-spam dups"
                        )
                        _maybe_resurrect_hidden_row(
                            cursor, 'action_items', 'item_id', row['item_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE (default OFF) — a
                        # door-blank arrival folding into a VISIBLE row that
                        # carries a GUESSED kid name still folds, but the
                        # survivor loses the guess (flag-gated, fail-open).
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'action_items', 'item_id',
                            row['item_id'], _new_set, door_kid_source)
                        return row['item_id']

            # Stage 2c — AMOUNT-SIGNATURE dedup (2026-06-28 Frances spot-check:
            # the same $35 Extended Day charge stored 4x with totally different
            # phrasings — "Pay $35.00 (Extended Day...)" vs "Pay upcoming amount
            # of $35.00..." — so the exact-twin (2b) and word-overlap fuzzy (2)
            # keys both miss them: no shared vocabulary). A single dollar amount
            # due on a single date for a single kid is one bill. Key on
            # (user, normalized-amount, deadline-date, kid) — ignores phrasing
            # entirely. Kid stays IN the key so two kids' identical-amount bills
            # on the same day are never wrongly merged. The first row wins.
            if user_id and task and deadline:
                _amt = _extract_payment_amount(task)
                if _amt is not None:
                    date_part = (deadline or '')[:10]
                    # Set-based kid-scope (2026-07-06): mirror 2b — fetch all
                    # same-date rows and gate on kid-scope in Python so a comma
                    # value ('benjamin,jonah') dedups the same bill against a
                    # single-kid 'jonah' row (overlap) while two DIFFERENT kids'
                    # identical-amount same-day bills (disjoint) stay separate.
                    _new_set = _kid_scope_set(child_name)
                    if date_part:
                        cursor.execute(
                            """SELECT item_id, task, child_name, dismissed_at
                                 FROM action_items
                               WHERE user_id = ?
                                 AND substr(coalesce(deadline, ''), 1, 10) = ?""",
                            (user_id, date_part),
                        )
                        for row in cursor.fetchall():
                            if _extract_payment_amount(row['task'] or '') != _amt:
                                continue
                            _row_set = _kid_scope_set(row['child_name'])
                            if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                                continue
                            # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — see
                            # the exact-twin stage above. Same unrecoverable
                            # class: an unattributed bill must not inherit a
                            # named kid's dismissal.
                            if _dedup_scope_asymmetry_blocks(
                                    _new_set, _row_set, row['dismissed_at']):
                                print(
                                    f"[add_action_item] scope-asymmetry guard: "
                                    f"NOT folding unattributed task={task!r} "
                                    f"into DISMISSED kid-named item_id="
                                    f"{row['item_id']} "
                                    f"(kid_scope={sorted(_row_set)!r}) - "
                                    f"storing separately (amount stage)"
                                )
                                continue
                            print(
                                f"[add_action_item] amount-signature dedup: "
                                f"new task={task!r} (amount={_amt}, kid_scope="
                                f"{sorted(_new_set)!r}, deadline={date_part!r}) -> "
                                f"existing item_id={row['item_id']} "
                                f"(task={row['task']!r}) - returning existing"
                            )
                            _maybe_resurrect_hidden_row(
                                cursor, 'action_items', 'item_id',
                                row['item_id'])
                            # DEDUP_REVIVE_BLANK_VISIBLE — see the
                            # exact-twin stage above.
                            _maybe_unconfirm_blank_survivor(
                                cursor, 'action_items', 'item_id',
                                row['item_id'], _new_set, door_kid_source)
                            return row['item_id']

            # Stage 2
            if user_id and task and deadline:
                normalized_new = _normalize_event_title(task)
                date_part = (deadline or '')[:10]
                if date_part and normalized_new:
                    cursor.execute(
                        """SELECT item_id, task, child_name, dismissed_at
                             FROM action_items
                           WHERE user_id = ?
                             AND substr(coalesce(deadline, ''), 1, 10) = ?
                             AND item_type = ?""",
                        (user_id, date_part, item_type),
                    )
                    _new_set = _kid_scope_set(child_name)
                    for row in cursor.fetchall():
                        existing_task = row['task'] or ''
                        # CROSS-KID GUARD (2026-06-28; set-based 2026-07-06):
                        # Stage 2 keys only on (user, date, item_type) and ignores
                        # child_name, so two DIFFERENT kids' same-amount same-date
                        # payments ('Pay $35 Extended Day' for kid A and kid B)
                        # merged and one kid silently lost theirs (Aurora/Anaya).
                        # Compare kid SCOPES as sets: block the merge ONLY when
                        # both name specific kids AND the scopes are DISJOINT. A
                        # dismissed 'jonah' row still matches an incoming
                        # 'benjamin,jonah' follow-up (overlap -> dismissal holds).
                        # Blank/Family/Unknown yields an empty scope (never
                        # disjoint-blocked), so generic reminder-spam collapse is
                        # preserved. Moves strictly in the safe direction.
                        _row_set = _kid_scope_set(row['child_name'])
                        if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                            continue
                        # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — see the
                        # exact-twin stage above. This stage's own comment
                        # already records the empty-scope hazard in the other
                        # direction ("never disjoint-blocked"); this closes the
                        # unrecoverable half of it.
                        if _dedup_scope_asymmetry_blocks(
                                _new_set, _row_set, row['dismissed_at']):
                            print(
                                f"[add_action_item] scope-asymmetry guard: "
                                f"NOT folding unattributed task={task!r} into "
                                f"DISMISSED kid-named item_id={row['item_id']} "
                                f"(kid_scope={sorted(_row_set)!r}) - storing "
                                f"separately (fuzzy stage)"
                            )
                            continue
                        if _action_tasks_are_similar(
                            _normalize_event_title(existing_task),
                            normalized_new,
                            raw_a=existing_task,
                            raw_b=task,
                        ):
                            print(
                                f"[add_action_item] fuzzy-dedup match: "
                                f"new task={task!r} -> existing item_id="
                                f"{row['item_id']} (existing task="
                                f"{existing_task!r}, deadline={date_part}) "
                                f"- returning existing to preserve dismiss"
                            )
                            _maybe_resurrect_hidden_row(
                                cursor, 'action_items', 'item_id',
                                row['item_id'])
                            # DEDUP_REVIVE_BLANK_VISIBLE — see the
                            # exact-twin stage above.
                            _maybe_unconfirm_blank_survivor(
                                cursor, 'action_items', 'item_id',
                                row['item_id'], _new_set, door_kid_source)
                            return row['item_id']

            # THE UNDATED-MINT INVARIANT, durable half (2026-08-03,
            # UNDATED_ACTION_MINT_INVARIANT, default OFF). A row written UNDATED
            # with no parent_actionable decision on it is UNREACHABLE: an
            # undated action renders only when
            # todo_promotion.on_your_list_member passes it, and that requires
            # parent_actionable == '1', so a NULL is treated exactly like a
            # deliberate 0 even though nobody decided anything. Not hidden, no
            # hidden_reason, absent from the Hidden footer and every count.
            # This is the ONE place that covers the producers which never pass
            # through parse_emails: the items_to_bring persist loops (which have
            # no such field by construction), forward-in/SMS ingest (whose
            # dedicated prompt omits the field entirely), the initial scan, and
            # the reparse endpoint. Fills an ABSENCE only — an explicit 0 is a
            # real verdict and survives untouched, exactly as
            # repair_availability_actionable already draws that line.
            # Gate-checked + fail-open inside the helper; OFF is byte-identical.
            try:
                from todo_promotion import resolve_minted_parent_actionable
                parent_actionable = resolve_minted_parent_actionable(
                    deadline, parent_actionable)
            except Exception as _mint_e:      # noqa: BLE001
                print(f"[DB] undated-mint invariant skipped (non-fatal): "
                      f"{_mint_e}")

            # INSERT — same connection so the dedup SELECTs and the
            # INSERT are one atomic unit.
            _door = (door_kid_source or '').strip() or None
            _date_res = (date_resolved or '').strip() or None
            _span = None if date_span_ok is None else (1 if date_span_ok else 0)
            cursor.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, deadline, urgency, child_name,
                    source_email_id, source_subject, item_type, activity_type,
                    priority, thread_id, event_group_id, parent_actionable,
                    attribution_evidence,
                    door_kid_source, date_resolved, date_span_ok)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (item_id, user_id, task, deadline, urgency, child_name,
                 source_email_id, source_subject, item_type, activity_type,
                 1 if priority else 0, thread_id, event_group_id,
                 (1 if str(parent_actionable).strip() == '1'
                  else (0 if str(parent_actionable).strip() == '0' else None)),
                 attribution_evidence,
                 _door, _date_res, _span)
            )
            conn.commit()
            return item_id

    def get_action_item(self, item_id: str) -> Optional[Dict]:
        """Get an action item by ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM action_items WHERE item_id = ?", (item_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_item_attribution_and_date(self, user_id: str, item_kind: str,
                                        item_id: str, new_child: str = None,
                                        new_date: str = None) -> bool:
        """Apply Fix It edits to an event or action item. Scopes the
        UPDATE to the user_id so a leaked signed link can't pivot to
        another user's items.

        Args:
          new_child: kid name, 'Family', or empty string. Pass None to
                     skip the child_name update.
          new_date: ISO-8601 date string ('YYYY-MM-DD' for all-day, or
                     'YYYY-MM-DD HH:MM[:SS]' for timed). Pass None to
                     skip the date update. For events the date writes to
                     start_time; for actions it writes to deadline.

        Returns True if at least one column was updated.
        """
        if item_kind not in ('event', 'action'):
            return False

        updates = {}
        if new_child is not None:
            normalized = (new_child or '').strip()
            updates['child_name'] = normalized or None

        if new_date is not None:
            normalized_date = (new_date or '').strip()
            if normalized_date:
                date_col = 'start_time' if item_kind == 'event' else 'deadline'
                updates[date_col] = normalized_date

        if not updates:
            return False

        set_clause = ', '.join(f'{col} = ?' for col in updates.keys())
        values = list(updates.values())
        with self._connection() as conn:
            cursor = conn.cursor()
            if item_kind == 'event':
                cursor.execute(
                    f"UPDATE pending_events SET {set_clause} "
                    "WHERE event_id = ? AND user_id = ?",
                    values + [item_id, user_id],
                )
            else:
                cursor.execute(
                    f"UPDATE action_items SET {set_clause} "
                    "WHERE item_id = ? AND user_id = ?",
                    values + [item_id, user_id],
                )
            conn.commit()
            return cursor.rowcount > 0

    def mark_action_done(self, item_id: str):
        """Mark an action item as done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE action_items SET done = 1, done_at = ? WHERE item_id = ?",
                (datetime.now(), item_id)
            )
            conn.commit()

    def mark_action_undone(self, item_id: str):
        """Undo marking an action item as done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE action_items SET done = 0, done_at = NULL WHERE item_id = ?",
                (item_id,)
            )
            conn.commit()

    def is_action_done(self, item_id: str) -> bool:
        """Check if an action item has been marked done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT done FROM action_items WHERE item_id = ?", (item_id,))
            row = cursor.fetchone()
            return row is not None and row[0] == 1

    def is_action_dismissed(self, item_id: str) -> bool:
        """Check if an action item has been dismissed (semantically
        distinct from done — done = 'I did it', dismissed = 'I don't
        care.' Either suppresses the row from future digests)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT dismissed_at FROM action_items WHERE item_id = ?",
                    (item_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception as e:
            print(f"[DB] is_action_dismissed failed for {item_id}: {e}")
            return False

    def dismiss_action_item(self, user_id: str, item_id: str) -> bool:
        """Soft-delete an action item by setting dismissed_at = now().
        Idempotent. Returns True on success."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET dismissed_at = ?
                       WHERE item_id = ? AND user_id = ?
                         AND dismissed_at IS NULL""",
                    (datetime.now(), item_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] dismiss_action_item failed: {e}")
                return False

    def undismiss_action_item(self, user_id: str, item_id: str) -> bool:
        """Reverse a dismiss. Returns True if a row was un-dismissed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET dismissed_at = NULL
                       WHERE item_id = ? AND user_id = ?""",
                    (item_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] undismiss_action_item failed: {e}")
                return False

    def get_done_actions(self, user_id: str, limit: int = 20) -> List[Dict]:
        """Get recently completed action items for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM action_items
                   WHERE user_id = ? AND done = 1
                   ORDER BY done_at DESC LIMIT ?""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_open_decisions(self, user_id: str, within_days: int = 10,
                           overdue_grace_days: int = 3,
                           undated_recent_days: int = 21,
                           limit: int = 5) -> List[Dict]:
        """Standing open decisions for the "Needs you" block.

        Returns action items that still need the parent (NOT done, NOT
        dismissed, NOT hidden) in two buckets:
          * dated: deadline within [today - overdue_grace_days, today + within_days]
          * undated: no / unparseable deadline but created within
            undated_recent_days. Catches deadline-less RSVPs/forms (the
            Mia/Sheera orphan class) that otherwise silently stop rendering
            once they leave a run's parse.
        Dated items sort first (soonest deadline), then recent undated items.
        Capped at `limit` so the block stays a glance. Read-only; fail-safe
        (returns [] on any error so it can never break a digest)."""
        out: List[Dict] = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT * FROM action_items
                       WHERE user_id = ?
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND (
                           (deadline IS NOT NULL AND deadline != ''
                            AND date(substr(deadline, 1, 10)) IS NOT NULL
                            AND date(substr(deadline, 1, 10)) >= date('now', ?)
                            AND date(substr(deadline, 1, 10)) <= date('now', ?))
                           OR
                           ((deadline IS NULL OR deadline = ''
                             OR date(substr(deadline, 1, 10)) IS NULL)
                            AND date(substr(created_at, 1, 10)) >= date('now', ?))
                         )
                       ORDER BY
                         CASE WHEN deadline IS NOT NULL
                                   AND date(substr(deadline, 1, 10)) IS NOT NULL
                              THEN 0 ELSE 1 END ASC,
                         date(substr(deadline, 1, 10)) ASC,
                         created_at DESC
                       LIMIT ?""",
                    (user_id,
                     f'-{int(overdue_grace_days)} days',
                     f'+{int(within_days)} days',
                     f'-{int(undated_recent_days)} days',
                     max(int(limit) * 4, 25))
                )
                rows = [dict(row) for row in cursor.fetchall()]
            # Collapse duplicate tasks before capping: one source email
            # often yields repeat RSVP/action rows (e.g. two "RSVP for
            # Franny & Roma" rows), so the block never shows the same
            # decision twice. Preserves the SQL ordering (soonest dated
            # first, then most-recent undated).
            seen = set()
            for r in rows:
                key = ' '.join((r.get('task') or '').lower().split())
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(r)
                if len(out) >= int(limit):
                    break
        except Exception as e:
            print(f"[DB] get_open_decisions failed: {e}")
        return out

    def get_open_action_items(self, user_id: str, horizon_days: int = 61,
                              overdue_grace_days: int = 0,  # no grace: a past-deadline to-do never surfaces (founder, 2026-06-02)
                              undated_recent_days: int = 30,
                              as_of: str = None) -> List[Dict]:
        """Durable OPEN action items for the holistic briefing, analogous to
        get_week_ahead_events (events). The per-email pipeline's action_items
        were never fed to the new system, so deadline-bound to-dos (e.g. a
        recital costume) had no durable path in. OPEN = NOT done, NOT dismissed,
        NOT hidden. Dated items with a deadline in [today-grace, today+horizon]
        PLUS undated items created within undated_recent_days (deadline-less
        RSVPs/forms). Unlike get_open_decisions this has NO glance LIMIT and a
        wider horizon. Child-filtered with parity to get_week_ahead_events.
        Read-only; fail-safe (returns [] on any error).

        `as_of` ('YYYY-MM-DD', optional): the day the window is anchored on,
        same contract and same reason as get_week_ahead_events. It matters
        most here because `overdue_grace_days` is 0 by deliberate founder
        rule, so there is nothing to absorb a one-day skew: on a server date
        one day ahead of the parent, a to-do due TODAY reads as overdue and
        vanishes. (Its near-twin get_open_decisions runs the same expression
        but with a 3-day grace, which is the only thing standing between it
        and this defect.) Defaults to `date('now')` = server clock, byte-
        identical to the pre-parameter behavior."""
        from time_utils import normalize_as_of as _norm_as_of
        _as_of = _norm_as_of(as_of)
        rows: List[Dict] = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT * FROM action_items
                       WHERE user_id = ?
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND (
                           (deadline IS NOT NULL AND deadline != ''
                            AND date(substr(deadline, 1, 10)) IS NOT NULL
                            AND date(substr(deadline, 1, 10)) >= date(COALESCE(?, 'now'), ?)
                            AND date(substr(deadline, 1, 10)) <= date(COALESCE(?, 'now'), ?))
                           OR
                           ((deadline IS NULL OR deadline = ''
                             OR date(substr(deadline, 1, 10)) IS NULL)
                            AND date(substr(created_at, 1, 10)) >= date(COALESCE(?, 'now'), ?))
                         )
                       ORDER BY
                         CASE WHEN deadline IS NOT NULL
                                   AND date(substr(deadline, 1, 10)) IS NOT NULL
                              THEN 0 ELSE 1 END ASC,
                         date(substr(deadline, 1, 10)) ASC,
                         created_at DESC""",
                    (user_id,
                     _as_of, f'-{int(overdue_grace_days)} days',
                     _as_of, f'+{int(horizon_days)} days',
                     _as_of, f'-{int(undated_recent_days)} days'))
                rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_open_action_items failed: {e}")
            return []
        # Dedup by collapsed task text (same as get_open_decisions), preserve order.
        seen, deduped = set(), []
        for r in rows:
            key = ' '.join((r.get('task') or '').lower().split())
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(r)
        # Child-filter with parity to get_week_ahead_events keep_event.
        known = {c['name'].strip().lower()
                 for c in (self.get_user_children(user_id) or []) if c.get('name')}
        if known:
            def keep(it):
                c = (it.get('child_name') or '').strip().lower()
                if (not c) or c in ('family', 'both', 'unknown') or c in known:
                    return True
                # First-token match, parity with get_week_ahead_events: a stored
                # "Charlie B." for registered "Charlie" must not be dropped
                # (audit #12, applied to to-dos too).
                return (c.split() or [''])[0] in known
            deduped = [r for r in deduped if keep(r)]
        # Drop building/mailroom package-pickup notices (BuildingLink-style):
        # household logistics, not kid to-dos. High-precision (a retrieve-verb
        # next to package/parcel AND a delivery corroborator). This is the
        # durable chokepoint both the digest's to-do section and the dry-run
        # load from, so committed package rows disappear everywhere.
        try:
            from family_filters import is_package_pickup_noise as _pkg_noise
            deduped = [r for r in deduped if not _pkg_noise(r.get('task') or '')]
        except Exception as _pe:
            print(f"[DB] package-pickup filter skipped: {_pe}")
        # Entertainment-festival marketing (defect 2, 2026-06-11): a music
        # festival's ticketing rows ("Camp Flog Gnaw Hotel Package") are not
        # kid to-dos. Same durable chokepoint as the package filter; the
        # detector needs >= 2 distinct festival signals across task + source
        # subject and zero kid/school context, so real camp/school rows pass.
        try:
            from family_filters import is_entertainment_festival_noise as _fest
            deduped = [r for r in deduped
                       if not _fest(r.get('task') or '',
                                    r.get('source_subject') or '')]
        except Exception as _fe:
            print(f"[DB] festival-marketing filter skipped: {_fe}")
        # Legal/ToS boilerplate (2026-06-12, jpkafenbaum SchoolDoc defect): a
        # vendor's terms-of-service clauses stored as to-dos ("opt out of the
        # arbitration agreement", "abide by all copyright notices") never
        # surface as tasks. Same durable chokepoint as the package filter, so
        # already-committed rows disappear fleet-wide without a re-parse. The
        # rows stay in the store (recoverable; the next pipeline run marks
        # them hidden_reason='legal_boilerplate' for the Hidden footer).
        try:
            from family_filters import is_legal_boilerplate_task as _legal
            deduped = [r for r in deduped
                       if r.get('user_unhidden_at')  # user's explicit recovery wins
                       or not _legal(r.get('task') or '')]
        except Exception as _le:
            print(f"[DB] legal-boilerplate filter skipped: {_le}")
        return deduped

    def log_digest(self, email_count: int, items_extracted: int, content: str,
                   user_id: str = None, digest_state: str = None,
                   resend_message_id: str = None, subject: str = None):
        """Log a sent digest for history.

        digest_state is one of the 7 two-state-framing labels (today_populated,
        today_empty_with_tomorrow, today_empty_no_tomorrow, tomorrow_populated,
        tomorrow_populated_with_later_tonight, tomorrow_empty) or 'legacy'/NULL
        for digests rendered before the two-state framing landed. Used to
        slice open rates by digest_state.

        resend_message_id is the Resend API id returned by send_email — lets
        the /webhooks/resend handler thread an opened/bounced/complained
        event back to the exact digest. Older rows are NULL; the webhook
        falls back to recipient-email matching for those.

        subject is the BASE (unstamped) subject line — read back by the
        stamp-only-on-repeat threading logic. NULL for older rows.

        Returns the new digest_history row id (B1 phase 1, 2026-08-04) so the
        render-manifest persist can link its 'sent' row. Additive: existing
        callers ignore the return value.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_history
                   (user_id, email_count, items_extracted, digest_content,
                    digest_state, resend_message_id, subject)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (user_id, email_count, items_extracted, content,
                 digest_state, resend_message_id, subject)
            )
            new_id = cursor.lastrowid
            conn.commit()
            return new_id

    def get_recent_digest_subjects(self, user_id: str, days: int = 7) -> list:
        """Non-null BASE subjects of this user's digests sent in the last
        ``days`` days, newest first. Consumed by the stamp-only-on-repeat
        threading logic (Gmail threads same-subject messages within roughly
        a week, so the window matches). Fail-soft to [] — a read error must
        never affect a send."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT subject FROM digest_history
                       WHERE user_id = ? AND subject IS NOT NULL
                         AND sent_at >= datetime('now', ?)
                       ORDER BY sent_at DESC LIMIT 20""",
                    (user_id, f'-{int(days)} days'))
                return [r[0] for r in cursor.fetchall() if r[0]]
        except Exception as e:
            print(f"[digest-history] recent-subjects read failed (fail-soft): {e}")
            return []

    # ============ AFFORDANCE CLICK TELEMETRY ============

    def record_affordance_click(self, user_id: str, item_kind: str,
                                  item_id: str, affordance: str,
                                  source: str = 'digest',
                                  user_agent: str = None) -> None:
        """Log a single Dismiss / Edit / Who's got it? / See email /
        Mark done click. Source is the surface (digest / dashboard /
        kid_timeline). Idempotency-free by design — every click is its
        own row, including repeated clicks (those are signal too:
        "user clicked Dismiss twice on the same item" tells us the
        first click might have looked like it didn't work)."""
        if not user_id or not affordance:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO affordance_clicks
                       (user_id, item_kind, item_id, affordance, source, user_agent)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (user_id, item_kind or '', item_id or '',
                     affordance, source or 'digest', user_agent or '')
                )
                conn.commit()
        except Exception as e:
            print(f"[affordance_click] insert failed: {e}")

    def get_affordance_click_counts(self, user_id: str) -> dict:
        """Return total Edit and Dismiss clicks for a user across all
        sources (digest, dashboard, kid_timeline). Used by the
        onboarding tip banner to gate visibility on user behavior.
        Fail-soft: returns zeros on any read error so a transient DB
        hiccup never inflates the banner trigger."""
        counts = {'edit': 0, 'dismiss': 0}
        if not user_id:
            return counts
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT affordance, COUNT(*) FROM affordance_clicks
                       WHERE user_id = ? AND affordance IN ('edit','dismiss')
                       GROUP BY affordance""",
                    (user_id,)
                )
                for aff, n in cursor.fetchall():
                    if aff in counts:
                        counts[aff] = n
        except Exception as e:
            print(f"[affordance_click counts] read failed: {e}")
        return counts

    # ============ CLAUDE API SPEND TELEMETRY ============

    def record_claude_call(self, caller: str, model: str,
                            input_tokens: int = 0, output_tokens: int = 0,
                            user_id: str = None) -> None:
        """Log a single Anthropic messages.create call. Drop-in,
        fail-soft: any error is swallowed (we never want telemetry
        to break a Claude call). user_id is optional — system-level
        callers (briefing, blog drafter) leave it null."""
        if not caller:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO claude_calls
                       (caller, model, input_tokens, output_tokens, user_id)
                       VALUES (?, ?, ?, ?, ?)""",
                    (caller, model or '', int(input_tokens or 0),
                     int(output_tokens or 0), user_id)
                )
                conn.commit()
        except Exception as e:
            print(f"[claude_call] log failed: {e}")

    def get_claude_spend_rollup(self, days: int = 7) -> List[Dict]:
        """Return per-(caller, model) rollup over the last N days.
        Returns: list of dicts with caller, model, calls, input_tokens,
        output_tokens. Cost is computed at read-time (in /admin)
        because the per-token price changes — storing dollars on each
        row would mean rewriting history when prices change."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT caller, model,
                              COUNT(*) AS calls,
                              COALESCE(SUM(input_tokens), 0) AS input_tokens,
                              COALESCE(SUM(output_tokens), 0) AS output_tokens
                       FROM claude_calls
                       WHERE called_at >= datetime('now', '-{int(days)} days')
                       GROUP BY caller, model
                       ORDER BY (COALESCE(SUM(input_tokens), 0) +
                                COALESCE(SUM(output_tokens), 0)) DESC""",
                )
                cols = [c[0] for c in cursor.description]
                return [dict(zip(cols, row)) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[claude_spend] rollup failed: {e}")
            return []

    # ==== JUDGE VERDICT CACHE + HAIKU SHADOW (2026-07-30 cost levers) ====

    def get_judge_cached_verdict(self, input_hash: str) -> Optional[Dict]:
        """Return the cached judge row for an exact input hash, or None.
        Fail-soft: any error reads as a miss (the caller then makes the
        real model call)."""
        if not input_hash:
            return None
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT input_hash, model, prompt_version, raw_response, "
                    "verdict_json, created_at FROM judge_verdict_cache "
                    "WHERE input_hash = ?", (input_hash,))
                row = cursor.fetchone()
                if not row:
                    return None
                cols = [c[0] for c in cursor.description]
                return dict(zip(cols, row))
        except Exception as e:
            print(f"[judge-cache] get failed: {e}")
            return None

    def put_judge_cached_verdict(self, input_hash: str, model: str,
                                 prompt_version: str, raw_response: str,
                                 verdict_json: str = None) -> bool:
        """Store (or refresh) one judge response under its input hash.
        Fail-soft: a store failure only means the next identical input pays
        for a real call again."""
        if not input_hash or not (raw_response or '').strip():
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT OR REPLACE INTO judge_verdict_cache "
                    "(input_hash, model, prompt_version, raw_response, "
                    "verdict_json) VALUES (?, ?, ?, ?, ?)",
                    (input_hash, model or '', prompt_version or '',
                     raw_response, verdict_json))
                conn.commit()
                return True
        except Exception as e:
            print(f"[judge-cache] put failed: {e}")
            return False

    def add_judge_shadow_result(self, input_hash: str, sonnet_verdict: str,
                                shadow_verdict: str, agree: bool,
                                sonnet_model: str = '', shadow_model: str = '',
                                disagreement_detail: str = None,
                                user_id: str = None) -> bool:
        """Record one Sonnet-vs-shadow-model comparison. Measurement only —
        nothing in the render path reads this table. Fail-soft."""
        if not input_hash:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO judge_shadow_results "
                    "(input_hash, user_id, sonnet_model, shadow_model, "
                    "sonnet_verdict, shadow_verdict, agree, "
                    "disagreement_detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (input_hash, user_id, sonnet_model or '',
                     shadow_model or '', sonnet_verdict or '',
                     shadow_verdict or '', 1 if agree else 0,
                     disagreement_detail))
                conn.commit()
                return True
        except Exception as e:
            print(f"[judge-shadow] record failed: {e}")
            return False

    def get_judge_shadow_rows(self, days: int = 30,
                              limit: int = 5000) -> List[Dict]:
        """Shadow comparison rows from the last N days, newest first.
        Read by /admin/judge-shadow/report."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT input_hash, user_id, sonnet_model, shadow_model,
                              sonnet_verdict, shadow_verdict, agree,
                              disagreement_detail, created_at
                       FROM judge_shadow_results
                       WHERE created_at >= datetime('now', '-{int(days)} days')
                       ORDER BY created_at DESC LIMIT ?""", (int(limit),))
                cols = [c[0] for c in cursor.description]
                return [dict(zip(cols, row)) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[judge-shadow] read failed: {e}")
            return []

    # ============ EMAIL EVENTS (Resend webhook) ============

    def record_email_event(self, resend_event_id: str, event_type: str,
                            recipient_email: str = None,
                            resend_message_id: str = None,
                            occurred_at: str = None,
                            user_agent: str = None,
                            raw_payload: str = None) -> Dict:
        """Record an inbound Resend webhook event (delivered/opened/
        bounced/complained). Idempotent on resend_event_id — duplicate
        webhook deliveries from Resend (which retries on non-2xx) won't
        double-count.

        Side effect: when event_type == 'email.opened', the matching
        digest_history row's opened_at gets stamped (first open) and
        opens_count incremented. Lookup is by resend_message_id when
        present, else by recipient_email + sent_at within 7 days.

        Returns {'inserted': bool, 'matched_digest_history_id': str|None}.
        """
        out = {'inserted': False, 'matched_digest_history_id': None}
        if not resend_event_id or not event_type:
            return out

        # Match to digest_history row, prefer message_id then email window.
        digest_history_id = None
        user_id = None
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                if resend_message_id:
                    cur.execute(
                        "SELECT id, user_id FROM digest_history "
                        "WHERE resend_message_id = ? ORDER BY sent_at DESC LIMIT 1",
                        (resend_message_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        digest_history_id = row['id']
                        user_id = row['user_id']
                if not digest_history_id and recipient_email:
                    # Recipient-email fallback for digests sent BEFORE
                    # we captured resend_message_id, OR for co-recipient
                    # opens (where the message_id maps to the primary).
                    cur.execute(
                        """SELECT dh.id, dh.user_id FROM digest_history dh
                           LEFT JOIN users u ON u.id = dh.user_id
                           WHERE LOWER(u.email) = LOWER(?)
                             AND dh.sent_at >= datetime('now', '-7 days')
                           ORDER BY dh.sent_at DESC LIMIT 1""",
                        (recipient_email,),
                    )
                    row = cur.fetchone()
                    if row:
                        digest_history_id = row['id']
                        user_id = row['user_id']
        except Exception as e:
            print(f"[email_event] match failed: {e}")

        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """INSERT OR IGNORE INTO email_events
                       (resend_event_id, resend_message_id, event_type,
                        recipient_email, digest_history_id, user_id,
                        user_agent, occurred_at, raw_payload)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (resend_event_id, resend_message_id, event_type,
                     (recipient_email or '').lower() or None,
                     digest_history_id, user_id,
                     (user_agent or '')[:500] or None,
                     occurred_at, (raw_payload or '')[:4000] or None),
                )
                if cur.rowcount > 0:
                    out['inserted'] = True
                conn.commit()

                # Denormalize first-open onto digest_history for fast
                # per-customer reads on /admin without join.
                if out['inserted'] and event_type == 'email.opened' and digest_history_id:
                    cur.execute(
                        """UPDATE digest_history
                           SET opens_count = COALESCE(opens_count, 0) + 1,
                               opened_at = COALESCE(opened_at, ?)
                           WHERE id = ?""",
                        (occurred_at, digest_history_id),
                    )
                    conn.commit()
        except Exception as e:
            print(f"[email_event] insert failed: {e}")

        out['matched_digest_history_id'] = digest_history_id
        return out

    def get_open_rate_metrics(self, days_back: int = 7) -> Dict:
        """Aggregate digest open metrics over the last N days. Returns:
          {
            'total_sent': int,
            'total_opened': int,
            'open_rate_pct': float,
            'by_state': [{state, sent, opened, open_rate}, ...],
            'by_time_bucket': [{bucket, sent, opened, open_rate}, ...]
          }
        Buckets:
          morning  = 5-11 ET hour
          midday   = 11-15
          evening  = 15-21
          night    = 21-5
        Computed off the user's digest_time at send. Uses a CASE
        expression so the bucketing happens in SQL — fast even with
        thousands of rows."""
        out = {
            'total_sent': 0, 'total_opened': 0, 'open_rate_pct': 0.0,
            'by_state': [], 'by_time_bucket': [],
        }
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    f"""SELECT COUNT(*) AS sent,
                              SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history
                       WHERE sent_at >= datetime('now', '-{int(days_back)} days')""",
                )
                row = cur.fetchone()
                if row:
                    out['total_sent'] = row['sent'] or 0
                    out['total_opened'] = row['opened'] or 0
                    if out['total_sent']:
                        out['open_rate_pct'] = round(100.0 * out['total_opened'] / out['total_sent'], 1)

                cur.execute(
                    f"""SELECT digest_state AS state,
                              COUNT(*) AS sent,
                              SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history
                       WHERE sent_at >= datetime('now', '-{int(days_back)} days')
                         AND digest_state IS NOT NULL
                       GROUP BY digest_state
                       ORDER BY sent DESC""",
                )
                for r in cur.fetchall():
                    s = r['sent'] or 0
                    o = r['opened'] or 0
                    out['by_state'].append({
                        'state': r['state'],
                        'sent': s, 'opened': o,
                        'open_rate_pct': round(100.0 * o / s, 1) if s else 0.0,
                    })

                cur.execute(
                    f"""SELECT
                          CASE
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 5 AND 10 THEN 'morning'
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 11 AND 14 THEN 'midday'
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 15 AND 20 THEN 'evening'
                            ELSE 'night'
                          END AS bucket,
                          COUNT(*) AS sent,
                          SUM(CASE WHEN dh.opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history dh
                       LEFT JOIN users u ON u.id = dh.user_id
                       WHERE dh.sent_at >= datetime('now', '-{int(days_back)} days')
                       GROUP BY bucket
                       ORDER BY bucket""",
                )
                for r in cur.fetchall():
                    s = r['sent'] or 0
                    o = r['opened'] or 0
                    out['by_time_bucket'].append({
                        'bucket': r['bucket'],
                        'sent': s, 'opened': o,
                        'open_rate_pct': round(100.0 * o / s, 1) if s else 0.0,
                    })
        except Exception as e:
            print(f"[open_rate] aggregate failed: {e}")
        return out

    def get_affordance_click_rates(self, days_back: int = 7) -> Dict:
        """Aggregate per-button click usage over the last N days. Returns:
          {
            'total_sent': int,        # digests sent in window (denominator)
            'total_clicks': int,
            'unique_clickers': int,
            'by_affordance': [
              {affordance, label, clicks, unique_users, per_send_pct}, ...
            ]
          }
        Mirrors the style of get_open_rate_metrics — single connection,
        f-string for whitelisted-int days_back, try/except + print fallback.
        """
        out = {
            'total_sent': 0, 'total_clicks': 0, 'unique_clickers': 0,
            'by_affordance': [],
        }
        # Display labels for the affordance keys recorded by /track.
        # Centralized here so the admin template doesn't have to know
        # them. Order = display order in the drilldown table.
        AFFORDANCE_LABELS = [
            ('add_to_calendar', '+ Calendar'),
            ('edit',            'Edit'),
            ('dismiss',         'Dismiss'),
            ('whos_got_it',     "Who's got it?"),
            ('see_email',       'See email'),
        ]
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    f"""SELECT COUNT(*) AS sent
                       FROM digest_history
                       WHERE sent_at >= datetime('now', '-{int(days_back)} days')""",
                )
                row = cur.fetchone()
                if row:
                    out['total_sent'] = row['sent'] or 0

                cur.execute(
                    f"""SELECT affordance,
                              COUNT(*) AS clicks,
                              COUNT(DISTINCT user_id) AS unique_users
                       FROM affordance_clicks
                       WHERE clicked_at >= datetime('now', '-{int(days_back)} days')
                         AND source = 'digest'
                       GROUP BY affordance""",
                )
                by_aff = {r['affordance']: (r['clicks'] or 0, r['unique_users'] or 0)
                          for r in cur.fetchall()}

                cur.execute(
                    f"""SELECT COUNT(*) AS clicks,
                              COUNT(DISTINCT user_id) AS unique_users
                       FROM affordance_clicks
                       WHERE clicked_at >= datetime('now', '-{int(days_back)} days')
                         AND source = 'digest'""",
                )
                row = cur.fetchone()
                if row:
                    out['total_clicks'] = row['clicks'] or 0
                    out['unique_clickers'] = row['unique_users'] or 0

                sent = out['total_sent']
                clickers = out['unique_clickers']
                for key, label in AFFORDANCE_LABELS:
                    clicks, unique_users = by_aff.get(key, (0, 0))
                    out['by_affordance'].append({
                        'affordance': key,
                        'label': label,
                        'clicks': clicks,
                        'unique_users': unique_users,
                        'per_send_pct': round(100.0 * clicks / sent, 1) if sent else 0.0,
                        # Share of people who clicked anything in the window
                        # — answers "of users who engaged at all, what did
                        # they reach for?"
                        'pct_of_clickers': round(100.0 * unique_users / clickers, 1) if clickers else 0.0,
                    })
        except Exception as e:
            print(f"[click_rate] aggregate failed: {e}")
        return out

    def get_per_user_engagement(self, days_back: int = 7,
                                  limit: int = 200) -> List[Dict]:
        """Per-user open + per-button click rollup over the last N days.
        Returns one dict per active user with sent, opened, open_rate_pct,
        and click counts for each of the five tracked affordances:
        edit, dismiss, whos_got_it, see_email, add_to_calendar.

        Designed for the /admin customer list: returns every active user
        (including those with zero sends, so the pill row still renders),
        ordered by sent DESC so the most-engaged customers surface first
        when /admin is scrolled.

        Single query — two LEFT JOIN subqueries against digest_history +
        affordance_clicks, pivoted via SUM(CASE WHEN affordance=...).
        Indexed by (user_id, sent_at) and (user_id, clicked_at).
        """
        rows = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    f"""SELECT u.id AS user_id, u.email AS email,
                              COALESCE(d.sent, 0)            AS sent,
                              COALESCE(d.opened, 0)          AS opened,
                              COALESCE(a.edit_clicks, 0)     AS edit_clicks,
                              COALESCE(a.dismiss_clicks, 0)  AS dismiss_clicks,
                              COALESCE(a.whos_clicks, 0)     AS whos_clicks,
                              COALESCE(a.see_email_clicks, 0) AS see_email_clicks,
                              COALESCE(a.calendar_clicks, 0) AS calendar_clicks
                       FROM users u
                       LEFT JOIN (
                         SELECT user_id,
                                COUNT(*) AS sent,
                                SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                         FROM digest_history
                         WHERE sent_at >= datetime('now', '-{int(days_back)} days')
                         GROUP BY user_id
                       ) d ON d.user_id = u.id
                       LEFT JOIN (
                         SELECT user_id,
                                SUM(CASE WHEN affordance='edit'            THEN 1 ELSE 0 END) AS edit_clicks,
                                SUM(CASE WHEN affordance='dismiss'         THEN 1 ELSE 0 END) AS dismiss_clicks,
                                SUM(CASE WHEN affordance='whos_got_it'     THEN 1 ELSE 0 END) AS whos_clicks,
                                SUM(CASE WHEN affordance='see_email'       THEN 1 ELSE 0 END) AS see_email_clicks,
                                SUM(CASE WHEN affordance='add_to_calendar' THEN 1 ELSE 0 END) AS calendar_clicks
                         FROM affordance_clicks
                         WHERE clicked_at >= datetime('now', '-{int(days_back)} days')
                           AND source = 'digest'
                         GROUP BY user_id
                       ) a ON a.user_id = u.id
                       WHERE u.is_active = 1
                       ORDER BY sent DESC
                       LIMIT {int(limit)}""",
                )
                for r in cur.fetchall():
                    sent = r['sent'] or 0
                    opened = r['opened'] or 0
                    rows.append({
                        'user_id':          r['user_id'],
                        'email':            r['email'],
                        'sent':             sent,
                        'opened':           opened,
                        'open_rate_pct':    round(100.0 * opened / sent, 1) if sent else 0.0,
                        'edit_clicks':      r['edit_clicks'] or 0,
                        'dismiss_clicks':   r['dismiss_clicks'] or 0,
                        'whos_clicks':      r['whos_clicks'] or 0,
                        'see_email_clicks': r['see_email_clicks'] or 0,
                        'calendar_clicks':  r['calendar_clicks'] or 0,
                        'total_clicks': (
                            (r['edit_clicks'] or 0)
                            + (r['dismiss_clicks'] or 0)
                            + (r['whos_clicks'] or 0)
                            + (r['see_email_clicks'] or 0)
                            + (r['calendar_clicks'] or 0)
                        ),
                    })
        except Exception as e:
            print(f"[per_user_engagement] aggregate failed: {e}")
        return rows

    def disengaged_winback_segment(self, days_back: int = 21,
                                    exclude_emails=None) -> Dict:
        """READ-ONLY. The most-disengaged paying customers for the win-back
        note (scripts/winback_campaign.py + GET /admin/winback/segment).

        Eligibility (active, paying, not the test cohort):
          - users.is_active = 1            (Stripe cancel webhook deactivates
                                            the household, so this excludes
                                            cancelled accounts)
          - paying / not trial-expired:    entitlement.entitled_sql() — a real
                                            subscription OR grandfathered OR
                                            still inside the free trial. That
                                            predicate USED to be a SQL literal
                                            here; it was extracted to
                                            entitlement.py 2026-07-29 so the
                                            send-path gate (scheduler.py) uses
                                            the SAME definition instead of a
                                            second, drifting copy.
          - email NOT IN exclude_emails    (the test cohort: radar_preview
                                            PREVIEW_ALLOWLIST + founder, passed
                                            in by the caller)

        "Disengaged" — OPEN DATA EXISTS (digest_history.opened_at, stamped by
        the Resend open webhook). For each eligible user we count digests sent
        in the window and how many were opened. We rank by recent-open signal:
          - opened == 0 over the window with sent >= 1  -> most disengaged
          - then by ascending open_rate, then by ascending last-open recency
        Users who received NO digests in the window are INCLUDED (sent=0) and
        ranked alongside the zero-open group — they're equally unengaged — but
        flagged so the report can say "no digests sent in window".

        Returns {'open_data_available': True, 'days_back': N,
                 'count': N, 'segment': [ {email, user_id, sent, opened,
                 open_rate_pct, last_opened_at, reason}, ... ]}
        ordered most-disengaged first. NEVER writes. Fails soft to an empty
        segment.
        """
        exclude = {(e or '').lower().strip() for e in (exclude_emails or [])}
        out = {'open_data_available': True, 'days_back': int(days_back),
               'count': 0, 'segment': []}
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    f"""SELECT u.id AS user_id, u.email AS email,
                              COALESCE(d.sent, 0)   AS sent,
                              COALESCE(d.opened, 0) AS opened,
                              d.last_opened_at      AS last_opened_at
                       FROM users u
                       LEFT JOIN (
                         SELECT user_id,
                                COUNT(*) AS sent,
                                SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened,
                                MAX(opened_at) AS last_opened_at
                         FROM digest_history
                         WHERE sent_at >= datetime('now', '-{int(days_back)} days')
                         GROUP BY user_id
                       ) d ON d.user_id = u.id
                       WHERE u.is_active = 1
                         AND {_entitled_sql('u', 'sqlite')}""",
                )
                rows = [dict(r) for r in cur.fetchall()]
        except Exception as e:
            print(f"[winback_segment] query failed: {e}")
            return out

        segment = []
        for r in rows:
            email = (r.get('email') or '').lower().strip()
            if not email or email in exclude:
                continue
            sent = r.get('sent') or 0
            opened = r.get('opened') or 0
            open_rate = round(100.0 * opened / sent, 1) if sent else 0.0
            if sent == 0:
                reason = (f'No digests sent in the last {int(days_back)} days — '
                          'unengaged (no recent delivery to open).')
            elif opened == 0:
                reason = (f'Received {sent} digest(s) in the last '
                          f'{int(days_back)} days, opened none.')
            else:
                reason = (f'Opened {opened} of {sent} digests '
                          f'({open_rate}% open rate) in the last '
                          f'{int(days_back)} days.')
            segment.append({
                'email': r.get('email'),
                'user_id': r.get('user_id'),
                'sent': sent,
                'opened': opened,
                'open_rate_pct': open_rate,
                'last_opened_at': r.get('last_opened_at'),
                'reason': reason,
            })

        # Rank MOST-disengaged first: 0 opens (incl. no-sends) before any
        # opens; then ascending open_rate; then oldest last-open (None oldest).
        def _rank(item):
            zero_open = 0 if item['opened'] == 0 else 1
            last = item['last_opened_at'] or ''
            return (zero_open, item['open_rate_pct'], last, item['email'] or '')
        segment.sort(key=_rank)

        out['segment'] = segment
        out['count'] = len(segment)
        return out

    def get_user_digest_history(self, user_id: str, limit: int = 10) -> List[Dict]:
        """Get recent digest history for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM digest_history
                   WHERE user_id = ?
                   ORDER BY sent_at DESC
                   LIMIT ?""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ USER PRIORITIES ============

    def get_user_priorities(self, user_id: str) -> Dict[str, List[str]]:
        """
        Get a user's personalization settings: priorities (things to flag),
        watch keywords (always include), and skip topics.
        Returns dict with keys 'priorities', 'watch_keywords', 'skip_topics'
        — each a list of strings.
        """
        user = self.get_user(user_id)
        if not user:
            return {'priorities': [], 'watch_keywords': [], 'skip_topics': []}

        def _parse(val):
            if not val:
                return []
            try:
                parsed = json.loads(val)
                return parsed if isinstance(parsed, list) else []
            except (json.JSONDecodeError, TypeError):
                return []

        return {
            'priorities': _parse(user.get('priorities')),
            'watch_keywords': _parse(user.get('watch_keywords')),
            'skip_topics': _parse(user.get('skip_topics')),
        }

    def set_user_priorities(self, user_id: str, priorities: List[str] = None,
                             watch_keywords: List[str] = None,
                             skip_topics: List[str] = None):
        """Update a user's priority settings. Pass None to skip updating a field."""
        updates = {}
        if priorities is not None:
            updates['priorities'] = json.dumps([p.strip() for p in priorities if p and p.strip()])
        if watch_keywords is not None:
            updates['watch_keywords'] = json.dumps([k.strip() for k in watch_keywords if k and k.strip()])
        if skip_topics is not None:
            updates['skip_topics'] = json.dumps([t.strip() for t in skip_topics if t and t.strip()])

        if not updates:
            return

        set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
        values = list(updates.values()) + [user_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = ?", values)
            conn.commit()

    # ============ DIGEST RECIPIENTS MANAGEMENT ============

    def add_recipient(self, user_id: str, email: str, name: str = None, relationship: str = None) -> str:
        """Add a digest recipient for a user. Returns the recipient ID.
        Also creates a digest_parents row so the recipient is immediately
        assignable in On Deck pickers without waiting for a migration sweep."""
        recipient_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_recipients (id, user_id, email, name, relationship)
                   VALUES (?, ?, ?, ?, ?)""",
                (recipient_id, user_id, email, name, relationship)
            )
            conn.commit()
        # On Deck: create the parent row so this recipient shows in pickers
        # right away. Failure here is non-fatal — the next full migration
        # sweep on _init_db will pick it up.
        try:
            self.ensure_recipient_parent(user_id, recipient_id)
        except Exception as e:
            print(f"[OnDeck] ensure_recipient_parent on add_recipient failed: {e}")
        return recipient_id

    def get_user_recipients(self, user_id: str) -> List[Dict]:
        """Get all active digest recipients for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM digest_recipients WHERE user_id = ? AND is_active = 1 ORDER BY name",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_recipient(self, recipient_id: str) -> Optional[Dict]:
        """Fetch ONE digest_recipients row by id, active or not.

        get_user_recipients filters is_active=1, so it can't answer "does this
        recipient row exist / is it already off?" — which the self-serve
        /unsubscribe/recipient route needs to stay idempotent and to 404 an
        unknown id. Returns None when the row is gone."""
        if not recipient_id:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM digest_recipients WHERE id = ?",
                (recipient_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def deactivate_recipient(self, recipient_id: str, source: str) -> bool:
        """Turn ONE recipient row off and record who did it.

        Returns True only if this call is what flipped it. An already-inactive
        row (or a missing one) returns False. That return value is the
        one-email-per-removal gate: the caller notifies the account holder only
        when it gets True, so an idempotent re-POST of the same unsubscribe
        link writes nothing and sends nothing.

        `source` is 'self' (the recipient followed their own tokenized link) or
        'admin' (support removed them on request). Only 'self' is ever
        reported to the account holder as the recipient's own action.
        """
        if not recipient_id:
            return False
        source = (source or '').strip().lower()
        if source not in ('self', 'admin'):
            source = 'admin'
        with self._connection() as conn:
            cursor = conn.cursor()
            # Single guarded UPDATE — the is_active = 1 predicate makes the
            # read-and-write atomic, so two simultaneous clicks can't both
            # come back True and send two emails.
            cursor.execute(
                "UPDATE digest_recipients "
                "SET is_active = 0, unsubscribed_at = CURRENT_TIMESTAMP, "
                "    unsubscribe_source = ? "
                "WHERE id = ? AND is_active = 1",
                (source, recipient_id)
            )
            changed = cursor.rowcount
            conn.commit()
        return changed > 0

    def get_self_removed_recipients(self, user_id: str) -> List[Dict]:
        """Recipient rows this user's co-parents took themselves OFF of.

        get_user_recipients only returns is_active=1, so without this the
        account holder's Settings page can't show that someone left (and can't
        warn before a one-click re-add restarts the loop). Admin-initiated
        removals are excluded: those are support actions, not the recipient's.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM digest_recipients "
                "WHERE user_id = ? AND is_active = 0 "
                "  AND unsubscribe_source = 'self' "
                "ORDER BY unsubscribed_at DESC",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def update_recipient(self, recipient_id: str, **kwargs):
        """Update a digest recipient's information."""
        allowed_fields = ['email', 'name', 'relationship', 'is_active']
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return

        set_clause = ', '.join(f'{k} = ?' for k in updates.keys())
        values = list(updates.values()) + [recipient_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE digest_recipients SET {set_clause} WHERE id = ?", values)
            conn.commit()

    def delete_recipient(self, recipient_id: str):
        """Delete a digest recipient."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM digest_recipients WHERE id = ?", (recipient_id,))
            conn.commit()

    # ============ ON DECK (per-item ownership) ============

    def get_digest_parents(self, user_id: str) -> List[Dict]:
        """Get all assignable parents for a user — owner + active recipients
        + custom labels. Ordered: owner first, then recipients by created_at,
        then custom labels. Used to render the picker."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT p.*
                   FROM digest_parents p
                   LEFT JOIN digest_recipients r ON p.recipient_id = r.id
                   WHERE p.user_id = ?
                     AND (p.kind != 'recipient' OR r.is_active = 1)
                   ORDER BY
                     CASE p.kind
                       WHEN 'owner' THEN 0
                       WHEN 'recipient' THEN 1
                       WHEN 'label' THEN 2
                       ELSE 3
                     END,
                     p.created_at ASC""",
                (user_id,)
            )
            rows = cursor.fetchall()
            return [dict(r) for r in rows]

    def get_digest_parent(self, parent_id: str, user_id: str = None) -> Optional[Dict]:
        """Get a single digest_parent. If user_id is provided, scope to
        that user (security: prevents cross-account ID guessing)."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT * FROM digest_parents WHERE parent_id = ? AND user_id = ?",
                    (parent_id, user_id)
                )
            else:
                cursor.execute(
                    "SELECT * FROM digest_parents WHERE parent_id = ?",
                    (parent_id,)
                )
            row = cursor.fetchone()
            return dict(row) if row else None

    def set_item_assignment(self, user_id: str, item_kind: str, item_id: str,
                             parent_id: Optional[str], assigned_by: Optional[str] = None) -> bool:
        """Assign (or unassign — pass parent_id=None) an item to a parent.
        Last-writer-wins via INSERT OR REPLACE on the (item_id, item_kind) PK.
        Returns True on success.

        Idempotent: re-running with the same args is a no-op state-wise."""
        if item_kind not in ('action', 'event'):
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            if parent_id is None:
                cursor.execute(
                    "DELETE FROM item_assignments WHERE item_id = ? AND item_kind = ? AND user_id = ?",
                    (item_id, item_kind, user_id)
                )
            else:
                cursor.execute(
                    """INSERT OR REPLACE INTO item_assignments
                       (item_id, item_kind, user_id, parent_id, assigned_by, assigned_at)
                       VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
                    (item_id, item_kind, user_id, parent_id, assigned_by)
                )
            conn.commit()
            return True

    def get_item_assignment(self, user_id: str, item_kind: str, item_id: str) -> Optional[Dict]:
        """Get the current assignment for an item (or None if unassigned).
        Returns the joined digest_parent row so the caller has display_name etc."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT a.parent_id, a.assigned_at, a.assigned_by,
                          p.display_name, p.email, p.kind
                   FROM item_assignments a
                   JOIN digest_parents p ON a.parent_id = p.parent_id
                   WHERE a.item_id = ? AND a.item_kind = ? AND a.user_id = ?""",
                (item_id, item_kind, user_id)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_assignments_for_items(self, user_id: str, item_specs: List[tuple]) -> Dict[tuple, Dict]:
        """Batch fetch assignments for many items at once (for digest render).
        item_specs is a list of (item_id, item_kind) tuples. Returns a dict
        keyed by (item_id, item_kind) → assignment dict (or missing key
        means unassigned)."""
        if not item_specs:
            return {}
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            placeholders = ' OR '.join(['(a.item_id = ? AND a.item_kind = ?)'] * len(item_specs))
            params = [user_id]
            for iid, ikind in item_specs:
                params.extend([iid, ikind])
            cursor.execute(
                f"""SELECT a.item_id, a.item_kind, a.parent_id, a.assigned_at,
                           p.display_name, p.email, p.kind
                    FROM item_assignments a
                    JOIN digest_parents p ON a.parent_id = p.parent_id
                    WHERE a.user_id = ? AND ({placeholders})""",
                params
            )
            out = {}
            for row in cursor.fetchall():
                d = dict(row)
                out[(d['item_id'], d['item_kind'])] = d
            return out

    def ensure_owner_parent(self, user_id: str) -> Optional[str]:
        """Ensure the user has an 'owner' digest_parents row. Returns the
        parent_id of the owner row (creates if missing). Used as a safety
        net for users who signed up before the migration."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT parent_id FROM digest_parents WHERE user_id = ? AND kind = 'owner'",
                (user_id,)
            )
            row = cursor.fetchone()
            if row:
                return row[0] if isinstance(row, tuple) else row['parent_id']
            user = self.get_user(user_id)
            if not user:
                return None
            name = user.get('display_name') or ''
            email = user.get('email') or ''
            first = name.split()[0] if name else (email.split('@')[0] if email else 'You')
            parent_uuid = str(uuid.uuid4())
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (?, ?, ?, NULL, ?, ?, 'owner')",
                    (parent_uuid, user_id, user_id, first, email)
                )
                conn.commit()
                return parent_uuid
            except Exception as e:
                print(f"[DB] ensure_owner_parent insert failed for {user_id}: {e}")
                return None

    # ============ ATTRIBUTION SIGNALS (Phase 1 — auto-binding) ============
    # smart_scanner extracts kid-name / class_id / grade / salutation
    # signals from email bodies during its existing read pass. The
    # aggregator below rolls per-(user, sender) signals up into
    # sender_kid_bindings entries automatically when one kid dominates,
    # so the parser has routing priors without waiting for the user to
    # manually correct misattributions.

    def log_sender_kid_signals(
        self,
        user_id: str,
        sender_domain: str,
        email_id: str,
        signals: List[Dict],
    ) -> int:
        """Persist signals extracted from one email. Returns rows inserted.
        Idempotent via UNIQUE(user_id, email_id, sender_domain, signal_kind,
        signal_value) — re-scans of the same email don't dupe."""
        if not user_id or not sender_domain or not email_id or not signals:
            return 0
        inserted = 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for sig in signals:
                    kind = (sig.get('kind') or '').strip()
                    value = (sig.get('value') or '').strip()
                    if not kind or not value:
                        continue
                    kid_match = sig.get('kid_match')
                    try:
                        cursor.execute(
                            """INSERT OR IGNORE INTO sender_kid_signals
                               (user_id, sender_domain, email_id, signal_kind,
                                signal_value, kid_match)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            (user_id, sender_domain.lower(), email_id, kind,
                             value, kid_match),
                        )
                        if cursor.rowcount > 0:
                            inserted += 1
                    except Exception as e:
                        print(f"[log_sender_kid_signals] one-row fail: {e}")
                conn.commit()
        except Exception as e:
            print(f"[log_sender_kid_signals] batch failed: {e}")
        return inserted

    def list_sender_kid_quotes(
        self,
        user_id: str,
        sender_address: str,
        cutoff=None,
    ) -> List[Dict]:
        """Prior salutation/grade/class quotes from THIS full address.

        Joins processed_emails.sender so we never key on domain (every
        teacher at a school shares sender_domain). kid_name votes are
        excluded. Fail-open to []. Does not write bindings."""
        if not user_id or not sender_address:
            return []
        try:
            from attribution_signals import (
                extract_sender_address, sender_memory_cutoff,
            )
            addr = extract_sender_address(sender_address) or (
                sender_address or '').strip().lower()
            if '@' not in addr:
                return []
            cut = cutoff or sender_memory_cutoff()
            cut_s = cut.isoformat() if hasattr(cut, 'isoformat') else str(cut)
        except Exception as e:
            print(f"[list_sender_kid_quotes] setup failed: {e}")
            return []
        out: List[Dict] = []
        try:
            with self._connection() as conn:
                conn.row_factory = __import__('sqlite3').Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT s.signal_kind, s.signal_value, s.kid_match,
                              s.created_at, p.sender
                       FROM sender_kid_signals s
                       JOIN processed_emails p
                         ON p.user_id = s.user_id AND p.email_id = s.email_id
                       WHERE s.user_id = ?
                         AND s.signal_kind IN ('salutation', 'grade', 'class_id')
                         AND date(s.created_at) >= date(?)""",
                    (user_id, cut_s),
                )
                for r in cursor.fetchall() or []:
                    try:
                        from attribution_signals import extract_sender_address
                        if extract_sender_address(r['sender'] or '') != addr:
                            continue
                        out.append({
                            'kind': r['signal_kind'],
                            'value': r['signal_value'],
                            'kid_match': r['kid_match'],
                            'created_at': r['created_at'],
                        })
                    except Exception:
                        continue
        except Exception as e:
            print(f"[list_sender_kid_quotes] query failed: {e}")
            return []
        return out

    def aggregate_sender_kid_signals(
        self,
        user_id: str,
        sender_domain: Optional[str] = None,
        lookback_days: int = 365,
    ) -> List[Dict]:
        """Roll signals up into per-(sender_domain) summaries.

        Returns: list of dicts, one per sender_domain with at least one
        recorded signal:
            {
                'sender_domain': str,
                'total_signals': int,           # raw count (for display)
                'distinct_emails': int,         # raw distinct email_id count
                'kid_counts': {kid_name: float} # RECENCY-WEIGHTED counts
                                                # (signals decay with age)
                'dominant_kid': str | None,
                'dominant_share': float,        # weighted share, 0.0-1.0
                'ambiguous_signals': float,     # weighted ambiguous count
            }

        sender_domain=None aggregates across all this user's senders.
        sender_domain='foo.org' restricts to that one.

        Time decay (A5, 2026-05-28): signals are weighted by recency
        so old evidence loses pull as kids change grades and senders
        churn over school years. Weights:
          - <= 30 days old:  1.0
          - 30-90 days:      0.5
          - 90-180 days:     0.2
          - 180+ days:       0.1
        kid_counts and dominant_share are computed from weighted values.
        distinct_emails and total_signals stay raw — they measure
        evidence VOLUME, not freshness.
        """
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                params = [user_id, f'-{int(lookback_days)} days']
                where = (
                    "WHERE user_id = ? AND date(created_at) >= date('now', ?)"
                )
                if sender_domain:
                    where += " AND sender_domain = ?"
                    params.append(sender_domain.lower())
                # The recency_weight CASE matches the docstring above.
                # julianday() is fractional days; we compare against the
                # signal's created_at to get age.
                cursor.execute(
                    f"""SELECT sender_domain, signal_kind, signal_value,
                              kid_match,
                              COUNT(*) AS n_raw,
                              SUM(
                                CASE
                                  WHEN julianday('now') - julianday(created_at) <= 30  THEN 1.0
                                  WHEN julianday('now') - julianday(created_at) <= 90  THEN 0.5
                                  WHEN julianday('now') - julianday(created_at) <= 180 THEN 0.2
                                  ELSE 0.1
                                END
                              ) AS n_weighted,
                              COUNT(DISTINCT email_id) AS distinct_emails
                       FROM sender_kid_signals
                       {where}
                       GROUP BY sender_domain, signal_kind, signal_value, kid_match""",
                    tuple(params),
                )
                rows = cursor.fetchall()
        except Exception as e:
            print(f"[aggregate_sender_kid_signals] failed: {e}")
            return []

        per_sender: Dict[str, Dict] = {}
        for r in rows:
            sd = r['sender_domain']
            if sd not in per_sender:
                per_sender[sd] = {
                    'sender_domain': sd,
                    'total_signals': 0,
                    'distinct_emails': 0,
                    'kid_counts': {},
                    'dominant_kid': None,
                    'dominant_share': 0.0,
                    'ambiguous_signals': 0.0,
                }
            bucket = per_sender[sd]
            bucket['total_signals'] += r['n_raw']
            bucket['distinct_emails'] = max(
                bucket['distinct_emails'], r['distinct_emails']
            )
            n_weighted = float(r['n_weighted'] or 0)
            if r['kid_match']:
                bucket['kid_counts'][r['kid_match']] = (
                    bucket['kid_counts'].get(r['kid_match'], 0.0) + n_weighted
                )
            else:
                bucket['ambiguous_signals'] += n_weighted

        for sd, bucket in per_sender.items():
            kc = bucket['kid_counts']
            resolved_total = sum(kc.values())
            if resolved_total == 0:
                continue
            top_kid = max(kc, key=kc.get)
            bucket['dominant_kid'] = top_kid
            bucket['dominant_share'] = kc[top_kid] / resolved_total

        return list(per_sender.values())

    def auto_bind_sender_from_signals(
        self,
        user_id: str,
        sender_domain: str,
        kid_name: str,
        evidence_signal_count: int,
    ) -> bool:
        """Write or update an auto-binding from the aggregator.

        Respects the firewall: NEVER overwrites a row whose source is
        'correction' (user-flipped wins always). Returns True if a row
        was created/updated, False if skipped due to existing correction.
        Stamped source='auto' so future aggregator runs can distinguish.
        """
        if not user_id or not sender_domain or not kid_name:
            return False
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT source FROM sender_kid_bindings
                       WHERE user_id = ? AND domain = ? AND kid_name = ?""",
                    (user_id, sender_domain.lower(), kid_name),
                )
                existing = cursor.fetchone()
                if existing and (existing['source'] or 'correction') == 'correction':
                    return False
                cursor.execute(
                    """INSERT INTO sender_kid_bindings
                       (user_id, domain, kid_name, correction_count,
                        last_corrected_at, source)
                       VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 'auto')
                       ON CONFLICT(user_id, domain, kid_name) DO UPDATE SET
                         correction_count = excluded.correction_count,
                         last_corrected_at = CURRENT_TIMESTAMP,
                         source = 'auto'""",
                    (user_id, sender_domain.lower(), kid_name,
                     evidence_signal_count),
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[auto_bind_sender_from_signals] failed: {e}")
            return False

    # ============ FAMILY LEDGER (the Relationship Ledger) ============
    # Append-only evidence rows; membership = EXISTS(unrevoked enrollment-grade
    # row). Reads union the household (a co-parent's receipt informs both
    # digests); writes are per-user with the household stamped. No aggregator,
    # no decay, no automatic revoker — contradiction is a human act
    # (/admin/ledger/revoke). See family_ledger.py for org identity.

    # Kept in sync with family_ledger.ENROLLMENT_GRADE_KINDS (the canonical
    # definition); the literal exists so a DB read never depends on an import.
    _LEDGER_ENROLLMENT_KINDS = ('payment', 'registration', 'waiver',
                                'assignment')

    def _household_user_ids(self, user_id: str):
        """(household_id, [member user_ids]) for reads that must union the
        household. A solo/unbackfilled user gets (None-or-hh, [user_id]).
        Fail-open to the single user."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT household_id FROM users WHERE id = ?",
                    (user_id,)).fetchone()
                hh = row[0] if row else None
                if not hh:
                    return None, [user_id]
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM users WHERE household_id = ?",
                    (hh,)).fetchall()]
                return hh, (ids or [user_id])
        except Exception as e:
            print(f"[ledger] household resolve failed (fail-open solo): {e}")
            return None, [user_id]

    def add_ledger_evidence(self, user_id: str, org_key: str,
                            evidence_kind: str, org_domain: str = None,
                            org_name: str = None, evidence_email_id: str = None,
                            evidence_subject: str = None,
                            evidence_sender: str = None, evidence_date=None,
                            kid_name: str = None, strength: float = None,
                            source: str = 'scan') -> bool:
        """Append one evidence row. Idempotent via idx_family_ledger_dedup
        (INSERT OR IGNORE), so re-runs of a seed/backfill/scan never duplicate.
        Returns True only when a NEW row was inserted. kid_name must already be
        a literal registered-name match — this method never validates a guess
        into a fact, it only stores what the caller proved. Fail-soft False."""
        if not user_id or not org_key or not evidence_kind:
            return False
        try:
            hh, _ = self._household_user_ids(user_id)
            if strength is None:
                strength = {'payment': 1.0, 'registration': 1.0,
                            'waiver': 0.9, 'assignment': 0.9,
                            'mention': 0.2}.get(evidence_kind, 0.2)
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """INSERT OR IGNORE INTO family_ledger
                       (user_id, household_id, org_key, org_domain, org_name,
                        evidence_kind, evidence_email_id, evidence_subject,
                        evidence_sender, evidence_date, kid_name, strength,
                        source)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, hh, org_key, org_domain, org_name,
                     evidence_kind, evidence_email_id, evidence_subject,
                     evidence_sender, evidence_date,
                     (kid_name or None), strength, source))
                conn.commit()
                return cur.rowcount > 0
        except Exception as e:
            print(f"[ledger] add_ledger_evidence failed: {e}")
            return False

    def get_ledger_entries_for_user(self, user_id: str,
                                    include_revoked: bool = False):
        """Every ledger evidence row visible to this user's HOUSEHOLD (union of
        member user_ids), unrevoked by default. Fail-open []."""
        if not user_id:
            return []
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                ph = ','.join(['?'] * len(ids))
                q = (f"SELECT * FROM family_ledger WHERE user_id IN ({ph}) "
                     + ("" if include_revoked else "AND revoked_at IS NULL ")
                     + "ORDER BY org_key, created_at")
                return [dict(r) for r in conn.execute(q, ids).fetchall()]
        except Exception as e:
            print(f"[ledger] get_ledger_entries_for_user failed: {e}")
            return []

    def family_uses_org(self, user_id: str, org_key: str) -> bool:
        """The Ledger membership test: does ANY unrevoked ENROLLMENT-GRADE row
        exist for this org in this household? One receipt beats fifty mentions
        by construction. Fail-open False (= no grant)."""
        if not user_id or not org_key:
            return False
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                ph = ','.join(['?'] * len(ids))
                kph = ','.join(['?'] * len(self._LEDGER_ENROLLMENT_KINDS))
                row = conn.execute(
                    f"SELECT 1 FROM family_ledger WHERE user_id IN ({ph}) "
                    f"AND org_key = ? AND revoked_at IS NULL "
                    f"AND evidence_kind IN ({kph}) LIMIT 1",
                    ids + [org_key] + list(self._LEDGER_ENROLLMENT_KINDS),
                ).fetchone()
                return row is not None
        except Exception as e:
            print(f"[ledger] family_uses_org failed: {e}")
            return False

    def ledger_kid_for_org(self, user_id: str, org_key: str):
        """The ONE kid bound to this org, or None. Returns a name only when the
        household's unrevoked rows for the org name EXACTLY ONE distinct kid —
        ambiguity abstains (2+ kids -> None), absence abstains (0 -> None).
        Never returns 'Family'/'Both'/'Unknown'. Fail-open None."""
        if not user_id or not org_key:
            return None
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                ph = ','.join(['?'] * len(ids))
                rows = conn.execute(
                    f"SELECT DISTINCT kid_name FROM family_ledger "
                    f"WHERE user_id IN ({ph}) AND org_key = ? "
                    f"AND revoked_at IS NULL AND kid_name IS NOT NULL "
                    f"AND kid_name != ''",
                    ids + [org_key]).fetchall()
                names = [r[0] for r in rows if r[0]]
                return names[0] if len(names) == 1 else None
        except Exception as e:
            print(f"[ledger] ledger_kid_for_org failed: {e}")
            return None

    def revoke_ledger_entry(self, entry_id, reason: str = None) -> bool:
        """Soft-revoke one evidence row (sets revoked_at + reason). Never
        deletes — 'permanent until contradicted' means the contradiction is
        recorded, not erased. Returns True when a live row was revoked."""
        if not entry_id:
            return False
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE family_ledger SET revoked_at = CURRENT_TIMESTAMP, "
                    "revoked_reason = ? WHERE id = ? AND revoked_at IS NULL",
                    ((reason or 'admin_revoke'), entry_id))
                conn.commit()
                return cur.rowcount > 0
        except Exception as e:
            print(f"[ledger] revoke_ledger_entry failed: {e}")
            return False

    # ============ DISMISS (smart per-event hide) ============
    # Soft-delete on pending_events + a separate signals table for the
    # learning loop. Dismissals are reversible (clear dismissed_at).
    # Signals capture sender + item_kind so we can later auto-suppress
    # low-signal senders or rerank based on dismiss patterns.

    # Camp-email selection — shared by the single-user and fleet camp re-parse.
    _CAMP_EMAIL_WHERE = (
        "source_email_id IS NOT NULL AND source_email_id != '' "
        "AND (lower(activity_type) = 'camp' "
        "     OR lower(source_sender) LIKE '%camp%' "
        "     OR lower(source_subject) LIKE '%camp%')")

    # A user's camp emails = the UNION of (a) emails that produced a camp event
    # and (b) SCANNED emails from a camp-ish sender/subject that produced NOTHING
    # (registration/order confirmations, forms — the worst misses). The old
    # pending_events-only selection skipped (b) entirely (Heather Soffer's Future
    # Stars CampSpot confirmation, 2026-06-07). Marketing items are filtered by
    # the parser post-extraction, so re-parsing a camp promo adds no digest noise.
    _CAMP_PROCESSED_WHERE = (
        "email_id IS NOT NULL AND email_id != '' "
        "AND (lower(sender) LIKE '%camp%' OR lower(subject) LIKE '%camp%')")

    def list_camp_email_ids(self, user_id: str):
        """Distinct gmail_ids of a user's camp emails — event-producing AND
        zero-event (scanned-only) ones."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    f"SELECT DISTINCT source_email_id FROM pending_events "
                    f"WHERE user_id = ? AND {self._CAMP_EMAIL_WHERE} "
                    f"UNION "
                    f"SELECT DISTINCT email_id FROM processed_emails "
                    f"WHERE user_id = ? AND {self._CAMP_PROCESSED_WHERE}",
                    (user_id, user_id)).fetchall()
                return [r[0] for r in rows]
        except Exception as e:
            print(f"[DB] list_camp_email_ids failed: {e}")
            return []

    def list_camp_users(self):
        """Every user with at least one camp email (event-producing OR scanned-
        only). Returns [(user_id, email, camp_email_count)], busiest first."""
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT u.id, u.email, COUNT(DISTINCT c.gid) AS n "
                    "FROM users u JOIN ("
                    "  SELECT user_id, source_email_id AS gid FROM pending_events "
                    f"   WHERE {self._CAMP_EMAIL_WHERE} "
                    "  UNION "
                    "  SELECT user_id, email_id AS gid FROM processed_emails "
                    f"   WHERE {self._CAMP_PROCESSED_WHERE} "
                    ") c ON c.user_id = u.id "
                    "GROUP BY u.id, u.email ORDER BY n DESC").fetchall()
                return [(r[0], r[1], r[2]) for r in rows]
        except Exception as e:
            print(f"[DB] list_camp_users failed: {e}")
            return []

    def list_camp_emails_with_meta(self, user_id: str):
        """(gmail_id, sender, subject) for a user's camp emails (both sources),
        deduped by gmail_id. Used to skip marketing junk when building the
        backfill queue."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT source_email_id AS gid, COALESCE(source_sender,'') AS snd, "
                    "       COALESCE(source_subject,'') AS subj "
                    f"FROM pending_events WHERE user_id = ? AND {self._CAMP_EMAIL_WHERE} "
                    "UNION "
                    "SELECT email_id AS gid, COALESCE(sender,'') AS snd, "
                    "       COALESCE(subject,'') AS subj "
                    f"FROM processed_emails WHERE user_id = ? AND {self._CAMP_PROCESSED_WHERE}",
                    (user_id, user_id)).fetchall()
            seen, out = set(), []
            for gid, snd, subj in rows:
                if gid in seen:
                    continue
                seen.add(gid)
                out.append((gid, snd, subj))
            return out
        except Exception as e:
            print(f"[DB] list_camp_emails_with_meta failed: {e}")
            return []

    # --- resumable camp-backfill work queue ---
    _CAMP_BACKFILL_MAX_ATTEMPTS = 3

    def enqueue_camp_backfill(self, user_id: str, gmail_id: str):
        """Add one (user, email) to the backfill queue. Idempotent."""
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO camp_backfill_queue (user_id, gmail_id) "
                    "VALUES (?, ?)", (user_id, gmail_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] enqueue_camp_backfill failed: {e}")

    def claim_camp_backfill_batch(self, limit: int = 12):
        """Return up to `limit` pending items (attempts under the cap) and bump
        their attempt count, so a chunk that's killed before mark can't loop
        forever. Returns [(user_id, gmail_id)]."""
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT user_id, gmail_id FROM camp_backfill_queue "
                    "WHERE status = 'pending' AND attempts < ? "
                    "ORDER BY updated_at LIMIT ?",
                    (self._CAMP_BACKFILL_MAX_ATTEMPTS, int(limit))).fetchall()
                for uid, gid in rows:
                    conn.execute(
                        "UPDATE camp_backfill_queue SET attempts = attempts + 1, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = ? AND gmail_id = ?", (uid, gid))
                conn.commit()
                return [(r[0], r[1]) for r in rows]
        except Exception as e:
            print(f"[DB] claim_camp_backfill_batch failed: {e}")
            return []

    def mark_camp_backfill(self, user_id: str, gmail_id: str, status: str):
        """Set an item's terminal status ('done' or 'error')."""
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE camp_backfill_queue SET status = ?, "
                    "updated_at = CURRENT_TIMESTAMP "
                    "WHERE user_id = ? AND gmail_id = ?", (status, user_id, gmail_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] mark_camp_backfill failed: {e}")

    def camp_backfill_counts(self):
        """Progress snapshot: {pending, done, error, stalled, total}. 'stalled' =
        pending rows that hit the attempt cap (claimed but never finished)."""
        out = {'pending': 0, 'done': 0, 'error': 0, 'stalled': 0, 'total': 0}
        try:
            with self._connection() as conn:
                for status, n in conn.execute(
                        "SELECT status, COUNT(*) FROM camp_backfill_queue GROUP BY status"):
                    out['total'] += n
                    if status in out:
                        out[status] += n
                out['stalled'] = conn.execute(
                    "SELECT COUNT(*) FROM camp_backfill_queue "
                    "WHERE status = 'pending' AND attempts >= ?",
                    (self._CAMP_BACKFILL_MAX_ATTEMPTS,)).fetchone()[0]
                out['pending'] = max(0, out['pending'] - out['stalled'])
        except Exception as e:
            print(f"[DB] camp_backfill_counts failed: {e}")
        return out

    def reset_camp_backfill(self):
        """Clear the queue (for a fresh build)."""
        try:
            with self._connection() as conn:
                conn.execute("DELETE FROM camp_backfill_queue")
                conn.commit()
        except Exception as e:
            print(f"[DB] reset_camp_backfill failed: {e}")

    def enqueue_pdf_retry(self, user_id: str, gmail_id: str):
        """Record an email whose PDF failed to extract, for re-fetch on a later
        scan. Idempotent — re-enqueuing an existing row does NOT reset attempts
        (INSERT OR IGNORE)."""
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO pdf_retry_queue (user_id, gmail_id) "
                    "VALUES (?, ?)", (user_id, gmail_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] enqueue_pdf_retry failed: {e}")

    def list_pdf_retry(self, user_id: str, max_attempts: int = 3):
        """gmail_ids still under the attempt cap for this user."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT gmail_id FROM pdf_retry_queue "
                    "WHERE user_id = ? AND attempts < ? ORDER BY created_at",
                    (user_id, max_attempts)).fetchall()
                return [r[0] for r in rows]
        except Exception as e:
            print(f"[DB] list_pdf_retry failed: {e}")
            return []

    def bump_pdf_retry(self, user_id: str, gmail_id: str):
        """Record one more failed attempt (still failing on re-fetch)."""
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE pdf_retry_queue SET attempts = attempts + 1, "
                    "last_attempt_at = CURRENT_TIMESTAMP "
                    "WHERE user_id = ? AND gmail_id = ?", (user_id, gmail_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] bump_pdf_retry failed: {e}")

    def dequeue_pdf_retry(self, user_id: str, gmail_id: str):
        """Remove an email from the queue (PDF succeeded, or hit the cap)."""
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "DELETE FROM pdf_retry_queue WHERE user_id = ? AND gmail_id = ?",
                    (user_id, gmail_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] dequeue_pdf_retry failed: {e}")

    def delete_reparse_targets(self, user_id: str, source_email_id: str):
        """Hard-delete the UN-PROTECTED parser outputs for ONE email so a re-parse
        can replace them cleanly. The re-scan-drift dedup (add_pending_event)
        assumes "first-seen = correct date" and would otherwise KEEP the old
        wrong-dated row and DROP the corrected one — so the backfill must delete
        first. PROTECTS what the user acted on: confirmed / calendar-added events,
        and done / dismissed items (never touch those). Scoped to one
        (user_id, source_email_id). Returns (events_deleted, actions_deleted)."""
        if not user_id or not source_email_id:
            return (0, 0)
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """DELETE FROM pending_events
                       WHERE user_id = ? AND source_email_id = ?
                         AND (confirmed IS NULL OR confirmed = 0)
                         AND (calendar_event_id IS NULL OR calendar_event_id = '')
                         AND dismissed_at IS NULL""",
                    (user_id, source_email_id))
                ev = cur.rowcount
                cur.execute(
                    """DELETE FROM action_items
                       WHERE user_id = ? AND source_email_id = ?
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL""",
                    (user_id, source_email_id))
                ac = cur.rowcount
                conn.commit()
                return (ev, ac)
        except Exception as e:
            print(f"[DB] delete_reparse_targets failed: {e}")
            return (0, 0)

    def is_event_dismissed(self, event_id: str) -> bool:
        """True if the event has been dismissed (dismissed_at IS NOT NULL).
        Symmetric with is_action_dismissed. main.py uses this after
        add_pending_event returns a dedup-resolved id to decide whether
        to drop the in-memory event from parsed_data['events']."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT dismissed_at FROM pending_events WHERE event_id = ?",
                    (event_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception as e:
            print(f"[DB] is_event_dismissed failed for {event_id}: {e}")
            return False

    def dismiss_event(self, user_id: str, event_id: str) -> bool:
        """Soft-delete an event from the user's digest by setting
        dismissed_at = now(). Idempotent. Returns True on success."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET dismissed_at = ?
                       WHERE event_id = ? AND user_id = ?
                         AND dismissed_at IS NULL""",
                    (datetime.now(), event_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] dismiss_event failed: {e}")
                return False

    def undismiss_event(self, user_id: str, event_id: str) -> bool:
        """Reverse a dismiss. Returns True if a row was un-dismissed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET dismissed_at = NULL
                       WHERE event_id = ? AND user_id = ?""",
                    (event_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] undismiss_event failed: {e}")
                return False

    # ============ B-9 transparency: hide / unhide ============

    def mark_event_hidden(self, user_id: str, event_id: str, reason: str) -> bool:
        """Set hidden_at + hidden_reason on a pending_event so it's
        suppressed from normal digest sections but rendered in the
        'We hid the following items...' footer. Idempotent.

        REFUSES to hide rows that are already dismissed (dismissed_at
        IS NOT NULL) OR that the user explicitly kept via the footer Add
        button (user_unhidden_at IS NOT NULL — V5). When fuzzy dedup
        matches such a row on a later scan, we must not resurface/re-hide
        it — the user already told us what they want. The WHERE clause
        does this atomically; no separate check needed.

        NAMED-KID FLOOR (default-OFF, NAMED_KID_HIDE_FLOOR): when the flag is on
        and `reason` is FLOORED (grade/judge/duplicate/critic — never marketing/
        family_noise), an event whose title names EXACTLY ONE registered kid is
        REFUSED the hide. Fail-open: any error falls through to the normal hide."""
        if _named_kid_hide_floor_enabled() and _reason_is_floored(reason):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT title FROM pending_events WHERE event_id = ? AND user_id = ?",
                        (event_id, user_id))
                    row = cur.fetchone()
                title = (row[0] if row else '') or ''
                if title and _names_exactly_one_registered_kid(
                        title, self.get_user_children(user_id)):
                    print(f"[named-kid-floor] refused {reason} hide "
                          f"uid={user_id} id={event_id} title={title!r}")
                    return False
            except Exception as _floor_e:
                # Fail-open: the floor must never block a normal hide on error.
                print(f"[named-kid-floor] event floor check skipped (non-fatal): {_floor_e}")
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET hidden_at = ?, hidden_reason = ?
                       WHERE event_id = ? AND user_id = ?
                         AND dismissed_at IS NULL
                         AND user_unhidden_at IS NULL""",
                    (datetime.now(), reason, event_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] mark_event_hidden failed: {e}")
                return False

    def mark_action_hidden(self, user_id: str, item_id: str, reason: str) -> bool:
        """Action-side counterpart. Same dismiss-refusal + user-kept (V5)
        semantics as mark_event_hidden, plus the same NAMED-KID FLOOR
        (default-OFF, NAMED_KID_HIDE_FLOOR): a floored-reason hide of an action
        whose task names EXACTLY ONE registered kid is REFUSED. Fail-open."""
        if _named_kid_hide_floor_enabled() and _reason_is_floored(reason):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT task FROM action_items WHERE item_id = ? AND user_id = ?",
                        (item_id, user_id))
                    row = cur.fetchone()
                task = (row[0] if row else '') or ''
                if task and _names_exactly_one_registered_kid(
                        task, self.get_user_children(user_id)):
                    print(f"[named-kid-floor] refused {reason} hide "
                          f"uid={user_id} id={item_id} title={task!r}")
                    return False
            except Exception as _floor_e:
                print(f"[named-kid-floor] action floor check skipped (non-fatal): {_floor_e}")
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET hidden_at = ?, hidden_reason = ?
                       WHERE item_id = ? AND user_id = ?
                         AND dismissed_at IS NULL
                         AND user_unhidden_at IS NULL""",
                    (datetime.now(), reason, item_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] mark_action_hidden failed: {e}")
                return False

    def unhide_event(self, user_id: str, event_id: str,
                     source: str = KEEP_SOURCE_USER) -> bool:
        """Clear hidden_at/reason on an event. Used by the digest's
        Add button so the parent can re-include something the filter
        wrongly hid.

        `source` records WHO recovered it — 'user' (the default: the footer Add
        button, the only path a real parent can take) or 'machine' (an admin
        sweep). It is written to user_unhidden_source and changes nothing else;
        only the born-hide recovered-veto reads it, and only when
        KEEP_PROVENANCE_VETO_ENABLED is on. Every non-parent caller must pass
        source='machine' — the point of the column is that a bulk sweep can no
        longer forge a parent's keep."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = ?, user_unhidden_source = ?
                       WHERE event_id = ? AND user_id = ?""",
                    (datetime.now(), _keep_source(source), event_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] unhide_event failed: {e}")
                return False

    def unhide_action(self, user_id: str, item_id: str,
                      source: str = KEEP_SOURCE_USER) -> bool:
        """Action-side twin of unhide_event, same `source` provenance
        semantics."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = ?, user_unhidden_source = ?
                       WHERE item_id = ? AND user_id = ?""",
                    (datetime.now(), _keep_source(source), item_id, user_id),
                )
                conn.commit()
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] unhide_action failed: {e}")
                return False

    # ============ Critic historical-cleanup sweep (2026-06-13) ============
    # The critic sweep reviews already-stored renderable items with the same
    # AI critic used at extraction. These helpers are its store interface:
    # pull a capped, never-yet-reviewed batch; stamp critic_reviewed_at when a
    # row is judged; null a date on a DEMOTE_DATELESS verdict.

    # The two sweeps that consume this each track their own per-row marker; the
    # column is interpolated into SQL so it MUST come from this hard whitelist
    # (a table/column identifier can't be a bound parameter). Never widen without
    # adding the column to both tables.
    _SWEEP_MARKER_COLS = frozenset({'critic_reviewed_at', 'judge_reviewed_at'})

    def get_renderable_items_for_critic_sweep(self, user_id: str,
                                              limit: int = 40,
                                              marker_col: str = 'critic_reviewed_at') -> dict:
        """A CAPPED batch of the user's currently-renderable stored items
        across BOTH bins (pending_events + action_items), prioritizing rows
        the sweep named by `marker_col` has not yet reviewed
        (<marker_col> IS NULL) so the backlog drains once across days.

        `marker_col` selects WHICH sweep's marker gates the batch — the critic
        sweep passes 'critic_reviewed_at' (default), the durable-judgment sweep
        passes 'judge_reviewed_at'. It is HARD-WHITELISTED against
        _SWEEP_MARKER_COLS because a column identifier cannot be a bound
        parameter; an unknown value fail-safes to empty bins (never interpolated
        raw).

        Renderable = active: NOT dismissed, NOT done (actions), NOT already
        hidden. The cap is split across the two bins. Returns
        {'events': [row, ...], 'actions': [row, ...]}. Read-only; fail-safe
        (returns empty bins on any error)."""
        out = {'events': [], 'actions': []}
        if limit <= 0:
            return out
        if marker_col not in self._SWEEP_MARKER_COLS:
            print(f"[DB] get_renderable_items_for_critic_sweep: "
                  f"rejected marker_col={marker_col!r} (not whitelisted)")
            return out
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT * FROM pending_events
                       WHERE user_id = ?
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND {marker_col} IS NULL
                       ORDER BY created_at ASC
                       LIMIT ?""",
                    (user_id, int(limit)))
                out['events'] = [dict(r) for r in cursor.fetchall()]
                remaining = int(limit) - len(out['events'])
                if remaining > 0:
                    cursor.execute(
                        f"""SELECT * FROM action_items
                           WHERE user_id = ?
                             AND dismissed_at IS NULL
                             AND (done IS NULL OR done = 0)
                             AND hidden_at IS NULL
                             AND {marker_col} IS NULL
                           ORDER BY created_at ASC
                           LIMIT ?""",
                        (user_id, remaining))
                    out['actions'] = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_renderable_items_for_critic_sweep failed: {e}")
        return out

    def count_unreviewed_renderable_items(self, user_id: str) -> int:
        """How many renderable stored items the critic sweep has not yet
        reviewed (drives backlog-drain telemetry + tests). Fail-safe -> 0."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT
                         (SELECT COUNT(*) FROM pending_events
                          WHERE user_id = ? AND dismissed_at IS NULL
                            AND hidden_at IS NULL AND critic_reviewed_at IS NULL)
                       + (SELECT COUNT(*) FROM action_items
                          WHERE user_id = ? AND dismissed_at IS NULL
                            AND (done IS NULL OR done = 0)
                            AND hidden_at IS NULL AND critic_reviewed_at IS NULL)""",
                    (user_id, user_id))
                return int(cursor.fetchone()[0] or 0)
        except Exception as e:
            print(f"[DB] count_unreviewed_renderable_items failed: {e}")
            return 0

    def mark_event_critic_reviewed(self, user_id: str, event_id: str) -> bool:
        """Stamp critic_reviewed_at on an event so the sweep doesn't re-pick
        it. Idempotent; never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events SET critic_reviewed_at = ? "
                    "WHERE event_id = ? AND user_id = ?",
                    (datetime.now(), event_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_event_critic_reviewed failed: {e}")
            return False

    def mark_action_critic_reviewed(self, user_id: str, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET critic_reviewed_at = ? "
                    "WHERE item_id = ? AND user_id = ?",
                    (datetime.now(), item_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_action_critic_reviewed failed: {e}")
            return False

    def mark_event_judge_reviewed(self, user_id: str, event_id: str) -> bool:
        """Stamp judge_reviewed_at on an event so the durable-judgment sweep
        doesn't re-pick it. Idempotent; never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events SET judge_reviewed_at = ? "
                    "WHERE event_id = ? AND user_id = ?",
                    (datetime.now(), event_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_event_judge_reviewed failed: {e}")
            return False

    def mark_action_judge_reviewed(self, user_id: str, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET judge_reviewed_at = ? "
                    "WHERE item_id = ? AND user_id = ?",
                    (datetime.now(), item_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_action_judge_reviewed failed: {e}")
            return False

    def get_hidden_judge_relevance_rows(self, days: int = 30, limit: int = 500,
                                        user_id: str = None) -> list:
        """READ-ONLY: currently-hidden rows hidden with reason EXACTLY
        'judge_relevance' (NOT the ':topic_rematch' children, NOT family_noise /
        marketing_*) within the last `days`. Powers the fulfill-floor shadow +
        the participant-floor shadow/remediation endpoints (each replays its own
        deterministic detector over real drops).

        Returns a flat list of dicts with kind/id/title/child/sender/subject/
        description/date/user_id. `description` mirrors judge_consumer._entity_in
        (an action carries its task text, which is all it has). `date` is
        start_time for an event, deadline for an action — the past-date guard the
        recovery routes apply reads it.

        The two SELECTs are independently try/excepted: action_items has NO
        source_sender column (2026-08-02 — the earlier version selected it, so
        the action query raised and this helper silently returned EVENTS ONLY,
        which is why judge_relevance action rows never showed up in any shadow).
        Fail-safe -> whatever was collected."""
        out = []
        since = judge_hide_window_start(days)
        if not since:
            return out
        _uf = " AND user_id = ?" if user_id else ""
        _args_e = [since] + ([user_id] if user_id else []) + [int(limit)]
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT event_id AS id, title, child_name, source_sender,
                              source_subject, description, start_time, user_id
                       FROM pending_events
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL AND hidden_at >= ?
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT ?""",
                    _args_e)
                for r in cursor.fetchall():
                    out.append({'kind': 'event', 'id': r['id'], 'title': r['title'],
                                'child': r['child_name'], 'sender': r['source_sender'],
                                'subject': r['source_subject'],
                                'description': r['description'],
                                'date': r['start_time'], 'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_rows (events) failed: {e}")
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT item_id AS id, task AS title, child_name,
                              source_subject, deadline, user_id
                       FROM action_items
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL AND hidden_at >= ?
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT ?""",
                    _args_e)
                for r in cursor.fetchall():
                    out.append({'kind': 'action', 'id': r['id'], 'title': r['title'],
                                'child': r['child_name'], 'sender': '',
                                'subject': r['source_subject'],
                                'description': r['title'],
                                'date': r['deadline'], 'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_rows (actions) failed: {e}")
        return out

    def get_hidden_family_noise_events(self, days: int = 60, limit: int = 800,
                                       user_id: str = None) -> list:
        """READ-ONLY: currently-hidden EVENTS hidden with reason EXACTLY
        'family_noise' within the last `days`. Powers the
        FAMILY_NOISE_SUBJECT_RULE A/B replay
        (/admin/family-noise-replay) — the only thing that can size that
        flag's blast radius, because a prompt change cannot be unit-tested.

        Events only on purpose: the unattributed-visibility finding is about
        events ("to-dos are less important than events"), and pending_events is
        where the 671 rows live. Fail-safe -> whatever was collected.

        Shapes each row the way family_filters expects (title / activity_type /
        source_sender), so the replay can feed them straight back through
        deterministic_verdict + the residue classifier."""
        out = []
        since = judge_hide_window_start(days)
        if not since:
            return out
        _uf = " AND user_id = ?" if user_id else ""
        _args = [since] + ([user_id] if user_id else []) + [int(limit)]
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT event_id, title, child_name, source_sender,
                              source_subject, description, activity_type,
                              start_time, user_id, hidden_at
                       FROM pending_events
                       WHERE hidden_reason = 'family_noise'
                         AND hidden_at IS NOT NULL AND hidden_at >= ?
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT ?""",
                    _args)
                for r in cursor.fetchall():
                    out.append({'event_id': r['event_id'], 'title': r['title'],
                                'child_name': r['child_name'],
                                'source_sender': r['source_sender'],
                                'source_subject': r['source_subject'],
                                'description': r['description'],
                                'activity_type': r['activity_type'],
                                'start_time': r['start_time'],
                                'user_id': r['user_id'],
                                'hidden_at': r['hidden_at']})
        except Exception as e:
            print(f"[DB] get_hidden_family_noise_events failed: {e}")
        return out

    def get_oldest_judge_relevance_hidden_at(self, user_id: str = None) -> str:
        """READ-ONLY: the EARLIEST hidden_at across every currently-hidden,
        non-dismissed row hidden with reason exactly 'judge_relevance', ignoring
        any lookback window. '' when there are none.

        The shadow + remediation endpoints echo this next to the window they
        actually covered, so a run that under-covers is self-evident from its own
        output instead of having to be inferred from a &days default the reader
        never set. One MIN() per table; fail-safe -> ''."""
        oldest = ''
        for table in ('pending_events', 'action_items'):
            try:
                with self._connection() as conn:
                    cursor = conn.cursor()
                    _uf = " AND user_id = ?" if user_id else ""
                    row = cursor.execute(
                        f"""SELECT MIN(hidden_at) FROM {table}
                            WHERE hidden_reason = 'judge_relevance'
                              AND hidden_at IS NOT NULL
                              AND dismissed_at IS NULL{_uf}""",
                        ([user_id] if user_id else [])).fetchone()
                    val = str(row[0]) if row and row[0] else ''
                    if val and (not oldest or val < oldest):
                        oldest = val
            except Exception as e:  # noqa: BLE001 — one table must not abort
                print(f"[DB] get_oldest_judge_relevance_hidden_at "
                      f"({table}) failed: {e}")
        return oldest

    # Kind -> (table, id column) for the guarded judge-relevance un-hide below.
    # A table/column identifier cannot be a bound parameter, so it MUST come
    # from this hard whitelist. Never widen it to a table without hidden_reason
    # / dismissed_at / user_unhidden_at columns.
    _JUDGE_UNHIDE_TABLES = {'event': ('pending_events', 'event_id'),
                            'action': ('action_items', 'item_id')}

    def unhide_judge_relevance_rows(self, targets: list, chunk: int = 200) -> dict:
        """REMEDIATION WRITE for the judge over-drop incident (2026-08-02): clear
        the machine hide on an EXPLICIT list of rows the caller has already
        proven carry a participation signal. Un-hide only — never deletes, never
        hides, never widens beyond the ids passed in.

        Per-row guards, all of them re-checked at write time INSIDE the UPDATE's
        own WHERE (so a concurrent send that re-hid the row for a different
        reason, or a parent who dismissed it between the dry run and the execute,
        wins the race):
          * hidden_reason must still be EXACTLY 'judge_relevance' — never
            marketing_sender, never family_noise, never a ':topic_rematch' child,
            never NULL,
          * dismissed_at must still be NULL — a parent dismissal is absolute and
            is never resurrected.
        A row failing either guard is counted and skipped, not written.

        Clears hidden_at + hidden_reason and stamps user_unhidden_at, exactly
        like unhide_event/unhide_action, so the born-hide pass's recovered-veto
        treats the row as pulled back and cannot re-bury it.

        `targets` = [{'kind': 'event'|'action', 'id': ..., 'user_id': ...,
                      'title': ...(log only), 'reason': ...(log only)}].
        Written in chunks of `chunk` (one transaction each) so the lone gunicorn
        worker never holds the SQLite write lock for a long single transaction.
        Fail-open per chunk: an error is recorded and the remaining chunks still
        run. Every un-hide is logged."""
        res = {'requested': len(targets or []), 'unhidden': 0,
               'skipped_not_found': 0, 'skipped_wrong_reason': 0,
               'skipped_dismissed': 0, 'skipped_already_clear': 0,
               'errors': 0, 'wrong_reason_breakdown': {}, 'rows': []}
        targets = list(targets or [])
        step = max(1, int(chunk or 200))
        for start in range(0, len(targets), step):
            batch = targets[start:start + step]
            try:
                with self._connection() as conn:
                    conn.row_factory = sqlite3.Row
                    cur = conn.cursor()
                    for t in batch:
                        kind = (t.get('kind') or '').strip()
                        rid = t.get('id')
                        uid = t.get('user_id')
                        spec = self._JUDGE_UNHIDE_TABLES.get(kind)
                        if not spec or not rid or not uid:
                            res['skipped_not_found'] += 1
                            continue
                        table, idcol = spec
                        row = cur.execute(
                            f"SELECT hidden_at, hidden_reason, dismissed_at "
                            f"FROM {table} WHERE {idcol} = ? AND user_id = ?",
                            (rid, uid)).fetchone()
                        if row is None:
                            res['skipped_not_found'] += 1
                            continue
                        if row['dismissed_at'] is not None:
                            res['skipped_dismissed'] += 1
                            continue
                        if row['hidden_reason'] is None and row['hidden_at'] is None:
                            res['skipped_already_clear'] += 1   # idempotent re-run
                            continue
                        if row['hidden_reason'] != 'judge_relevance':
                            res['skipped_wrong_reason'] += 1
                            _k = row['hidden_reason'] or 'NULL'
                            res['wrong_reason_breakdown'][_k] = \
                                res['wrong_reason_breakdown'].get(_k, 0) + 1
                            continue
                        cur.execute(
                            f"UPDATE {table} SET hidden_at = NULL, "
                            f"hidden_reason = NULL, user_unhidden_at = ?, "
                            f"user_unhidden_source = ? "
                            f"WHERE {idcol} = ? AND user_id = ? "
                            f"  AND hidden_reason = 'judge_relevance' "
                            f"  AND dismissed_at IS NULL",
                            (datetime.now(), KEEP_SOURCE_MACHINE, rid, uid))
                        if cur.rowcount > 0:
                            res['unhidden'] += 1
                            res['rows'].append(
                                {'kind': kind, 'id': rid, 'user_id': uid,
                                 'title': t.get('title'),
                                 'signal': t.get('reason')})
                            print(f"[participant-unhide] un-hid {kind}:{rid} "
                                  f"user={uid} signal={t.get('reason')} "
                                  f"{(t.get('title') or '')[:70]}")
                        else:
                            res['skipped_wrong_reason'] += 1
            except Exception as e:    # noqa: BLE001 — one chunk must not abort
                res['errors'] += 1
                print(f"[participant-unhide] chunk failed (rows unchanged): {e}")
        return res

    def get_hidden_judge_relevance_actions(self, user_id: str = None,
                                           limit: int = None,
                                           after_hidden_at: str = None,
                                           after_id: str = None) -> list:
        """READ-ONLY: the item-1 replay population — ACTION rows still hidden
        with reason EXACTLY 'judge_relevance' (~585 fleet-wide as of
        2026-08-03). NO lookback window on purpose, unlike
        get_hidden_judge_relevance_rows: the population predicate is the whole
        contract and a windowed default would silently leave the oldest hides
        out of the replay.

        Predicate: hidden_reason='judge_relevance' AND hidden_at IS NOT NULL
        AND dismissed_at IS NULL AND (done IS NULL OR done = 0). The done half
        matches the RENDER queries (get_open_decisions:7746 /
        get_open_action_items:7811) rather than a bare `done = 0`: those two
        were written defensively because NULLs exist in this column, and a
        `done = 0` predicate would make a done-IS-NULL row invisible to both
        this SELECT and the companion COUNT — hidden forever while the
        remaining-count reported zero of them (gotcha #1's shape, narrower).
        The write guard is unaffected either way: NULL fails `done = 0` there,
        which fails CLOSED.

        Ordered oldest-hide-first, tie-broken by item_id, and paginated by an
        (after_hidden_at, after_id) CURSOR rather than an offset. Rows the
        replay keeps leave the population, so an offset would shift under a
        second run; a cursor cannot. Without pagination successive &limit runs
        just re-walk the same already-judged drops/errors, which is what made
        the 'test on 50 then widen' rollout impossible.

        Fail-safe -> whatever was collected (empty on error)."""
        out = []
        where = [
            "hidden_reason = 'judge_relevance'",
            "hidden_at IS NOT NULL",
            "dismissed_at IS NULL",
            "(done IS NULL OR done = 0)",
        ]
        args = []
        if user_id:
            where.append("user_id = ?")
            args.append(user_id)
        if after_hidden_at is not None:
            # Strict "after" on the (hidden_at, item_id) sort key, so a tie on
            # hidden_at cannot skip a row.
            where.append("(hidden_at > ? OR (hidden_at = ? AND item_id > ?))")
            args += [after_hidden_at, after_hidden_at, after_id or '']
        _lim = ""
        if limit:
            _lim = " LIMIT ?"
            args.append(int(limit))
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT item_id AS id, task AS title, child_name,
                              source_subject, deadline, hidden_at, user_id
                       FROM action_items
                       WHERE {' AND '.join(where)}
                       ORDER BY hidden_at ASC, item_id ASC{_lim}""",
                    args)
                for r in cursor.fetchall():
                    out.append({'kind': 'action', 'id': r['id'],
                                'title': r['title'], 'child': r['child_name'],
                                'subject': r['source_subject'],
                                'date': r['deadline'],
                                'hidden_at': str(r['hidden_at'] or ''),
                                'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_actions failed: {e}")
        return out

    def count_hidden_judge_relevance_actions(self, user_id: str = None) -> int:
        """READ-ONLY: COUNT(*) over the exact replay predicate above (same
        done IS NULL OR done = 0 half — the count and the population must not
        disagree). The replay endpoint re-queries this AFTER its writes so
        completion is verified against the DB, never against the job's own loop
        counter (gotcha #1). Fail-safe -> -1 (an unreadable count must never
        read as 'done')."""
        try:
            _uf = " AND user_id = ?" if user_id else ""
            with self._connection() as conn:
                row = conn.execute(
                    f"""SELECT COUNT(*) FROM action_items
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL
                         AND dismissed_at IS NULL
                         AND (done IS NULL OR done = 0){_uf}""",
                    ([user_id] if user_id else [])).fetchone()
                return int(row[0]) if row else -1
        except Exception as e:  # noqa: BLE001 — reporting only, never raise
            print(f"[DB] count_hidden_judge_relevance_actions failed: {e}")
            return -1

    def unhide_judge_replay_actions(self, targets: list, chunk: int = 200) -> dict:
        """REMEDIATION WRITE for the item-1 railed-judge replay: clear the
        machine hide on an EXPLICIT list of ACTION rows the railed judge has
        just KEPT. Un-hide only — never deletes, never hides, never widens
        beyond the ids passed in. Same write semantics as
        unhide_judge_relevance_rows (hidden_at=NULL, hidden_reason=NULL,
        user_unhidden_at stamped so the born-hide recovered-veto treats the row
        as pulled back), with ALL FIVE guards re-checked INSIDE the UPDATE's own
        WHERE so a concurrent dismissal / completion / re-hide between the judge
        call and the write wins the race:
          * hidden_reason still EXACTLY 'judge_relevance',
          * hidden_at still set,
          * dismissed_at still NULL (a parent dismissal is absolute),
          * still not done (a completed task is never resurrected). Expressed
            as (done IS NULL OR done = 0) to MATCH the population predicate and
            the render queries — a bare `done = 0` would fail closed on a
            done-IS-NULL row, which sounds safe but means that row enters the
            population, gets judged every run, and can never be written: stuck
            hidden forever with no counter saying so. done = 1 is still refused,
            which is the guard that matters,
          * item_id + user_id match.
        A row failing any guard is counted and skipped, not written.

        `targets` = [{'id': ..., 'user_id': ..., 'title': ...(log only),
                      'reason': ...(log only)}]. Chunked transactions; fail-open
        per chunk (an error is recorded, remaining chunks still run — the
        skipped rows stay in the replay population for a clean re-run)."""
        res = {'requested': len(targets or []), 'unhidden': 0,
               'skipped_not_found': 0, 'skipped_wrong_reason': 0,
               'skipped_dismissed': 0, 'skipped_done': 0,
               'skipped_already_clear': 0, 'errors': 0, 'rows': []}
        targets = list(targets or [])
        step = max(1, int(chunk or 200))
        for start in range(0, len(targets), step):
            batch = targets[start:start + step]
            try:
                with self._connection() as conn:
                    conn.row_factory = sqlite3.Row
                    cur = conn.cursor()
                    for t in batch:
                        rid = t.get('id')
                        uid = t.get('user_id')
                        if not rid or not uid:
                            res['skipped_not_found'] += 1
                            continue
                        row = cur.execute(
                            "SELECT hidden_at, hidden_reason, dismissed_at, "
                            "done FROM action_items "
                            "WHERE item_id = ? AND user_id = ?",
                            (rid, uid)).fetchone()
                        if row is None:
                            res['skipped_not_found'] += 1
                            continue
                        if row['dismissed_at'] is not None:
                            res['skipped_dismissed'] += 1
                            continue
                        if row['done']:
                            res['skipped_done'] += 1
                            continue
                        if row['hidden_reason'] is None and row['hidden_at'] is None:
                            res['skipped_already_clear'] += 1   # idempotent re-run
                            continue
                        if row['hidden_reason'] != 'judge_relevance' \
                                or row['hidden_at'] is None:
                            res['skipped_wrong_reason'] += 1
                            continue
                        cur.execute(
                            "UPDATE action_items SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = ?, "
                            "user_unhidden_source = ? "
                            "WHERE item_id = ? AND user_id = ? "
                            "  AND hidden_reason = 'judge_relevance' "
                            "  AND hidden_at IS NOT NULL "
                            "  AND dismissed_at IS NULL "
                            "  AND (done IS NULL OR done = 0)",
                            (datetime.now(), KEEP_SOURCE_MACHINE, rid, uid))
                        if cur.rowcount > 0:
                            res['unhidden'] += 1
                            res['rows'].append(
                                {'id': rid, 'user_id': uid,
                                 'title': t.get('title'),
                                 'reason': t.get('reason')})
                            print(f"[judge-replay] un-hid action:{rid} "
                                  f"user={uid} "
                                  f"{(t.get('title') or '')[:70]}")
                        else:
                            res['skipped_wrong_reason'] += 1
            except Exception as e:    # noqa: BLE001 — one chunk must not abort
                res['errors'] += 1
                print(f"[judge-replay] chunk failed (rows unchanged): {e}")
        return res

    def get_hidden_topics(self, user_id: str, days: int = 30) -> list:
        """The user's recently-hidden JUDGE topics — the seed set for the
        durable-judgment content-following (born-hide) pass. SEEDED ONLY from
        hidden_reason 'judge_relevance' and its ':topic_rematch' children
        (red-team F5): NOT 'family_noise', NOT 'marketing_sender', NOT
        'marketing_content' — those are sender/source-class hides that must never
        drive a content match. Each topic carries title + kid + KIND (F3) so the
        born-hide matcher can enforce strict kid + kind scope. Read-only,
        fail-safe -> []."""
        out = []
        try:
            since = (datetime.now() - timedelta(days=max(1, int(days)))
                     ).strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT title, child_name FROM pending_events
                       WHERE user_id = ? AND hidden_at IS NOT NULL
                         AND hidden_at >= ? AND dismissed_at IS NULL
                         AND (hidden_reason = 'judge_relevance'
                              OR hidden_reason LIKE 'judge_relevance:%')""",
                    (user_id, since))
                for r in cursor.fetchall():
                    out.append({'title': r['title'], 'kid': r['child_name'],
                                'kind': 'event'})
                cursor.execute(
                    """SELECT task, child_name FROM action_items
                       WHERE user_id = ? AND hidden_at IS NOT NULL
                         AND hidden_at >= ? AND dismissed_at IS NULL
                         AND (hidden_reason = 'judge_relevance'
                              OR hidden_reason LIKE 'judge_relevance:%')""",
                    (user_id, since))
                for r in cursor.fetchall():
                    out.append({'title': r['task'], 'kid': r['child_name'],
                                'kind': 'action'})
        except Exception as e:
            print(f"[DB] get_hidden_topics failed: {e}")
        return out

    def get_user_unhidden_topics(self, user_id: str) -> list:
        """Topics the user has EXPLICITLY recovered (clicked Add) — the recovered
        veto for the born-hide pass: never re-bury something the parent pulled
        back. unhide_event/unhide_action NULL both hidden_at AND hidden_reason and
        stamp user_unhidden_at, so we key on user_unhidden_at ONLY (red-team F9).
        Each carries title + kid + kind. Read-only, fail-safe -> [].

        PROVENANCE (KEEP_PROVENANCE_VETO_ENABLED, default OFF): admin bulk
        un-hide sweeps stamp the same column the parent's Add button does, so
        a sweep could forge this veto at scale — 1,049 events + 697 actions
        across 47 accounts, in three seconds, on 2026-08-03. With the flag ON
        only a keep whose provenance is 'user' (or NULL, i.e. written before
        the column existed) counts. OFF = the pre-2026-08-07 behaviour."""
        out = []
        # A NULL source is a row stamped before the column existed; it keeps
        # today's meaning so the guard never re-judges history.
        _prov = (" AND (user_unhidden_source IS NULL OR user_unhidden_source = "
                 f"'{KEEP_SOURCE_USER}')") if _keep_provenance_veto_enabled() else ""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT title, child_name FROM pending_events
                        WHERE user_id = ? AND user_unhidden_at IS NOT NULL
                        {_prov}""",
                    (user_id,))
                for r in cursor.fetchall():
                    out.append({'title': r['title'], 'kid': r['child_name'],
                                'kind': 'event'})
                cursor.execute(
                    f"""SELECT task, child_name FROM action_items
                        WHERE user_id = ? AND user_unhidden_at IS NOT NULL
                        {_prov}""",
                    (user_id,))
                for r in cursor.fetchall():
                    out.append({'title': r['task'], 'kid': r['child_name'],
                                'kind': 'action'})
        except Exception as e:
            print(f"[DB] get_user_unhidden_topics failed: {e}")
        return out

    def unhide_user_submitted_judge_drops(self, execute: bool = False,
                                          user_id: str = None) -> dict:
        """REPAIR for the Aug 14 incident (2026-07-30): clear judge hides on
        rows the PARENT sent us herself.

        The relevance judge hid "Last Day of Camp" (Aug 14) with reason
        'judge_relevance' even though its source was her own texted photo,
        so a date she personally supplied never reached her digest. The
        judge is now exempted for user-submitted content in both judge
        paths, but that fix is forward-only — rows already hidden stay
        hidden, and dedup makes each one permanent (every re-send is
        swallowed as a duplicate of the hidden row).

        SCOPE, deliberately narrow:
          - hidden_reason LIKE 'judge_relevance%'  (our machine guess)
          - AND source_email_id LIKE 'sms-%' or 'fwd-%'  (she sent it)
          - AND dismissed_at IS NULL  (never overrides HER OWN decision)

        A dismissal is the parent's call and is left alone; only our own
        guess is reversed. dry-run (default) returns count + sample."""
        res = {'count': 0, 'events': 0, 'actions': 0, 'sample': [],
               'executed': bool(execute)}
        _src = ("(source_email_id LIKE 'sms-%' "
                "OR source_email_id LIKE 'fwd-%')")
        _where = (f"hidden_at IS NOT NULL "
                  f"AND hidden_reason LIKE 'judge_relevance%' "
                  f"AND dismissed_at IS NULL AND {_src}")
        try:
            _uf = " AND user_id = ?" if user_id else ""
            _args = [user_id] if user_id else []
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                for table, title_col, date_col, kind in (
                        ('pending_events', 'title', 'start_time', 'event'),
                        ('action_items', 'task', 'deadline', 'action')):
                    rows = conn.execute(
                        f"SELECT {title_col} AS title, {date_col} AS d, "
                        f"hidden_reason FROM {table} "
                        f"WHERE {_where}{_uf}", _args).fetchall()
                    res['count'] += len(rows)
                    res['events' if kind == 'event' else 'actions'] = len(rows)
                    for r in rows[:20]:
                        res['sample'].append(
                            {'kind': kind, 'title': r['title'],
                             'date': r['d'], 'reason': r['hidden_reason']})
                    if execute and rows:
                        conn.execute(
                            f"UPDATE {table} SET hidden_at = NULL, "
                            f"hidden_reason = NULL "
                            f"WHERE {_where}{_uf}", _args)
        except Exception as e:                        # noqa: BLE001
            print(f"[unhide-user-submitted] failed (non-fatal): {e}")
            res['error'] = str(e)
        return res

    def mass_unhide_topic_rematch(self, execute: bool = False,
                                  user_id: str = None) -> dict:
        """ESCAPE HATCH (durable-judgment F6): clear every born-hide
        (hidden_reason='judge_relevance:topic_rematch') so a misfiring
        content-following feature can be reversed in one call. Touches ONLY the
        topic_rematch reason — never a plain 'judge_relevance' judge drop or any
        other hide. dry-run (default) returns count + sample; execute=True clears
        hidden_at + hidden_reason. Fail-safe -> {'count':0,...} on error."""
        res = {'count': 0, 'events': 0, 'actions': 0, 'sample': [],
               'executed': bool(execute)}
        try:
            _uf = " AND user_id = ?" if user_id else ""
            _args = [user_id] if user_id else []
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT title FROM pending_events
                        WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                    _args)
                _ev = [r['title'] for r in cursor.fetchall()]
                cursor.execute(
                    f"""SELECT task FROM action_items
                        WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                    _args)
                _ac = [r['task'] for r in cursor.fetchall()]
                res['events'] = len(_ev)
                res['actions'] = len(_ac)
                res['count'] = len(_ev) + len(_ac)
                res['sample'] = (_ev + _ac)[:25]
                if execute and res['count']:
                    cursor.execute(
                        f"""UPDATE pending_events
                            SET hidden_at = NULL, hidden_reason = NULL
                            WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                        _args)
                    cursor.execute(
                        f"""UPDATE action_items
                            SET hidden_at = NULL, hidden_reason = NULL
                            WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                        _args)
                    conn.commit()
        except Exception as e:
            print(f"[DB] mass_unhide_topic_rematch failed: {e}")
        return res

    def demote_event_dateless(self, user_id: str, event_id: str) -> bool:
        """DEMOTE_DATELESS on a stored event: clear its date so it leaves the
        dated week-ahead set but survives in the store (shown as on-your-plate).
        start_time is NOT NULL in schema, so we write '' (the
        get_week_ahead_events date filter treats it as undated). Also stamps
        critic_reviewed_at so the sweep doesn't revisit it. Never raises.

        REVERSIBLE (2026-06-13 never-destroy fix): the original date is stashed
        into demoted_start_time/demoted_end_time BEFORE nulling, so a wrong
        demote can be undone with restore_event_date — removal is a status
        change, never destruction. SQLite evaluates the SET right-hand sides
        against the pre-update row, so the stash captures the old start_time
        even though the same statement also clears it. The stash is only
        written on the FIRST demote (CASE guard) so a re-demote can't overwrite
        the true original."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events "
                    "SET demoted_start_time = CASE "
                    "        WHEN demoted_start_time IS NULL OR demoted_start_time = '' "
                    "        THEN start_time ELSE demoted_start_time END, "
                    "    demoted_end_time = CASE "
                    "        WHEN demoted_end_time IS NULL THEN end_time "
                    "        ELSE demoted_end_time END, "
                    "    start_time = '', end_time = NULL, all_day = 0, "
                    "    critic_reviewed_at = ? "
                    "WHERE event_id = ? AND user_id = ? "
                    "  AND dismissed_at IS NULL AND user_unhidden_at IS NULL",
                    (datetime.now(), event_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] demote_event_dateless failed: {e}")
            return False

    def restore_event_date(self, user_id: str, event_id: str) -> bool:
        """Reverse a critic DEMOTE on an event: put the stashed pre-demote date
        back and clear the stash. The never-destroy counterpart to
        demote_event_dateless. No-op (returns False) on a row that wasn't
        demoted. Never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events "
                    "SET start_time = demoted_start_time, "
                    "    end_time = demoted_end_time, "
                    "    demoted_start_time = NULL, demoted_end_time = NULL "
                    "WHERE event_id = ? AND user_id = ? "
                    "  AND demoted_start_time IS NOT NULL "
                    "  AND demoted_start_time != ''",
                    (event_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] restore_event_date failed: {e}")
            return False

    def demote_action_dateless(self, user_id: str, item_id: str) -> bool:
        """DEMOTE_DATELESS on a stored action: clear its deadline so it's no
        longer a dated to-do but stays in the store. Stamps critic_reviewed_at.
        Never raises.

        REVERSIBLE (2026-06-13 never-destroy fix): the original deadline is
        stashed into demoted_deadline BEFORE nulling, so restore_action_date
        can undo a wrong demote. Stash written only on the first demote.

        FORCES parent_actionable = 1 IN THE SAME STATEMENT (2026-08-02), and
        that is load bearing rather than tidy-up: a DATED action renders in the
        digest's dated sections whatever its parent_actionable value, but an
        UNDATED one renders only if todo_promotion.on_your_list_member passes
        it, which requires parent_actionable == '1'. Nulling the deadline alone
        therefore SILENTLY DELETED every parent_actionable != 1 row demoted here
        — not hidden, absent from the recoverable Hidden footer, absent from
        every count. Both callers (radar_critic_sweep's DEMOTE_DATELESS verdict
        and /admin/repair-availability-deadlines) mean 'this row is real, its
        DATE is wrong', so a demoted row must keep rendering. Doing it in this
        one UPDATE is what makes the pairing impossible to forget at a call
        site. See the invariant block in todo_promotion.py."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items "
                    "SET demoted_deadline = CASE "
                    "        WHEN demoted_deadline IS NULL OR demoted_deadline = '' "
                    "        THEN deadline ELSE demoted_deadline END, "
                    "    deadline = NULL, parent_actionable = 1, "
                    "    critic_reviewed_at = ? "
                    "WHERE item_id = ? AND user_id = ? "
                    "  AND dismissed_at IS NULL AND user_unhidden_at IS NULL",
                    (datetime.now(), item_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] demote_action_dateless failed: {e}")
            return False

    def restore_action_date(self, user_id: str, item_id: str) -> bool:
        """Reverse a critic DEMOTE on an action: put the stashed deadline back
        and clear the stash. No-op (False) if the row wasn't demoted. Never
        raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items "
                    "SET deadline = demoted_deadline, demoted_deadline = NULL "
                    "WHERE item_id = ? AND user_id = ? "
                    "  AND demoted_deadline IS NOT NULL "
                    "  AND demoted_deadline != ''",
                    (item_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] restore_action_date failed: {e}")
            return False

    def repair_availability_actionable(self, user_id: str,
                                       item_id: str) -> bool:
        """REPAIR (2026-08-02, one-time): force parent_actionable = 1 on ONE
        stored action item that the pre-fix apply_availability_deadline_guard
        silently deleted.

        THE CASUALTY CLASS: that guard nulled the deadline WITHOUT forcing
        parent_actionable = 1 (the invariant now stated in todo_promotion.py and
        enforced by both sanctioned strip sites). A DATED action renders in the
        digest's dated sections whatever its parent_actionable value; an UNDATED
        one renders only if todo_promotion.on_your_list_member passes it, which
        requires parent_actionable == '1'. So every row that guard touched with
        parent_actionable NULL stopped rendering: not dismissed, not hidden, not
        in the recoverable Hidden footer, not in any count. The code fix (main
        499a631) protects new mail; this recovers the rows already broken.

        EVERY GUARD IS RE-CHECKED INSIDE THIS UPDATE's OWN WHERE, not just by
        the caller's pre-filter, so a concurrent change wins the race:
          * parent_actionable IS NULL   -> never overwrite a deliberate 0 (a
            classifier's real "not for the parent" verdict) or an existing 1.
          * deadline empty              -> only the undated population is at
            risk; a row that got a real date back needs nothing from us.
          * dismissed_at IS NULL, done not set, hidden_at IS NULL -> a parent
            who acted on the row in the meantime is not overridden.

        Idempotent by construction: a successful write makes parent_actionable
        non-NULL, so the same row can never match twice.

        This can only make a row RENDER, never remove one, so it needs no flag.
        Deliberately NOT added to dual_write.WRITE_METHODS: it is a one-time
        repair driven by an admin endpoint, not a pipeline write path.

        Returns True when this row was actually repaired. Never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET parent_actionable = 1 "
                    "WHERE item_id = ? AND user_id = ? "
                    "  AND parent_actionable IS NULL "
                    "  AND (deadline IS NULL OR TRIM(deadline) = '') "
                    "  AND dismissed_at IS NULL "
                    "  AND (done IS NULL OR done = 0) "
                    "  AND hidden_at IS NULL",
                    (item_id, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] repair_availability_actionable failed: {e}")
            return False

    def get_hidden_items_for_user_since(self, user_id: str, since_iso: str,
                                        include_marketing: bool = False) -> dict:
        """Return all hidden items (events + actions) for this user
        whose hidden_at is >= since_iso. Used by the digest's "We hid
        the following items..." footer to show what got filtered in
        the current digest cycle.

        Returns: {'events': [dict, ...], 'actions': [dict, ...]}
        Each row carries the same shape as the parsed_data dicts so
        the renderer doesn't need a separate code path.

        marketing_sender hides are excluded from the ACTIONS query always, and
        from the EVENTS query unless MARKETING_EVENTS_IN_HIDDEN_FOOTER is on
        (see _marketing_events_in_hidden_footer_enabled), unless
        include_marketing=True (admin left-out audit — every reason).
        """
        out = {'events': [], 'actions': []}
        event_mkt = ('' if include_marketing
                     else _hidden_footer_marketing_sql('event'))
        action_mkt = ('' if include_marketing
                      else "AND (hidden_reason IS NULL OR hidden_reason != 'marketing_sender')")
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT event_id, title, start_time, end_time, child_name,
                              hidden_at, hidden_reason, source_subject,
                              source_email_id, description
                       FROM pending_events
                       WHERE user_id = ?
                         AND hidden_at IS NOT NULL
                         AND hidden_at >= ?
                         AND dismissed_at IS NULL
                         {event_mkt}
                       ORDER BY hidden_at DESC""",
                    (user_id, since_iso),
                )
                for row in cursor.fetchall():
                    out['events'].append({
                        '_event_id': row['event_id'],
                        'event_id': row['event_id'],
                        'title': row['title'],
                        'date': row['start_time'],
                        'end_date': row['end_time'],
                        'child': row['child_name'],
                        'hidden_at': row['hidden_at'],
                        'hidden_reason': row['hidden_reason'],
                        'source_subject': row['source_subject'],
                        'gmail_id': row['source_email_id'],
                        'description': row['description'],
                    })
                # ACTIONS: the marketing_sender exclusion stays in BOTH flag
                # states for the customer footer. Admin audit opts in.
                cursor.execute(
                    f"""SELECT item_id, task, deadline, child_name, item_type,
                              hidden_at, hidden_reason, source_subject,
                              source_email_id
                       FROM action_items
                       WHERE user_id = ?
                         AND hidden_at IS NOT NULL
                         AND hidden_at >= ?
                         AND dismissed_at IS NULL
                         {action_mkt}
                       ORDER BY hidden_at DESC""",
                    (user_id, since_iso),
                )
                for row in cursor.fetchall():
                    out['actions'].append({
                        '_action_id': row['item_id'],
                        'item_id': row['item_id'],
                        'task': row['task'],
                        'deadline': row['deadline'],
                        'child': row['child_name'],
                        'item_type': row['item_type'],
                        'hidden_at': row['hidden_at'],
                        'hidden_reason': row['hidden_reason'],
                        'source_subject': row['source_subject'],
                        'gmail_id': row['source_email_id'],
                    })
        except Exception as e:
            print(f"[DB] get_hidden_items_for_user_since failed: {e}")
        # Lobby/mailroom package-pickup notices (BuildingLink-style) shouldn't be
        # picked up at all -- not even surfaced in the Hidden box. The to-do query
        # (get_open_action_items) already drops them; apply the SAME high-precision
        # filter here so they disappear everywhere, including items already hidden.
        # Camp shipments (ShipCamps luggage) are NOT a package/parcel notice and
        # are unaffected.
        try:
            from family_filters import is_package_pickup_noise as _pkg_noise
            out['actions'] = [a for a in out['actions']
                              if not _pkg_noise(a.get('task') or '')]
        except Exception as _pe:
            print(f"[DB] hidden-box package-pickup filter skipped: {_pe}")
        return out

    def get_event_senders(self, user_id: str, event_ids: list) -> dict:
        """READ-ONLY {event_id: source_sender} for this user's pending events.

        Exists so the /digest/hidden org pill (HIDDEN_ORG_PILL_ENABLED) can
        resolve a sender without widening get_hidden_items_for_user_since's
        returned shape - that dict also feeds the digest's Hidden footer, whose
        _v2_hidden_reason_phrase already reads 'source_sender', so adding the key
        there would change sent email with the pill flag OFF. Kept separate and
        called only when the flag is on.

        action_items has no source_sender column, so actions are not covered.
        Fail-open to {} - a missing sender just means no pill."""
        ids = [str(i) for i in (event_ids or []) if i]
        if not user_id or not ids:
            return {}
        out = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                # Chunked so a long hidden list can't blow SQLite's variable cap.
                for start in range(0, len(ids), 400):
                    chunk = ids[start:start + 400]
                    placeholders = ','.join('?' for _ in chunk)
                    cursor.execute(
                        f"""SELECT event_id, source_sender
                            FROM pending_events
                            WHERE user_id = ? AND event_id IN ({placeholders})""",
                        (user_id, *chunk),
                    )
                    for row in cursor.fetchall():
                        if row[1]:
                            out[row[0]] = row[1]
        except Exception as e:
            print(f"[DB] get_event_senders failed: {e}")
            return {}
        return out

    def is_event_hidden(self, event_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT hidden_at FROM pending_events WHERE event_id = ?",
                    (event_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception:
            return False

    def is_action_hidden(self, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT hidden_at FROM action_items WHERE item_id = ?",
                    (item_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception:
            return False

    def log_dismiss_signal(self, user_id: str, item_kind: str, item_id: str,
                            sender_domain: str = '', sender_normalized: str = '',
                            title_hash: str = '', source: str = 'row') -> None:
        """Append a row to dismiss_signals for the learning loop. Failure
        is non-fatal — the dismiss itself already succeeded on the
        pending_events row.

        source: 'row' (in-digest Dismiss link) or 'edit_page' (Remove
        from digest, reached from the Fix It picker). The two carry
        different signal weight — edit_page implies more deliberation.
        """
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO dismiss_signals
                       (user_id, item_kind, item_id, sender_domain,
                        sender_normalized, title_hash, source)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, item_kind, item_id, sender_domain,
                     sender_normalized, title_hash, source or 'row'),
                )
                conn.commit()
        except Exception as e:
            print(f"[DB] log_dismiss_signal failed: {e}")

    def count_recent_dismisses_for_sender_domain(
        self, user_id: str, sender_domain: str, days: int = 30
    ) -> int:
        """A1 dismiss-rule lookup. Counts DISTINCT items dismissed by this
        user from this sender_domain in the last `days` days.

        DISTINCT item_id (not COUNT(*)) so a user who undismissed and
        re-dismissed the same item doesn't double-count toward the
        threshold — that pattern reflects ambivalence, not 2 dismissals.

        Returns 0 on error (fail-soft — we'd rather LLM-classify than
        silently suppress on a query failure).
        """
        if not user_id or not sender_domain:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT COUNT(DISTINCT item_id)
                       FROM dismiss_signals
                       WHERE user_id = ?
                         AND LOWER(sender_domain) = LOWER(?)
                         AND dismissed_at > datetime('now', ?)""",
                    (user_id, sender_domain, f'-{int(days)} days'),
                )
                row = cursor.fetchone()
                return int(row[0] or 0)
        except Exception as e:
            print(f"[A1] count_recent_dismisses query failed: {e}")
            return 0

    # ============ LEARNING FOUNDATION writers / resolver ============

    def log_attribution_correction(self, user_id: str, item_id: str,
                                   item_kind: str, source_email_id: str,
                                   sender_domain: str, field_changed: str,
                                   from_value: str = None, to_value: str = None,
                                   parser_confidence_at_time: float = None,
                                   sender_lock_applied: bool = False) -> None:
        """One row per field changed via the Fix It picker (or the Remove
        link from the picker — that's a 'removed' field). Failure is
        non-fatal — the correction itself already committed."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO attribution_corrections
                       (user_id, item_id, item_kind, source_email_id,
                        sender_domain, field_changed, from_value, to_value,
                        parser_confidence_at_time, sender_lock_applied)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, item_id, item_kind, source_email_id or '',
                     (sender_domain or '').lower(), field_changed,
                     from_value, to_value,
                     parser_confidence_at_time,
                     1 if sender_lock_applied else 0),
                )
                conn.commit()
        except Exception as e:
            print(f"[DB] log_attribution_correction failed: {e}")

    def log_classification_outcome(self, user_id: str, source_email_id: str,
                                   sender_domain: str, classifier_decision: str,
                                   classifier_confidence: float = None,
                                   items_extracted_count: int = 0) -> None:
        """Insert a classification_outcomes row. INSERT OR IGNORE on the
        unique (user_id, source_email_id) index so re-scans don't dupe.

        Dormant until A1 ships — call sites are added in gate 2.
        """
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT OR IGNORE INTO classification_outcomes
                       (user_id, source_email_id, sender_domain,
                        classifier_decision, classifier_confidence,
                        items_extracted_count)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (user_id, source_email_id,
                     (sender_domain or '').lower(),
                     classifier_decision,
                     classifier_confidence,
                     items_extracted_count or 0),
                )
                conn.commit()
        except Exception as e:
            print(f"[DB] log_classification_outcome failed: {e}")

    def propagate_kid_correction(self, user_id: str, item: Dict,
                                 from_kid: str, to_kid: str) -> Dict[str, int]:
        """A3 entity write-back. When the user reassigns an item from
        from_kid to to_kid via the Fix It picker, propagate the change to:

          - extracted_entities: for entities tied to this item's
            source_email_id under from_kid, decrement mention_count by 1
            (floor at 1) and INSERT/UPDATE under to_kid with a +3 boost.
            The +3 is intentional: it has to outweigh routine drift from
            background mentions of from_kid in adjacent emails.
          - learned_senders: bind sender domain → 'kid_relevant' so future
            emails from this sender don't get re-classified by the LLM.
            This is the load-bearing write — it's what closes the loop.
          - kid_profiles.activities: SKIPPED for now. The simpler version
            you approved was 'add to to_kid, don't remove from from_kid,'
            but kid_profiles.current_activities lacks per-activity
            provenance — we can't tell which activity came from this
            email without re-parsing. Logged as TODO. Revisit at 90 days
            if data shows kid_profiles staleness is causing routing
            errors.

        All writes are best-effort; failures are logged and the function
        returns a summary dict {'entities_decremented', 'entities_boosted',
        'sender_bound', 'activities_updated', 'binding_written'} for
        caller / test assertion.
        """
        summary = {
            'entities_decremented': 0,
            'entities_boosted': 0,
            'sender_bound': 0,
            'activities_updated': 0,  # always 0 in MVP
            'binding_written': 0,     # Ship 1: sender_kid_bindings write
        }
        if not user_id or not from_kid or not to_kid:
            return summary
        # Phase A.2: canonicalize both sides before comparison so a
        # "rebind Vivienne Davis -> Vivienne" no-op (same canonical kid,
        # different surface string) doesn't trigger entity decrement +
        # re-INSERT. Also ensures the to_kid INSERT below lands on the
        # registered canonical name rather than a UI-provided variant.
        from_kid = self._canonicalize_for_write(
            user_id, from_kid, log_prefix='propagate_kid_correction.from'
        )
        to_kid = self._canonicalize_for_write(
            user_id, to_kid, log_prefix='propagate_kid_correction.to'
        )
        if from_kid.strip().lower() == to_kid.strip().lower():
            return summary

        source_email_id = (item.get('source_email_id') or '').strip()
        sender = (item.get('source_sender') or item.get('sender') or '').strip().lower()

        # Domain extraction — mirror the existing pattern in
        # web_server.py::dismiss_event_route.
        domain = ''
        if '@' in sender:
            tail = sender.rsplit('@', 1)[-1]
            domain = tail.rstrip('>').strip()
        elif '<' in sender and '>' in sender:
            inner = sender.split('<', 1)[-1].rstrip('>').strip()
            if '@' in inner:
                domain = inner.rsplit('@', 1)[-1]

        # 1. extracted_entities: precise update keyed on source_email_id.
        if source_email_id:
            try:
                with self._connection() as conn:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute(
                        """SELECT id, entity_type, name, name_normalized,
                                  role_hint, mention_count
                           FROM extracted_entities
                           WHERE user_id = ? AND child_name = ?
                             AND source_email_id = ?""",
                        (user_id, from_kid, source_email_id),
                    )
                    rows = [dict(r) for r in cursor.fetchall()]

                for row in rows:
                    # Decrement from_kid count, floor at 1 (deletion would
                    # break analytics; we want to keep the row visible
                    # with weight near zero).
                    new_count = max(1, (row['mention_count'] or 1) - 1)
                    with self._connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "UPDATE extracted_entities SET mention_count = ?, "
                            "last_seen = CURRENT_TIMESTAMP WHERE id = ?",
                            (new_count, row['id']),
                        )
                        conn.commit()
                    summary['entities_decremented'] += 1

                    # INSERT or UPDATE the same entity under to_kid with +3 boost.
                    new_id = str(uuid.uuid4())
                    with self._connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            """INSERT INTO extracted_entities
                               (id, user_id, child_name, entity_type, name,
                                name_normalized, role_hint, source_email_id,
                                mention_count)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT(user_id, child_name, entity_type, name_normalized)
                               DO UPDATE SET
                                 mention_count = mention_count + 3,
                                 last_seen = CURRENT_TIMESTAMP,
                                 source_email_id = COALESCE(excluded.source_email_id, source_email_id)""",
                            (new_id, user_id, to_kid, row['entity_type'],
                             row['name'], row['name_normalized'],
                             row['role_hint'], source_email_id, 3),
                        )
                        conn.commit()
                    summary['entities_boosted'] += 1
            except Exception as e:
                print(f"[A3] extracted_entities propagation failed: {e}")

        # 2. learned_senders: bind sender domain → kid_relevant so the
        # next scan auto-includes without LLM. Doesn't bind the *kid* —
        # that happens at parse time via extracted_entities (which we
        # just boosted). This is the load-bearing write.
        if domain:
            try:
                with self._connection() as conn:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT id, classification, confidence FROM learned_senders "
                        "WHERE user_id = ? AND domain = ?",
                        (user_id, domain),
                    )
                    existing = cursor.fetchone()
                    if existing:
                        if existing['classification'] == 'skip':
                            # User explicitly corrected an item from this
                            # sender — flip it from 'skip' back to
                            # kid_relevant.
                            cursor.execute(
                                "UPDATE learned_senders "
                                "SET classification = 'kid_relevant', "
                                "    confidence = 1, last_seen = CURRENT_TIMESTAMP "
                                "WHERE id = ?",
                                (existing['id'],),
                            )
                        else:
                            cursor.execute(
                                "UPDATE learned_senders "
                                "SET confidence = confidence + 1, "
                                "    last_seen = CURRENT_TIMESTAMP "
                                "WHERE id = ?",
                                (existing['id'],),
                            )
                    else:
                        cursor.execute(
                            "INSERT INTO learned_senders "
                            "(user_id, domain, classification, confidence) "
                            "VALUES (?, ?, 'kid_relevant', 1)",
                            (user_id, domain),
                        )
                    conn.commit()
                summary['sender_bound'] = 1
            except Exception as e:
                print(f"[A3] learned_senders bind failed: {e}")

        # 3. sender_kid_bindings (Ship 1 May 7 2026): persist the
        # (sender, kid) routing prior so the parser reads it as an
        # attribution hint on the next email from this domain. Closes
        # the loop that the learned_senders write opens but can't carry
        # through (no kid column on that table).
        #
        # Strength model: N=1 to bind. UPSERT increments correction_count.
        # No decay — eviction via the parser's top-30 most-recent cap
        # handles staleness.
        if domain and to_kid:
            try:
                with self._connection() as conn:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT id FROM sender_kid_bindings "
                        "WHERE user_id = ? AND domain = ? "
                        "  AND LOWER(kid_name) = LOWER(?)",
                        (user_id, domain, to_kid),
                    )
                    existing = cursor.fetchone()
                    if existing:
                        cursor.execute(
                            "UPDATE sender_kid_bindings SET "
                            "    correction_count = correction_count + 1, "
                            "    last_corrected_at = CURRENT_TIMESTAMP "
                            "WHERE id = ?",
                            (existing['id'],),
                        )
                    else:
                        cursor.execute(
                            "INSERT INTO sender_kid_bindings "
                            "    (user_id, domain, kid_name) "
                            "VALUES (?, ?, ?)",
                            (user_id, domain, to_kid),
                        )
                    conn.commit()
                summary['binding_written'] = 1
            except Exception as e:
                print(f"[A3] sender_kid_bindings write failed: {e}")

        # 4. kid_profiles.activities — TODO (deferred per gate-1 review).
        # Re-evaluate at 90 days if observed staleness causes routing errors.

        return summary

    def resolve_classification_outcomes(self, observation_days: int = 7) -> Dict[str, int]:
        """Nightly resolver. For unresolved rows older than observation_days,
        compute user_action by joining against pending_events,
        action_items, and attribution_corrections.

        Buckets (per gate-1 approval):
          - 'no_action'  : nothing extracted, OR extracted but no user signal
          - 'confirmed'  : items were Mark done / Add to calendar / kept
          - 'rejected'   : items were dismissed
          - 'corrected'  : user opened Fix It and edited (kid/date/etc.)
          - 'mixed'      : multiple action types fired on the same email

        Returns a summary dict for the caller / cron output.
        """
        from datetime import datetime as _dt, timedelta as _td
        cutoff = _dt.now() - _td(days=observation_days)

        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT id, user_id, source_email_id, items_extracted_count
                   FROM classification_outcomes
                   WHERE observation_window_closed_at IS NULL
                     AND created_at < ?""",
                (cutoff,),
            )
            rows = [dict(r) for r in cursor.fetchall()]

        summary = {
            'rows_resolved': 0,
            'no_action': 0, 'confirmed': 0, 'rejected': 0,
            'corrected': 0, 'mixed': 0,
        }

        for row in rows:
            user_id = row['user_id']
            sei = row['source_email_id']
            items_count = row['items_extracted_count'] or 0

            confirmed = rejected = edit_count = 0
            last_at = None

            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                c = conn.cursor()

                # action_items: confirmed = done & not dismissed; rejected = dismissed.
                c.execute(
                    """SELECT
                         COALESCE(SUM(CASE WHEN done = 1 AND dismissed_at IS NULL THEN 1 ELSE 0 END), 0) AS c,
                         COALESCE(SUM(CASE WHEN dismissed_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS r,
                         MAX(COALESCE(done_at, dismissed_at)) AS last_at
                       FROM action_items
                       WHERE user_id = ? AND source_email_id = ?""",
                    (user_id, sei),
                )
                a = c.fetchone()
                confirmed += a['c'] or 0
                rejected += a['r'] or 0
                if a['last_at']:
                    last_at = a['last_at']

                # pending_events: confirmed = confirmed flag & not dismissed; rejected = dismissed.
                c.execute(
                    """SELECT
                         COALESCE(SUM(CASE WHEN confirmed = 1 AND dismissed_at IS NULL THEN 1 ELSE 0 END), 0) AS c,
                         COALESCE(SUM(CASE WHEN dismissed_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS r,
                         MAX(dismissed_at) AS last_at
                       FROM pending_events
                       WHERE user_id = ? AND source_email_id = ?""",
                    (user_id, sei),
                )
                e = c.fetchone()
                confirmed += e['c'] or 0
                rejected += e['r'] or 0
                if e['last_at'] and (not last_at or e['last_at'] > last_at):
                    last_at = e['last_at']

                # attribution_corrections (Edit corrections — the 'corrected' bucket).
                c.execute(
                    """SELECT COALESCE(COUNT(*), 0) AS n,
                              MAX(created_at) AS last_at
                       FROM attribution_corrections
                       WHERE user_id = ? AND source_email_id = ?""",
                    (user_id, sei),
                )
                cc = c.fetchone()
                edit_count = cc['n'] or 0
                if cc['last_at'] and (not last_at or cc['last_at'] > last_at):
                    last_at = cc['last_at']

            # Bucketing logic. Edit signal kept distinct per gate-1 ruling.
            action_kinds = []
            if confirmed > 0: action_kinds.append('confirmed')
            if rejected > 0: action_kinds.append('rejected')
            if edit_count > 0: action_kinds.append('corrected')

            if items_count == 0 or len(action_kinds) == 0:
                user_action = 'no_action'
            elif len(action_kinds) == 1:
                user_action = action_kinds[0]
            else:
                user_action = 'mixed'

            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE classification_outcomes
                       SET user_action = ?, user_action_at = ?,
                           observation_window_closed_at = CURRENT_TIMESTAMP
                       WHERE id = ?""",
                    (user_action, last_at, row['id']),
                )
                conn.commit()
            summary['rows_resolved'] += 1
            summary[user_action] = summary.get(user_action, 0) + 1

        return summary

    # ============ LUP — learned_patterns CRUD ============
    # Methods that the Phase B aggregator and Phase D
    # renderer/Settings call. No business logic — pure storage
    # primitives. See memory/lup_rate_based_promotion.md for the
    # math and memory/lup_phase_b_reentry_checkpoint.md for the
    # taxonomy-health gate before any aggregator work begins.

    def insert_learned_pattern(
        self,
        user_id: str,
        feature_type: str,
        feature_value: str,
        state: str = 'observed',
        exposure_count: int = 0,
        dismiss_count: int = 0,
        positive_count: int = 0,
        baseline_dismiss_rate: float = None,
        net_signal: float = None,
    ) -> Optional[int]:
        """Seed-only insert for a (user_id, feature_type, feature_value)
        bucket. Idempotent via the UNIQUE index: if a row already exists
        for the bucket, returns its id WITHOUT touching counters or state
        — the existing row's values are authoritative. Aggregator should
        call update_pattern_counters / update_pattern_state to mutate an
        existing row.

        Returned dict from get_pattern includes all timestamp columns
        (first_observed_at, became_active_at, etc.) so Settings copy
        can derive "21 days" from first_observed_at directly.

        Returns: row id (int) on success; None on unexpected failure.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT OR IGNORE INTO learned_patterns
                       (user_id, feature_type, feature_value, state,
                        exposure_count, dismiss_count, positive_count,
                        baseline_dismiss_rate, net_signal)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, feature_type, feature_value, state,
                     exposure_count, dismiss_count, positive_count,
                     baseline_dismiss_rate, net_signal),
                )
                if cursor.rowcount > 0:
                    new_id = cursor.lastrowid
                    conn.commit()
                    return new_id
                # Conflict — recover existing id via the UNIQUE key.
                cursor.execute(
                    """SELECT id FROM learned_patterns
                       WHERE user_id = ? AND feature_type = ?
                         AND feature_value = ?""",
                    (user_id, feature_type, feature_value),
                )
                row = cursor.fetchone()
                if row:
                    return int(row[0])
                # Should be unreachable; log and return None.
                print(
                    f"[insert_learned_pattern] insert ignored but "
                    f"recovery select found no row: "
                    f"user_id={user_id!r} feature_type={feature_type!r} "
                    f"feature_value={feature_value!r}"
                )
                return None
            except Exception as e:
                print(f"[insert_learned_pattern] failed: {e}")
                return None

    def get_active_patterns(self, user_id: str) -> List[Dict]:
        """Return all learned_patterns rows for the user where
        state = 'active' AND revoked_at IS NULL. Each dict carries
        every column (SELECT *), so callers can read timestamps
        (became_active_at, first_observed_at) and counters directly.
        Used by the digest renderer at item-score time.

        Returns: list of dicts (may be empty).
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = ?
                         AND state = 'active'
                         AND revoked_at IS NULL
                       ORDER BY became_active_at DESC""",
                    (user_id,),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_active_patterns] failed: {e}")
                return []

    def get_candidate_patterns(self, user_id: str) -> List[Dict]:
        """Return all learned_patterns rows for the user where
        state = 'candidate' AND revoked_at IS NULL. Used by the
        Settings "What DailyNest is noticing" surface to show
        patterns we're watching but not yet acting on. Active
        patterns are fetched separately via get_active_patterns.

        Returns: list of dicts (may be empty).
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = ?
                         AND state = 'candidate'
                         AND revoked_at IS NULL
                       ORDER BY became_candidate_at DESC""",
                    (user_id,),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_candidate_patterns] failed: {e}")
                return []

    def get_observed_patterns(self, user_id: str, limit: int = 50) -> List[Dict]:
        """Return learned_patterns rows for the user in the 'observed' state
        (revoked_at IS NULL), newest-first by first_observed_at. Observed
        patterns filter nothing — they're what the aggregator is watching but
        hasn't promoted. Used by the /settings/learning watching-level empty
        state so a user with only observed patterns sees the truth ("we're
        watching N patterns") instead of "nothing yet".

        Returns: list of dicts (may be empty).
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = ?
                         AND state = 'observed'
                         AND revoked_at IS NULL
                       ORDER BY first_observed_at DESC
                       LIMIT ?""",
                    (user_id, limit),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_observed_patterns] failed: {e}")
                return []

    def get_pattern(self, pattern_id: int) -> Optional[Dict]:
        """Look up a single learned_patterns row by id. Returns None
        if not found. Used by the Settings revoke endpoint and debug
        / admin diagnostic paths."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT * FROM learned_patterns WHERE id = ?",
                    (pattern_id,),
                )
                row = cursor.fetchone()
                return dict(row) if row else None
            except Exception as e:
                print(f"[get_pattern] failed: {e}")
                return None

    def update_pattern_state(self, pattern_id: int, new_state: str) -> bool:
        """Advance a learned_patterns row's state. Refuses to mutate
        a row whose state is already 'revoked' — that's the
        user-controlled terminal state and the aggregator must never
        resurrect it. On first transition to 'candidate' sets
        became_candidate_at; on first transition to 'active' sets
        became_active_at. Always bumps last_computed_at.

        Returns: True if a row was updated. False if no row matched
        (e.g., row is already revoked, pattern_id doesn't exist, or
        the row was already in new_state with timestamps set).
        """
        if new_state not in ('observed', 'candidate', 'active'):
            print(f"[update_pattern_state] invalid new_state={new_state!r}")
            return False
        # Set the matching timestamp on FIRST entry into the state.
        # COALESCE preserves whatever's already there (idempotent
        # for repeat-entry into the same state).
        if new_state == 'candidate':
            ts_clause = (
                ", became_candidate_at = COALESCE(became_candidate_at, "
                "CURRENT_TIMESTAMP)"
            )
        elif new_state == 'active':
            ts_clause = (
                ", became_active_at = COALESCE(became_active_at, "
                "CURRENT_TIMESTAMP)"
            )
        else:
            ts_clause = ""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    f"""UPDATE learned_patterns
                        SET state = ?,
                            last_computed_at = CURRENT_TIMESTAMP
                            {ts_clause}
                        WHERE id = ?
                          AND state != 'revoked'""",
                    (new_state, pattern_id),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[update_pattern_state] failed: {e}")
                return False

    def mark_activation_footer_sent(self, pattern_id: int) -> bool:
        """Phase D.4 — set activation_footer_sent_at = CURRENT_TIMESTAMP
        on a learned_patterns row, but only if currently NULL. This
        is the "fire once per pattern, ever" guard: the renderer
        loads patterns where activation_footer_sent_at IS NULL, fires
        their footers, then calls this to mark each one sent. Even
        if the digest send is retried, the footer won't re-fire."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET activation_footer_sent_at = CURRENT_TIMESTAMP
                       WHERE id = ? AND activation_footer_sent_at IS NULL""",
                    (pattern_id,),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[mark_activation_footer_sent] failed: {e}")
                return False

    def revoke_pattern(
        self,
        pattern_id: int,
        reason: str = 'user_revoked',
    ) -> bool:
        """Set state='revoked', revoked_at=CURRENT_TIMESTAMP,
        revoked_reason=reason. Idempotent — re-revoking an already-
        revoked row returns False without mutation. Called by the
        Settings revoke endpoint (route-level should verify
        ownership before calling).

        Returns: True if this call revoked the row, False if the
        row was already revoked or doesn't exist.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET state = 'revoked',
                           revoked_at = CURRENT_TIMESTAMP,
                           revoked_reason = ?,
                           last_computed_at = CURRENT_TIMESTAMP
                       WHERE id = ? AND revoked_at IS NULL""",
                    (reason, pattern_id),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[revoke_pattern] failed: {e}")
                return False

    def update_pattern_counters(
        self,
        pattern_id: int,
        exposure_count: int,
        dismiss_count: int,
        positive_count: int,
        baseline_dismiss_rate: float,
        net_signal: float,
    ) -> bool:
        """Overwrite the cached rate snapshot on a learned_patterns
        row and bump last_computed_at. Does NOT change state —
        update_pattern_state handles that. Aggregator calls this
        after each recompute pass over engagement signals.

        Returns: True if a row was updated.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET exposure_count = ?,
                           dismiss_count = ?,
                           positive_count = ?,
                           baseline_dismiss_rate = ?,
                           net_signal = ?,
                           last_computed_at = CURRENT_TIMESTAMP
                       WHERE id = ?""",
                    (exposure_count, dismiss_count, positive_count,
                     baseline_dismiss_rate, net_signal, pattern_id),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[update_pattern_counters] failed: {e}")
                return False

    def update_pattern_evidence(
        self,
        pattern_id: int,
        display_label: str = None,
        evidence_dismisses: int = None,
        evidence_exposures: int = None,
        evidence_window_days: int = None,
    ) -> bool:
        """Update the B.0 evidence columns on a learned_patterns row.
        Persists the frozen display_label + the numerator/denominator/
        window triplet that Phase D's Settings copy reads verbatim
        ("6 dismisses out of 8 events over 180 days").

        Separate from update_pattern_counters so callers can refresh
        the rate snapshot without touching the persisted display_label
        (which should NOT drift — designer panel review locked this)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET display_label        = COALESCE(?, display_label),
                           evidence_dismisses   = COALESCE(?, evidence_dismisses),
                           evidence_exposures   = COALESCE(?, evidence_exposures),
                           evidence_window_days = COALESCE(?, evidence_window_days),
                           last_computed_at     = CURRENT_TIMESTAMP
                       WHERE id = ?""",
                    (display_label, evidence_dismisses, evidence_exposures,
                     evidence_window_days, pattern_id),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[update_pattern_evidence] failed: {e}")
                return False

    def start_aggregator_run(self, run_id: str, user_id: str) -> Optional[int]:
        """Insert an 'in_progress' lup_aggregator_runs row for one
        (run_id, user_id) pair. Returns the row id, or the existing
        row's id if (run_id, user_id) conflicts (idempotent).

        Used by Phase B.4's recompute_user_patterns at the top of the
        per-user sweep."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT OR IGNORE INTO lup_aggregator_runs
                       (run_id, user_id, status)
                       VALUES (?, ?, 'in_progress')""",
                    (run_id, user_id),
                )
                if cursor.rowcount > 0:
                    row_id = cursor.lastrowid
                    conn.commit()
                    return row_id
                # Conflict — find existing id
                cursor.execute(
                    """SELECT id FROM lup_aggregator_runs
                       WHERE run_id = ? AND user_id = ?""",
                    (run_id, user_id),
                )
                row = cursor.fetchone()
                return int(row[0]) if row else None
            except Exception as e:
                print(f"[start_aggregator_run] failed: {e}")
                return None

    def complete_aggregator_run(
        self,
        row_id: int,
        status: str,
        stats: Dict = None,
        error: str = None,
    ) -> bool:
        """Mark a lup_aggregator_runs row complete with final stats.
        status ∈ {'completed', 'failed', 'skipped'}.

        stats dict optional keys: patterns_observed, patterns_candidate,
        patterns_active, patterns_revoked, items_in_window, duration_ms."""
        if stats is None:
            stats = {}
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE lup_aggregator_runs
                       SET completed_at        = CURRENT_TIMESTAMP,
                           status              = ?,
                           patterns_observed   = ?,
                           patterns_candidate  = ?,
                           patterns_active     = ?,
                           patterns_revoked    = ?,
                           items_in_window     = ?,
                           duration_ms         = ?,
                           error               = ?
                       WHERE id = ?""",
                    (
                        status,
                        stats.get('patterns_observed', 0),
                        stats.get('patterns_candidate', 0),
                        stats.get('patterns_active', 0),
                        stats.get('patterns_revoked', 0),
                        stats.get('items_in_window', 0),
                        stats.get('duration_ms'),
                        error,
                        row_id,
                    ),
                )
                affected = cursor.rowcount
                conn.commit()
                return affected > 0
            except Exception as e:
                print(f"[complete_aggregator_run] failed: {e}")
                return False

    def log_filtered_item(
        self,
        user_id: str,
        item_kind: str,
        item_id: str,
        matched_patterns: str,
        final_score: float,
        digest_send_id: int = None,
        item_title_snapshot: str = None,
        source_sender_snapshot: str = None,
    ) -> Optional[int]:
        """Append a row to filtered_items when Phase D.1's renderer
        silently hides an item from a digest.

        Args:
          matched_patterns: JSON string of (feature_type, feature_value)
            tuples that triggered the filter. Phase D.2's Settings
            audit page renders these in plain English.
          item_title_snapshot: the item's title at filter time. Frozen
            here so Settings can show what was hidden even if the
            underlying pending_events/action_items row later changes.
          source_sender_snapshot: the source (e.g. school name) at
            filter time. Same freeze rationale.

        Best-effort: failure here MUST NOT block the digest send."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO filtered_items
                       (user_id, item_kind, item_id, matched_patterns,
                        final_score, digest_send_id,
                        item_title_snapshot, source_sender_snapshot)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user_id, item_kind, item_id, matched_patterns,
                     final_score, digest_send_id,
                     item_title_snapshot, source_sender_snapshot),
                )
                row_id = cursor.lastrowid
                conn.commit()
                return row_id
            except Exception as e:
                print(f"[log_filtered_item] failed: {e}")
                return None

    def log_engagement_event(
        self,
        user_id: str,
        item_kind: str,
        item_id: str,
        event_type: str,
        target_value: str = None,
        source: str = None,
    ) -> Optional[int]:
        """Append a row to engagement_events. Used by the Assign
        handlers (event_type='assigned'), the +Calendar route at /add
        (event_type='calendar_added'), and the /track click telemetry
        bridge for See email (event_type='email_viewed') and dashboard
        Edit (event_type='item_edited'), and the Dismissed-items restore
        page (event_type='restored' — a strong positive counter-signal to a
        prior dismiss). The aggregator reads this table as a positive
        counter-signal alongside attribution_corrections.

        Returns the row id on success, None on failure. Logging
        engagement is best-effort — a failure here MUST NOT block
        the user-facing assignment / calendar-add flow.

        'marked_done' (added for the design-refresh Did-it button) is the
        strongest positive signal in the set: a parent tapping Did it on a
        to-do is explicit engagement, so the aggregator must count it exactly
        like calendar_added."""
        if event_type not in ('assigned', 'calendar_added', 'email_viewed',
                               'item_edited', 'restored', 'marked_done'):
            print(f"[log_engagement_event] unknown event_type={event_type!r}")
            return None
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO engagement_events
                       (user_id, item_kind, item_id, event_type,
                        target_value, source)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (user_id, item_kind, item_id, event_type,
                     target_value, source),
                )
                row_id = cursor.lastrowid
                conn.commit()
                return row_id
            except Exception as e:
                print(f"[log_engagement_event] failed: {e}")
                return None

    # Ordered onboarding screens, signup to paid. The live chain is three
    # screens as of 2026-08-03 (children -> schedule -> plan; priorities/
    # recipients are legacy routes no longer linked from onboarding, see
    # tests/test_onboard_step_indicators.py). 'signed_up' and 'stripe
    # started' already exist as users.created_at / users.stripe_customer_id.
    ONBOARDING_STEPS = ('children', 'schedule', 'plan')

    def log_onboarding_step(self, user_id: str, step: str) -> None:
        """Record that this user reached an onboarding screen. One row per
        visit (not deduped) so a step someone bounced off and returned to is
        visible in the data, not hidden. Best-effort: never blocks the
        onboarding page it's called from."""
        if step not in self.ONBOARDING_STEPS:
            print(f"[log_onboarding_step] unknown step={step!r}")
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO onboarding_step_events (user_id, step) "
                    "VALUES (?, ?)",
                    (user_id, step),
                )
                conn.commit()
        except Exception as e:
            print(f"[log_onboarding_step] failed: {e}")

    def get_onboarding_funnel_by_step(self, days: int = 14) -> dict:
        """Distinct signups who reached each onboarding screen in the last
        `days`, keyed by step name. Distinct-user counts (not row counts),
        so a step someone revisited three times still counts once. Used by
        the admin funnel view to show exactly where a cohort dropped."""
        out = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for step in self.ONBOARDING_STEPS:
                    cursor.execute(
                        "SELECT COUNT(DISTINCT user_id) FROM onboarding_step_events "
                        "WHERE step = ? AND created_at >= datetime('now', ?)",
                        (step, f'-{int(days)} days'),
                    )
                    out[step] = (cursor.fetchone() or [0])[0]
        except Exception as e:
            print(f"[get_onboarding_funnel_by_step] failed: {e}")
            out = {s: None for s in self.ONBOARDING_STEPS}
        return out

    def aggregator_user_completed_since(
        self,
        user_id: str,
        cutoff_iso: str,
    ) -> bool:
        """Return True if the user has a 'completed' aggregator run
        since `cutoff_iso`. Used by the paginated B.5 endpoint to
        skip users already processed in the current cron cycle —
        the engineer panel review's resumable-run requirement."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """SELECT 1 FROM lup_aggregator_runs
                       WHERE user_id = ?
                         AND status = 'completed'
                         AND completed_at >= ?
                       LIMIT 1""",
                    (user_id, cutoff_iso),
                )
                return cursor.fetchone() is not None
            except Exception as e:
                print(f"[aggregator_user_completed_since] failed: {e}")
                return False

    def stash_pending_form(self, token: str, target_url: str,
                            form_data: Dict) -> bool:
        """Save a POST body so it can be replayed after re-auth.

        Used by @login_required / @onboarding_required when a POST
        request arrives without a valid session — Safari ITP eviction is
        the typical cause. Token is generated by the caller (uuid4 hex).
        Returns True on success, False on any error (caller continues to
        login redirect either way; preservation is best-effort).
        """
        try:
            payload = json.dumps(form_data) if form_data else '{}'
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO pending_form_submissions
                       (token, target_url, form_data_json)
                       VALUES (?, ?, ?)""",
                    (token, target_url, payload),
                )
                conn.commit()
            return True
        except Exception as e:
            print(f"[DB] stash_pending_form failed: {e}")
            return False

    def consume_pending_form(self, token: str,
                              max_age_minutes: int = 15) -> Optional[Dict]:
        """Fetch + delete a pending form submission by token. Single-use.

        Returns dict {target_url, form_data} or None if:
          - Token not found
          - Stash is older than max_age_minutes (default 15)
          - Any DB error

        Always deletes the row if it existed (even if expired) so a
        leaked token can't be retried indefinitely.
        """
        try:
            from datetime import datetime as _dt, timedelta as _td
            cutoff = _dt.utcnow() - _td(minutes=max_age_minutes)
            cutoff_str = cutoff.strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT token, target_url, form_data_json, created_at "
                    "FROM pending_form_submissions WHERE token = ?",
                    (token,),
                )
                row = cursor.fetchone()
                if not row:
                    return None
                # Delete unconditionally — single-use, even if expired.
                cursor.execute(
                    "DELETE FROM pending_form_submissions WHERE token = ?",
                    (token,),
                )
                conn.commit()
                created_at = row['created_at']
                # SQLite returns naive timestamp string; compare lexically.
                if created_at and created_at < cutoff_str:
                    return None  # expired
                form_data = json.loads(row['form_data_json'] or '{}')
                return {
                    'target_url': row['target_url'],
                    'form_data': form_data,
                }
        except Exception as e:
            print(f"[DB] consume_pending_form failed: {e}")
            return None

    def cleanup_expired_pending_forms(self, max_age_minutes: int = 15) -> int:
        """Delete pending_form_submissions older than max_age_minutes.

        Called opportunistically (e.g. once per stash) to keep the table
        small. Returns count deleted. Failure is non-fatal.
        """
        try:
            from datetime import datetime as _dt, timedelta as _td
            cutoff = _dt.utcnow() - _td(minutes=max_age_minutes)
            cutoff_str = cutoff.strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM pending_form_submissions WHERE created_at < ?",
                    (cutoff_str,),
                )
                conn.commit()
                return cursor.rowcount or 0
        except Exception as e:
            print(f"[DB] cleanup_expired_pending_forms failed: {e}")
            return 0

    def log_admin_action(self, action_type: str,
                          target_user_id: Optional[str] = None,
                          target_user_email: Optional[str] = None,
                          parameters: Optional[Dict] = None,
                          result_summary: Optional[str] = None,
                          rows_affected: Optional[int] = None,
                          ip_address: Optional[str] = None,
                          actor_note: Optional[str] = None) -> Optional[int]:
        """Append a row to admin_actions for forensic auditing of
        admin-endpoint operations. Best-effort — failure is non-fatal
        because we never want a missing audit row to block the actual
        admin operation."""
        try:
            params_json = json.dumps(parameters) if parameters else None
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO admin_actions
                       (action_type, target_user_id, target_user_email,
                        parameters, result_summary, rows_affected,
                        ip_address, actor_note)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (action_type, target_user_id, target_user_email,
                     params_json, result_summary, rows_affected,
                     ip_address, actor_note),
                )
                conn.commit()
                return cursor.lastrowid
        except Exception as e:
            print(f"[DB] log_admin_action failed (non-fatal): {e}")
            return None

    def add_label_parent(self, user_id: str, display_name: str) -> Optional[str]:
        """Create a 'label' kind digest_parents row for a custom name like
        Grandma, Nanny, or Coach. These are NOT recipients — they don't
        receive briefings. They just exist as assignable labels in the
        Who's-got-it picker for items that go to someone outside the
        recipient list.

        Returns the new parent_id, or None on failure.
        """
        clean = (display_name or '').strip()[:60]
        if not clean:
            return None
        parent_uuid = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (?, ?, NULL, NULL, ?, NULL, 'label')",
                    (parent_uuid, user_id, clean)
                )
                conn.commit()
                return parent_uuid
            except Exception as e:
                print(f"[DB] add_label_parent failed for {user_id}: {e}")
                return None

    def ensure_recipient_parent(self, user_id: str, recipient_id: str) -> Optional[str]:
        """Ensure a recipient has a digest_parents row. Returns parent_id.
        Called when a new recipient is added so they're immediately
        assignable in the picker without waiting for migration sweep."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT parent_id FROM digest_parents WHERE recipient_id = ?",
                (recipient_id,)
            )
            row = cursor.fetchone()
            if row:
                return row[0] if isinstance(row, tuple) else row['parent_id']
            cursor.execute(
                "SELECT email, name FROM digest_recipients WHERE id = ? AND user_id = ?",
                (recipient_id, user_id)
            )
            r = cursor.fetchone()
            if not r:
                return None
            email = (r[0] if isinstance(r, tuple) else r['email']) or ''
            rname = (r[1] if isinstance(r, tuple) else r['name']) or ''
            if not rname:
                rname = email.split('@')[0] if email else 'Recipient'
            first = rname.split()[0]
            parent_uuid = str(uuid.uuid4())
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (?, ?, NULL, ?, ?, ?, 'recipient')",
                    (parent_uuid, user_id, recipient_id, first, email)
                )
                conn.commit()
                return parent_uuid
            except Exception as e:
                print(f"[DB] ensure_recipient_parent failed for recipient {recipient_id}: {e}")
                return None

    # ============ CONTENT CATEGORIES MANAGEMENT ============

    def set_content_categories(self, user_id: str, categories: List[str]):
        """Set the content categories for a user (replaces existing)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM content_categories WHERE user_id = ?", (user_id,))
            for category in categories:
                cursor.execute(
                    "INSERT INTO content_categories (user_id, category) VALUES (?, ?)",
                    (user_id, category)
                )
            conn.commit()

    def get_user_content_categories(self, user_id: str) -> List[str]:
        """Get active content categories for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT category FROM content_categories WHERE user_id = ? AND is_active = 1",
                (user_id,)
            )
            return [row[0] for row in cursor.fetchall()]

    def get_digest_content(self, digest_id, user_id: str = None) -> Optional[str]:
        """Get the full content of a digest by its ID. If user_id is provided, only return if it belongs to that user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT digest_content FROM digest_history WHERE id = ? AND user_id = ?",
                    (digest_id, user_id)
                )
            else:
                cursor.execute(
                    "SELECT digest_content FROM digest_history WHERE id = ?",
                    (digest_id,)
                )
            row = cursor.fetchone()
            return row[0] if row else None

    def verify_ownership(self, table: str, record_id, user_id: str) -> bool:
        """Check that a record in the given table belongs to the specified user.
        Returns True if the record exists and its user_id matches."""
        allowed_tables = {'children', 'watched_senders', 'digest_recipients'}
        if table not in allowed_tables:
            raise ValueError(f"Table '{table}' is not allowed for ownership checks")
        pk_col = 'id'
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT user_id FROM {table} WHERE {pk_col} = ?",
                (record_id,)
            )
            row = cursor.fetchone()
            if not row:
                return False
            return row[0] == user_id

    # ============ SCAN JOBS MANAGEMENT ============

    def create_scan_job(self, user_id: str) -> str:
        """Create a new scan job and return its ID."""
        job_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO scan_jobs (id, user_id, status) VALUES (?, ?, 'pending')",
                (job_id, user_id)
            )
        return job_id

    def update_scan_job(self, job_id: str, status: str, results: dict = None, error: str = None):
        """Update a scan job's status and results."""
        with self._connection() as conn:
            cursor = conn.cursor()
            completed_at = datetime.now() if status in ('complete', 'failed') else None
            results_json = json.dumps(results) if results else None
            cursor.execute(
                """UPDATE scan_jobs
                   SET status = ?, results = ?, error = ?, completed_at = ?
                   WHERE id = ?""",
                (status, results_json, error, completed_at, job_id)
            )

    def get_scan_job(self, job_id: str) -> Optional[Dict]:
        """Get a scan job by ID."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM scan_jobs WHERE id = ?", (job_id,))
            row = cursor.fetchone()
            if row:
                result = dict(row)
                if result.get('results'):
                    result['results'] = json.loads(result['results'])
                return result
            return None

    def get_latest_scan_results(self, user_id: str) -> Optional[Dict]:
        """Fetch the most recent completed scan job's results JSON for a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM scan_jobs
                   WHERE user_id = ? AND status = 'complete' AND results IS NOT NULL
                   ORDER BY completed_at DESC
                   LIMIT 1""",
                (user_id,)
            )
            row = cursor.fetchone()
            if row:
                result = dict(row)
                if result.get('results'):
                    result['results'] = json.loads(result['results'])
                return result
            return None

    def cleanup_scan_jobs(self, hours: int = 24):
        """Remove scan jobs older than the specified hours."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM scan_jobs WHERE created_at < datetime('now', ?)",
                (f'-{hours} hours',)
            )

    # ============ REFERRALS ============

    def create_referral(self, referrer_id: str, referred_id: str, status: str = 'converted') -> str:
        """Create a referral record. Returns the referral ID.

        status defaults to 'converted' to preserve the existing Mother's Day
        referral flow (count-only, no reward). The /r/<code> cookie flow
        passes status='pending' so the Stripe webhook can flip it to
        'converted' and grant the reward exactly once."""
        referral_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO referrals (id, referrer_user_id, referred_user_id, status)
                   VALUES (?, ?, ?, ?)""",
                (referral_id, referrer_id, referred_id, status)
            )
        return referral_id

    def get_user_referral_count(self, user_id: str) -> int:
        """Get the number of users this user has referred."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM referrals WHERE referrer_user_id = ?",
                (user_id,)
            )
            return cursor.fetchone()[0]

    def get_referral_by_referred_user(self, referred_id: str) -> Optional[Dict]:
        """Return the referral row where this user was the one referred, if any."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM referrals WHERE referred_user_id = ?", (referred_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def mark_referral_converted(self, referral_id: str) -> None:
        """Flip a pending referral to converted. Scoped to status='pending'
        so a retried Stripe webhook can't grant the reward twice."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE referrals SET status = 'converted' WHERE id = ? AND status = 'pending'",
                (referral_id,)
            )

    # ============ DIGEST JOBS (error tracking) ============

    def create_digest_job(self, user_id: str, trigger_source: str = 'manual',
                          retry_count: int = 0, parent_job_id: str = None) -> str:
        """Create a digest job to track a digest attempt. Returns the job ID.

        retry_count + parent_job_id are set by the watchdog auto-retry
        path (expire_stale_digest_jobs) when re-spawning an orphaned
        job that was killed mid-flight by a deploy. retry_count caps
        retry loops so a chronically failing job doesn't retry forever
        (current cap: retry once, then mark failed + alert).
        """
        job_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO digest_jobs (id, user_id, status, trigger_source, retry_count, parent_job_id) "
                "VALUES (?, ?, 'running', ?, ?, ?)",
                (job_id, user_id, trigger_source, retry_count, parent_job_id)
            )
        return job_id

    def complete_digest_job(self, job_id: str, status: str = 'success', error: str = None):
        """Mark a digest job as completed (success or failed)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE digest_jobs SET status = ?, error = ?, completed_at = ? WHERE id = ?",
                (status, error, datetime.now(), job_id)
            )

    def get_digest_job(self, job_id: str) -> Optional[Dict]:
        """Get a digest job by ID."""
        self.expire_stale_digest_jobs()
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM digest_jobs WHERE id = ?", (job_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def expire_stale_digest_jobs(self, max_age_minutes: int = 10) -> List[Dict]:
        """Mark digest jobs stuck in 'running' for too long, with a
        three-step recovery sequence:

        1. SUCCESS-CHECK GUARD: if a digest_history row exists for this
           user with sent_at >= job.created_at AND <= job.created_at+15min,
           the job actually completed (the row update just didn't land
           — common with mid-deploy worker death). Mark 'success', no
           retry, no alert.

        2. AUTO-RETRY ONCE: if no success row exists AND retry_count == 0,
           mark this job 'failed' with a deploy-orphan error message
           (no admin alert), and return it in the retry list. The
           caller (web_server._sweep_stale_digests) is responsible for
           spawning the retry job + thread.

        3. GIVE UP + ALERT: if retry_count >= 1, this is the second-time
           orphan. Mark 'failed' with a "retried-once-and-stuck" error,
           alert admin. No further retries.

        Per-trigger threshold preserved: initial_scan / billing_success /
        onboarding / connect_attach / onboarding_no_card get 90 min before
        considered stuck (May 1 / 120-day-floor backfill is longer than
        the old 30-day scan; 30 minutes was killing still-running jobs.
        Those legitimately run longer than daily digests on school-heavy
        inboxes -- all four of connect_attach, onboarding,
        onboarding_no_card, and billing_success are _fire_first_digest_async
        call sites running the identical backfill + first-send
        pipeline as initial_scan; connect_attach and onboarding_no_card were
        missing from this list until 2026-08-03, which caused a real
        duplicate first-digest send via connect_attach: the original job
        was still genuinely running at 10min, got retried as "stuck", then
        both the original and the retry completed and each sent a real
        email). Other triggers use max_age_minutes (default 10).

        Returns: list of dicts representing jobs that need a retry spawn.
        Each dict: {user_id, trigger_source, original_job_id, retry_count}.
        Empty list when no retries needed.
        """
        SLOW_TRIGGERS = ('initial_scan', 'billing_success', 'onboarding',
                        'connect_attach', 'onboarding_no_card')
        slow_age_minutes = 90
        success_check_window_min = 15  # how recently a successful digest_history must exist to count as auto-resolve

        retries_to_spawn = []

        with self._connection() as conn:
            cursor = conn.cursor()
            slow_placeholders = ','.join('?' * len(SLOW_TRIGGERS))

            # Find stale jobs (existing logic, includes retry_count + parent_job_id now).
            cursor.execute(
                f"""SELECT dj.id, dj.user_id, u.email, dj.trigger_source,
                          dj.created_at, dj.retry_count, dj.parent_job_id
                   FROM digest_jobs dj
                   LEFT JOIN users u ON u.id = dj.user_id
                   WHERE dj.status = 'running'
                   AND (
                       (dj.trigger_source IN ({slow_placeholders})
                            AND dj.created_at < datetime('now', '-{slow_age_minutes} minutes'))
                       OR (dj.trigger_source NOT IN ({slow_placeholders})
                            AND dj.created_at < datetime('now', '-{max_age_minutes} minutes'))
                   )""",
                (*SLOW_TRIGGERS, *SLOW_TRIGGERS),
            )
            stale_jobs = cursor.fetchall()

            if not stale_jobs:
                return []

            # Lazy-import the alert sender so a circular import in tests
            # doesn't crash the watchdog. Best-effort.
            try:
                from web_server import _send_admin_alert
            except Exception:
                _send_admin_alert = None

            for job in stale_jobs:
                job_id, user_id, email, trigger_source, created_at, retry_count, parent_job_id = job
                retry_count = retry_count or 0
                threshold = slow_age_minutes if trigger_source in SLOW_TRIGGERS else max_age_minutes

                # Step 1: Success-check. The digest may have actually
                # completed and called Resend, but the row update was
                # killed by the deploy. If digest_history shows a send
                # within ~15min of the job's start, mark success.
                cursor.execute(
                    """SELECT id, sent_at FROM digest_history
                       WHERE user_id = ?
                         AND sent_at >= ?
                         AND sent_at <= datetime(?, '+{} minutes')
                       ORDER BY sent_at ASC LIMIT 1""".format(success_check_window_min),
                    (user_id, created_at, created_at),
                )
                history_row = cursor.fetchone()
                if history_row:
                    cursor.execute(
                        "UPDATE digest_jobs SET status = 'success', error = ?, completed_at = ? WHERE id = ?",
                        (
                            f'Auto-resolved: digest_history row {history_row[0]} confirms send at {history_row[1]}',
                            datetime.now(),
                            job_id,
                        ),
                    )
                    print(
                        f"[Watchdog] Job {job_id} auto-resolved from digest_history (user={email or user_id})"
                    )
                    continue

                # Step 2: Auto-retry once. retry_count == 0 means this is
                # the original orphan. Mark failed (with a non-alerting
                # message), schedule retry.
                if retry_count == 0:
                    cursor.execute(
                        "UPDATE digest_jobs SET status = 'failed', error = ?, completed_at = ? WHERE id = ?",
                        (
                            f'Killed during deploy after {threshold} minutes; auto-retry spawned',
                            datetime.now(),
                            job_id,
                        ),
                    )
                    retries_to_spawn.append({
                        'user_id': user_id,
                        'trigger_source': trigger_source,
                        'original_job_id': job_id,
                        'retry_count': retry_count + 1,
                    })
                    print(
                        f"[Watchdog] Job {job_id} marked orphan, scheduling retry "
                        f"(user={email or user_id}, trigger={trigger_source})"
                    )
                    continue

                # Step 3: Give up + alert. retry_count >= 1 means this
                # is a second-time stuck job — the retry itself didn't
                # finish. Probably a real bug, not a deploy interruption.
                cursor.execute(
                    "UPDATE digest_jobs SET status = 'failed', error = ?, completed_at = ? WHERE id = ?",
                    (
                        f'Timed out after retry (exceeded {threshold} minutes twice)',
                        datetime.now(),
                        job_id,
                    ),
                )
                if _send_admin_alert is not None:
                    try:
                        _send_admin_alert(
                            f"Digest timed out for {email or user_id} (retry also stuck)",
                            (f"Job {job_id} ({trigger_source}) was the auto-retry of {parent_job_id} "
                             f"and ALSO got stuck in 'running' for over {threshold} minutes. "
                             f"This isn't a deploy-orphan pattern — likely a real bug in the digest pipeline. "
                             f"Investigate Anthropic API hangs, Gmail auth issues, or DB locks."),
                        )
                    except Exception as e:
                        print(f"[Watchdog] Alert send failed: {e}")

        return retries_to_spawn

    def get_latest_digest_job(self, user_id: str) -> Optional[Dict]:
        """Get the most recent digest job for a user."""
        self.expire_stale_digest_jobs()
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM digest_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def has_digest_job_since(self, user_id: str, since_utc_iso: str,
                             statuses=('success', 'duplicate_blocked')):
        """True iff a digest_jobs row for user_id with status in `statuses`
        was created at/after since_utc_iso ('YYYY-MM-DD HH:MM:SS', UTC — the
        format CURRENT_TIMESTAMP writes). Used by the missed-digest watchdog
        (missed_digest_watchdog.py). Fail-soft: returns None (not False) on
        any error so the caller can abstain instead of reading an error as
        'no send happened' and false-alarming."""
        try:
            qmarks = ','.join('?' for _ in statuses)
            with self._connection() as conn:
                row = conn.execute(
                    f"SELECT 1 FROM digest_jobs WHERE user_id = ? "
                    f"AND status IN ({qmarks}) AND created_at >= ? LIMIT 1",
                    (user_id, *statuses, since_utc_iso)).fetchone()
            return row is not None
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] has_digest_job_since failed: {e}")
            return None

    def is_user_entitled(self, user_id: str) -> bool:
        """True iff this user is entitled to service: a live subscription OR
        grandfathered OR still inside the free trial.

        Uses the SAME predicate as disengaged_winback_segment via
        entitlement.entitled_sql() — one definition, two callers, so the
        send-path gate can never drift from the billing-segment definition
        (that drift is exactly how the 2026-07-29 "trial-expired accounts
        still receiving digests" bug happened).

        Fail-OPEN by design: an unknown user_id or any error returns True.
        The caller (scheduler send gate) must never go dark on a paying
        customer because a read failed.
        """
        try:
            with self._connection() as conn:
                row = conn.execute(
                    f"SELECT CASE WHEN {_entitled_sql('users', 'sqlite')} "
                    f"THEN 1 ELSE 0 END FROM users WHERE id = ?",
                    (user_id,)).fetchone()
            if row is None:
                return True          # no such user — not ours to gate
            return bool(row[0])
        except Exception as e:                       # noqa: BLE001 — fail-open
            print(f"[DB] is_user_entitled failed for {user_id} "
                  f"(treating as entitled): {e}")
            return True

    def is_household_entitled(self, household_id: str) -> bool:
        """True iff ANY active member of this household is entitled, or the
        household row itself carries a Stripe subscription.

        The household is the billing unit (see CLAUDE.md "Household model"):
        a paired household's subscription can live on either member's users
        row, and `backfill_households` mirrors a member's sub onto
        households.stripe_subscription_id. Checking only the primary could
        take a PAYING household dark, so this check is deliberately the
        widest of the three signals — it can only ever produce FEWER skips.

        Member entitlement uses the same entitlement.entitled_sql() predicate
        as is_user_entitled and the win-back segment.

        Fail-OPEN: unknown household or any error returns True.
        """
        try:
            with self._connection() as conn:
                row = conn.execute(
                    f"""SELECT CASE WHEN (
                              h.stripe_subscription_id IS NOT NULL
                              OR EXISTS (SELECT 1 FROM users u
                                          WHERE u.household_id = h.id
                                            AND (u.is_active IS NULL OR u.is_active = 1)
                                            AND {_entitled_sql('u', 'sqlite')})
                        ) THEN 1 ELSE 0 END
                        FROM households h WHERE h.id = ?""",
                    (household_id,)).fetchone()
            if row is None:
                return True          # no such household — not ours to gate
            return bool(row[0])
        except Exception as e:                       # noqa: BLE001 — fail-open
            print(f"[DB] is_household_entitled failed for {household_id} "
                  f"(treating as entitled): {e}")
            return True

    def has_quality_event_since(self, user_id: str, kind: str,
                                since_utc_iso: str):
        """True iff a digest_quality_events row (user_id, kind) exists
        at/after since_utc_iso. Dedup-marker read for the missed-digest
        watchdog (kind='digest_missed_alert'). Fail-soft: returns None on
        any error so the caller can abstain (no alert, failure visible in
        the sweep JSON) rather than alert-loop."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT 1 FROM digest_quality_events "
                    "WHERE user_id = ? AND kind = ? AND created_at >= ? LIMIT 1",
                    (user_id, kind, since_utc_iso)).fetchone()
            return row is not None
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] has_quality_event_since failed: {e}")
            return None

    # ============ CHILD HISTORY TIMELINE ============

    def save_history_items(self, user_id: str, parsed_data: dict):
        """Save parsed digest items to child_history for the timeline.

        Each item carries a memory_type:
          - events default to 'durable' (or 'milestone' if the parser flagged it)
          - schedule changes default to 'durable'
          - action_items and items_to_bring default to 'transactional'
            (they expire when the action is complete)

        Deduplicates by (user_id, title, item_date) so re-running a digest
        won't create duplicate rows.
        """
        items_to_insert = []

        # Canonicalize every parser-routed child name through the
        # registered-children resolver before INSERT. Routes "Vivienne
        # Davis" -> "Vivienne" when the registered kid is "Vivienne",
        # preventing the kid timeline from fragmenting across name
        # variants of the same kid. Sentinels (Family/Both/Unknown)
        # and unregistered kids pass through unchanged.
        def _canon(raw):
            return self._canonicalize_for_write(
                user_id, raw, log_prefix='save_history_items'
            )

        # Events → type 'event'. Honors parser-supplied memory_type when present
        # so milestones (lost tooth, first day, graduation) get tagged at extraction.
        for event in parsed_data.get('events', []):
            mtype = (event.get('memory_type') or '').strip().lower()
            if mtype not in ('durable', 'milestone', 'transactional'):
                mtype = 'durable'
            items_to_insert.append({
                'child_name': _canon(event.get('child', 'Family')),
                'item_type': 'event',
                'title': event.get('title', event.get('event', '')),
                'detail': event.get('description', ''),
                'item_date': event.get('date', ''),
                'source_email_id': event.get('gmail_id', ''),
                'source_sender': event.get('source_sender', ''),
                'source_subject': (event.get('source_subject_full')
                                   or event.get('source_subject') or ''),
                'memory_type': mtype,
            })

        # Action items → type 'action'. Always transactional — actions
        # expire when complete and don't belong on the permanent timeline.
        for item in parsed_data.get('action_items', []):
            items_to_insert.append({
                'child_name': _canon(item.get('child', 'Family')),
                'item_type': 'action',
                'title': item.get('task', ''),
                'detail': item.get('details', ''),
                'item_date': item.get('deadline', ''),
                'source_email_id': item.get('gmail_id', ''),
                'source_sender': item.get('source_sender', ''),
                'source_subject': (item.get('source_subject_full')
                                   or item.get('source_subject') or ''),
                'memory_type': 'transactional',
            })

        # Schedule changes → type 'change'. Durable: a closure or early
        # dismissal IS part of the kid's record (school year cadence).
        for change in parsed_data.get('schedule_changes', []):
            items_to_insert.append({
                'child_name': _canon(change.get('child', 'Family')),
                'item_type': 'change',
                'title': change.get('change', ''),
                'detail': f"New time: {change.get('new_time')}" if change.get('new_time') else '',
                'item_date': change.get('date', ''),
                'source_email_id': change.get('gmail_id', ''),
                'source_sender': change.get('source_sender', ''),
                'source_subject': (change.get('source_subject_full')
                                   or change.get('source_subject') or ''),
                'memory_type': 'durable',
            })

        # Items to bring → type 'bring'. Always transactional.
        for item in parsed_data.get('items_to_bring', []):
            items_to_insert.append({
                'child_name': _canon(item.get('child', 'Family')),
                'item_type': 'bring',
                'title': item.get('item', ''),
                'detail': '',
                'item_date': item.get('date_needed', ''),
                'source_email_id': item.get('gmail_id', ''),
                'source_sender': item.get('source_sender', ''),
                'source_subject': (item.get('source_subject_full')
                                   or item.get('source_subject') or ''),
                'memory_type': 'transactional',
            })

        # Multi-kid fan-out (2026-07-06): a comma-joined child_name ('Lucie,Jack')
        # is stored verbatim by _canon, but get_child_history retrieves on exact
        # child_name = ?, so a comma row would appear under NEITHER kid's
        # timeline. Expand each comma value into one row PER kid (first name), so
        # every attending kid sees the item. Single-kid / generic values are
        # untouched (byte-identical). The per-kid dedup below keys on the now
        # single-kid child_name, so it still collapses re-runs per kid.
        _expanded = []
        for item in items_to_insert:
            _cn = str(item.get('child_name') or '')
            if ',' in _cn:
                _seen = set()
                for _part in _cn.split(','):
                    _toks = _part.strip().split()
                    if not _toks:
                        continue
                    _first = _toks[0]
                    if _first.lower() in _seen:
                        continue
                    _seen.add(_first.lower())
                    _clone = dict(item)
                    _clone['child_name'] = _first
                    _expanded.append(_clone)
            else:
                _expanded.append(item)
        items_to_insert = _expanded

        # Write-path hygiene guards. Both fail OPEN: any error keeps the item
        # (never drops a real memory on a guard bug).
        #   (e) Hide mirroring: don't write a timeline twin for an item whose
        #       source sender is a marketing/bulk sender. The digest already
        #       hides these (family_noise/marketing_content); this stops the
        #       same content leaking onto the permanent timeline via the raw
        #       parser output that save_history_items reads.
        #   (d) Far-future sanity: an action-type row dated >10 months out is a
        #       parse error, not a to-do. Refuse it and log one line.
        try:
            from attribution_rules import is_marketing_sender as _is_mkt
        except Exception:
            _is_mkt = None
        _kept = []
        for item in items_to_insert:
            sender = item.get('source_sender') or ''
            try:
                if _is_mkt is not None and sender and _is_mkt(sender):
                    print(f"[History] Skipped marketing-sender twin "
                          f"(user {user_id}, sender {sender!r}, "
                          f"title {(item.get('title') or '')[:60]!r})")
                    continue
            except Exception:
                pass  # fail open — keep the item
            try:
                if _history_action_too_far_future(item.get('item_type'),
                                                  item.get('item_date')):
                    print(f"[History] Skipped far-future action "
                          f"(user {user_id}, date {item.get('item_date')!r}, "
                          f"title {(item.get('title') or '')[:60]!r})")
                    continue
            except Exception:
                pass  # fail open
            _kept.append(item)
        items_to_insert = _kept

        if not items_to_insert:
            return

        with self._connection() as conn:
            cursor = conn.cursor()
            inserted = 0
            for item in items_to_insert:
                if not item['title']:
                    continue
                # Exact dedup on (user_id, source_email_id, title): skip
                # if we've already written this exact item from this exact
                # source email. Catches the resurfaced-undated-to-do case
                # where the SAME action item (item_date '') is re-appended
                # on every digest run — the fuzzy pass below keys on
                # item_date and can miss undated repeats. Only applies when
                # source_email_id is present, so unrelated undated items
                # (blank source) never collapse into one.
                src_id = item.get('source_email_id') or ''
                if src_id:
                    cursor.execute(
                        """SELECT 1 FROM child_history
                           WHERE user_id = ? AND source_email_id = ?
                             AND title = ? LIMIT 1""",
                        (user_id, src_id, item['title'])
                    )
                    if cursor.fetchone():
                        continue
                # Fuzzy dedup: skip if there's already a row for the
                # same user + kid + date with a similar title (60%+ word
                # overlap, ignoring stopwords). Catches the common case
                # where a teacher emails a "save the date" + a "week-of
                # reminder" + a "day-of reminder" — all different
                # phrasings of the same field day, all dated the same.
                # Same matcher used by add_pending_event.
                normalized_new = _normalize_event_title(item['title'])
                cursor.execute(
                    """SELECT title FROM child_history
                       WHERE user_id = ? AND child_name = ? AND item_date = ?""",
                    (user_id, item['child_name'], item['item_date'])
                )
                is_duplicate = False
                for row in cursor.fetchall():
                    existing_title = row[0] or ''
                    if _events_are_similar(
                        _normalize_event_title(existing_title), normalized_new,
                        raw_a=existing_title, raw_b=item['title'] or '',
                    ):
                        is_duplicate = True
                        break
                if is_duplicate:
                    continue
                cursor.execute(
                    """INSERT INTO child_history
                       (id, user_id, child_name, item_type, title, detail,
                        item_date, source_email_id, source_sender,
                        source_subject, memory_type)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        str(uuid.uuid4()),
                        user_id,
                        item['child_name'],
                        item['item_type'],
                        item['title'],
                        item['detail'],
                        item['item_date'],
                        item['source_email_id'],
                        item.get('source_sender') or '',
                        item.get('source_subject') or '',
                        item['memory_type'],
                    )
                )
                inserted += 1
            conn.commit()
            if inserted:
                print(f"[History] Saved {inserted} new items for user {user_id}")

    def dedupe_child_history(self, user_id: str = None,
                             execute: bool = False) -> Dict:
        """Retro cleanup of duplicate child_history rows.

        Groups rows by (user_id, source_email_id, normalized title) and, for
        any group with more than one row, keeps the OLDEST (by created_at, then
        id as a stable tiebreak) and DELETES the rest. Only groups with a
        non-empty source_email_id are considered — a blank source can't prove
        two rows came from the same email, so those are never collapsed.

        This is safe: the surviving row is the original, and every deleted row
        is an exact duplicate re-appended on a later digest run (the bug fixed
        by the write-side (user_id, source_email_id, title) guard in
        save_history_items).

        user_id: scope to one user, or None for all users.
        execute: False (default) = dry run, count only, delete nothing.

        Returns a summary dict: groups scanned, duplicate rows found, rows
        deleted (0 on a dry run), and a small sample of what would be removed.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            query = (
                "SELECT id, user_id, source_email_id, title, created_at "
                "FROM child_history "
                "WHERE source_email_id IS NOT NULL AND source_email_id != ''"
            )
            params: list = []
            if user_id:
                query += " AND user_id = ?"
                params.append(user_id)
            cursor.execute(query, params)
            rows = cursor.fetchall()

        # Group in Python so we can normalize titles with the shared helper.
        groups: Dict[tuple, list] = {}
        for r in rows:
            key = (r['user_id'], r['source_email_id'],
                   _normalize_event_title(r['title'] or ''))
            groups.setdefault(key, []).append(r)

        to_delete = []
        sample = []
        for key, members in groups.items():
            if len(members) < 2:
                continue
            # Oldest survives: created_at ascending, id ascending as tiebreak.
            ordered = sorted(
                members,
                key=lambda x: ((x['created_at'] or ''), (x['id'] or '')),
            )
            keep = ordered[0]
            for dup in ordered[1:]:
                to_delete.append(dup['id'])
                if len(sample) < 25:
                    sample.append({
                        'user_id': dup['user_id'],
                        'title': dup['title'],
                        'source_email_id': dup['source_email_id'],
                        'deleted_id': dup['id'],
                        'kept_id': keep['id'],
                    })

        deleted = 0
        if execute and to_delete:
            with self._connection() as conn:
                cursor = conn.cursor()
                # Chunk the IN clause to stay under SQLite's variable limit.
                for i in range(0, len(to_delete), 500):
                    chunk = to_delete[i:i + 500]
                    placeholders = ','.join('?' * len(chunk))
                    cursor.execute(
                        f"DELETE FROM child_history WHERE id IN ({placeholders})",
                        chunk,
                    )
                    deleted += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else len(chunk)
                conn.commit()

        return {
            'scope': user_id or 'ALL',
            'executed': bool(execute),
            'groups_scanned': len(groups),
            'duplicate_rows_found': len(to_delete),
            'rows_deleted': deleted,
            'sample': sample,
        }

    def hygiene_child_history(self, user_id: str = None,
                              execute: bool = False) -> Dict:
        """Retro hygiene sweep over child_history — the deeper rot beyond exact
        duplicates. Three delete classes, dry-run by default, counts reported
        per class. All are safe: child_history is our own derived table; the
        source emails still exist and re-parse cleanly.

        (b) cross_kid_family_twin — same (user, source_email_id, normalized
            title, item_date) exists as BOTH a child_name='Family' row and a
            specific-kid row. Keep the kid row, delete the Family twin.
        (c) marketing_junk — rows whose source sender is a marketing/bulk
            sender (attribution_rules.is_marketing_sender), OR whose title is a
            bracketed raw-dump prefix ('[Rising Ballers...] ...'). The sender
            is read from child_history.source_sender when present, else
            recovered by joining pending_events on (user_id, source_email_id).
        (d) far_future_action — item_type='action' rows dated >10 months out
            (a to-do dated 2027 is a parse error, not a memory).

        user_id: scope to one user, or None for all.
        execute: False (default) = dry run.
        Returns per-class counts + samples.
        """
        try:
            from attribution_rules import is_marketing_sender as _is_mkt
        except Exception:
            _is_mkt = None

        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            q = ("SELECT id, user_id, child_name, item_type, title, "
                 "item_date, source_email_id, source_sender "
                 "FROM child_history")
            params: list = []
            if user_id:
                q += " WHERE user_id = ?"
                params.append(user_id)
            cursor.execute(q, params)
            rows = [dict(r) for r in cursor.fetchall()]

            # Sender recovery: for rows with a blank source_sender, pull the
            # sender off the matching pending_events row (events carry it;
            # action_items don't, so a blank stays blank and only the title
            # junk-regex can flag those). Done INSIDE the connection scope and
            # stashed on each row as '_resolved_sender' so the later marketing
            # loop needs no live cursor.
            sender_cache: Dict[tuple, str] = {}
            for r in rows:
                s = (r.get('source_sender') or '').strip()
                if s:
                    r['_resolved_sender'] = s
                    continue
                src_id = r.get('source_email_id') or ''
                if not src_id:
                    r['_resolved_sender'] = ''
                    continue
                key = (r['user_id'], src_id)
                if key not in sender_cache:
                    cursor.execute(
                        """SELECT source_sender FROM pending_events
                           WHERE user_id = ? AND source_email_id = ?
                             AND source_sender IS NOT NULL AND source_sender != ''
                           LIMIT 1""",
                        (r['user_id'], src_id),
                    )
                    got = cursor.fetchone()
                    sender_cache[key] = (got['source_sender'] if got else '') or ''
                r['_resolved_sender'] = sender_cache[key]

        def _sender_for(row):
            return row.get('_resolved_sender') or ''

        # ---- (b) cross-kid Family/kid twins ----
        # Group by (user, source_email_id, norm title, item_date); a group with
        # a Family row AND >=1 specific-kid row -> delete the Family row(s).
        fam_groups: Dict[tuple, list] = {}
        for r in rows:
            if not (r.get('source_email_id') or ''):
                continue
            key = (r['user_id'], r['source_email_id'],
                   _normalize_event_title(r.get('title') or ''),
                   (r.get('item_date') or ''))
            fam_groups.setdefault(key, []).append(r)

        cross_kid_ids = set()
        cross_kid_sample = []
        _GENERIC = {'family', 'both', 'unknown', ''}
        for key, members in fam_groups.items():
            fam = [m for m in members
                   if (m.get('child_name') or '').strip().lower() in _GENERIC]
            kid = [m for m in members
                   if (m.get('child_name') or '').strip().lower() not in _GENERIC]
            if fam and kid:
                for m in fam:
                    cross_kid_ids.add(m['id'])
                    if len(cross_kid_sample) < 25:
                        cross_kid_sample.append({
                            'title': m.get('title'),
                            'dropped_child': m.get('child_name'),
                            'kept_child': kid[0].get('child_name'),
                        })

        # ---- (c) marketing / raw-dump junk ----
        marketing_ids = set()
        junk_title_ids = set()
        marketing_sample = []
        junk_sample = []
        for r in rows:
            title = r.get('title') or ''
            if _title_is_raw_dump(title):
                junk_title_ids.add(r['id'])
                if len(junk_sample) < 25:
                    junk_sample.append({'title': title,
                                        'child': r.get('child_name')})
                continue
            if _is_mkt is not None:
                sender = _sender_for(r)
                try:
                    if sender and _is_mkt(sender):
                        marketing_ids.add(r['id'])
                        if len(marketing_sample) < 25:
                            marketing_sample.append({'title': title,
                                                     'sender': sender})
                except Exception:
                    pass  # fail open — keep the row

        # ---- (d) far-future actions ----
        far_future_ids = set()
        far_future_sample = []
        for r in rows:
            if _history_action_too_far_future(r.get('item_type'),
                                              r.get('item_date')):
                far_future_ids.add(r['id'])
                if len(far_future_sample) < 25:
                    far_future_sample.append({'title': r.get('title'),
                                              'item_date': r.get('item_date')})

        # ---- (f) catalog explosion ----
        # A single course-catalog email that spawned >15 history rows for one
        # user is a brochure minted as if the kid attends every option. Within
        # such a source: rows titled with enrollment-CONDITIONAL phrasing are
        # OPTIONS -> delete. The rest are listed (NOT deleted) under
        # catalog_ambiguous for founder review. Threshold 15 mirrors the
        # team-lead spec (founder anchor: source 19ea4e7d4afc0ddb -> 51 rows).
        by_source: Dict[str, list] = {}
        for r in rows:
            src = r.get('source_email_id') or ''
            if not src:
                continue
            by_source.setdefault(src, []).append(r)

        catalog_option_ids = set()
        catalog_option_sample = []
        catalog_ambiguous = []
        for src, members in by_source.items():
            if len(members) <= 15:
                continue
            for m in members:
                if _title_is_catalog_option(m.get('title')):
                    catalog_option_ids.add(m['id'])
                    if len(catalog_option_sample) < 25:
                        catalog_option_sample.append({
                            'title': m.get('title'),
                            'source_email_id': src,
                            'child': m.get('child_name'),
                        })
                else:
                    # Kept — surfaced for review, not deleted.
                    if len(catalog_ambiguous) < 100:
                        catalog_ambiguous.append({
                            'title': m.get('title'),
                            'source_email_id': src,
                            'child': m.get('child_name'),
                            'item_date': m.get('item_date'),
                        })

        all_ids = (cross_kid_ids | marketing_ids | junk_title_ids
                   | far_future_ids | catalog_option_ids)

        deleted = 0
        if execute and all_ids:
            id_list = list(all_ids)
            with self._connection() as conn:
                cursor = conn.cursor()
                for i in range(0, len(id_list), 500):
                    chunk = id_list[i:i + 500]
                    placeholders = ','.join('?' * len(chunk))
                    cursor.execute(
                        f"DELETE FROM child_history WHERE id IN ({placeholders})",
                        chunk,
                    )
                    deleted += cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else len(chunk)
                conn.commit()

        return {
            'scope': user_id or 'ALL',
            'executed': bool(execute),
            'rows_scanned': len(rows),
            'cross_kid_family_twin': {
                'count': len(cross_kid_ids), 'sample': cross_kid_sample},
            'marketing_sender': {
                'count': len(marketing_ids), 'sample': marketing_sample},
            'raw_dump_title': {
                'count': len(junk_title_ids), 'sample': junk_sample},
            'far_future_action': {
                'count': len(far_future_ids), 'sample': far_future_sample},
            'catalog_explosion': {
                'count': len(catalog_option_ids),
                'sample': catalog_option_sample},
            'catalog_ambiguous': {
                'count': len(catalog_ambiguous),
                'rows': catalog_ambiguous},
            'total_to_delete': len(all_ids),
            'rows_deleted': deleted,
        }

    # Timeline hidden-twin suppression (2026-07-17, founder screenshot: a
    # judge-hidden adult concerto still rendered on the Family Timeline).
    # House class rule: every consumer surface filters like the digest. But
    # child_history rows were mirrored at parse time, BEFORE the judge/date-
    # reconcile hid their source items, and the table has no hidden column —
    # so the filter must resolve hidden-ness through the source tables at
    # read time. A history row is suppressed when its title matches a
    # currently-HIDDEN event/action for the same user AND no VISIBLE item
    # with that title exists (precision guard: if a visible twin exists the
    # memory is legitimate and stays). Dismissed items are deliberately NOT
    # suppressed — a dismissed event still happened and belongs to memory.
    _HISTORY_HIDDEN_TWIN_FILTER = (
        " AND NOT ("
        " (EXISTS (SELECT 1 FROM pending_events ph WHERE ph.user_id = child_history.user_id"
        "   AND ph.title = child_history.title AND ph.hidden_at IS NOT NULL)"
        "  OR EXISTS (SELECT 1 FROM action_items ah WHERE ah.user_id = child_history.user_id"
        "   AND ah.task = child_history.title AND ah.hidden_at IS NOT NULL))"
        " AND NOT EXISTS (SELECT 1 FROM pending_events pv WHERE pv.user_id = child_history.user_id"
        "   AND pv.title = child_history.title AND pv.hidden_at IS NULL AND pv.dismissed_at IS NULL)"
        " AND NOT EXISTS (SELECT 1 FROM action_items av WHERE av.user_id = child_history.user_id"
        "   AND av.task = child_history.title AND av.hidden_at IS NULL AND av.dismissed_at IS NULL)"
        " )"
    )

    def get_child_history(self, user_id: str, child_name: str = None,
                          search: str = None, limit: int = 50, offset: int = 0,
                          exclude_undated_actions: bool = False,
                          timeline_order: bool = False) -> List[Dict]:
        """Return child history items, newest first.

        Filters by child_name and/or search term (LIKE match on title and detail).

        exclude_undated_actions: when True, drop item_type='action' rows that
        have no item_date. These are administrative to-dos (e.g. "complete the
        camper form") that carry no date and don't belong on the family
        timeline as 'moments'. Rows stay in the DB — this is a render-only
        filter used by the /history page.

        timeline_order: when True, order the result as a STORY — most-recent
        PAST first (descending), then future items after (ascending). Default
        (False) keeps the legacy flat "newest date first" order, which put
        far-future rows (a to-do dated 2027) at the top of the page. Undated
        rows sort as past (they fall back to created_at, always <= now).
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            query = ("SELECT * FROM child_history WHERE user_id = ?"
                     + self._HISTORY_HIDDEN_TWIN_FILTER)
            params: list = [user_id]

            if child_name:
                query += " AND child_name = ?"
                params.append(child_name)

            if exclude_undated_actions:
                # Undated administrative to-dos are not timeline moments.
                query += " AND NOT (item_type = 'action' AND " \
                         "(item_date IS NULL OR item_date = ''))"

            if search:
                query += " AND (title LIKE ? OR detail LIKE ?)"
                like = f"%{search}%"
                params.extend([like, like])

            if timeline_order:
                # Story order: PAST (incl. today + undated) first, most-recent
                # first; then FUTURE ascending. `is_future` = 1 when item_date
                # is strictly after today. Sort arms:
                #   1. is_future ASC  -> the past group leads the page.
                #   2. future dates ASC (soonest-upcoming first). Past rows get
                #      NULL here (CASE with no ELSE), which sorts first and is
                #      then broken by arm 3.
                #   3. COALESCE(item_date, created_at) DESC -> within the past
                #      group, most-recent first; harmless for future rows
                #      (already ordered by arm 2).
                is_future = ("(item_date IS NOT NULL AND item_date != '' AND "
                             "date(substr(item_date,1,10)) > date('now'))")
                query += (
                    f" ORDER BY {is_future} ASC,"
                    f" CASE WHEN {is_future} THEN COALESCE(item_date, created_at) END ASC,"
                    f" COALESCE(item_date, created_at) DESC"
                    f" LIMIT ? OFFSET ?"
                )
            else:
                query += " ORDER BY COALESCE(item_date, created_at) DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])

            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    # === Memory product wiring helpers ====================================
    # Backed by extracted_entities and kid_profiles. Populated by main.py
    # after each parser pass. Read by /k/<name> (built in Chunk C) and the
    # dashboard (Phase 1 brand-language sweep).

    def upsert_extracted_entity(self, user_id: str, child_name: str,
                                entity_type: str, name: str,
                                role_hint: str = None,
                                source_email_id: str = None) -> str:
        """Insert or update an entity row (person/place/activity/season).

        Dedup key: (user_id, child_name, entity_type, lowercased name).
        On duplicate: increments mention_count and bumps last_seen.

        Phase A.2: child_name is canonicalized through the resolver
        before the dedup-key lookup. Layer 3 routing reads this table
        to build sender->kid history priors, so a fragmented child_name
        ("Vivienne Davis" vs "Vivienne") would split the historical
        signal across two buckets and reduce routing accuracy.
        Canonicalization here makes the routing signal cleaner over time.
        """
        if not name or not entity_type:
            return ''
        if entity_type not in ('person', 'place', 'activity', 'season_period'):
            return ''
        name_clean = name.strip()
        if not name_clean:
            return ''
        normalized = name_clean.lower()
        kid = (child_name or 'Family').strip() or 'Family'
        kid = self._canonicalize_for_write(
            user_id, kid, log_prefix='upsert_extracted_entity'
        )
        # Multi-kid fan-out (2026-07-06): store one entity row PER kid (first
        # name) so the exact child_name = ? readers (list_entities_for_child and
        # the Layer-3 sender->kid routing prior in get_sender_history_entities)
        # see each kid, instead of a 'Lucie,Jack' bucket that fragments the
        # routing signal. Single-kid / generic values fall through unchanged.
        if ',' in kid:
            _last_id = ''
            _seen = set()
            for _part in kid.split(','):
                _toks = _part.strip().split()
                if not _toks:
                    continue
                _first = _toks[0]
                if _first.lower() in _seen:
                    continue
                _seen.add(_first.lower())
                _last_id = self.upsert_extracted_entity(
                    user_id, _first, entity_type, name,
                    role_hint=role_hint, source_email_id=source_email_id)
            return _last_id
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT id FROM extracted_entities
                   WHERE user_id = ? AND child_name = ?
                     AND entity_type = ? AND name_normalized = ?""",
                (user_id, kid, entity_type, normalized),
            )
            row = cursor.fetchone()
            if row:
                cursor.execute(
                    """UPDATE extracted_entities
                       SET mention_count = mention_count + 1,
                           last_seen = CURRENT_TIMESTAMP,
                           role_hint = COALESCE(?, role_hint),
                           source_email_id = COALESCE(?, source_email_id)
                       WHERE id = ?""",
                    (role_hint, source_email_id, row[0]),
                )
                conn.commit()
                return row[0]
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO extracted_entities
                   (id, user_id, child_name, entity_type, name, name_normalized,
                    role_hint, source_email_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_id, user_id, kid, entity_type, name_clean, normalized,
                 role_hint, source_email_id),
            )
            conn.commit()
            return new_id

    def list_entities_for_child(self, user_id: str, child_name: str,
                                entity_type: str = None,
                                limit: int = 50) -> List[Dict]:
        """Return entities for a child, ordered by mention_count desc.

        Pass entity_type to filter (e.g. 'person'); omit for all types.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            query = "SELECT * FROM extracted_entities WHERE user_id = ? AND child_name = ?"
            params: list = [user_id, child_name]
            if entity_type:
                query += " AND entity_type = ?"
                params.append(entity_type)
            query += " ORDER BY mention_count DESC, last_seen DESC LIMIT ?"
            params.append(limit)
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def count_entities_for_child(self, user_id: str, child_name: str) -> Dict:
        """Return a dict {entity_type: count} for a child."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT entity_type, COUNT(*) FROM extracted_entities
                   WHERE user_id = ? AND child_name = ?
                   GROUP BY entity_type""",
                (user_id, child_name),
            )
            return {row[0]: row[1] for row in cursor.fetchall()}

    def get_sender_history_entities(self, user_id: str, days: int = 180) -> List[Dict]:
        """Return prior extracted_entities for this user, each joined with
        the sender of the email it came from.

        Used by Layer 3 sender-history routing in claude_parser.py:
        if a new generic email arrives from a sender that has historically
        produced entities tied to one specific kid, we route the new item
        to that kid.

        Window is last `days` days based on extracted_entities.last_seen.
        The join key is (source_email_id, user_id) against processed_emails.

        Returns a list of dicts with keys: sender, child_name, last_seen.
        Rows whose source_email_id is missing or doesn't match a
        processed_emails row are dropped by the inner join.
        """
        if not user_id:
            return []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT pe.sender       AS sender,
                           ee.child_name   AS child_name,
                           ee.last_seen    AS last_seen
                    FROM extracted_entities ee
                    JOIN processed_emails pe
                      ON pe.email_id = ee.source_email_id
                     AND pe.user_id  = ee.user_id
                    WHERE ee.user_id = ?
                      AND ee.source_email_id IS NOT NULL
                      AND ee.source_email_id != ''
                      AND ee.last_seen >= datetime('now', '-{int(days)} days')""",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def update_kid_profile(self, user_id: str, child_name: str,
                           school: str = None, teacher: str = None,
                           grade: str = None, classroom: str = None,
                           activities: list = None,
                           source_email_id: str = None,
                           resolution_source: str = None,
                           resolution_detail: str = None) -> str:
        """Upsert a kid_profiles row. Latest non-empty signal wins.

        resolution_source/resolution_detail record HOW this write's kid was
        determined ('kid_named' when the email named the kid; otherwise the
        attribution_rules resolution source + what matched). Audit-only --
        nothing reads them to make a decision; they exist so a wrong write is
        traceable and revocable. Omitted -> the columns are left as-is.

        For activities, merges with the existing JSON list (deduped,
        case-insensitive) instead of replacing — kids' activities accrue
        over time. Other fields take the latest value provided.

        Routes the incoming child_name through _resolve_canonical_kid_name
        so parser-extracted variants ("Vivienne Davis") upsert the
        registered kid's existing profile ("Vivienne") instead of
        forking a new row. Passthrough when no children row matches —
        preserves prior behavior for kids not yet registered.
        """
        import json as _json
        kid = (child_name or '').strip()
        if not kid:
            return ''
        # Multi-kid fan-out (2026-07-06): a comma value would upsert a single
        # 'Lucie,Jack' profile row that neither kid's exact child_name = ? read
        # ever sees. Recurse per kid (first name) so each kid's profile accrues
        # the school/teacher/activity signal. Single-kid / generic unchanged.
        if ',' in kid:
            _last = ''
            _seen = set()
            for _part in kid.split(','):
                _toks = _part.strip().split()
                if not _toks:
                    continue
                _first = _toks[0]
                if _first.lower() in _seen:
                    continue
                _seen.add(_first.lower())
                _last = self.update_kid_profile(
                    user_id, _first, school=school, teacher=teacher,
                    grade=grade, classroom=classroom, activities=activities,
                    source_email_id=source_email_id,
                    resolution_source=resolution_source,
                    resolution_detail=resolution_detail)
            return _last
        # Write-time dedup. Prevents kid_profiles re-fragmentation on
        # every digest run for users where the parser keeps extracting
        # name variants of an already-registered kid.
        canonical = self._resolve_canonical_kid_name(user_id, kid)
        if canonical and canonical != kid:
            print(f"[update_kid_profile] canonicalize: raw={kid!r} -> "
                  f"{canonical!r} (user={user_id})")
            kid = canonical
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM kid_profiles WHERE user_id = ? AND child_name = ?",
                (user_id, kid),
            )
            row = cursor.fetchone()
            if row:
                existing_activities = []
                if row['current_activities']:
                    try:
                        existing_activities = _json.loads(row['current_activities']) or []
                    except Exception:
                        existing_activities = []
                merged_activities = list(existing_activities)
                if activities:
                    seen = {a.lower() for a in merged_activities}
                    for a in activities:
                        a_clean = (a or '').strip()
                        if a_clean and a_clean.lower() not in seen:
                            merged_activities.append(a_clean)
                            seen.add(a_clean.lower())
                updates = {}
                if school and school.strip():
                    updates['current_school'] = school.strip()
                if teacher and teacher.strip():
                    updates['current_teacher'] = teacher.strip()
                if grade and grade.strip():
                    updates['current_grade'] = grade.strip()
                if classroom and classroom.strip():
                    updates['current_classroom'] = classroom.strip()
                if merged_activities != existing_activities:
                    updates['current_activities'] = _json.dumps(merged_activities)
                if source_email_id:
                    updates['last_source_email_id'] = source_email_id
                if updates and resolution_source:
                    # Provenance describes the write we're about to make, so
                    # only stamp it when something actually changes.
                    updates['last_resolution_source'] = resolution_source
                    updates['last_resolution_detail'] = resolution_detail
                if updates:
                    updates['updated_at'] = 'CURRENT_TIMESTAMP_PLACEHOLDER'
                    set_parts = []
                    values = []
                    for k, v in updates.items():
                        if k == 'updated_at':
                            set_parts.append("updated_at = CURRENT_TIMESTAMP")
                        else:
                            set_parts.append(f"{k} = ?")
                            values.append(v)
                    cursor.execute(
                        f"UPDATE kid_profiles SET {', '.join(set_parts)} WHERE id = ?",
                        values + [row['id']],
                    )
                    conn.commit()
                return row['id']
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO kid_profiles
                   (id, user_id, child_name, current_school, current_teacher,
                    current_grade, current_classroom, current_activities,
                    last_source_email_id, last_resolution_source,
                    last_resolution_detail)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (new_id, user_id, kid,
                 (school or '').strip() or None,
                 (teacher or '').strip() or None,
                 (grade or '').strip() or None,
                 (classroom or '').strip() or None,
                 _json.dumps(activities or []) if activities else None,
                 source_email_id, resolution_source, resolution_detail),
            )
            conn.commit()
            return new_id

    def get_kid_profile(self, user_id: str, child_name: str) -> Optional[Dict]:
        """Return the kid_profiles row for a kid, or None if not yet built."""
        import json as _json
        kid = (child_name or '').strip()
        if not kid:
            return None
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM kid_profiles WHERE user_id = ? AND child_name = ?",
                (user_id, kid),
            )
            row = cursor.fetchone()
            if not row:
                return None
            d = dict(row)
            if d.get('current_activities'):
                try:
                    d['current_activities'] = _json.loads(d['current_activities']) or []
                except Exception:
                    d['current_activities'] = []
            else:
                d['current_activities'] = []
            return d

    def upsert_class_life_entry(self, user_id: str, child_name: str,
                                narrative: str, headline_phrase: str = None,
                                source_email_id: str = None,
                                source_subject: str = None) -> str:
        """Persist one class_life narrative entry. Dedup by
        (user, kid, source_email_id) — same newsletter mentioning the
        same kid is one record. Returns the row id (existing or new)."""
        if not narrative or not narrative.strip():
            return ''
        kid = (child_name or '').strip()
        if not kid or kid.lower() in ('family', 'unknown', 'both'):
            return ''
        # Phase A.3: canonicalize the kid name so class_life_history rows
        # land under the registered canonical name. The Saturday-recap
        # magazine block groups by child_name; fragmentation here would
        # split a single kid's class_life narrative across two surfaces.
        kid = self._canonicalize_for_write(
            user_id, kid, log_prefix='upsert_class_life_entry'
        )
        gid = (source_email_id or '').strip() or ''
        with self._connection() as conn:
            cursor = conn.cursor()
            if gid:
                cursor.execute(
                    """SELECT id FROM class_life_history
                       WHERE user_id = ? AND child_name = ? AND source_email_id = ?""",
                    (user_id, kid, gid),
                )
                existing = cursor.fetchone()
                if existing:
                    cursor.execute(
                        """UPDATE class_life_history
                           SET narrative = ?, headline_phrase = ?,
                               source_subject = COALESCE(?, source_subject)
                           WHERE id = ?""",
                        (narrative.strip(), (headline_phrase or '').strip() or None,
                         source_subject, existing[0]),
                    )
                    return existing[0]
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO class_life_history
                   (id, user_id, child_name, narrative, headline_phrase,
                    source_email_id, source_subject)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (new_id, user_id, kid, narrative.strip(),
                 (headline_phrase or '').strip() or None,
                 gid or None, source_subject),
            )
            return new_id

    def get_class_life_for_week(self, user_id: str, days: int = 7) -> List[Dict]:
        """Return class_life entries for this user from the last N days,
        most recent first. Saturday recap loads this to build the
        per-kid narrative blocks even when the daily 24h scan window
        doesn't include the source newsletters."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM class_life_history
                   WHERE user_id = ?
                     AND created_at >= datetime('now', ?)
                   ORDER BY created_at DESC""",
                (user_id, f'-{days} days'),
            )
            return [dict(row) for row in cursor.fetchall()]

    # === End memory product wiring helpers ================================

    def get_history_stats(self, user_id: str) -> Dict:
        """Return counts per child and per item type for the history timeline.

        Excludes undated administrative to-dos (item_type='action' with no
        item_date) so the counts match what the /history page actually renders
        (see get_child_history exclude_undated_actions). Those rows stay in the
        DB; they're just not counted as timeline moments.
        """
        # Shared filter so the counts line up 1:1 with the rendered list.
        undated_action = "NOT (item_type = 'action' AND (item_date IS NULL OR item_date = ''))"
        hidden_twin = self._HISTORY_HIDDEN_TWIN_FILTER
        with self._connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                f"SELECT child_name, COUNT(*) as cnt FROM child_history WHERE user_id = ? AND {undated_action}{hidden_twin} GROUP BY child_name ORDER BY cnt DESC",
                (user_id,)
            )
            by_child = {row[0]: row[1] for row in cursor.fetchall()}

            cursor.execute(
                f"SELECT item_type, COUNT(*) as cnt FROM child_history WHERE user_id = ? AND {undated_action}{hidden_twin} GROUP BY item_type ORDER BY cnt DESC",
                (user_id,)
            )
            by_type = {row[0]: row[1] for row in cursor.fetchall()}

            total = sum(by_child.values())

            return {'by_child': by_child, 'by_type': by_type, 'total': total}

    def cleanup_old_records(self, days: int = 30, user_id: str = None):
        """Remove records older than specified days.

        IMPORTANT: this used to be a memory-loss bug — pending_events
        and action_items were deleted based on created_at, which meant
        a row inserted in March for a May event got cleaned up in April
        (30 days after creation), well before the event happened. The
        user got NO reminder when the event came around.

        Fixed May 1, 2026: pending_events cleanup now keys on
        start_time (when the event happens) and action_items cleanup
        keys on deadline / done state. Future events survive forever
        until they actually happen, then are kept for a 3-day grace
        before purge so a user can see "yesterday" briefly. Records
        with no usable date fall back to the original created_at rule.

        UNDATED_EVENT_PERSIST third leg (2026-08-03): that dateless fallback is
        a SECOND silent-loss surface one layer down. get_week_ahead_events
        resurfaces a date-stripped row for exactly 30 days -- the same cutoff
        this DELETE fires at -- so a date_stripped row is never hard-deleted
        by the dateless rule: it is first HIDDEN with reason
        'undated_unconfirmed', which puts it in the digest's recoverable "We hid
        the following items" footer with an Add button, and only the normal
        post-hide retention deletes it. A parent's explicit "Add" recovery
        (user_unhidden_at) is never re-tombstoned by a later run of this
        cleanup (redteam finding: un-hiding a row only to have the very next
        cleanup silently hide it again). Deliberately NOT flag-gated — it has
        to keep protecting rows the flag already created if the flag is
        rolled back, and it touches nothing on a DB with no date_stripped=1
        rows.
        """
        # Tombstone-before-delete for date-stripped rows. Same statement for
        # the per-user and fleet branches; a no-op when no such row exists.
        _tombstone_sql = (
            "UPDATE pending_events "
            "   SET hidden_at = datetime('now'), "
            "       hidden_reason = 'undated_unconfirmed' "
            " WHERE confirmed = 0 "
            "   AND (start_time IS NULL OR start_time = '') "
            "   AND COALESCE(date_stripped, 0) = 1 "
            "   AND hidden_at IS NULL "
            "   AND dismissed_at IS NULL "
            # A parent who tapped Add in the Hidden footer already recovered
            # this row (unhide_event stamps user_unhidden_at). Re-tombstoning
            # it here would silently undo her tap on the very next digest —
            # redteam-verified: without this guard the row comes back hidden
            # within one cleanup pass. Her explicit recovery must be permanent.
            "   AND user_unhidden_at IS NULL "
            "   AND created_at < datetime('now', ?)")
        # A date_stripped row only becomes deletable once it HAS a tombstone
        # (hidden_at) that has itself aged out. Never "never rendered and never
        # hidden, then gone."
        _undated_delete_guard = (
            " AND (COALESCE(date_stripped, 0) = 0"
            "      OR (hidden_at IS NOT NULL"
            f"          AND hidden_at < datetime('now', '-{days} days')))")
        # THE UNREACHABLE-ROW DELETE GUARD (2026-08-03,
        # PRESERVE_UNREACHABLE_ACTIONS, default OFF). The undated branch of the
        # action_items DELETE below destroys rows that were never shown to the
        # customer and never hidden with a reason.
        #
        # HOW A ROW GETS THERE: an undated action item renders only when
        # todo_promotion.on_your_list_member passes it, which requires
        # parent_actionable == '1'. A row minted undated with NULL (nobody
        # decided) or 0 renders in no digest, appears in no Hidden footer,
        # carries no hidden_reason, and is excluded from the family timeline
        # (/api/history passes exclude_undated_actions=True). Measured against
        # prod 2026-08-03: 969 such rows across 45 customers, ~41% of a sampled
        # 100 real parent obligations (school health-form portals, 2026-27
        # enrollment, camp balances). main.py calls this cleanup after EVERY
        # digest delivery, so the whole population is on a 30-day clock — the
        # oldest survivor was created exactly 30 days ago, which means
        # everything older has already been destroyed and is uncountable.
        #
        # WHAT THE GUARD DOES: refuses the delete for undated rows that are
        # unreachable (parent_actionable != 1) AND were never hidden AND were
        # never dismissed. Deleting a row that was never shown and never
        # recorded as suppressed is the one operation with no recovery path;
        # a hidden row went through the recoverable Hidden footer, a dismissed
        # row the parent acted on, and both stay collectable.
        #
        # ZERO CUSTOMER-VISIBLE CHANGE, on purpose: these rows render nowhere
        # today, so preserving them alters no digest. This flag is preservation
        # only and is deliberately INDEPENDENT of
        # UNDATED_ACTION_MINT_INVARIANT, so it can be turned on alone without
        # surfacing anything. Read at CALL TIME. OFF interpolates to the empty
        # string, so the statement differs from today's only in whitespace and
        # deletes exactly the same rows (pinned by
        # test_cleanup_sql_is_unchanged_with_the_preserve_flag_off).
        _preserve_unreachable = False
        try:
            from user_config import env_flag
            _preserve_unreachable = env_flag('PRESERVE_UNREACHABLE_ACTIONS',
                                             default_on=False)
        except Exception as _pe:              # noqa: BLE001
            print(f"[DB] PRESERVE_UNREACHABLE_ACTIONS read failed "
                  f"(defaulting OFF): {_pe}")
        # Appended INSIDE the undated branch of the DELETE only. Note the SQL
        # NULL semantics do the right thing unaided: `parent_actionable = 1` is
        # NULL (not true) for a NULL column, so an untagged row is preserved.
        _undated_keep = (
            " AND (parent_actionable = 1"
            "      OR hidden_at IS NOT NULL"
            "      OR dismissed_at IS NOT NULL)"
        ) if _preserve_unreachable else ""

        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                if user_id:
                    cursor.execute(_tombstone_sql + " AND user_id = ?",
                                   (f'-{days} days', user_id))
                else:
                    cursor.execute(_tombstone_sql, (f'-{days} days',))
            except Exception as e:                    # noqa: BLE001 — fail-open
                print(f"[cleanup] undated tombstone skipped (non-fatal): {e}")
            if user_id:
                cursor.execute(
                    """DELETE FROM processed_emails
                       WHERE processed_at < datetime('now', ?) AND user_id = ?""",
                    (f'-{days} days', user_id)
                )
                # Pending events: keep future events forever; clean up
                # events whose start_time has already passed (3-day grace).
                # Defensive: nuke truly orphaned dateless rows after 30 days.
                cursor.execute(
                    f"""DELETE FROM pending_events
                       WHERE confirmed = 0 AND user_id = ?
                         AND (
                           (start_time IS NOT NULL AND start_time != ''
                            AND substr(start_time, 1, 10) < date('now', '-3 days'))
                           OR
                           ((start_time IS NULL OR start_time = '')
                            AND created_at < datetime('now', ?)
                            {_undated_delete_guard})
                         )""",
                    (user_id, f'-{days} days')
                )
                cursor.execute(
                    """DELETE FROM digest_history
                       WHERE sent_at < datetime('now', ?) AND user_id = ?""",
                    (f'-{days} days', user_id)
                )
                cursor.execute(
                    """DELETE FROM digest_jobs
                       WHERE created_at < datetime('now', ?) AND user_id = ?""",
                    (f'-{days} days', user_id)
                )
                # Action items: keep future-deadline items forever; clean
                # up done items 30d after completion + past-deadline items
                # 30d after the deadline + dateless undone items 30d after
                # creation.
                cursor.execute(
                    f"""DELETE FROM action_items
                        WHERE user_id = ?
                          AND (
                            (done = 1 AND (done_at IS NULL OR done_at < datetime('now', '-{days} days')))
                            OR (deadline IS NOT NULL AND deadline != ''
                                AND substr(deadline, 1, 10) < date('now', '-{days} days'))
                            OR ((deadline IS NULL OR deadline = '')
                                AND done = 0
                                AND created_at < datetime('now', '-{days} days')
                                {_undated_keep})
                          )""",
                    (user_id,)
                )
            else:
                cursor.execute(
                    """DELETE FROM processed_emails
                       WHERE processed_at < datetime('now', ?)""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    f"""DELETE FROM pending_events
                       WHERE confirmed = 0
                         AND (
                           (start_time IS NOT NULL AND start_time != ''
                            AND substr(start_time, 1, 10) < date('now', '-3 days'))
                           OR
                           ((start_time IS NULL OR start_time = '')
                            AND created_at < datetime('now', ?)
                            {_undated_delete_guard})
                         )""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    """DELETE FROM digest_history
                       WHERE sent_at < datetime('now', ?)""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    """DELETE FROM digest_jobs
                       WHERE created_at < datetime('now', ?)""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    f"""DELETE FROM action_items
                        WHERE
                          (done = 1 AND (done_at IS NULL OR done_at < datetime('now', '-{days} days')))
                          OR (deadline IS NOT NULL AND deadline != ''
                              AND substr(deadline, 1, 10) < date('now', '-{days} days'))
                          OR ((deadline IS NULL OR deadline = '')
                              AND done = 0
                              AND created_at < datetime('now', '-{days} days')
                              {_undated_keep})""",
                )
            conn.commit()

    def get_users_due_for_digest(self, current_time: datetime) -> List[Dict]:
        """Get users whose digest time matches the current time (within the same hour/minute)."""
        time_str = current_time.strftime('%H:%M')
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM users
                   WHERE is_active = 1
                   AND onboarding_complete = 1
                   AND digest_time = ?""",
                (time_str,)
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ DRIP EMAIL MANAGEMENT ============

    def schedule_user_drips(self, user_id: str, signup_date: datetime = None):
        """Schedule all drip emails for a new trial user."""
        from drip_emails import DRIP_SCHEDULE
        if signup_date is None:
            signup_date = datetime.now()

        with self._connection() as conn:
            cursor = conn.cursor()
            for drip_number, timing in DRIP_SCHEDULE.items():
                scheduled_at = signup_date + timedelta(
                    days=timing['day_offset'],
                    hours=timing.get('hour_offset', 0)
                )
                cursor.execute(
                    """INSERT OR IGNORE INTO user_drips
                       (user_id, drip_number, scheduled_at, status)
                       VALUES (?, ?, ?, 'pending')""",
                    (user_id, drip_number, scheduled_at)
                )
            conn.commit()

    def get_pending_drips(self, current_time: datetime = None) -> List[Dict]:
        """Get all drip emails that are due to be sent.

        Same T-vs-space lexical-TEXT-cutoff bug as get_abandoned_billing_
        eligible_users / get_incomplete_onboarding_eligible_users (2026-08-02):
        scheduled_at is stored space-separated (sqlite3's datetime adapter),
        so the cutoff must match that format, not .isoformat()'s 'T'
        separator, or same-calendar-day drips fire hours early.
        """
        if current_time is None:
            current_time = datetime.now()
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM user_drips
                   WHERE status = 'pending'
                   AND scheduled_at <= ?
                   ORDER BY scheduled_at ASC""",
                (current_time.strftime('%Y-%m-%d %H:%M:%S'),)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_all_user_events(self, user_id: str, days_back: int = 90, days_forward: int = 90) -> List[Dict]:
        """Get all pending_events for a user within a date range (for calendar feed).
        Returns both confirmed and unconfirmed events."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            now = datetime.now()
            start_date = (now - timedelta(days=days_back)).strftime('%Y-%m-%d')
            end_date = (now + timedelta(days=days_forward)).strftime('%Y-%m-%d')
            cursor.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = ?
                   AND start_time >= ?
                   AND start_time <= ?
                   AND dismissed_at IS NULL
                   ORDER BY start_time ASC""",
                (user_id, start_date, end_date)
            )
            return [dict(row) for row in cursor.fetchall()]

    def mark_drip_sent(self, user_id: str, drip_number: int):
        """Mark a drip email as sent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE user_drips
                   SET status = 'sent', sent_at = ?
                   WHERE user_id = ? AND drip_number = ?""",
                (datetime.now(), user_id, drip_number)
            )

    def get_abandoned_billing_eligible_users(self) -> List[Dict]:
        """Find users who completed onboarding 24+ hours ago but bailed on
        Stripe Checkout. Eligible if:
          - Account active
          - Onboarding complete
          - Created 24+ hours ago
          - NOT grandfathered
          - NO stripe_customer_id (means they never finished Checkout)
          - abandoned_billing_email_sent_at IS NULL (only send once)

        CUTOFF FORMAT: must match SQLite's own CURRENT_TIMESTAMP rendering
        exactly ('YYYY-MM-DD HH:MM:SS', space separator, no microseconds,
        no 'T') because created_at is compared as TEXT, lexicographically.
        `.isoformat()` produces 'YYYY-MM-DDTHH:MM:SS.ffffff' — the 'T'
        (0x54) sorts ABOVE the space (0x20), so on any SAME CALENDAR DATE
        the buggy cutoff string was silently ordered "later" than the true
        24-hours-ago instant, satisfying `created_at <= cutoff` for users who
        signed up as little as minutes ago. Confirmed in prod 2026-08-02: a
        10:47pm signup got this email at 1:15am (~2.5h later), a 11:57pm
        signup got it 40 minutes later. `strftime('%Y-%m-%d %H:%M:%S')`
        matches CURRENT_TIMESTAMP's format byte-for-byte, so the lexical
        comparison now reflects real elapsed time.
        """
        cutoff = (datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, email, display_name, timezone
                FROM users
                WHERE is_active = 1
                  AND onboarding_complete = 1
                  AND created_at <= ?
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND (stripe_customer_id IS NULL OR stripe_customer_id = '')
                  AND abandoned_billing_email_sent_at IS NULL
            """, (cutoff,))
            return [dict(row) for row in cursor.fetchall()]

    def mark_connect_stall_alerted(self, user_id: str):
        """Record that the founder was alerted about this user's Gmail-connect
        stall (one alert per user; see connect_stall_alerted_at migration)."""
        with self._connection() as conn:
            conn.execute(
                "UPDATE users SET connect_stall_alerted_at = ? WHERE id = ?",
                (datetime.now(), user_id))
            conn.commit()

    def mark_abandoned_billing_email_sent(self, user_id: str):
        """Record that the abandoned-billing follow-up email was sent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET abandoned_billing_email_sent_at = ? WHERE id = ?",
                (datetime.now().isoformat(), user_id)
            )

    # ================= TRIAL-ENDING NOTICE (2026-07-31) =================
    #
    # Two sends, driven off users.trial_ends_at (NOT signup + 30) so a cohort
    # with a different trial length can never be told the wrong date:
    #   4 days out — everyone still on trial. Two variants downstream (add a
    #                card vs. a courtesy "you'll be charged" heads-up).
    #   1 day out  — the no-card case only. Enforced downstream, at send time,
    #                because a card added between the two sends must cancel it.
    #
    # WHY THE EXACT WINDOW IS APPLIED IN PYTHON, NOT SQL: trial_ends_at is
    # written as `.isoformat()` (auth.py, deletion_flow.py) = 'YYYY-MM-DDTHH:..'
    # while SQLite's own CURRENT_TIMESTAMP / datetime('now') render
    # 'YYYY-MM-DD HH:..'. 'T' sorts ABOVE ' ', so a lexical TEXT comparison
    # between the two forms silently misjudges same-day rows — the documented
    # bug already sitting in get_abandoned_billing_eligible_users and
    # get_pending_drips. SQL here only narrows on the DATE PREFIX (stable in
    # both formats, deliberately inclusive of one extra day at each edge) and
    # Python does the real datetime comparison. An unparseable trial_ends_at
    # drops the user from the batch rather than guessing a date at her.

    # Days before trial end that each notice goes out.
    TRIAL_ENDING_LEAD_DAYS = 4
    TRIAL_ENDING_FINAL_LEAD_DAYS = 1
    # Minimum gap between the 4-day notice and the 1-day nudge. Stops a user
    # who first became eligible late (flag flipped on with 1 day left) from
    # getting both emails in the same processor pass.
    TRIAL_ENDING_MIN_GAP_HOURS = 24

    @staticmethod
    def _parse_naive_dt(value):
        """ISO string (or datetime) -> naive datetime, or None if unusable.
        Used both for users.trial_ends_at and for the sent-at stamps below.

        trial_ends_at comes back as an ISO string on every current write path,
        but accepts a datetime too (update_user_billing does not coerce). Anything with a
        timezone is flattened to naive so it compares against datetime.now(),
        the same clock auth.py used to write it."""
        if not value:
            return None
        dt = value
        if isinstance(dt, str):
            try:
                dt = datetime.fromisoformat(dt.strip().replace('Z', '+00:00'))
            except Exception:
                return None
        if not isinstance(dt, datetime):
            return None
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt

    def _trial_ending_candidates(self, sent_column: str, lead_days: int,
                                 now: datetime = None) -> List[Dict]:
        """Shared body for the two notices. Returns active, onboarded,
        non-grandfathered users whose trial ends inside (now, now+lead_days]
        and who have not had `sent_column` stamped.

        Deliberately does NOT decide which VARIANT to send or whether a card
        is on file — that is re-read at send time so it reflects the customer's
        state now, not when she was queued."""
        if sent_column not in ('trial_ending_email_sent_at',
                               'trial_ending_final_email_sent_at',
                               'trial_ending_courtesy_sent_at'):
            raise ValueError(f"unexpected column {sent_column!r}")
        # The 4-days-out pass is ONE pass that picks its variant at send time,
        # but it now writes to one of TWO one-shot columns (warning vs
        # card_on_file courtesy). Both must close the door or a card-on-file
        # customer stays eligible and gets the courtesy note every hour. The
        # 1-day pass is unaffected: it is no-card only, and a courtesy-only
        # user is already excluded by its "the 4-day WARNING went out first"
        # check in get_trial_ending_final_eligible_users.
        extra = ('AND trial_ending_courtesy_sent_at IS NULL'
                 if sent_column == 'trial_ending_email_sent_at' else '')
        now = now or datetime.now()
        horizon = now + timedelta(days=lead_days)
        # Date-prefix band, widened a day on each side; Python tightens it.
        lo = (now - timedelta(days=1)).strftime('%Y-%m-%d')
        hi = (horizon + timedelta(days=1)).strftime('%Y-%m-%d')
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(f"""
                SELECT id, email, display_name, timezone, trial_ends_at,
                       stripe_customer_id, stripe_subscription_id,
                       digests_stopped_at, grandfathered,
                       trial_ending_email_sent_at,
                       trial_ending_final_email_sent_at,
                       trial_ending_courtesy_sent_at
                FROM users
                WHERE is_active = 1
                  AND onboarding_complete = 1
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND trial_ends_at IS NOT NULL
                  AND {sent_column} IS NULL
                  {extra}
                  AND substr(trial_ends_at, 1, 10) >= ?
                  AND substr(trial_ends_at, 1, 10) <= ?
            """, (lo, hi))
            rows = [dict(r) for r in cursor.fetchall()]
        out = []
        for row in rows:
            ends = self._parse_naive_dt(row.get('trial_ends_at'))
            if ends is None:
                print(f"[TrialEnding] unparseable trial_ends_at for "
                      f"{row.get('email')}, skipping")
                continue
            if not (now < ends <= horizon):
                continue
            row['trial_end_dt'] = ends
            out.append(row)
        return out

    def get_trial_ending_eligible_users(self, lead_days: int = None,
                                        now: datetime = None) -> List[Dict]:
        """The 4-days-out notice. One per user, ever."""
        lead = self.TRIAL_ENDING_LEAD_DAYS if lead_days is None else lead_days
        return self._trial_ending_candidates(
            'trial_ending_email_sent_at', lead, now=now)

    def get_trial_courtesy_eligible_users(self, lead_days: int = None,
                                          now: datetime = None) -> List[Dict]:
        """Card-on-file courtesy notice. Own stamp so it can never be read
        as entitlement-warning evidence."""
        lead = (self.TRIAL_ENDING_FINAL_LEAD_DAYS if lead_days is None
                else lead_days)
        return self._trial_ending_candidates(
            'trial_ending_courtesy_sent_at', lead, now=now)

    def get_trial_ending_final_eligible_users(self, lead_days: int = None,
                                              now: datetime = None) -> List[Dict]:
        """The 1-day-out final nudge. Additionally requires that the 4-day
        notice already went out at least TRIAL_ENDING_MIN_GAP_HOURS ago, so
        the two can never land together."""
        lead = (self.TRIAL_ENDING_FINAL_LEAD_DAYS if lead_days is None
                else lead_days)
        now = now or datetime.now()
        cutoff = now - timedelta(hours=self.TRIAL_ENDING_MIN_GAP_HOURS)
        out = []
        for row in self._trial_ending_candidates(
                'trial_ending_final_email_sent_at', lead, now=now):
            first = self._parse_naive_dt(row.get('trial_ending_email_sent_at'))
            if first is None or first > cutoff:
                continue
            out.append(row)
        return out

    def mark_trial_ending_email_sent(self, user_id: str, final: bool = False,
                                     courtesy: bool = False):
        """Stamp the one-shot tracker for whichever notice just went out.

        `courtesy=True` is the card_on_file variant and gets its OWN column.
        It must never land in the two WARNING columns: those are read as
        evidence by the entitlement interlock, and this email's copy promises
        the digest keeps arriving. Callers pass the variant, not a guess."""
        if courtesy:
            col = 'trial_ending_courtesy_sent_at'
        else:
            col = ('trial_ending_final_email_sent_at' if final
                   else 'trial_ending_email_sent_at')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE users SET {col} = ? WHERE id = ?",
                (datetime.now().isoformat(), user_id)
            )

    # ===================== RE-AUTH RESCUE (2026-07-06) =====================

    def mark_reauth_required(self, user_id: str) -> bool:
        """Stamp reauth_required_at on FIRST detection only (WHERE it IS NULL),
        so the founder gets exactly ONE 'paused for re-auth' alert per episode.
        Mints reconnect_episode_id if the column is empty so the 3-email
        money-protection sequence has a stable unique key. Returns True iff
        this call newly stamped reauth_required_at (was NULL), False if it
        was already set. Fail-safe -> False."""
        try:
            episode = str(uuid.uuid4())
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET reauth_required_at = ?, "
                    "reconnect_episode_id = COALESCE("
                    "NULLIF(reconnect_episode_id, ''), ?) "
                    "WHERE id = ? AND reauth_required_at IS NULL",
                    (datetime.now().isoformat(), episode, user_id))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_reauth_required failed: {e}")
            return False

    def clear_reauth(self, user_id: str, keep_email_stamp: bool = False):
        """Clear the reauth pause. Two callers, two meanings:

        - A REAL reconnect (OAuth callback): default — clear the pause, the
          one-email stamp, AND reconnect_episode_id so a FUTURE revocation
          starts a fresh episode (re-pause + a new 1-or-3 email sequence).
        - The ADMIN unpause (/admin/reauth/clear): keep_email_stamp=True.
          2026-08-03 incident: admin-clearing a customer whose token was STILL
          dead wiped the one-per-episode email stamp, the next sweep
          re-detected the dead token, and the customer (a 2-day-old signup)
          got the same reconnect email 4 times in 30 minutes. The unpause must
          not re-arm a customer-facing send; if the token is still dead, the
          same episode continues (episode id kept) and the customer was
          already told once.

        Idempotent; never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if keep_email_stamp:
                    cursor.execute(
                        "UPDATE users SET reauth_required_at = NULL "
                        "WHERE id = ?", (user_id,))
                else:
                    cursor.execute(
                        "UPDATE users SET reauth_required_at = NULL, "
                        "reauth_email_sent_at = NULL, "
                        "reconnect_episode_id = NULL WHERE id = ?",
                        (user_id,))
                conn.commit()
        except Exception as e:
            print(f"[DB] clear_reauth failed: {e}")

    def mark_reauth_email_sent(self, user_id: str):
        """Record that the one-per-episode reconnect email was sent."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET reauth_email_sent_at = ? WHERE id = ?",
                    (datetime.now().isoformat(), user_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] mark_reauth_email_sent failed: {e}")

    def is_reauth_required(self, user_id: str) -> bool:
        """True iff the user is currently paused for re-auth. Fail-safe -> False
        (so a query error never SKIPS a healthy user's digest)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT reauth_required_at FROM users WHERE id = ?", (user_id,))
                row = cursor.fetchone()
                return bool(row and row[0])
        except Exception as e:
            print(f"[DB] is_reauth_required failed: {e}")
            return False

    # -------- VACATION PAUSE (/settings/pause) ---------------------------- #

    # ---- PREVIEW MODE (founder-ordered 2026-07-25) ----
    # A previewing family's digest is built normally and delivered to the
    # review address. They receive nothing. This is how we find errors in a
    # real inbox before that family's first impression — and the default
    # state for founding-member waitlist signups until their wave opens.

    PREVIEW_ALWAYS = 'always'

    def set_preview_mode(self, user_id: str, until=None) -> bool:
        """Put a user IN preview mode. `until` = ISO date, 'always', or None
        (which means 'always'). Idempotent; stamps preview_started_at once."""
        if not user_id:
            return False
        val = (until or self.PREVIEW_ALWAYS)
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE users SET preview_until = ?, "
                    "preview_started_at = COALESCE(preview_started_at, ?) "
                    "WHERE id = ?", (val, datetime.now(), user_id))
                conn.commit()
                return cur.rowcount > 0
        except Exception as e:
            print(f"[DB] set_preview_mode failed: {e}")
            return False

    def clear_preview_mode(self, user_id: str) -> bool:
        """GO LIVE: the family starts receiving their own digest."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute("UPDATE users SET preview_until = NULL "
                            "WHERE id = ?", (user_id,))
                conn.commit()
                return cur.rowcount > 0
        except Exception as e:
            print(f"[DB] clear_preview_mode failed: {e}")
            return False

    def is_previewing(self, user_id: str, today_iso: str = None) -> bool:
        """True when this user's digest must NOT go to them yet. 'always'
        never expires; a date expires at end of that day (same semantics as
        pause_until). Fail-CLOSED to False so a read error can never silently
        withhold a live customer's digest."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT preview_until FROM users WHERE id = ?",
                    (user_id,)).fetchone()
            val = (row[0] if row else None)
            if not val:
                return False
            val = str(val).strip()
            if val.lower() == self.PREVIEW_ALWAYS:
                return True
            today = today_iso or datetime.now().strftime('%Y-%m-%d')
            return val[:10] >= today
        except Exception as e:
            print(f"[DB] is_previewing failed (fail-open to live): {e}")
            return False

    def list_previewing_users(self) -> list:
        """Every user currently in preview mode, for the review surface."""
        try:
            import sqlite3 as _sq
            with self._connection() as conn:
                conn.row_factory = _sq.Row
                rows = conn.execute(
                    "SELECT id, email, display_name, preview_until, "
                    "preview_started_at, wave_start_date FROM users "
                    "WHERE preview_until IS NOT NULL "
                    "ORDER BY preview_started_at").fetchall()
                return [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] list_previewing_users failed: {e}")
            return []

    def set_pause_until(self, user_id: str, iso_date_or_none) -> bool:
        """Set (or clear) the vacation-pause resume date on a user row.

        iso_date_or_none: 'YYYY-MM-DD' to pause until that date (the digest
        resumes ON that date), or None/'' to resume now. Stored on the
        household's state-owner (primary) row; the scheduler reads it off the
        primary. Touches ONLY pause_until — never is_active, billing, or any
        subscription flag. Returns True if a row was updated."""
        val = (iso_date_or_none or None)
        if val is not None:
            val = str(val).strip()[:10] or None
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET pause_until = ? WHERE id = ?",
                    (val, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] set_pause_until failed: {e}")
            return False

    def get_pause_until(self, user_id: str):
        """Return the user's pause_until ISO date string, or None if not
        paused. Fail-safe -> None (a query error never falsely pauses)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT pause_until FROM users WHERE id = ?", (user_id,))
                row = cursor.fetchone()
                return (row[0] or None) if row else None
        except Exception as e:
            print(f"[DB] get_pause_until failed: {e}")
            return None

    def is_paused(self, user_id: str, today_iso: str = None) -> bool:
        """True iff the user has a pause_until date strictly in the future
        (>= today means still paused; the resume date is the first day that
        sends again, so we compare pause_until > today). Fail-safe -> False
        (a query error never SKIPS a healthy user's digest)."""
        try:
            pu = self.get_pause_until(user_id)
            if not pu:
                return False
            if today_iso is None:
                today_iso = datetime.now().strftime('%Y-%m-%d')
            return str(pu)[:10] > str(today_iso)[:10]
        except Exception as e:
            print(f"[DB] is_paused failed: {e}")
            return False

    # -------- DIGESTS STOPPED BY USER CHOICE (holder unsubscribe ladder) --- #

    def set_digests_stopped(self, user_id: str, stopped: bool) -> bool:
        """Set (True) or clear (False) users.digests_stopped_at — the account
        holder's own "stop my daily digests" switch. Stored on the household's
        state-owner (primary) row, same convention as pause_until. Touches
        ONLY digests_stopped_at — never is_active (account deactivation is a
        different concept: admin pause, Stripe cancel), never billing, never
        any unsubscribe flag. Returns True if a row was updated."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if stopped:
                    cursor.execute(
                        "UPDATE users SET digests_stopped_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?", (user_id,))
                else:
                    cursor.execute(
                        "UPDATE users SET digests_stopped_at = NULL "
                        "WHERE id = ?", (user_id,))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] set_digests_stopped failed: {e}")
            return False

    def get_digests_stopped_at(self, user_id: str):
        """Return the user's digests_stopped_at timestamp string, or None if
        not stopped. Fail-safe -> None (a query error never falsely stops)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT digests_stopped_at FROM users WHERE id = ?",
                    (user_id,))
                row = cursor.fetchone()
                return (row[0] or None) if row else None
        except Exception as e:
            print(f"[DB] get_digests_stopped_at failed: {e}")
            return None

    def digests_stopped(self, user_id: str) -> bool:
        """True iff the account holder stopped their own digests (the holder
        unsubscribe ladder). Fail-OPEN to False so a read error never skips a
        healthy customer's digest — same failure posture as is_paused."""
        if not user_id:
            return False
        return self.get_digests_stopped_at(user_id) is not None

    # -------- REPORT A MISTAKE (/report-mistake) -------------------------- #

    def count_user_reports_today(self, user_id: str) -> int:
        """Number of kind='user_reported' quality events this user logged
        today (UTC day) — the rate-limit counter. Fail-safe -> a high number
        so a broken count never lets an unbounded flood through? No: fail-safe
        -> 0 here would OPEN the gate on error, but this method only gates an
        INSERT of harmless free text, so returning 0 on error (allow the
        report) is the friendlier failure. Returns 0 on any error."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM digest_quality_events "
                    "WHERE user_id = ? AND kind = 'user_reported' "
                    "AND date(created_at) = date('now')",
                    (user_id,))
                row = cursor.fetchone()
                return int(row[0]) if row else 0
        except Exception as e:
            print(f"[DB] count_user_reports_today failed: {e}")
            return 0

    def get_user_reported_events_for_day(self, day_iso: str) -> List[Dict]:
        """Return kind='user_reported' quality events created on the given UTC
        day (YYYY-MM-DD), newest first. Used by the morning report's REPORTED
        BY CUSTOMERS section. Fail-safe -> []."""
        out = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT user_email, detail, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind = 'user_reported' "
                    "AND date(created_at) = date(?) "
                    "ORDER BY created_at DESC",
                    (day_iso,)).fetchall()
            out = [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] get_user_reported_events_for_day failed: {e}")
        return out

    def get_quality_events_for_days(self, day_isos, kinds) -> List[Dict]:
        """digest_quality_events rows of the given kinds created on any of the
        given UTC days (list of 'YYYY-MM-DD'), newest first. Generalizes the
        single-kind/single-day read above; used by the morning report's
        entitlement-gate roll-up, which spans yesterday+today because evening
        sends fire at ~23:00 UTC and morning sends after the report goes out.
        Fail-safe -> []."""
        days = [d for d in (day_isos or []) if d]
        kinds = [k for k in (kinds or []) if k]
        if not days or not kinds:
            return []
        out = []
        try:
            qk = ','.join('?' * len(kinds))
            qd = ','.join('?' * len(days))
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    f"SELECT user_id, user_email, kind, detail, severity, "
                    f"created_at FROM digest_quality_events "
                    f"WHERE kind IN ({qk}) AND date(created_at) IN ({qd}) "
                    f"ORDER BY created_at DESC",
                    (*kinds, *days)).fetchall()
            out = [dict(r) for r in rows]
        except Exception as e:                       # noqa: BLE001 — fail-safe
            print(f"[DB] get_quality_events_for_days failed: {e}")
        return out

    # A trial-ending notice stamped more than this long before the trial end
    # it is supposed to be about is not evidence about THIS lapse. The notice
    # goes out 4 days and 1 day ahead (TRIAL_ENDING_LEAD_DAYS), so 30 days is
    # generous slack; what it excludes is a stamp left behind by a DIFFERENT,
    # earlier trial end — e.g. deletion_flow pushing trial_ends_at out by a
    # year, which would otherwise let a year-old email authorize a cutoff.
    WARNING_EVIDENCE_MAX_LEAD_DAYS = 30

    def entitlement_warning_evidence(self, user_id: str,
                                     household_id=None) -> Dict:
        """Evidence that we TOLD this customer their digests were about to
        stop, before the entitlement gate stops them.

        Returns {'warned': bool, 'at': iso-or-None, 'email': str-or-None}.
        Evaluated across the household's ACTIVE members (or the single user
        when no household_id is given) — the household is the billing unit
        and the trial clock sits on whichever member's row carries it, so one
        warned member is the household warned.

        WHAT THIS ACTUALLY GUARANTEES, stated plainly because the interlock
        depends on it: that Resend accepted a send of the no_card WARNING copy
        to her address, recently, for the trial end that is lapsing now. NOT
        that she read it. A hard bounce or a spam-folder landing still stamps;
        closing that needs bounce webhooks we do not have. So this is
        "we sent it", not "she knows" — the interlock buys the customer a
        warning attempt, not certainty.

        Only TWO columns count, and the third is deliberately excluded:
        `trial_ending_courtesy_sent_at` is the card_on_file variant, whose
        copy says "your digest keeps arriving exactly as it has been". That
        is the OPPOSITE of a warning. Do not widen this read to include it.

        A STAMP IS NOT AUTOMATICALLY EVIDENCE. `trial_ending_email_sent_at` is
        one-shot and never cleared, so on its own it says "we once emailed her
        about a trial ending", not "we warned her about the lapse that is
        stopping her digest today". Two bounds, both of which narrow the
        warned set (= more sending, the customer's favour):

          1. RECENCY. The stamp must be no more than
             WARNING_EVIDENCE_MAX_LEAD_DAYS before that member's CURRENT
             trial_ends_at. A trial pushed out later leaves the old stamp
             stranded far in the past, and it stops counting.
          2. THE LAPSE MUST BE A PLAIN TRIAL EXPIRY. A member with a
             stripe_customer_id has been through checkout, so if she is
             unentitled today her subscription went away (billing.py nulls
             stripe_subscription_id on cancellation) — a lapse the
             trial-ending notice never spoke to. Her stamp is not evidence
             about it, and she keeps receiving digests. That is deliberate:
             a cancellation is customer-initiated and belongs to the billing
             / dunning path, which owns telling her; it must not be laundered
             into "she was warned" by a stamp from a different event months
             earlier. This is the incident's own class (a silent cutoff
             justified by something that was never about the cutoff) and it
             is named here rather than left inside "the error paths are
             covered". Cost of the choice: a cancelled customer keeps getting
             digests until dunning handles her.

        Read-only. Fail-safe -> None (unknown), which every caller must treat
        as NOT warned; see entitlement.warning_evidence.
        """
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cols = ("SELECT email, trial_ends_at, stripe_customer_id, "
                        "trial_ending_email_sent_at, "
                        "trial_ending_final_email_sent_at FROM users ")
                if household_id:
                    rows = conn.execute(
                        cols + "WHERE household_id = ? AND is_active = 1",
                        (household_id,)).fetchall()
                else:
                    rows = conn.execute(
                        cols + "WHERE id = ?", (user_id,)).fetchall()
        except Exception as e:                       # noqa: BLE001 — fail-safe
            print(f"[DB] entitlement_warning_evidence failed for "
                  f"{user_id}: {e}")
            return None
        best_at, best_email = None, None
        for r in rows:
            stamp = None
            for col in ('trial_ending_email_sent_at',
                        'trial_ending_final_email_sent_at'):
                val = (r[col] or '').strip() if r[col] else ''
                if val and (stamp is None or val > stamp):
                    stamp = val
            if not stamp:
                continue
            if (r['stripe_customer_id'] or '').strip():
                print(f"[DB] warning stamp on {r['email']} ignored: the "
                      f"account has been through checkout, so this lapse is "
                      f"not the trial expiry that notice was about")
                continue
            ends = self._parse_naive_dt(r['trial_ends_at'])
            sent = self._parse_naive_dt(stamp)
            if ends is None or sent is None:
                continue                     # unverifiable -> not evidence
            if sent < ends - timedelta(days=self.WARNING_EVIDENCE_MAX_LEAD_DAYS):
                print(f"[DB] warning stamp on {r['email']} ignored: sent "
                      f"{stamp}, but the current trial ends {r['trial_ends_at']} "
                      f"— too far apart to be about the same lapse")
                continue
            if best_at is None or stamp > best_at:
                best_at, best_email = stamp, r['email']
        return {'warned': best_at is not None, 'at': best_at,
                'email': best_email}

    def get_reauth_email_eligible_users(self) -> List[Dict]:
        """Paused users who have NOT yet received the reconnect email (one per
        episode). Eligible: active, reauth_required_at set, reauth_email_sent_at
        NULL. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, email, display_name FROM users
                    WHERE is_active = 1
                      AND reauth_required_at IS NOT NULL
                      AND reauth_email_sent_at IS NULL
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_reauth_email_eligible_users failed: {e}")
            return []

    def get_reauth_paused_users(self) -> List[Dict]:
        """Every currently-paused active user, including those who already
        received reconnect email 1. Used by the 3-email money-protection
        sequence to send emails 2 and 3. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, email, display_name, household_id, is_active,
                           google_id,
                           reconnect_episode_id, reauth_required_at,
                           reauth_email_sent_at
                    FROM users
                    WHERE is_active = 1
                      AND reauth_required_at IS NOT NULL
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_reauth_paused_users failed: {e}")
            return []

    def ensure_reconnect_episode(self, user_id: str) -> str:
        """Return the current reconnect episode id, minting one if empty.
        Does not stamp reauth_required_at. Fail-safe -> new uuid (not
        persisted) only if the UPDATE itself fails; callers still get a
        key for the unique send row."""
        minted = str(uuid.uuid4())
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT reconnect_episode_id FROM users WHERE id = ?",
                    (user_id,))
                row = cursor.fetchone()
                existing = ''
                if row:
                    existing = (row['reconnect_episode_id'] or '').strip()
                if existing:
                    return existing
                cursor.execute(
                    "UPDATE users SET reconnect_episode_id = ? "
                    "WHERE id = ? AND (reconnect_episode_id IS NULL "
                    "OR reconnect_episode_id = '')",
                    (minted, user_id))
                conn.commit()
                cursor.execute(
                    "SELECT reconnect_episode_id FROM users WHERE id = ?",
                    (user_id,))
                row = cursor.fetchone()
                if row and (row['reconnect_episode_id'] or '').strip():
                    return row['reconnect_episode_id']
                return minted
        except Exception as e:
            print(f"[DB] ensure_reconnect_episode failed: {e}")
        return minted

    def stamp_onboarding_completed(self, user_id: str, when=None) -> bool:
        """Set onboarding_completed_at once. Returns True if this call wrote."""
        stamp = when.isoformat() if hasattr(when, 'isoformat') else (
            when or datetime.utcnow().isoformat())
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET onboarding_completed_at = ? "
                    "WHERE id = ? AND onboarding_completed_at IS NULL",
                    (stamp, user_id))
                conn.commit()
                return cursor.rowcount == 1
        except Exception as e:
            print(f"[DB] stamp_onboarding_completed failed: {e}")
            return False

    def count_active_household_members(self, household_id: str) -> int:
        if not household_id:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM users WHERE household_id = ? "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (household_id,))
                return int(cursor.fetchone()[0] or 0)
        except Exception as e:
            print(f"[DB] count_active_household_members failed: {e}")
            return 0
            return minted

    def insert_lifecycle_send(self, *, id: str, user_id: str,
                              household_id: str = None, campaign: str,
                              step: str, trigger: str = None,
                              template_version: str = None,
                              eligibility: str = None,
                              suppression_reason: str = None,
                              send_status: str, provider_message_id: str = None,
                              episode_id: str = '',
                              created_at: str = None) -> bool:
        """Claim the unique (user_id, campaign, step, episode_id) slot.

        Returns False if a row already exists with send_status='sent'
        (duplicate job — caller must not send again). A 'failed' or STALE
        'claimed' row is retried in place so a Resend blip cannot
        permanently silence the notice. A FRESH 'claimed' row (younger
        than 15 minutes) also returns False: it means another sender is
        mid-flight RIGHT NOW — two hourly jobs both dispatch reconnect
        2/3 (reauth_rescue + money_protection, registered at the same
        boot instant so their ticks align), and treating an in-flight
        claim as retryable is what double-sent "Your Gmail is still
        disconnected" ~250ms apart on 2026-08-15 (linzkgeorge,
        kevin.p.king). A crashed send's claim goes stale in 15 minutes
        and the next hourly tick retries it, so nothing is permanently
        silenced.

        The reclaim UPDATE is a COMPARE-AND-SWAP on the exact
        (send_status, created_at) just read, not an unconditional write
        (Cursor Bugbot review of PR 57, 2026-08-17): without it, two
        threads racing the SELECT above on the same stale-claimed or
        failed row both pass the check and both UPDATE, so BOTH callers
        get True and BOTH dispatch a send — the identical double-send
        shape this function exists to close, just moved from the fresh-
        claim window into the reclaim window. rowcount == 0 means someone
        else's CAS won first; that caller retries next tick like any
        other momentarily-contended claim. IntegrityError on the INSERT
        race (first-ever claim on this slot) is treated as a duplicate."""
        episode_id = episode_id or ''
        now = created_at or datetime.utcnow().isoformat()
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT send_status, created_at FROM lifecycle_sends "
                    "WHERE user_id = ? AND campaign = ? AND step = ? "
                    "AND episode_id = ?",
                    (user_id, campaign, step, episode_id))
                existing = cursor.fetchone()
                if existing:
                    prior_status = (existing['send_status'] or '')
                    prior_created_at = (existing['created_at'] or '')
                    if prior_status == 'sent':
                        return False
                    if prior_status == 'claimed':
                        # Both writers of created_at use .isoformat()
                        # (lifecycle._send_lifecycle and the fallback one
                        # line above), so the lexical compare is safe; an
                        # unparseable/legacy value compares "stale" and
                        # falls through to the retry — the old behavior.
                        claim_cutoff = (datetime.utcnow()
                                        - timedelta(minutes=15)).isoformat()
                        if prior_created_at > claim_cutoff:
                            return False
                    # CAS: only overwrite the row if it still matches what
                    # was just read. A concurrent winner's UPDATE already
                    # moved send_status/created_at, so this WHERE matches
                    # nothing and rowcount is 0 — the losing caller must
                    # not report success for a send it did not make.
                    # COALESCE on both sides: a legacy row can carry a real
                    # NULL in either column, and bare `col = ''` never
                    # matches NULL in SQL — that would make a legacy-NULL
                    # row permanently unreclaimable instead of merely
                    # falling through to the (already-existing) stale-retry
                    # path.
                    cursor.execute(
                        "UPDATE lifecycle_sends SET send_status = ?, "
                        "trigger = ?, template_version = ?, eligibility = ?, "
                        "suppression_reason = ?, provider_message_id = NULL, "
                        "created_at = ? "
                        "WHERE user_id = ? AND campaign = ? AND step = ? "
                        "AND episode_id = ? AND COALESCE(send_status, '') = ? "
                        "AND COALESCE(created_at, '') = ?",
                        (send_status, trigger, template_version, eligibility,
                         suppression_reason, now, user_id, campaign, step,
                         episode_id, prior_status, prior_created_at))
                    conn.commit()
                    return cursor.rowcount > 0
                cursor.execute(
                    """INSERT INTO lifecycle_sends (
                           id, user_id, household_id, campaign, step, trigger,
                           template_version, eligibility, suppression_reason,
                           send_status, provider_message_id, episode_id,
                           created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (id, user_id, household_id, campaign, step, trigger,
                     template_version, eligibility, suppression_reason,
                     send_status, provider_message_id, episode_id, now))
                conn.commit()
                return True
        except sqlite3.IntegrityError:
            return False
        except Exception as e:
            print(f"[DB] insert_lifecycle_send failed: {e}")
            return False

    def update_lifecycle_send_status(self, user_id: str, campaign: str,
                                     step: str, episode_id: str,
                                     send_status: str,
                                     provider_message_id: str = None):
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE lifecycle_sends SET send_status = ?, "
                    "provider_message_id = COALESCE(?, provider_message_id) "
                    "WHERE user_id = ? AND campaign = ? AND step = ? "
                    "AND episode_id = ?",
                    (send_status, provider_message_id, user_id, campaign,
                     step, episode_id or ''))
                conn.commit()
        except Exception as e:
            print(f"[DB] update_lifecycle_send_status failed: {e}")

    def get_lifecycle_send(self, user_id: str, campaign: str, step: str,
                           episode_id: str) -> Optional[Dict]:
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT * FROM lifecycle_sends "
                    "WHERE user_id = ? AND campaign = ? AND step = ? "
                    "AND episode_id = ?",
                    (user_id, campaign, step, episode_id or ''))
                row = cursor.fetchone()
                return dict(row) if row else None
        except Exception as e:
            print(f"[DB] get_lifecycle_send failed: {e}")
            return None

    def lifecycle_send_exists(self, user_id: str, campaign: str, step: str,
                              episode_id: str) -> bool:
        """True only when this unique key has already SENT successfully.
        A failed/claimed row must not block a retry."""
        row = self.get_lifecycle_send(user_id, campaign, step, episode_id)
        return bool(row and (row.get('send_status') or '') == 'sent')

    def list_lifecycle_sends(self, user_id: str, campaign: str,
                             step: str) -> list:
        """Successful rows for one campaign/step, oldest first."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT * FROM lifecycle_sends "
                    "WHERE user_id = ? AND campaign = ? AND step = ? "
                    "AND send_status = 'sent' "
                    "ORDER BY created_at ASC",
                    (user_id, campaign, step))
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_lifecycle_sends failed: {e}")
            return []

    def set_payment_dunning(self, user_id: str, episode_id: str):
        """Open (or keep) a payment-failure episode. Does not reset
        payment_dunning_started_at if one is already open, so Email 22's
        +3 day clock survives Stripe retries of the same invoice."""
        if not user_id or not episode_id:
            return
        now = datetime.utcnow().isoformat()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET payment_dunning_episode_id = ?, "
                    "payment_dunning_started_at = COALESCE("
                    "payment_dunning_started_at, ?) WHERE id = ?",
                    (episode_id, now, user_id))
                conn.commit()
        except Exception as e:
            print(f"[DB] set_payment_dunning failed: {e}")

    def clear_payment_dunning(self, user_id: str):
        if not user_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET payment_dunning_episode_id = NULL, "
                    "payment_dunning_started_at = NULL WHERE id = ?",
                    (user_id,))
                conn.commit()
        except Exception as e:
            print(f"[DB] clear_payment_dunning failed: {e}")

    def list_open_payment_dunning(self) -> List[Dict]:
        """Users with an open payment-failure episode. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, email, display_name, household_id, is_active,
                           payment_dunning_episode_id,
                           payment_dunning_started_at,
                           stripe_subscription_id, stripe_customer_id
                    FROM users
                    WHERE payment_dunning_episode_id IS NOT NULL
                      AND payment_dunning_episode_id != ''
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_open_payment_dunning failed: {e}")
            return []

    def get_users_with_dead_tokens(self) -> List[Dict]:
        """Active, NOT-yet-paused users in the dead-token state — the backfill
        set for the live incident. Dead = NO user_tokens row, OR their LATEST
        digest_jobs row failed with the re-auth error class. Read-only; the
        caller stamps + alerts. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT u.id, u.email, u.display_name FROM users u
                    WHERE u.is_active = 1
                      AND u.reauth_required_at IS NULL
                      AND (
                        NOT EXISTS (SELECT 1 FROM user_tokens t WHERE t.user_id = u.id)
                        OR EXISTS (
                          SELECT 1 FROM digest_jobs j
                          WHERE j.user_id = u.id
                            AND j.status = 'failed'
                            AND (j.error LIKE '%re-authenticate%'
                                 OR j.error LIKE '%No OAuth tokens%'
                                 OR j.error LIKE '%invalid_grant%'
                                 OR j.error LIKE '%expired or revoked%')
                            AND j.created_at = (
                              SELECT MAX(j2.created_at) FROM digest_jobs j2
                              WHERE j2.user_id = u.id)
                        )
                      )
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_users_with_dead_tokens failed: {e}")
            return []

    def mark_user_unsubscribed(self, user_id: str):
        """Opt a user out of marketing/announcement emails (one-click
        unsubscribe). Idempotent: preserves the original opt-out timestamp
        so a repeated unsubscribe doesn't reset it. Does NOT affect the paid
        daily digest."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET email_unsubscribed_at = ? "
                "WHERE id = ? AND email_unsubscribed_at IS NULL",
                (datetime.now().isoformat(), user_id)
            )

    def is_user_unsubscribed(self, user_id: str) -> bool:
        """True if the user has opted out of marketing/announcement emails."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT email_unsubscribed_at FROM users WHERE id = ?", (user_id,)
            )
            row = cursor.fetchone()
            return bool(row and row[0])

    def get_summer_camp_blast_candidates(self) -> List[Dict]:
        """Audience for the one-time summer "tell us your camps" blast.

        Active (paying or trialing) + onboarding complete + not unsubscribed
        + not already sent. Onboarding-complete is required because the CTA
        points at the Kids Profile, which only exists post-onboarding. Local
        11am gating is applied by the processor, not here — this returns the
        full not-yet-sent pool with the timezone each one needs."""
        import sqlite3 as _sqlite3
        with self._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, email, display_name, timezone
                  FROM users
                 WHERE is_active = 1
                   AND onboarding_complete = 1
                   AND email_unsubscribed_at IS NULL
                   AND summer_camp_email_sent_at IS NULL
                   AND email IS NOT NULL AND email != ''
            """)
            return [dict(row) for row in cursor.fetchall()]

    def mark_summer_camp_email_sent(self, user_id: str):
        """Record that the summer camp blast was sent to this user. Idempotent:
        preserves the first send timestamp so re-runs / hourly ticks never
        double-send."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET summer_camp_email_sent_at = ? "
                "WHERE id = ? AND summer_camp_email_sent_at IS NULL",
                (datetime.now().isoformat(), user_id)
            )

    def get_incomplete_onboarding_eligible_users(self) -> List[Dict]:
        """Find users who Google-signed-in 24+ hours ago but never finished
        onboarding (never submitted /onboard/schedule). Eligible if:
          - Account active
          - onboarding_complete = 0 (never picked a digest time)
          - Created 24+ hours ago
          - NOT grandfathered
          - incomplete_onboarding_email_sent_at IS NULL (only send once)

        CUTOFF FORMAT: see get_abandoned_billing_eligible_users above for why
        this must be `strftime('%Y-%m-%d %H:%M:%S')` and not `.isoformat()` —
        same TEXT-column lexical-comparison bug, same fix.
        """
        cutoff = (datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, email, display_name, timezone
                FROM users
                WHERE is_active = 1
                  AND (onboarding_complete IS NULL OR onboarding_complete = 0)
                  AND created_at <= ?
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND incomplete_onboarding_email_sent_at IS NULL
            """, (cutoff,))
            return [dict(row) for row in cursor.fetchall()]

    def mark_incomplete_onboarding_email_sent(self, user_id: str):
        """Record that the incomplete-onboarding follow-up email was sent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET incomplete_onboarding_email_sent_at = ? WHERE id = ?",
                (datetime.now().isoformat(), user_id)
            )

    # ============ WAITLIST ============

    def add_to_waitlist(self, email: str, source: str = None) -> bool:
        """Add an email to the waitlist. Returns True if new, False if already exists."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO waitlist (id, email, source) VALUES (?, ?, ?)",
                    (str(uuid.uuid4()), email.lower().strip(), source)
                )
                return True
            except sqlite3.IntegrityError:
                return False

    def get_waitlist_count(self) -> int:
        """Get the total number of people on the waitlist."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM waitlist")
            return cursor.fetchone()[0]

    def get_all_waitlist(self):
        """All waitlist entries, newest first, with a 'converted' flag if the email became a user."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute("""
                SELECT w.email, w.source, w.created_at,
                       CASE WHEN u.id IS NOT NULL THEN 1 ELSE 0 END AS converted
                FROM waitlist w
                LEFT JOIN users u ON LOWER(u.email) = LOWER(w.email)
                ORDER BY w.created_at DESC
            """)
            return [dict(row) for row in cursor.fetchall()]

    def delete_waitlist_entry(self, email: str) -> int:
        """Delete a single waitlist entry. Returns number of rows deleted (0 or 1)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM waitlist WHERE LOWER(email) = LOWER(?)", (email.strip(),))
            return cursor.rowcount

    def bulk_delete_waitlist(self, emails):
        """Delete multiple waitlist entries by email. Returns total rows deleted."""
        if not emails:
            return 0
        deleted = 0
        with self._connection() as conn:
            cursor = conn.cursor()
            for e in emails:
                cursor.execute("DELETE FROM waitlist WHERE LOWER(email) = LOWER(?)", (e.strip(),))
                deleted += cursor.rowcount
        return deleted

    def get_user_digest_count(self, user_id: str) -> int:
        """Total successful digests delivered to this user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT COUNT(*) FROM digest_jobs WHERE user_id = ? AND status = 'success'",
                    (user_id,),
                )
                return cursor.fetchone()[0]
            except Exception:
                return 0

    # ============ CHIEF OF STAFF CONTENT PIPELINE EVENTS ============

    def insert_draft_event(self, blog_page_id: str, blog_title: str,
                           event_type: str, notes: str = None) -> int:
        """Log a content pipeline event (drafted, publish_reminder_sent, etc.)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO draft_events (blog_page_id, blog_title, event_type, notes)
                   VALUES (?, ?, ?, ?)""",
                (blog_page_id, blog_title, event_type, notes),
            )
            return cursor.lastrowid

    def has_event_today(self, blog_page_id: str, event_type: str) -> bool:
        """
        Has an event of `event_type` been logged for this page on today's UTC
        date? Used to dedupe daily publish reminders so a single page doesn't
        get two emails if the cron is triggered manually after the scheduled run.
        """
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT COUNT(*) FROM draft_events
                   WHERE blog_page_id = ?
                     AND event_type = ?
                     AND DATE(event_date) = DATE('now')""",
                (blog_page_id, event_type),
            )
            row = cursor.fetchone()
            return bool(row and row[0] > 0)

    # ============ CHIEF OF STAFF BRIEFINGS ============

    def insert_briefing_snapshot(self, metrics: Dict) -> int:
        """Insert a new briefing snapshot row. Returns the new row id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO briefing_snapshots (
                    signups_today, signups_this_week, signups_last_week,
                    mrr_cents, active_subscribers,
                    digests_sent_24h, digests_failed_24h,
                    customers_needing_attention, summary_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    metrics.get('signups_today', 0),
                    metrics.get('signups_this_week', 0),
                    metrics.get('signups_last_week', 0),
                    metrics.get('mrr_cents', 0),
                    metrics.get('active_subscribers', 0),
                    metrics.get('digests_sent_24h', 0),
                    metrics.get('digests_failed_24h', 0),
                    metrics.get('customers_needing_attention', 0),
                    metrics.get('summary_text'),
                ),
            )
            return cursor.lastrowid

    def get_latest_briefing(self) -> Optional[Dict]:
        """Return the most recent briefing snapshot as a dict, or None."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM briefing_snapshots ORDER BY created_at DESC LIMIT 1"
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ THE WEEKLY NUMBER (convergence plan Phase 1) ============

    # Whitelist of writable columns. Explicit so a caller typo raises here
    # instead of silently dropping a metric out of the trend.
    _WEEKLY_NUMBER_COLUMNS = (
        'run_status', 'completed_at', 'week_of', 'window_label',
        'window_start', 'window_end', 'accounts_requested', 'accounts_ok',
        'accounts_failed', 'accounts_insufficient', 'accounts_truncated',
        'accounts_skipped', 'should_have_items', 'recall_numerator', 'recall',
        'precision_', 'item_hits', 'surfaced_items', 'tray_items', 'tray_rate',
        'tray_rate_exceeded', 'missed_event', 'wrong_date', 'wrong_kid',
        'missed_task', 'extra_item', 'demoted_to_tray', 'unplaceable_items',
        'emails_in_window', 'emails_examined', 'emails_captured',
        'emails_graded', 'bodies_truncated', 'capture_sampled',
        'capture_with_items', 'capture_est_lost', 'quotable', 'shadow',
        'runs_per_account', 'max_emails', 'grader_model', 'grader_fallback',
        'grader_tokens_in', 'grader_tokens_out', 'grading_cost_cents',
        'basis', 'extra_items_downgraded', 'detail_json',
    )

    def save_weekly_number_snapshot(self, **fields) -> int:
        """INSERT a weekly-number snapshot row and return its rowid. Called at
        run START with run_status='running' so an aborted run (mid-run deploy
        restart) still leaves a visible record."""
        cols = [c for c in self._WEEKLY_NUMBER_COLUMNS if c in fields]
        unknown = set(fields) - set(self._WEEKLY_NUMBER_COLUMNS)
        if unknown:
            raise ValueError(
                f"unknown weekly_number_snapshots column(s): {sorted(unknown)}")
        with self._connection() as conn:
            cursor = conn.cursor()
            if not cols:
                cursor.execute(
                    "INSERT INTO weekly_number_snapshots (run_status) "
                    "VALUES ('running')")
                return cursor.lastrowid
            cursor.execute(
                f"INSERT INTO weekly_number_snapshots ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                tuple(fields[c] for c in cols),
            )
            return cursor.lastrowid

    def finish_weekly_number_snapshot(self, snapshot_id: int, **fields) -> bool:
        """UPDATE a snapshot row at the end of a run (normally to
        run_status='complete' with the pooled metrics)."""
        cols = [c for c in self._WEEKLY_NUMBER_COLUMNS if c in fields]
        unknown = set(fields) - set(self._WEEKLY_NUMBER_COLUMNS)
        if unknown:
            raise ValueError(
                f"unknown weekly_number_snapshots column(s): {sorted(unknown)}")
        if not cols:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE weekly_number_snapshots SET "
                f"{', '.join(c + ' = ?' for c in cols)} WHERE id = ?",
                tuple(fields[c] for c in cols) + (snapshot_id,),
            )
            return cursor.rowcount > 0

    def get_previous_weekly_number_snapshot(self, window_label: str,
                                            before: str) -> Optional[Dict]:
        """The newest COMPLETE snapshot for this window label whose created_at
        precedes `before` (this run's start). Same-label only: two windows are
        two different measurements and must never be differenced."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM weekly_number_snapshots "
                "WHERE window_label = ? AND run_status = 'complete' "
                "AND created_at < ? ORDER BY created_at DESC LIMIT 1",
                (window_label, before),
            ).fetchone()
            return dict(row) if row else None

    def get_latest_weekly_number_snapshot(self,
                                          window_label: str = None,
                                          complete_only: bool = False
                                          ) -> Optional[Dict]:
        """Newest snapshot row (any status by default, so ?status=1 can see a
        'running' or aborted run)."""
        sql = "SELECT * FROM weekly_number_snapshots"
        clauses, params = [], []
        if window_label:
            clauses.append("window_label = ?")
            params.append(window_label)
        if complete_only:
            clauses.append("run_status = 'complete'")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id DESC LIMIT 1"
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(sql, tuple(params)).fetchone()
            return dict(row) if row else None

    # ============ HOUSEHOLDS ============

    def insert_household(self, primary_user_id, billing_tier, stripe_subscription_id,
                         timezone, digest_time, digest_frequency, digest_days):
        """Create a new household row. Returns the household id (uuid hex)."""
        hh_id = uuid.uuid4().hex
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO households (id, primary_user_id, billing_tier,
                                        stripe_subscription_id, timezone, digest_time,
                                        digest_frequency, digest_days)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (hh_id, primary_user_id, billing_tier, stripe_subscription_id,
                  timezone, digest_time, digest_frequency, digest_days))
        return hh_id

    def fetch_household(self, household_id):
        """Return household row as dict, or None if missing."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM households WHERE id = ?", (household_id,)
            ).fetchone()
        return dict(row) if row else None

    def sync_household_schedule_from_primary(self, user_id: str) -> bool:
        """Copy a user's schedule fields (timezone, digest_time,
        digest_frequency, digest_days) into their household row — but only
        when that user is the household's PRIMARY.

        The digest scheduler builds each household's cron from the HOUSEHOLD
        row (scheduler._schedule_household_digest), NOT the per-user row. The
        onboarding (/onboard/schedule) and settings (/settings/digest) forms
        write only the users table, so without this call a primary's chosen
        time/timezone never reaches the cron and the digest fires at the
        household's stale 'America/New_York' / '07:00' creation defaults.
        That's the 2026-05-29 "6 AM instead of 7 AM" bug — Rachel Watkins
        picked 7 AM America/Chicago, but her household stayed on the NY
        default, so her 07:00 cron fired at 7 AM ET = 6 AM CT.

        Invariant: a household's schedule mirrors its primary's schedule.
        Returns True if a household row was updated.
        """
        user = self.get_user(user_id)
        if not user:
            return False
        hh_id = user.get('household_id')
        if not hh_id:
            return False
        hh = self.fetch_household(hh_id)
        # Only the primary's schedule governs the shared household cron.
        if not hh or hh.get('primary_user_id') != user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE households
                      SET timezone = ?, digest_time = ?,
                          digest_frequency = ?, digest_days = ?
                    WHERE id = ?""",
                (
                    user.get('timezone') or 'America/New_York',
                    user.get('digest_time') or '07:00',
                    user.get('digest_frequency') or 'daily',
                    user.get('digest_days') or 'everyday',
                    hh_id,
                ),
            )
            return cursor.rowcount > 0

    def backfill_household_schedules(self):
        """Idempotent repair: align every household's schedule fields with
        its PRIMARY user's schedule fields.

        Fixes households created by create_user() with the placeholder
        'America/New_York' default whose primary later picked a different
        timezone/time in onboarding — that choice was written to the users
        table but never propagated to the household, so the cron fired at
        the wrong wall-clock time (the 2026-05-29 "6 AM instead of 7 AM"
        bug). Only rewrites rows that are actually out of sync, so it's a
        no-op on every boot after the first. Runs automatically at the end
        of _init_db() so existing deployments self-heal on the next boot.
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT h.id AS hh_id,
                       u.timezone AS u_tz, u.digest_time AS u_time,
                       u.digest_frequency AS u_freq, u.digest_days AS u_days,
                       h.timezone AS h_tz, h.digest_time AS h_time,
                       h.digest_frequency AS h_freq, h.digest_days AS h_days
                  FROM households h
                  JOIN users u ON u.id = h.primary_user_id
            """).fetchall()

            fixed = 0
            for r in rows:
                tz = r['u_tz'] or 'America/New_York'
                dt = r['u_time'] or '07:00'
                freq = r['u_freq'] or 'daily'
                days = r['u_days'] or 'everyday'
                if (tz == r['h_tz'] and dt == r['h_time']
                        and freq == r['h_freq'] and days == r['h_days']):
                    continue
                conn.execute(
                    """UPDATE households
                          SET timezone = ?, digest_time = ?,
                              digest_frequency = ?, digest_days = ?
                        WHERE id = ?""",
                    (tz, dt, freq, days, r['hh_id']),
                )
                fixed += 1

            if fixed:
                print(f"[DB Migration] Re-synced {fixed} household schedule(s) from primary user")

    def create_household_invite(self, household_id, inviter_user_id, partner_email,
                                partner_first_name):
        """Create an invite, auto-cancelling any prior pending invite for the same household.

        UPDATE (cancel-prior) + INSERT (new invite) share a single `_connection()`
        block on purpose — they execute in one implicit SQLite transaction so a
        crash between them can't leave a household with all invites cancelled but
        no replacement. Do NOT split into two `with` blocks.

        Returns the new invite as a dict.
        """
        invite_id = uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        expires_at = (datetime.utcnow() + timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')

        with self._connection() as conn:
            # Cancel any prior pending invite for this household
            conn.execute("""
                UPDATE household_invites
                   SET cancelled_at = CURRENT_TIMESTAMP
                 WHERE household_id = ?
                   AND accepted_at IS NULL
                   AND cancelled_at IS NULL
            """, (household_id,))

            conn.execute("""
                INSERT INTO household_invites (id, household_id, inviter_user_id,
                                               partner_email, partner_first_name,
                                               token, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (invite_id, household_id, inviter_user_id, partner_email,
                  partner_first_name, token, expires_at))

        return self.fetch_household_invite_by_token(token)

    def fetch_household_invite_by_token(self, token):
        """Return invite row by token, or None."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM household_invites WHERE token = ?", (token,)
            ).fetchone()
        return dict(row) if row else None

    def mark_household_invite_accepted(self, invite_id, accepted_user_id):
        """Mark invite as accepted. Returns True on success, False if the invite
        doesn't exist OR has already been accepted OR has been cancelled.

        The state guard (AND accepted_at IS NULL AND cancelled_at IS NULL) closes
        a race where a partner clicks an old invite link after the inviter sent
        a replacement.
        """
        with self._connection() as conn:
            cur = conn.execute("""
                UPDATE household_invites
                   SET accepted_at = CURRENT_TIMESTAMP,
                       accepted_user_id = ?
                 WHERE id = ?
                   AND accepted_at IS NULL
                   AND cancelled_at IS NULL
            """, (accepted_user_id, invite_id))
            return cur.rowcount > 0

    def normalize_school_names(self):
        """Idempotent migration: rewrite every children.school cell through
        normalize_school_name() so variant strings ("ECFS" / "Ethical
        Culture" / "ethical culture fieldston") collapse to one canonical
        name per institution. Rows already canonical are no-ops.

        Surfaced because Neha Ruch 2026-05-28 had Bodie's school as
        "Ethical Culture", Lyla's as "ECFS", and a stray third variant.
        The multi-kid same-school logic (SHARED-SCHOOL OVERRIDE prompt
        rule, lopsided check, A2 backfill-flagged, A3 sanity check) all
        group by exact school-string match — without normalization Neha's
        household looked like two unrelated single-kid families and got
        none of the routing improvements Lyla needed.

        Runs on every boot. Variant rows update; canonical rows skip.
        Failure is non-fatal — the migration loop catches per-row
        exceptions so one bad row doesn't block the rest.
        """
        try:
            from school_aliases import normalize_school_name
        except Exception as e:
            print(f"[DB Migration] school_aliases import failed: {e}")
            return

        rewrites = 0
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute("SELECT id, school FROM children WHERE school IS NOT NULL AND school != ''")
                rows = [dict(r) for r in cur.fetchall()]

            for row in rows:
                try:
                    original = row['school']
                    canonical = normalize_school_name(original)
                    if canonical and canonical != original:
                        with self._connection() as conn2:
                            cur2 = conn2.cursor()
                            cur2.execute(
                                "UPDATE children SET school = ? WHERE id = ?",
                                (canonical, row['id']),
                            )
                            conn2.commit()
                        rewrites += 1
                except Exception as e:
                    print(f"[DB Migration] normalize_school_names per-row "
                          f"failed for child={row.get('id')}: {e}")

            if rewrites:
                print(
                    f"[DB Migration] normalize_school_names rewrote "
                    f"{rewrites} children.school cells to canonical form"
                )
        except Exception as e:
            print(f"[DB Migration] normalize_school_names sweep failed (non-fatal): {e}")

    def backfill_households(self):
        """Idempotent backfill: every user without a household_id gets a
        1-person household. Also populates household_id on all per-user state
        tables for rows where it's still NULL.

        Safe to run multiple times; the WHERE household_id IS NULL guard means
        users that already have a household are left alone, and state-table
        rows that already have a household_id are not overwritten. This runs
        automatically at the end of _init_db() so existing deployments get
        backfilled on the next process boot.
        """
        state_tables = [
            'children', 'pending_events', 'action_items', 'digest_history',
            'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
            'digest_recipients', 'digest_parents', 'item_assignments',
            'kid_profiles', 'extracted_entities', 'learned_senders',
        ]

        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            users_without_household = conn.execute("""
                SELECT id, stripe_subscription_id, timezone, digest_time,
                       digest_frequency, digest_days, grandfathered, is_active
                  FROM users
                 WHERE household_id IS NULL
            """).fetchall()

            if users_without_household:
                print(f"[DB Migration] Backfilling {len(users_without_household)} users into 1-person households")

            for user in users_without_household:
                hh_id = uuid.uuid4().hex
                tier = 'grandfathered' if (user['grandfathered'] or 0) else 'individual'
                conn.execute("""
                    INSERT INTO households (id, primary_user_id, billing_tier,
                                            stripe_subscription_id, timezone, digest_time,
                                            digest_frequency, digest_days, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    hh_id, user['id'], tier,
                    user['stripe_subscription_id'],
                    user['timezone'] or 'America/New_York',
                    user['digest_time'] or '07:00',
                    user['digest_frequency'] or 'daily',
                    user['digest_days'] or 'everyday',
                    user['is_active'] if user['is_active'] is not None else 1,
                ))
                conn.execute(
                    "UPDATE users SET household_id = ?, role = 'primary' WHERE id = ?",
                    (hh_id, user['id'])
                )

            # Populate household_id on state tables for rows still missing it.
            # Each table has user_id; we join through users to inherit the
            # household_id the loop above (or a prior run) assigned.
            for table in state_tables:
                conn.execute(f"""
                    UPDATE {table}
                       SET household_id = (SELECT household_id FROM users WHERE users.id = {table}.user_id)
                     WHERE household_id IS NULL
                       AND user_id IS NOT NULL
                """)

            # Reconcile 1-person households whose tier/stripe_sub drifted from
            # the user's state. This matters because create_user now auto-creates
            # a household with billing_tier='individual', stripe_subscription_id=NULL.
            # If a user is then marked grandfathered, or a stripe_subscription_id
            # is filled in directly, the household row should track that. Only
            # touch SOLO households (size = 1) so we never overwrite a paired
            # tier or sub_id with primary-only data.
            conn.row_factory = sqlite3.Row
            solo_to_fix = conn.execute("""
                SELECT u.id AS user_id, u.household_id, u.grandfathered,
                       u.stripe_subscription_id AS user_sub,
                       h.billing_tier AS hh_tier,
                       h.stripe_subscription_id AS hh_sub,
                       (SELECT COUNT(*) FROM users u2
                         WHERE u2.household_id = u.household_id
                           AND (u2.is_active IS NULL OR u2.is_active = 1)) AS member_count
                  FROM users u
                  JOIN households h ON h.id = u.household_id
                 WHERE u.household_id IS NOT NULL
                   AND u.role = 'primary'
            """).fetchall()
            for row in solo_to_fix:
                if row['member_count'] != 1:
                    continue  # don't touch paired households
                desired_tier = 'grandfathered' if (row['grandfathered'] or 0) else row['hh_tier']
                # Only promote individual → grandfathered automatically.
                # Never demote household → individual here.
                if row['hh_tier'] == 'individual' and desired_tier == 'grandfathered':
                    conn.execute(
                        "UPDATE households SET billing_tier = 'grandfathered' WHERE id = ?",
                        (row['household_id'],),
                    )
                # Mirror the user's stripe_subscription_id when the household
                # row is still NULL (the common case immediately after a
                # /billing/success that bypassed this reconciliation).
                if row['hh_sub'] is None and row['user_sub'] is not None:
                    conn.execute(
                        "UPDATE households SET stripe_subscription_id = ? WHERE id = ?",
                        (row['user_sub'], row['household_id']),
                    )

    def count_household_members(self, household_id):
        """Count active members of a household."""
        with self._connection() as conn:
            row = conn.execute("""
                SELECT COUNT(*) AS c FROM users
                 WHERE household_id = ?
                   AND (is_active IS NULL OR is_active = 1)
            """, (household_id,)).fetchone()
        return row[0] if row else 0

    def fetch_active_users_for_household(self, household_id):
        """Return all active (is_active=1) users belonging to a household.

        Sorted primary-first, then by creation time, so the inviter is always [0].
        """
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT * FROM users
                 WHERE household_id = ?
                   AND (is_active IS NULL OR is_active = 1)
                 ORDER BY (role = 'primary') DESC, created_at ASC
            """, (household_id,)).fetchall()
        return [dict(r) for r in rows]

    def household_is_onboarded(self, household_id) -> bool:
        """True if a household is provably set up and should be scheduled.

        Returns True when EITHER:
          (a) any active member has onboarding_complete = 1 AND at least one
              active member has a user_tokens row (a connected inbox), OR
          (b) the household has at least one prior digest_history row
              (a digest was actually sent + delivered at some point),
              keyed by household_id OR by any active member's user_id.

        Why the tokens half of (a) (2026-07-31, email-first signup): once an
        account can exist BEFORE Gmail is connected, onboarding_complete alone
        stops meaning "there is an inbox to scan". A half-finished account with
        kids + a schedule but no tokens would otherwise be scheduled, fail on
        "No OAuth tokens found", and get treated as a re-auth episode: founder
        alert plus a "reconnect your Gmail" email to someone who never
        connected one. This is the ONE seam that keeps those accounts out of
        the digest machinery, so it is deliberately checked here rather than at
        each of the five call sites.

        Why (b) still stands alone, ahead of tokens: a long-time customer whose
        tokens were revoked or deleted must stay SCHEDULED so she hits the
        re-auth pause and gets the rescue email. Gating her on tokens would
        silently un-schedule her instead of pausing her, which disables the
        rescue for a paying customer. A prior send outranks everything.

        Why (b): the only place that sets onboarding_complete is the
        /onboard/schedule POST. A user can be delivered a real digest via a
        non-form path ('direct'/admin/code-test send) that never touches the
        flag, so a provably-served user can sit at onboarding_complete=0 and
        the legacy primary-only gate silently skips them forever (the
        carraway.heather case, 2026-06 audit). A prior successful send is
        irrefutable proof the account is set up, so we honor it.

        Why (a) spans all members, not just the primary: the legacy gate keyed
        only on the primary, so a paired partner who onboarded got nothing if
        the primary's flag was stale. ANY onboarded member means the household
        is real.

        Pure read; never mutates. Safe to call on every scheduler pass.
        """
        if not household_id:
            return False
        members = self.fetch_active_users_for_household(household_id)
        if not members:
            # No ACTIVE member -> never schedule, even if a prior digest exists
            # (a churned customer must not be re-scheduled off old household-keyed
            # history). This makes the prior-digest clause below respect is_active.
            return False
        member_ids = [m['id'] for m in members if m.get('id')]
        if (any(m.get('onboarding_complete') for m in members)
                and self._any_member_has_tokens(member_ids)):
            return True
        with self._connection() as conn:
            cur = conn.cursor()
            # (1) household-keyed history (multi-account era rows)
            row = cur.execute(
                "SELECT 1 FROM digest_history WHERE household_id = ? LIMIT 1",
                (household_id,),
            ).fetchone()
            if row:
                return True
            # (2) member-keyed history (pre-multi-account rows have a NULL
            #     household_id but carry the user_id). Provable past send.
            if member_ids:
                placeholders = ",".join("?" for _ in member_ids)
                row = cur.execute(
                    f"SELECT 1 FROM digest_history WHERE user_id IN ({placeholders}) LIMIT 1",
                    member_ids,
                ).fetchone()
                if row:
                    return True
        return False

    def _any_member_has_tokens(self, member_ids) -> bool:
        """True if any of these user_ids has a user_tokens row (i.e. an inbox
        was connected at some point). Says nothing about whether the tokens
        still WORK — a revoked-but-present row is deliberately still a yes, so
        a live customer whose Google access lapsed keeps getting scheduled and
        reaches the re-auth pause instead of vanishing from the scheduler.
        Pure read; never raises on an empty list."""
        if not member_ids:
            return False
        with self._connection() as conn:
            placeholders = ",".join("?" for _ in member_ids)
            row = conn.execute(
                f"SELECT 1 FROM user_tokens WHERE user_id IN ({placeholders}) LIMIT 1",
                member_ids,
            ).fetchone()
        return row is not None

    def fetch_household_recipients(self, household_id):
        """Return all delivery targets for a household digest.

        Combines household members' own emails + every row in digest_recipients
        keyed to this household. Deduplicates by email (case-insensitive).
        Returns list of dicts with keys: email, display_name.

        Note: the digest_recipients column is `name`, aliased here to
        `display_name` to match the household-recipient contract callers expect.
        """
        seen = {}
        members = self.fetch_active_users_for_household(household_id)
        for m in members:
            key = (m['email'] or '').strip().lower()
            if key and key not in seen:
                seen[key] = {'email': m['email'], 'display_name': m.get('display_name') or ''}
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT email, name AS display_name
                  FROM digest_recipients
                 WHERE household_id = ?
                   AND (is_active IS NULL OR is_active = 1)
            """, (household_id,)).fetchall()
        for r in rows:
            key = (r['email'] or '').strip().lower()
            if key and key not in seen:
                seen[key] = {'email': r['email'], 'display_name': r['display_name'] or ''}
        return list(seen.values())

    # ============ RADAR ENTITY STORE CRUD (Phase 0 rebuild) ============

    def _deserialize_radar_item(self, row: dict) -> dict:
        """Deserialize JSON columns on a radar_items row."""
        item_id = row.get('item_id', '<unknown>')
        for col in ('kids', 'facets', 'change_log'):
            val = row.get(col)
            if isinstance(val, str):
                try:
                    row[col] = json.loads(val)
                except (ValueError, TypeError):
                    print(f"[radar] bad JSON in {col} for {item_id}")
                    row[col] = None
        row.setdefault('description', None)
        row.setdefault('change_log', None)
        row.setdefault('org', None)
        return row

    def add_radar_item(self, item_id: str, user_id: str, kind: str, title: str,
                       household_id: str = None, date: str = None, time: str = None,
                       end_date: str = None, kids: list = None, facets: list = None,
                       status: str = 'active', status_reason: str = None,
                       category: str = None, description: str = None,
                       org: str = None) -> str:
        """Insert a new radar item. Returns item_id."""
        kids_json = json.dumps(kids) if kids is not None else None
        facets_json = json.dumps(facets) if facets is not None else None
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO radar_items
                    (item_id, household_id, user_id, kind, title, date, time,
                     end_date, kids, facets, status, status_reason, category,
                     description, org)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (item_id, household_id, user_id, kind, title, date, time,
                  end_date, kids_json, facets_json, status, status_reason,
                  category, description, org))
        return item_id

    def get_radar_item(self, item_id: str) -> Optional[Dict]:
        """Return a single radar_item by id, or None if not found."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM radar_items WHERE item_id = ?", (item_id,)
            ).fetchone()
        if row is None:
            return None
        return self._deserialize_radar_item(dict(row))

    def get_radar_items_for_user(self, user_id: str,
                                 status: str = None) -> List[Dict]:
        """Return radar_items for a user, optionally filtered by status."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM radar_items WHERE user_id = ? AND status = ? "
                    "ORDER BY created_at DESC, rowid DESC",
                    (user_id, status)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM radar_items WHERE user_id = ? "
                    "ORDER BY created_at DESC, rowid DESC",
                    (user_id,)
                ).fetchall()
        return [self._deserialize_radar_item(dict(r)) for r in rows]

    def update_radar_item_status(self, item_id: str, status: str,
                                 reason: str = None) -> None:
        """Update the status (and optional reason) of a radar item, bumping updated_at."""
        with self._connection() as conn:
            conn.execute(
                """UPDATE radar_items
                      SET status = ?, status_reason = ?,
                          updated_at = CURRENT_TIMESTAMP
                    WHERE item_id = ?""",
                (status, reason, item_id)
            )

    def update_radar_item_fields(self, item_id: str, title: str = None,
                                 date: str = None, time: str = None,
                                 end_date: str = None, kids: list = None,
                                 facets: list = None, kind: str = None,
                                 description: str = None, org: str = None,
                                 change_log_entries: list = None) -> None:
        """Update mutable fields on a radar item (resolver updates). Bumps updated_at.
        Only non-None arguments are applied.

        ``change_log_entries`` is APPENDED to the item's existing change_log
        (read-modify-write under the same connection) — never overwritten, so
        the change trail accumulates across runs. Each entry is a dict
        ({field, from, to, source_obs, at}); supersession + change-surfacing,
        2026-06-13."""
        updates = {}
        if title is not None:
            updates['title'] = title
        if date is not None:
            updates['date'] = date
        if time is not None:
            updates['time'] = time
        if end_date is not None:
            updates['end_date'] = end_date
        if kind is not None:
            updates['kind'] = kind
        if description is not None:
            updates['description'] = description
        if org is not None:
            updates['org'] = org
        if kids is not None:
            updates['kids'] = json.dumps(kids)
        if facets is not None:
            updates['facets'] = json.dumps(facets)
        if not updates and not change_log_entries:
            return
        with self._connection() as conn:
            if change_log_entries:
                row = conn.execute(
                    "SELECT change_log FROM radar_items WHERE item_id = ?",
                    (item_id,)
                ).fetchone()
                existing = []
                if row and row[0]:
                    try:
                        existing = json.loads(row[0]) or []
                    except (ValueError, TypeError):
                        existing = []
                if not isinstance(existing, list):
                    existing = []
                existing.extend(change_log_entries)
                updates['change_log'] = json.dumps(existing)
            set_clause = ', '.join(f"{k} = ?" for k in updates)
            values = list(updates.values()) + [item_id]
            conn.execute(
                f"UPDATE radar_items SET {set_clause}, updated_at = CURRENT_TIMESTAMP "
                f"WHERE item_id = ?",
                values
            )

    # ---- observations ----

    def _deserialize_observation(self, row: dict) -> dict:
        """Deserialize JSON columns on an observations row."""
        obs_id = row.get('obs_id', '<unknown>')
        for col in ('extracted', 'spans'):
            val = row.get(col)
            if isinstance(val, str):
                try:
                    row[col] = json.loads(val)
                except (ValueError, TypeError):
                    print(f"[radar] bad JSON in {col} for {obs_id}")
                    row[col] = None
        return row

    def add_observation(self, obs_id: str, user_id: str, source_email_id: str,
                        doc_ref: str, extracted, spans,
                        parse_version: int) -> str:
        """Insert an immutable observation record. Returns obs_id."""
        extracted_json = json.dumps(extracted) if extracted is not None else None
        spans_json = json.dumps(spans) if spans is not None else None
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO observations
                    (obs_id, user_id, source_email_id, doc_ref, extracted, spans, parse_version)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (obs_id, user_id, source_email_id, doc_ref,
                  extracted_json, spans_json, parse_version))
        return obs_id

    def get_observations_for_user(self, user_id: str) -> List[Dict]:
        """Return all observations for a user, newest first."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM observations WHERE user_id = ? ORDER BY created_at DESC, rowid DESC",
                (user_id,)
            ).fetchall()
        return [self._deserialize_observation(dict(r)) for r in rows]

    # ---- obs_links ----

    def add_obs_link(self, link_id: str, obs_id: str, item_id: str,
                     decision: str, confidence: float = None,
                     decided_by: str = None, guard_verdict: str = None) -> str:
        """Insert an obs → item link record. Returns link_id."""
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO obs_links
                    (link_id, obs_id, item_id, decision, confidence, decided_by, guard_verdict)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (link_id, obs_id, item_id, decision, confidence, decided_by, guard_verdict))
        return link_id

    def get_obs_links_for_item(self, item_id: str) -> List[Dict]:
        """Return all obs_links for a given radar item, newest first."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM obs_links WHERE item_id = ? ORDER BY created_at DESC, rowid DESC",
                (item_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_source_ids_for_radar_items(self, item_ids) -> Dict[str, set]:
        """item_id -> set of source_email_ids of the observations linked to
        that radar item (via obs_links). Used by radar_comparator's
        source-overlap coverage pass: a shipped digest item whose source
        email fed a radar item is COVERED even when the rebuilt engine
        renamed or consolidated it. Bounded: one indexed JOIN per 400-id
        chunk; empty/None ids skipped."""
        out: Dict[str, set] = {}
        ids = [str(i) for i in (item_ids or []) if i]
        if not ids:
            return out
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            for start in range(0, len(ids), 400):
                chunk = ids[start:start + 400]
                placeholders = ','.join('?' * len(chunk))
                rows = conn.execute(
                    f"""SELECT l.item_id, o.source_email_id
                          FROM obs_links l
                          JOIN observations o ON o.obs_id = l.obs_id
                         WHERE l.item_id IN ({placeholders})
                           AND o.source_email_id IS NOT NULL
                           AND o.source_email_id != ''""",
                    chunk,
                ).fetchall()
                for r in rows:
                    out.setdefault(r['item_id'], set()).add(
                        r['source_email_id'])
        return out

    # ---- legacy status mirror (radar_resolver.sync_status_from_legacy) ----

    def get_legacy_rows_for_source_email(self, user_id: str,
                                         source_email_id: str) -> List[Dict]:
        """Read-only view of the legacy rows (pending_events + action_items)
        tied to one source email, with a single 'retired' flag meaning the
        user has removed the row from their digest (dismissed/hidden, or done
        for actions). Used by radar_resolver to mirror verbs from the old
        digest onto radar items during the side-by-side period.
        Note: pending_events.confirmed (added to calendar) is NOT retirement —
        a calendared event should still be on the radar."""
        out: List[Dict] = []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT title,
                          (dismissed_at IS NOT NULL OR hidden_at IS NOT NULL)
                              AS retired
                     FROM pending_events
                    WHERE user_id = ? AND source_email_id = ?""",
                (user_id, source_email_id)
            ).fetchall()
            for r in rows:
                out.append({'table': 'pending_events', 'title': r['title'],
                            'retired': bool(r['retired'])})
            rows = conn.execute(
                """SELECT task AS title,
                          (dismissed_at IS NOT NULL OR hidden_at IS NOT NULL
                           OR done = 1) AS retired
                     FROM action_items
                    WHERE user_id = ? AND source_email_id = ?""",
                (user_id, source_email_id)
            ).fetchall()
            for r in rows:
                out.append({'table': 'action_items', 'title': r['title'],
                            'retired': bool(r['retired'])})
        return out

    # ---- capture_log ----

    # Keep ~30 days of scan verdicts per user. capture_log is a diagnostic
    # feed for the recall drop-review net (recall_review.review_drops), not a
    # permanent record, so it's bounded by row count per user to stay cheap on
    # the single SQLite writer. Mirrors RADAR_SNAPSHOTS_KEEP_PER_USER. A busy
    # inbox sees ~50-150 emails/day; 3000 rows covers roughly a month with
    # headroom while keeping the table small.
    CAPTURE_LOG_KEEP_PER_USER = 3000

    def _prune_capture_log(self, conn, user_id: str) -> None:
        """Delete all but the newest CAPTURE_LOG_KEEP_PER_USER rows for a user.
        Caller supplies an open connection so this runs in the same
        transaction as the insert (one writer lock, not two)."""
        conn.execute("""
            DELETE FROM capture_log
             WHERE user_id = ?
               AND log_id NOT IN (
                   SELECT log_id FROM capture_log
                    WHERE user_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?)
        """, (user_id, user_id, self.CAPTURE_LOG_KEEP_PER_USER))

    def log_capture(self, log_id: str, user_id: str, gmail_id: str,
                    sender: str, subject: str, verdict: str,
                    tier: str = None, reason: str = None) -> str:
        """Append a capture-or-drop log entry, then prune to the per-user
        window. Returns log_id."""
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO capture_log
                    (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason))
            self._prune_capture_log(conn, user_id)
        return log_id

    def log_captures_batch(self, rows: List[tuple]) -> int:
        """Append many capture_log entries in ONE transaction (single writer
        lock for a whole scan), then prune per affected user. Each row is the
        positional tuple
            (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason)
        matching log_capture's signature. Returns the number of rows inserted.

        Used by the scanner's end-of-scan flush so per-email logging never adds
        latency to the hot classification path."""
        rows = [r for r in (rows or []) if r]
        if not rows:
            return 0
        with self._connection() as conn:
            conn.executemany("""
                INSERT INTO capture_log
                    (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, rows)
            for user_id in {r[1] for r in rows if r[1]}:
                self._prune_capture_log(conn, user_id)
        return len(rows)

    # ---- scan_dispositions (B1 phase 0) ----

    def log_scan_dispositions_batch(self, rows: List[tuple]) -> int:
        """APPEND-ONLY batch insert into scan_dispositions. Each row is the
        positional tuple
            (user_id, gmail_id, disposition, reason, tier, sender, subject)
        No upsert and no unique constraint on (user_id, gmail_id) by design
        (B1 amendment B): the scanner's per-scan verdict dict is rebuilt every
        scan, so an upsert would overwrite the ORIGINAL drop reason; readers
        take newest/oldest at query time instead. The 90-day prune piggybacks
        here (same transaction, one writer lock). Returns rows inserted."""
        rows = [r for r in (rows or []) if r]
        if not rows:
            return 0
        with self._connection() as conn:
            conn.executemany("""
                INSERT INTO scan_dispositions
                    (user_id, gmail_id, disposition, reason, tier, sender, subject)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, rows)
            for user_id in {r[0] for r in rows if r[0]}:
                conn.execute(
                    "DELETE FROM scan_dispositions "
                    "WHERE user_id = ? AND scanned_at < datetime('now', '-90 days')",
                    (user_id,))
        return len(rows)

    def get_max_fetch_truncations_since(self, hours: int = 24) -> List[Dict]:
        """scan_dispositions rows where the daily scan overran the cap,
        newest first. `tier` carries the list_total as a string (see
        smart_scanner._write_truncation_disposition) -- the tripwire caller
        casts it to compare against the live MAX_FETCH. Read-only, feeds the
        morning report's truncation-ceiling section."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT user_id, gmail_id, scanned_at, tier "
                "FROM scan_dispositions "
                "WHERE disposition = 'truncated' AND reason = 'max_fetch' "
                "AND scanned_at >= datetime('now', ?) "
                "ORDER BY scanned_at DESC",
                (f'-{int(hours)} hours',)).fetchall()
        return [dict(r) for r in rows]

    def get_scan_dispositions_for_window(self, user_id: str, start_date: str,
                                         end_date: str) -> List[Dict]:
        """B1 phase 2b (census grader) — ONE user's scan_dispositions rows
        scanned in [start_date, end_date), end-EXCLUSIVE at midnight (the
        sim/census window contract). scanned_at is the CURRENT_TIMESTAMP
        'YYYY-MM-DD HH:MM:SS' form, so plain string comparison against a
        'YYYY-MM-DD' bound is exact. Includes the gmail_id-NULL
        disposition='truncated' rows — the census grader's window_truncated
        signal. The table is APPEND-ONLY: callers dedupe per gmail_id
        themselves (newest wins). Read-only."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM scan_dispositions
                    WHERE user_id = ?
                      AND scanned_at >= ? AND scanned_at < ?
                 ORDER BY id""",
                (user_id, start_date, end_date)).fetchall()
        return [dict(r) for r in rows]

    # ---- render_manifests (B1 phase 1) ----

    def insert_render_manifest(self, user_id: str, status: str,
                               digest_history_id=None, local_date: str = None,
                               rows_json: str = None, state_json: str = None,
                               html_row_count: int = 0,
                               manifest_row_count: int = 0,
                               dropped_after_emit: int = 0,
                               untraced_rows: int = 0,
                               conservation_ok: int = None,
                               op_row_count: int = None,
                               tray_json: str = None):
        """One render_manifests row per send attempt (status 'sent' | 'held').
        Returns the new row id.

        op_row_count / tray_json (B1 phase 2a) both default None so every
        existing caller and every already-written row keeps its meaning:
        NULL = "this send predates the column", never 0."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO render_manifests
                       (user_id, status, digest_history_id, local_date,
                        rows_json, state_json, html_row_count,
                        manifest_row_count, dropped_after_emit,
                        untraced_rows, conservation_ok, op_row_count,
                        tray_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, status, digest_history_id, local_date,
                 rows_json, state_json, html_row_count, manifest_row_count,
                 dropped_after_emit, untraced_rows, conservation_ok,
                 op_row_count, tray_json))
            new_id = cursor.lastrowid
            conn.commit()
            return new_id

    def get_recent_render_manifests(self, limit: int = 30) -> List[Dict]:
        """Newest render_manifests rows across all users, for the read-only
        /admin/manifest/status endpoint. Deliberately excludes rows_json /
        state_json (bulk payloads) — counts + status only."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT rm.id, rm.user_id, u.email AS user_email,
                          rm.digest_history_id, rm.sent_at, rm.local_date,
                          rm.html_row_count, rm.manifest_row_count,
                          rm.dropped_after_emit, rm.untraced_rows,
                          rm.conservation_ok, rm.op_row_count, rm.status
                     FROM render_manifests rm
                LEFT JOIN users u ON u.id = rm.user_id
                 ORDER BY rm.id DESC LIMIT ?""",
                (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def get_render_manifests_for_window(self, user_id: str, start_date: str,
                                        end_date: str) -> List[Dict]:
        """B1 phase 2b (census grader) — ONE user's render_manifests rows
        whose local calendar day falls in [start_date, end_date),
        end-EXCLUSIVE (the sim/census window contract). INCLUDES rows_json /
        state_json / tray_json: the census grader needs the delivered rows
        themselves, which get_recent_render_manifests deliberately excludes
        (and that reader is not user-scoped). local_date is the send's own
        local day; rows that predate the column fall back to date(sent_at).
        Read-only."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM render_manifests
                    WHERE user_id = ?
                      AND COALESCE(local_date, date(sent_at)) >= ?
                      AND COALESCE(local_date, date(sent_at)) < ?
                 ORDER BY id""",
                (user_id, start_date, end_date)).fetchall()
        return [dict(r) for r in rows]

    # ---- census_bodies (B1 phase 2a) ----

    # Per-row cap = the parser's own max_body_length. A stored body must never
    # be LONGER than what the parser read, or the grader judges text
    # production never saw.
    CENSUS_BODY_CHARS_CAP = 12000
    # Retention: 28-day census window + 14 days of grading slack.
    CENSUS_BODY_RETENTION_DAYS = 42
    # Total byte budget across ALL users. Above it, writes are REFUSED and
    # logged loudly rather than quietly filling the 1 GB Render disk. 120 MB
    # is ~12% of the disk and ~3x the worst-case 42-day projection for the
    # three consented accounts (~40 MB with page overhead).
    CENSUS_BODY_BYTES_BUDGET = 120 * 1024 * 1024

    def census_bodies_bytes(self) -> int:
        """Total stored body bytes. Cheap enough to check on every write
        batch (one SUM over a table bounded at a few thousand rows)."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(body)), 0) FROM census_bodies"
                ).fetchone()
            return int((row or [0])[0] or 0)
        except Exception:
            # Fail CLOSED on the budget check: an unreadable size must not
            # license an unbounded write.
            return self.CENSUS_BODY_BYTES_BUDGET

    def log_census_bodies_batch(self, rows: List[tuple]) -> int:
        """B1 phase 2a — store the parser-ready body of captured emails.

        Each row is the positional tuple
            (user_id, gmail_id, sent_at, subject, sender, body, truncated)

        Three guards, all here so no caller can skip one:
          1. Per-row cap at CENSUS_BODY_CHARS_CAP.
          2. Prune older than CENSUS_BODY_RETENTION_DAYS on the write path,
             same idiom as log_scan_dispositions_batch's 90-day prune.
          3. Total byte budget — over it the batch is REFUSED with a loud
             log and 0 returned. Refusing is the correct failure: a full
             disk takes the whole product down, a missing corpus week only
             degrades a measurement.

        UPSERT (not append-only, unlike scan_dispositions): the body is the
        text of ONE email, so a re-scan of the same gmail_id is the same
        fact, not a second verdict. Returns rows written."""
        rows = [r for r in (rows or []) if r and r[0] and r[1]]
        if not rows:
            return 0
        used = self.census_bodies_bytes()
        if used >= self.CENSUS_BODY_BYTES_BUDGET:
            print(f"[census-bodies] REFUSED {len(rows)} row(s): stored "
                  f"{used} bytes is at/over the "
                  f"{self.CENSUS_BODY_BYTES_BUDGET}-byte budget. Nothing "
                  f"was written. Prune or raise the budget.")
            return 0
        prepared = []
        for (user_id, gmail_id, sent_at, subject, sender, body,
             truncated) in rows:
            b = (body or '')[:self.CENSUS_BODY_CHARS_CAP]
            prepared.append((str(user_id), str(gmail_id),
                             (sent_at or None), (subject or None),
                             (sender or None), b, len(b),
                             1 if truncated else 0))
        with self._connection() as conn:
            conn.executemany("""
                INSERT INTO census_bodies
                    (user_id, gmail_id, sent_at, subject, sender, body,
                     body_chars, parser_truncated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, gmail_id) DO UPDATE SET
                    captured_at = CURRENT_TIMESTAMP,
                    sent_at = excluded.sent_at,
                    subject = excluded.subject,
                    sender = excluded.sender,
                    body = excluded.body,
                    body_chars = excluded.body_chars,
                    parser_truncated = excluded.parser_truncated
            """, prepared)
            conn.execute(
                "DELETE FROM census_bodies WHERE captured_at < "
                "datetime('now', ?)",
                (f'-{int(self.CENSUS_BODY_RETENTION_DAYS)} days',))
        return len(prepared)

    def get_census_bodies(self, user_id: str, gmail_ids=None) -> Dict:
        """{gmail_id: row dict} for one user, optionally narrowed to a set of
        gmail_ids. Read-only; the grader's stored-body side."""
        ids = [str(g) for g in (gmail_ids or []) if g]
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            if ids:
                out = {}
                for i in range(0, len(ids), 400):
                    chunk = ids[i:i + 400]
                    q = ('SELECT * FROM census_bodies WHERE user_id = ? '
                         'AND gmail_id IN (%s)'
                         % ','.join('?' * len(chunk)))
                    for r in conn.execute(q, [user_id] + chunk).fetchall():
                        out[r['gmail_id']] = dict(r)
                return out
            rows = conn.execute(
                'SELECT * FROM census_bodies WHERE user_id = ?',
                (user_id,)).fetchall()
        return {r['gmail_id']: dict(r) for r in rows}

    def get_dropped_capture_log_since(self, hours: int = 24,
                                      limit: int = 2000) -> List[Dict]:
        """Every DROPPED capture_log row across ALL users in the last `hours`,
        newest first. Feeds the morning report's SCHOOL-SHAPED DROPS watchdog,
        which filters these to school-looking drops so no such drop stays
        invisible for more than a day. Read-only; caller does the school-context
        filtering (recall_review.flag_drop). Bounded by `limit`."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM capture_log "
                "WHERE verdict = 'dropped' "
                "AND created_at >= datetime('now', ?) "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (f'-{int(hours)} hours', limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_capture_log_sender_domains(self, user_id: str) -> set:
        """Every distinct sender DOMAIN that appears in this user's capture_log
        (any verdict, over the retained window). The scanner uses this as the
        'have we ever seen this sender' set for the Tier 6/6.5 first-contact
        guard: a domain absent here has zero prior scan history for the user and
        must be routed to the AI once (never dropped pre-AI on a promo signal).

        capture_log stores the full `sender` string, not a domain column, so we
        pull distinct senders and reduce them to domains via sender_utils. The
        table is pruned to ~30 days, so 'zero history' is scoped to that window —
        which matches the intent: a September first-touch from a new-school
        sender has nothing here even if the school mailed once last spring."""
        try:
            from sender_utils import extract_domain
        except Exception:
            return set()
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT sender FROM capture_log WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        out = set()
        for r in rows:
            d = extract_domain((r[0] or ''))
            if d:
                out.add(d)
        return out

    def get_capture_log_for_user(self, user_id: str, verdict: str = None,
                                 limit: int = 200) -> List[Dict]:
        """Return capture log rows for a user, newest first.
        Optionally filter by verdict; limit defaults to 200."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            if verdict is not None:
                rows = conn.execute(
                    "SELECT * FROM capture_log WHERE user_id = ? AND verdict = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (user_id, verdict, limit)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM capture_log WHERE user_id = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (user_id, limit)
                ).fetchall()
        return [dict(r) for r in rows]

    # ---- detected_camps (inbox-based camp detection) ----

    def get_scanner_seen_mail(self, user_id: str, limit: int = 2000) -> List[Dict]:
        """Every email the scanner has SEEN for this user — captured OR dropped —
        as [{gmail_id, sender, subject, date}], deduped by gmail_id. Unions
        processed_emails (what we ingested) with capture_log (every verdict,
        including drops). This is the source camp_detection reads: a camp's mail
        that got DROPPED still tells us the family is enrolled there.

        Read-only. Fail-open to []. Newest-ish first is not guaranteed (dedup by
        id only); callers fold by domain, so order doesn't matter."""
        if not user_id:
            return []
        seen = set()
        out: List[Dict] = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                # processed_emails (ingested).
                for r in conn.execute(
                    "SELECT email_id AS gid, COALESCE(sender,'') AS sender, "
                    "COALESCE(subject,'') AS subject, processed_at AS date "
                    "FROM processed_emails WHERE user_id = ? "
                    "ORDER BY processed_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall():
                    gid = r['gid']
                    if not gid or gid in seen:
                        continue
                    seen.add(gid)
                    out.append({'gmail_id': gid, 'sender': r['sender'],
                                'subject': r['subject'], 'date': r['date']})
                # capture_log (all verdicts — recovers dropped camp mail).
                for r in conn.execute(
                    "SELECT gmail_id AS gid, COALESCE(sender,'') AS sender, "
                    "COALESCE(subject,'') AS subject, created_at AS date "
                    "FROM capture_log WHERE user_id = ? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall():
                    gid = r['gid']
                    if not gid or gid in seen:
                        continue
                    seen.add(gid)
                    out.append({'gmail_id': gid, 'sender': r['sender'],
                                'subject': r['subject'], 'date': r['date']})
        except Exception as e:
            print(f"[DB] get_scanner_seen_mail failed: {e}")
            return []
        return out

    def upsert_detected_camp(self, user_id: str, domain: str,
                             camp_name: str = None, confidence: float = None,
                             signals: str = None, email_count: int = None,
                             first_seen=None, last_seen=None) -> None:
        """Insert or refresh a detected camp row keyed on (user_id, domain).
        Idempotent. Preserves dismissed_at — a re-detection does NOT un-dismiss a
        camp the founder/user has parked. Fail-soft (logs, never raises)."""
        if not user_id or not domain:
            return
        domain = domain.strip().lower()
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT 1 FROM detected_camps WHERE user_id = ? AND domain = ?",
                    (user_id, domain))
                exists = cur.fetchone() is not None
                if exists:
                    cur.execute(
                        "UPDATE detected_camps SET "
                        "camp_name = COALESCE(?, camp_name), "
                        "confidence = COALESCE(?, confidence), "
                        "signals = COALESCE(?, signals), "
                        "email_count = COALESCE(?, email_count), "
                        "first_seen = COALESCE(?, first_seen), "
                        "last_seen = COALESCE(?, last_seen) "
                        "WHERE user_id = ? AND domain = ?",
                        (camp_name, confidence, signals, email_count,
                         first_seen, last_seen, user_id, domain))
                else:
                    cur.execute(
                        "INSERT INTO detected_camps "
                        "(user_id, domain, camp_name, confidence, signals, "
                        " email_count, first_seen, last_seen) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (user_id, domain, camp_name, confidence, signals,
                         email_count or 0, first_seen, last_seen))
                conn.commit()
        except Exception as e:
            print(f"[DB] upsert_detected_camp failed: {e}")

    def get_detected_camps(self, user_id: str,
                           include_dismissed: bool = False) -> List[Dict]:
        """Detected camps for a user, highest-confidence first. Excludes
        dismissed rows by default (so a dismissed camp never drives force-include
        again); include_dismissed=True returns the full audit trail."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                q = ("SELECT * FROM detected_camps WHERE user_id = ? "
                     + ("" if include_dismissed else "AND dismissed_at IS NULL ")
                     + "ORDER BY confidence DESC, domain ASC")
                rows = conn.execute(q, (user_id,)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] get_detected_camps failed: {e}")
            return []

    def get_detected_camp_domains(self, user_id: str) -> set:
        """The set of ACTIVE (non-dismissed) detected camp domains for a user —
        what the scanner force-include tier consults. Fail-open to empty set."""
        return {r['domain'] for r in self.get_detected_camps(user_id)
                if r.get('domain')}

    def dismiss_detected_camp(self, user_id: str, domain: str) -> None:
        """Soft-dismiss a detected camp (sets dismissed_at). Never deletes —
        keeps the audit trail and lets the founder see what was parked."""
        if not user_id or not domain:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE detected_camps SET dismissed_at = ? "
                    "WHERE user_id = ? AND domain = ?",
                    (datetime.now(), user_id, domain.strip().lower()))
                conn.commit()
        except Exception as e:
            print(f"[DB] dismiss_detected_camp failed: {e}")

    def camp_unhide_sweep(self, camp_roots, today_iso: str,
                          execute: bool = False) -> Dict:
        """FIX 2 (2026-07-08). Find pending_events + action_items hidden as
        marketing_sender whose sending domain matches one of the camp-platform
        registrable ROOTS (camp_roots — pass attribution_rules._CAMP_PLATFORM_
        ROOTS) AND whose date/deadline is TODAY-or-future, then (when execute)
        un-hide them (hidden_at=NULL, hidden_reason=NULL, user_unhidden_at=now).

        These are exactly the rows the FIX-1 exemption would never have hidden —
        real camp logistics silently buried by the marketing subdomain heuristic.
        Past-dated items stay buried (no value in resurfacing a bus time from
        last week). Action items with a NULL deadline are treated as still-open
        (kept) — a no-deadline camp to-do isn't past.

        Events carry source_sender directly; action_items don't, so their sender
        is resolved via a join to processed_emails on (source_email_id, user_id).

        Returns {'events': [...], 'actions': [...], 'per_user': {...},
        'executed': bool}. DRY by default: execute=False mutates NOTHING."""
        roots = {(r or '').lower().strip() for r in (camp_roots or set()) if r}
        today = (today_iso or '')[:10]
        out = {'events': [], 'actions': [], 'per_user': {},
               'executed': bool(execute)}
        if not roots or not today:
            return out

        def _root_of(sender):
            import re as _re
            m = _re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
            if not m:
                return ''
            dom = m.group(1).rstrip('.>')
            parts = dom.split('.')
            return '.'.join(parts[-2:]) if len(parts) >= 2 else dom

        def _bump(uid, title):
            u = out['per_user'].setdefault(
                uid, {'count': 0, 'titles': []})
            u['count'] += 1
            if len(u['titles']) < 25:
                u['titles'].append(title)

        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                # Events: source_sender inline. Future-or-today start_time.
                ev_rows = conn.execute(
                    "SELECT event_id, user_id, title, source_sender, start_time "
                    "FROM pending_events "
                    "WHERE hidden_reason = 'marketing_sender' "
                    "AND source_sender IS NOT NULL "
                    "AND substr(COALESCE(start_time,''),1,10) >= ?",
                    (today,)).fetchall()
                for r in ev_rows:
                    if _root_of(r['source_sender']) in roots:
                        out['events'].append(
                            {'event_id': r['event_id'], 'user_id': r['user_id'],
                             'title': r['title'], 'date': r['start_time']})
                        _bump(r['user_id'], r['title'])

                # Actions: sender via processed_emails join. Keep NULL deadline
                # (open to-do) OR today-or-future deadline.
                ac_rows = conn.execute(
                    "SELECT a.item_id, a.user_id, a.task, a.deadline, "
                    "       p.sender AS snd "
                    "FROM action_items a "
                    "JOIN processed_emails p "
                    "  ON a.source_email_id = p.email_id "
                    " AND a.user_id = p.user_id "
                    "WHERE a.hidden_reason = 'marketing_sender' "
                    "AND (a.deadline IS NULL OR a.deadline = '' "
                    "     OR substr(a.deadline,1,10) >= ?)",
                    (today,)).fetchall()
                for r in ac_rows:
                    if _root_of(r['snd']) in roots:
                        out['actions'].append(
                            {'item_id': r['item_id'], 'user_id': r['user_id'],
                             'task': r['task'], 'deadline': r['deadline']})
                        _bump(r['user_id'], r['task'])

                if execute:
                    for e in out['events']:
                        conn.execute(
                            "UPDATE pending_events SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = ?, "
                            "user_unhidden_source = ? "
                            "WHERE event_id = ? AND user_id = ?",
                            (datetime.now(), KEEP_SOURCE_MACHINE,
                             e['event_id'], e['user_id']))
                    for a in out['actions']:
                        conn.execute(
                            "UPDATE action_items SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = ?, "
                            "user_unhidden_source = ? "
                            "WHERE item_id = ? AND user_id = ?",
                            (datetime.now(), KEEP_SOURCE_MACHINE,
                             a['item_id'], a['user_id']))
                    conn.commit()
        except Exception as e:
            print(f"[DB] camp_unhide_sweep failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def camp_dated_items_health(self, camp_roots, days: int = 7) -> Dict:
        """FIX 5 (2026-07-08). Measure the LAYER that was silently breaking camp
        logistics: dated camp items created in the last `days`, split by whether
        they reached a digest or were hidden as marketing_sender. 'N detected, 0
        gaps' measured the detection layer (which was fine); this measures the
        drop layer (which was hiding real packing lists).

        A 'camp item' here = a pending_event/action_item whose sending domain
        matches a camp-platform registrable ROOT (camp_roots). We scope to those
        roots (not all detected_camps) because that's the population the marketing
        heuristic collides with — a camp mailing via a marketing-looking
        subdomain.

        Returns:
          reached: dated camp items NOT hidden (surfaced to the digest)
          hidden_marketing: dated camp items hidden_reason='marketing_sender'
          hidden_senders: [{sender, n}] for those hidden rows (so the founder
                          sees WHICH mailer is being dropped)
        Read-only, fail-open to zeros."""
        roots = {(r or '').lower().strip() for r in (camp_roots or set()) if r}
        out = {'days': days, 'reached': 0, 'hidden_marketing': 0,
               'hidden_senders': [], 'dated_roots': []}
        if not roots:
            return out
        producing_roots = set()

        def _root_of(sender):
            import re as _re
            m = _re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
            if not m:
                return ''
            dom = m.group(1).rstrip('.>')
            parts = dom.split('.')
            return '.'.join(parts[-2:]) if len(parts) >= 2 else dom

        since = (datetime.now() - timedelta(days=days))
        sender_counts = {}
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                # Events carry source_sender inline. A "dated" event has a
                # start_time; created in the window.
                ev = conn.execute(
                    "SELECT source_sender AS snd, hidden_reason, "
                    "       (start_time IS NOT NULL AND start_time != '') AS dated "
                    "FROM pending_events "
                    "WHERE created_at >= ? AND source_sender IS NOT NULL",
                    (since,)).fetchall()
                for r in ev:
                    if not r['dated']:
                        continue
                    rt = _root_of(r['snd'])
                    if rt not in roots:
                        continue
                    producing_roots.add(rt)
                    if r['hidden_reason'] == 'marketing_sender':
                        out['hidden_marketing'] += 1
                        sender_counts[r['snd']] = sender_counts.get(r['snd'], 0) + 1
                    elif not r['hidden_reason']:
                        out['reached'] += 1

                # Actions: sender via processed_emails join; "dated" = deadline set.
                ac = conn.execute(
                    "SELECT p.sender AS snd, a.hidden_reason, "
                    "       (a.deadline IS NOT NULL AND a.deadline != '') AS dated "
                    "FROM action_items a "
                    "JOIN processed_emails p "
                    "  ON a.source_email_id = p.email_id "
                    " AND a.user_id = p.user_id "
                    "WHERE a.created_at >= ?",
                    (since,)).fetchall()
                for r in ac:
                    if not r['dated']:
                        continue
                    rt = _root_of(r['snd'])
                    if rt not in roots:
                        continue
                    producing_roots.add(rt)
                    if r['hidden_reason'] == 'marketing_sender':
                        out['hidden_marketing'] += 1
                        sender_counts[r['snd']] = sender_counts.get(r['snd'], 0) + 1
                    elif not r['hidden_reason']:
                        out['reached'] += 1
        except Exception as e:
            print(f"[DB] camp_dated_items_health failed: {e}")
            out['error'] = str(e)[:200]

        out['dated_roots'] = sorted(producing_roots)
        out['hidden_senders'] = sorted(
            ({'sender': s, 'n': n} for s, n in sender_counts.items()),
            key=lambda x: -x['n'])[:10]
        return out

    def detected_camps_cleanup(self, denylist_fn, execute: bool = False) -> Dict:
        """FIX 4 (2026-07-08). Soft-dismiss detected_camps rows whose domain is
        denylisted (personal inbox / consumer-commerce / marketing — see
        camp_detection.is_camp_detection_denylisted, passed in as denylist_fn).
        Never hard-deletes: sets dismissed_at so the audit trail survives and the
        scanner force-include tier stops consulting them.

        Returns {'matched': [{user_id, domain, camp_name}], 'count': N,
        'executed': bool}. DRY by default: execute=False mutates NOTHING."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(denylist_fn):
            return out
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT user_id, domain, camp_name, signals FROM detected_camps "
                    "WHERE dismissed_at IS NULL").fetchall()
                for r in rows:
                    try:
                        hit = denylist_fn(r['domain'])
                    except Exception:
                        hit = False
                    # PROTECT (2026-07-24 incident): an unmistakable camp is
                    # never dismissed by a hygiene sweep, whatever the
                    # denylist says.
                    if hit and _camp_row_protected(
                            r['domain'], r['camp_name'], _row_signals(r)):
                        hit = False
                    if hit:
                        out['matched'].append(
                            {'user_id': r['user_id'], 'domain': r['domain'],
                             'camp_name': r['camp_name']})
                out['count'] = len(out['matched'])
                if execute and out['matched']:
                    now = datetime.now()
                    for m in out['matched']:
                        conn.execute(
                            "UPDATE detected_camps SET dismissed_at = ? "
                            "WHERE user_id = ? AND domain = ? "
                            "AND dismissed_at IS NULL",
                            (now, m['user_id'], m['domain']))
                    conn.commit()
        except Exception as e:
            print(f"[DB] detected_camps_cleanup failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def detected_camps_restore(self, keepable_fn, execute: bool = False) -> Dict:
        """REPAIR (2026-07-24): restore detected camps that a past cleanup sweep
        wrongly dismissed. Incident: the 2026-07-11 sweep soft-dismissed 13 rows,
        12 of which TODAY's rules say to keep — including real camps whose domain
        literally contains 'camp' (campmohawk.com, campwalden-ny.com) and
        Heather's Spring Lake (sldc.com, 20 emails). A dismissed camp loses
        force-include protection, so its mail gets filtered as noise — which is
        exactly what the founder kept reporting.

        `keepable_fn(domain, camp_name) -> bool` decides, under CURRENT rules,
        whether the row should exist. Only rows it approves are un-dismissed, so
        genuine junk (a person-named row, a denylisted domain) stays dismissed.
        Clears dismissed_at only; never invents a row. DRY by default."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(keepable_fn):
            return out
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT user_id, domain, camp_name, email_count, signals "
                    "FROM detected_camps WHERE dismissed_at IS NOT NULL").fetchall()
                for r in rows:
                    try:
                        ok = keepable_fn(r['domain'], r['camp_name'],
                                         _row_signals(r))
                    except Exception:
                        ok = False
                    if ok:
                        out['matched'].append({
                            'user_id': r['user_id'], 'domain': r['domain'],
                            'camp_name': r['camp_name'],
                            'email_count': r['email_count']})
                out['count'] = len(out['matched'])
                if execute and out['matched']:
                    for m in out['matched']:
                        conn.execute(
                            "UPDATE detected_camps SET dismissed_at = NULL "
                            "WHERE user_id = ? AND domain = ?",
                            (m['user_id'], m['domain']))
                    conn.commit()
        except Exception as e:
            print(f"[DB] detected_camps_restore failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def detected_camps_person_name_cleanup(self, classify_fn,
                                            execute: bool = False) -> Dict:
        """PERSON-NAMED CAMP HYGIENE (2026-07-10). A detected_camps.camp_name
        that is a PERSON ('Erik Landgren at ECFS', 'Layla DeLuca') is not a camp
        NAME — it fabricates a person the source never carried when it
        canonicalizes an org's rows. `classify_fn(camp_name)` returns
        ('keep'|'normalize'|'dismiss', value):
          - 'normalize' -> rewrite camp_name to the ORG part (value), e.g.
                           'Erik Landgren at ECFS' -> 'ECFS'. The row is kept.
          - 'dismiss'   -> a bare person with no salvageable org part
                           ('Layla DeLuca'): soft-dismiss (set dismissed_at). We
                           deliberately do NOT invent a domain-derived name
                           ('Fscamps') — a clean org-signed email re-registers it.

        Never hard-deletes. Returns {'matched': [{user_id, domain, camp_name,
        action, new_name}], 'count', 'executed'}. DRY by default."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(classify_fn):
            return out
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT user_id, domain, camp_name, signals FROM detected_camps "
                    "WHERE dismissed_at IS NULL").fetchall()
                plan = []
                for r in rows:
                    try:
                        action, value = classify_fn(r['camp_name'])
                    except Exception:
                        action, value = ('keep', r['camp_name'])
                    if action == 'keep':
                        continue
                    # PROTECT (2026-07-24 incident). A row headed for
                    # DISMISSAL that is really a camp keeps its protection and
                    # loses only the fabricated person name: rewrite it to a
                    # domain-derived label ('Layla DeLuca' on fscamps.com ->
                    # 'Fscamps'). The 2026-07-10 design dismissed these
                    # instead, reasoning a clean org-signed mail would
                    # re-register the camp — but re-registration needs a whole
                    # detection cycle and force-include protection is gone
                    # meanwhile. That is the trade that filtered Heather's
                    # Spring Lake mail for two weeks. Ugly label beats absent
                    # protection; a fabricated human name is still removed.
                    if (action != 'normalize' or not value) and \
                            _camp_row_protected(
                                r['domain'], r['camp_name'], _row_signals(r)):
                        derived = ''
                        try:
                            from camp_detection import _clean_camp_name
                            derived = _clean_camp_name('', r['domain']) or ''
                        except Exception:
                            derived = ''
                        if derived and derived != r['camp_name']:
                            action, value = 'normalize', derived
                        else:
                            continue
                    plan.append({
                        'user_id': r['user_id'], 'domain': r['domain'],
                        'camp_name': r['camp_name'], 'action': action,
                        'new_name': value if action == 'normalize' else None,
                    })
                out['matched'] = plan
                out['count'] = len(plan)
                if execute and plan:
                    now = datetime.now()
                    for m in plan:
                        if m['action'] == 'normalize' and m['new_name']:
                            conn.execute(
                                "UPDATE detected_camps SET camp_name = ? "
                                "WHERE user_id = ? AND domain = ? "
                                "AND dismissed_at IS NULL",
                                (m['new_name'], m['user_id'], m['domain']))
                        else:
                            conn.execute(
                                "UPDATE detected_camps SET dismissed_at = ? "
                                "WHERE user_id = ? AND domain = ? "
                                "AND dismissed_at IS NULL",
                                (now, m['user_id'], m['domain']))
                    conn.commit()
        except Exception as e:
            print(f"[DB] detected_camps_person_name_cleanup failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def forget_processed_email_ids(self, user_id: str, gmail_ids) -> int:
        """RECOVER action for PROACTIVE RECALL: delete specific processed_emails
        dedup rows by gmail_id so the next scan re-ingests those exact emails.

        Mirrors /admin/forget-emails (sender-LIKE bulk forget) but targets a
        precise id list — used after recall_review flags likely-missed emails.
        Removes ONLY the dedup record; never touches pending_events/action_items.
        The parser's fuzzy dedup handles re-extraction without duplicating.
        Returns the number of rows deleted."""
        ids = [g for g in (gmail_ids or []) if g]
        if not user_id or not ids:
            return 0
        deleted = 0
        with self._connection() as conn:
            cur = conn.cursor()
            # Chunk to stay well under SQLite's variable limit.
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                placeholders = ','.join('?' for _ in chunk)
                cur.execute(
                    f"DELETE FROM processed_emails "
                    f"WHERE user_id = ? AND email_id IN ({placeholders})",
                    (user_id, *chunk))
                deleted += cur.rowcount
            conn.commit()
        return deleted

    # ---- code_test_sends ----

    def claim_code_test_send(self, send_key: str, email: str) -> bool:
        """Durable exactly-once claim for a code-queued test send.
        Returns True when THIS call claimed the key (caller should send);
        False when the key was already processed on a prior boot."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT OR IGNORE INTO code_test_sends (send_key, email) "
                "VALUES (?, ?)", (send_key, email))
            return cur.rowcount == 1

    # ---- radar_run_snapshots ----

    RADAR_SNAPSHOTS_KEEP_PER_USER = 30

    def _deserialize_radar_run_snapshot(self, row: dict) -> dict:
        """Deserialize the digest_json column on a radar_run_snapshots row."""
        snapshot_id = row.get('snapshot_id', '<unknown>')
        val = row.get('digest_json')
        if isinstance(val, str):
            try:
                row['digest_json'] = json.loads(val)
            except (ValueError, TypeError):
                print(f"[radar] bad JSON in digest_json for {snapshot_id}")
                row['digest_json'] = None
        return row

    def add_radar_run_snapshot(self, snapshot_id: str, user_id: str,
                               user_email: str, digest_json) -> str:
        """Insert a per-run structured digest snapshot, then prune so only
        the newest RADAR_SNAPSHOTS_KEEP_PER_USER rows remain for this user.
        digest_json may be a dict (serialised here) or a pre-serialised
        string. Returns snapshot_id."""
        if not isinstance(digest_json, str):
            digest_json = json.dumps(digest_json)
        email_norm = (user_email or '').strip().lower()
        with self._connection() as conn:
            conn.execute("""
                INSERT INTO radar_run_snapshots
                    (snapshot_id, user_id, user_email, digest_json)
                VALUES (?, ?, ?, ?)
            """, (snapshot_id, user_id, email_norm, digest_json))
            conn.execute("""
                DELETE FROM radar_run_snapshots
                 WHERE user_id = ?
                   AND snapshot_id NOT IN (
                       SELECT snapshot_id FROM radar_run_snapshots
                        WHERE user_id = ?
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT ?)
            """, (user_id, user_id, self.RADAR_SNAPSHOTS_KEEP_PER_USER))
        return snapshot_id

    def get_latest_radar_run_snapshot(self, user_email: str) -> Optional[Dict]:
        """Return the newest radar run snapshot for a user email (digest_json
        deserialised), or None if there isn't one."""
        email_norm = (user_email or '').strip().lower()
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM radar_run_snapshots WHERE user_email = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (email_norm,)
            ).fetchone()
        if row is None:
            return None
        return self._deserialize_radar_run_snapshot(dict(row))

    # ---- radar_compare_results (old-vs-new comparator trend store) ----

    def add_radar_compare_result(self, run_date: str, user_email: str,
                                 result) -> None:
        """Append one account's daily old-vs-new comparator result
        (radar_comparator.compare_account dict, serialised to JSON)."""
        if not isinstance(result, str):
            result = json.dumps(result)
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO radar_compare_results "
                "(run_date, user_email, result_json) VALUES (?, ?, ?)",
                (run_date, (user_email or '').strip().lower(), result)
            )

    def get_radar_compare_results(self, user_email: str = None,
                                  days: int = 30) -> List[Dict]:
        """Comparator trend rows (newest first), optionally for one email,
        within the last `days` days. result_json comes back deserialised."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            params = [f'-{int(days)} days']
            where = "WHERE created_at >= datetime('now', ?)"
            if user_email:
                where += " AND user_email = ?"
                params.append((user_email or '').strip().lower())
            rows = conn.execute(
                f"SELECT * FROM radar_compare_results {where} "
                "ORDER BY created_at DESC, rowid DESC",
                params
            ).fetchall()
        out = []
        for r in rows:
            row = dict(r)
            try:
                row['result_json'] = json.loads(row.get('result_json') or 'null')
            except (ValueError, TypeError):
                print(f"[radar-compare] bad JSON in result_json row {row.get('id')}")
                row['result_json'] = None
            out.append(row)
        return out

    # ============ Pre-send digest safety gate (held_digests) ============
    # Backing store for digest_safety_gate.py. 'held' rows carry the exact
    # HTML snapshot for one-click release; 'alerted' rows are lightweight
    # throttle markers for the send+alert path (no html).

    def create_held_digest(self, user_id: str, user_email: str, reasons: str,
                           html: str, subject: str = None,
                           text_body: str = None, recipients: str = None,
                           status: str = 'held') -> int:
        """Persist a held digest (or an 'alerted' throttle marker). reasons
        and recipients are JSON-encoded strings. Returns the new row id."""
        with self._connection() as conn:
            cur = conn.execute(
                """INSERT INTO held_digests
                       (user_id, user_email, reasons, html, subject,
                        text_body, recipients, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, (user_email or '').lower().strip(), reasons, html,
                 subject, text_body, recipients, status))
            return cur.lastrowid

    def get_held_digest(self, hold_id) -> Optional[Dict]:
        """Full row (including the html snapshot) for the release endpoint."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM held_digests WHERE id = ?", (hold_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_open_hold_for_user(self, user_id: str) -> Optional[Dict]:
        """Newest still-held row for a user (None when nothing is held).
        Used to dedupe repeat holds and to auto-release on a clean pass."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, user_id, user_email, created_at, reasons, status, "
                "       rerun_attempted_at, reminder_sent_at "
                "FROM held_digests WHERE user_id = ? AND status = 'held' "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_held_digests(self, status: str = None, limit: int = 50) -> List[Dict]:
        """Light listing for /admin/digest-gate/held — no html snapshot.
        status=None lists hold-lifecycle rows (everything except the
        'alerted' throttle markers)."""
        q = ("SELECT id, user_id, user_email, created_at, reasons, status, "
             "       subject, rerun_attempted_at, reminder_sent_at, "
             "       released_at "
             "FROM held_digests ")
        params: list = []
        if status:
            q += "WHERE status = ? "
            params.append(status)
        else:
            # 'alerted' and 'pause_alert' are throttle markers, not holds.
            q += "WHERE status NOT IN ('alerted', 'pause_alert') "
        q += "ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(q, params).fetchall()
        return [dict(r) for r in rows]

    def update_held_digest_status(self, hold_id, status: str) -> bool:
        """Flip a hold's status; release-style statuses also stamp
        released_at."""
        with self._connection() as conn:
            if status in ('released', 'released_auto', 'expired'):
                cur = conn.execute(
                    "UPDATE held_digests SET status = ?, "
                    "released_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (status, hold_id))
            else:
                cur = conn.execute(
                    "UPDATE held_digests SET status = ? WHERE id = ?",
                    (status, hold_id))
            return cur.rowcount > 0

    def mark_hold_rerun_attempted(self, hold_id, commit: str = None) -> bool:
        """Stamp BEFORE attempting the fresh re-render so a crash mid-rerun
        can never loop. Also records the running build's commit: the sweep
        re-arms ONE more rerun when the live commit differs from the last
        attempted one (loop-safety is per commit, enforced by the caller's
        compare — which is why this no longer guards on IS NULL)."""
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE held_digests SET rerun_attempted_at = CURRENT_TIMESTAMP, "
                "rerun_attempted_commit = ? WHERE id = ?", (commit, hold_id))
            return cur.rowcount > 0

    def mark_hold_reminder_sent(self, hold_id) -> bool:
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE held_digests SET reminder_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND reminder_sent_at IS NULL", (hold_id,))
            return cur.rowcount > 0

    def get_holds_needing_resolved_followup(self,
                                            within_minutes: float = 30) -> List[Dict]:
        """Holds that RELEASED (auto or manual) within `within_minutes` AFTER a
        STILL-HELD reminder was sent, and have not yet had the one-shot
        'Resolved itself' founder follow-up. These are the exact race the
        follow-up exists to close: the reminder fired, then the fix landed
        moments later. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT id, user_id, user_email, reminder_sent_at, released_at "
                    "FROM held_digests "
                    "WHERE status IN ('released', 'released_auto') "
                    "  AND reminder_sent_at IS NOT NULL "
                    "  AND released_at IS NOT NULL "
                    "  AND resolved_followup_sent_at IS NULL "
                    "  AND (julianday(released_at) - julianday(reminder_sent_at)) "
                    "      * 24.0 * 60.0 BETWEEN 0 AND ? "
                    # Recency bound: only holds released in the last 24h. The first
                    # deploy had no bound and backfilled follow-ups for every
                    # HISTORICAL qualifying hold — a 16-email burst to the founder
                    # (2026-07-07 incident). This is a live-race notice, not an
                    # archaeology report.
                    "  AND released_at >= datetime('now', '-1 day')",
                    (float(within_minutes),)
                ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] get_holds_needing_resolved_followup failed: {e}")
            return []

    def mark_hold_resolved_followup_sent(self, hold_id) -> bool:
        """Stamp the follow-up ONCE (WHERE it IS NULL) so concurrent sweeps can't
        double-send. Returns True iff this call claimed the send."""
        try:
            with self._connection() as conn:
                cur = conn.execute(
                    "UPDATE held_digests SET resolved_followup_sent_at = "
                    "CURRENT_TIMESTAMP WHERE id = ? AND "
                    "resolved_followup_sent_at IS NULL", (hold_id,))
                return cur.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_hold_resolved_followup_sent failed: {e}")
            return False

    def get_stale_holds(self, min_age_hours: float = 2) -> List[Dict]:
        """Still-held rows at least min_age_hours old, with computed
        age_hours, for the auto-expiry sweep. Carries reasons + the held
        snapshot's byte size (html_bytes) so the STILL-HELD reminder can
        report them without log access, and rerun_attempted_commit for the
        per-commit re-arm."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, user_id, user_email, created_at, status, reasons, "
                "       rerun_attempted_at, rerun_attempted_commit, "
                "       reminder_sent_at, "
                "       length(CAST(html AS BLOB)) AS html_bytes, "
                "       (julianday('now') - julianday(created_at)) * 24.0 "
                "           AS age_hours "
                "FROM held_digests WHERE status = 'held' "
                "  AND (julianday('now') - julianday(created_at)) * 24.0 >= ? "
                "ORDER BY created_at ASC",
                (float(min_age_hours),)
            ).fetchall()
        return [dict(r) for r in rows]

    def update_held_digest_reasons(self, hold_id, reasons: str) -> bool:
        """Refresh a hold's reasons with the LATEST failed attempt's findings
        (the dedup path re-fails without stacking rows; reminders should
        report what's wrong NOW, not what was wrong at creation)."""
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE held_digests SET reasons = ? WHERE id = ?",
                (reasons, hold_id))
            return cur.rowcount > 0

    def record_gate_alert(self, user_id: str, user_email: str,
                          reasons: str) -> int:
        """Throttle marker for the send+alert path (status='alerted',
        no html snapshot — it's an audit row, not a recoverable hold)."""
        return self.create_held_digest(
            user_id=user_id, user_email=user_email, reasons=reasons,
            html=None, status='alerted')

    def gate_alert_sent_today(self, user_id: str) -> bool:
        """True when a send+alert email already went out for this user today
        (UTC day, matching created_at's CURRENT_TIMESTAMP) — the <=1 alert
        per user per day throttle."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM held_digests WHERE user_id = ? "
                "  AND status = 'alerted' "
                "  AND date(created_at) = date('now') LIMIT 1",
                (user_id,)
            ).fetchone()
        return row is not None

    # -------- DIGESTS_PAUSED full-pause switch (founder directive 2026-06-12)

    def count_paused_digest_jobs_today(self) -> int:
        """Distinct users whose digest was skipped by DIGESTS_PAUSED today
        (UTC day) — the N in the once-a-day founder pause alert."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT user_id) FROM digest_jobs "
                "WHERE status = 'paused' AND date(created_at) = date('now')"
            ).fetchone()
        return int(row[0] if row else 0)

    def pause_alert_sent_today(self) -> bool:
        """True when the once-a-day 'digests are PAUSED' founder alert
        already went out today (UTC day)."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM held_digests WHERE status = 'pause_alert' "
                "  AND date(created_at) = date('now') LIMIT 1"
            ).fetchone()
        return row is not None

    def record_pause_alert(self) -> int:
        """Daily marker row for the pause alert (status='pause_alert',
        no html — a throttle marker like 'alerted', never a hold)."""
        return self.create_held_digest(
            user_id='system', user_email='digests-paused',
            reasons='DIGESTS_PAUSED daily founder alert marker',
            html=None, status='pause_alert')

    # ---------- ASSEMBLY_CONTRACT fleet-wide daily alert throttle
    # Mirrors the pause-alert markers above: a systemic contract bug could fire
    # once per send fleet-wide, so we cap the founder alert email at <=1 per
    # calendar day (UTC, matching created_at's CURRENT_TIMESTAMP). Every
    # throttled occurrence still writes a 'contract_alert_suppressed' marker so
    # the next sent alert can report a batch count — the email volume is capped,
    # but no violation is silently lost.

    def contract_alert_sent_today(self) -> bool:
        """True when today's fleet-wide contract-violation alert email already
        went out (UTC day) — the <=1 alert per calendar day throttle."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM held_digests WHERE status = 'contract_alert' "
                "  AND date(created_at) = date('now') LIMIT 1"
            ).fetchone()
        return row is not None

    def record_contract_alert(self, reasons: str = None) -> int:
        """Daily marker for a SENT contract-violation alert (throttle marker,
        no html — never a hold). One per calendar day fleet-wide."""
        return self.create_held_digest(
            user_id='system', user_email='assembly-contract',
            reasons=(reasons or 'ASSEMBLY_CONTRACT daily alert marker'),
            html=None, status='contract_alert')

    def record_contract_alert_suppressed(self, reasons: str = None) -> int:
        """Marker for a contract violation whose alert email was THROTTLED (a
        later occurrence the same calendar day). Batched into the next sent
        alert's body so nothing is lost, only the email volume."""
        return self.create_held_digest(
            user_id='system', user_email='assembly-contract',
            reasons=(reasons or 'ASSEMBLY_CONTRACT suppressed occurrence'),
            html=None, status='contract_alert_suppressed')

    def count_contract_alerts_suppressed_since_last(self) -> int:
        """How many contract violations had their alert email throttled since
        the last SENT alert — the batch count the next alert reports so no
        occurrence is silently dropped. Counts ALL suppressed markers when no
        alert has ever been sent."""
        with self._connection() as conn:
            last = conn.execute(
                "SELECT MAX(created_at) FROM held_digests "
                "WHERE status = 'contract_alert'"
            ).fetchone()
            last_at = last[0] if last else None
            if last_at:
                # >= (not >) because a suppressed occurrence recorded in the
                # same clock-second as the sent alert is still AFTER it (the
                # sent marker is written first); the status filter guarantees we
                # never count the sent marker itself.
                row = conn.execute(
                    "SELECT COUNT(*) FROM held_digests "
                    "WHERE status = 'contract_alert_suppressed' "
                    "  AND created_at >= ?", (last_at,)
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) FROM held_digests "
                    "WHERE status = 'contract_alert_suppressed'"
                ).fetchone()
        return int(row[0] if row else 0)

    # ------------------- QA topline (Quality pass rate) backing math

    def gate_day_stats(self, day_iso: str = None) -> Dict:
        """Inputs for the daily QA email's 'Quality pass rate' topline, for
        one UTC day (default: yesterday).

          sent     — digests actually delivered (digest_history rows that
                     day; a held digest never writes history, so this counts
                     true sends only)
          alerted  — sends the gate flagged but let through (status='alerted'
                     markers; throttled to <=1/user/day, so this counts
                     flagged users). clean = sent - alerted.
          held     — holds created that day (strict-promoted majors and
                     catastrophics alike), whatever happened to them later
          released — holds released that day (founder one-click or the
                     auto-release on a passing fresh render)
        """
        if not day_iso:
            # UTC, matching the CURRENT_TIMESTAMP stamps these rows carry.
            day_iso = (datetime.utcnow() - timedelta(days=1)).strftime('%Y-%m-%d')
        with self._connection() as conn:
            sent = conn.execute(
                "SELECT COUNT(*) FROM digest_history "
                "WHERE date(sent_at) = ?", (day_iso,)).fetchone()[0]
            alerted = conn.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status = 'alerted' AND date(created_at) = ?",
                (day_iso,)).fetchone()[0]
            held = conn.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status NOT IN ('alerted', 'pause_alert') "
                "  AND date(created_at) = ?", (day_iso,)).fetchone()[0]
            released = conn.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status IN ('released', 'released_auto') "
                "  AND date(released_at) = ?", (day_iso,)).fetchone()[0]
        return {'sent': int(sent), 'alerted': int(alerted),
                'held': int(held), 'released': int(released)}

    def log_quality_event(self, user_id: str = None, kind: str = '',
                          detail: str = None, severity: str = None,
                          user_email: str = None) -> None:
        """Append one pre-send quality event (presend-quality system). kind in
        {'auto_fixed','hidden','flagged','held','sent'}; detail is the fix name
        / finding type / hide reason. Fail-soft: a logging failure must never
        affect a send."""
        if not kind:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_id, user_email, kind, detail, severity) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_id, user_email, kind, detail, severity))
                conn.commit()
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[quality-events] log skipped (non-fatal): {e}")

    # ============ SCHOOL CALENDARS (Digest 2.0 spine) ============

    def upsert_school_calendar(self, school_key: str, school_name: str = '',
                               feed_url: str = '', source: str = 'manual',
                               status: str = 'active') -> int:
        """Insert or update one school-scoped calendar. Returns id."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT id FROM school_calendars WHERE school_key = ?",
                (school_key,))
            row = cur.fetchone()
            if row:
                cal_id = int(row['id'])
                cur.execute(
                    """UPDATE school_calendars
                          SET school_name = COALESCE(NULLIF(?, ''), school_name),
                              feed_url = CASE WHEN ? != '' THEN ? ELSE feed_url END,
                              source = COALESCE(NULLIF(?, ''), source),
                              status = COALESCE(NULLIF(?, ''), status)
                        WHERE id = ?""",
                    (school_name or '', feed_url or '', feed_url or '',
                     source or '', status or '', cal_id))
                return cal_id
            cur.execute(
                """INSERT INTO school_calendars
                       (school_key, school_name, feed_url, source, status)
                   VALUES (?, ?, ?, ?, ?)""",
                (school_key, school_name or school_key, feed_url or '',
                 source or 'manual', status or 'active'))
            return int(cur.lastrowid)

    def get_school_calendar_by_key(self, school_key: str):
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM school_calendars WHERE school_key = ?",
                (school_key,)).fetchone()
            return dict(row) if row else None

    def get_school_calendar(self, calendar_id: int):
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM school_calendars WHERE id = ?",
                (calendar_id,)).fetchone()
            return dict(row) if row else None

    def list_school_calendars(self):
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM school_calendars ORDER BY school_name"
            ).fetchall()
            return [dict(r) for r in rows]

    def touch_school_calendar(self, calendar_id: int, status: str = None,
                              last_error: str = None, fetched: bool = False):
        sets = []
        args = []
        if status is not None:
            sets.append('status = ?')
            args.append(status)
        if last_error is not None:
            sets.append('last_error = ?')
            args.append(last_error)
        if fetched:
            sets.append("last_fetched_at = CURRENT_TIMESTAMP")
        if not sets:
            return
        args.append(calendar_id)
        with self._connection() as conn:
            conn.execute(
                "UPDATE school_calendars SET " + ', '.join(sets) + " WHERE id = ?",
                args)

    def replace_school_calendar_events(self, calendar_id: int, events,
                                       merge: bool = True) -> int:
        """Upsert events. merge=True keeps titles the incoming list does
        not mention (set-dates overlay on an ICS feed). merge=False
        deletes rows for this calendar first."""
        events = list(events or [])
        with self._connection() as conn:
            cur = conn.cursor()
            if not merge:
                cur.execute(
                    "DELETE FROM school_calendar_events WHERE calendar_id = ?",
                    (calendar_id,))
            n = 0
            for ev in events:
                date = (ev.get('date') or '')[:10]
                title = (ev.get('title') or '').strip()
                if not date or not title:
                    continue
                cur.execute(
                    """INSERT INTO school_calendar_events
                           (calendar_id, date, end_date, title, kind, raw_uid)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(calendar_id, date, title) DO UPDATE SET
                           end_date = excluded.end_date,
                           kind = excluded.kind,
                           raw_uid = excluded.raw_uid""",
                    (calendar_id, date, ev.get('end_date') or None, title,
                     ev.get('kind') or 'event', (ev.get('raw_uid') or '')[:200]))
                n += 1
            return n

    def get_school_calendar_events(self, calendar_id: int, start: str = None,
                                   end: str = None, kinds=None):
        q = "SELECT * FROM school_calendar_events WHERE calendar_id = ?"
        args = [calendar_id]
        if start:
            q += " AND (date >= ? OR (end_date IS NOT NULL AND end_date >= ?))"
            args.extend([start, start])
        if end:
            q += " AND date <= ?"
            args.append(end)
        if kinds:
            q += " AND kind IN (%s)" % ','.join('?' * len(list(kinds)))
            args.extend(list(kinds))
        q += " ORDER BY date, title"
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(q, args).fetchall()]

    def list_school_calendars_for_user(self, user_id: str):
        keys = self._school_keys_for_user(user_id)
        if not keys:
            return []
        q = ("SELECT * FROM school_calendars WHERE school_key IN (%s)"
             % ','.join('?' * len(keys)))
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(q, keys).fetchall()]

    def _school_keys_for_user(self, user_id: str):
        children = self.get_user_children(user_id) or []
        keys = []
        seen = set()
        try:
            import school_calendar as _sc
        except Exception:
            _sc = None
        for c in children:
            raw = (c.get('school') or '').strip()
            if not raw:
                continue
            key = _sc.school_key(raw) if _sc else raw.lower()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
        return keys

    def get_school_calendar_events_for_user(self, user_id: str, start: str = None,
                                            end: str = None, kinds=None):
        cals = self.list_school_calendars_for_user(user_id)
        out = []
        for cal in cals:
            rows = self.get_school_calendar_events(
                cal['id'], start=start, end=end, kinds=kinds)
            for r in rows:
                r = dict(r)
                r['school_key'] = cal.get('school_key')
                r['school_name'] = cal.get('school_name')
                out.append(r)
        out.sort(key=lambda r: ((r.get('date') or ''), r.get('title') or ''))
        return out

    def school_calendar_coverage(self):
        """Distinct children.school on active users + resolved calendar."""
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT TRIM(c.school) AS school,
                       COUNT(DISTINCT c.user_id) AS family_count
                  FROM children c
                  JOIN users u ON u.id = c.user_id
                 WHERE TRIM(COALESCE(c.school, '')) != ''
                   AND u.is_active = 1
                 GROUP BY TRIM(c.school)
                 ORDER BY family_count DESC, school
            """).fetchall()
        try:
            import school_calendar as _sc
        except Exception:
            _sc = None
        out = []
        for r in rows:
            school = r['school']
            key = _sc.school_key(school) if _sc else (school or '').lower()
            cal = self.get_school_calendar_by_key(key) if key else None
            event_count = 0
            if cal:
                start = datetime.now().strftime('%Y-%m-%d')
                end = (datetime.now() + timedelta(days=60)).strftime('%Y-%m-%d')
                kinds = None
                if _sc is not None:
                    kinds = sorted(getattr(_sc, 'STRUCTURE_KINDS', []) or [])
                    if not kinds:
                        kinds = None
                event_count = len(self.get_school_calendar_events(
                    cal['id'], start=start, end=end, kinds=kinds))
            out.append({
                'school': school,
                'school_key': key,
                'family_count': int(r['family_count'] or 0),
                'calendar_id': cal['id'] if cal else None,
                'status': (cal or {}).get('status'),
                'source': (cal or {}).get('source'),
                'last_fetched_at': (cal or {}).get('last_fetched_at'),
                'last_error': (cal or {}).get('last_error'),
                'event_count_60d': event_count,
                'covered': bool(cal and (cal.get('status') == 'active')
                                and event_count > 0),
            })
        return out

    def list_user_ids_for_school(self, school_key_val: str):
        """Active users whose children.school normalizes to this key."""
        key = (school_key_val or '').strip()
        if not key:
            return []
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT DISTINCT c.user_id, TRIM(c.school) AS school
                  FROM children c
                  JOIN users u ON u.id = c.user_id
                 WHERE TRIM(COALESCE(c.school, '')) != ''
                   AND u.is_active = 1
            """).fetchall()
        try:
            import school_calendar as _sc
        except Exception:
            return []
        out = []
        seen = set()
        for r in rows:
            if _sc.school_key(r['school']) != key:
                continue
            uid = r['user_id']
            if uid not in seen:
                seen.add(uid)
                out.append(uid)
        return out

    def insert_school_calendar_changes(self, calendar_id: int, changes) -> int:
        """Append added/removed/moved rows. Dedupes against unreported twins."""
        n = 0
        with self._connection() as conn:
            cur = conn.cursor()
            for ch in changes or []:
                kind = (ch.get('change') or '').strip()
                if kind not in ('added', 'removed', 'moved'):
                    continue
                date = (ch.get('date') or '')[:10] or None
                old_date = (ch.get('old_date') or '')[:10] or None
                title = (ch.get('title') or '').strip()
                cur.execute(
                    """SELECT id FROM school_calendar_changes
                        WHERE calendar_id = ? AND change = ?
                          AND IFNULL(date,'') = IFNULL(?, '')
                          AND IFNULL(old_date,'') = IFNULL(?, '')
                          AND IFNULL(title,'') = IFNULL(?, '')
                          AND reported_at IS NULL
                        LIMIT 1""",
                    (calendar_id, kind, date, old_date, title))
                if cur.fetchone():
                    continue
                cur.execute(
                    """INSERT INTO school_calendar_changes
                           (calendar_id, date, old_date, title, change)
                       VALUES (?, ?, ?, ?, ?)""",
                    (calendar_id, date, old_date, title, kind))
                n += 1
        return n

    def list_unreported_school_calendar_changes(self, calendar_id: int):
        with self._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT * FROM school_calendar_changes
                    WHERE calendar_id = ? AND reported_at IS NULL
                    ORDER BY detected_at, id""",
                (calendar_id,)).fetchall()
            return [dict(r) for r in rows]

    def mark_school_calendar_changes_reported(self, ids):
        ids = [int(i) for i in (ids or []) if i is not None]
        if not ids:
            return
        with self._connection() as conn:
            conn.execute(
                "UPDATE school_calendar_changes SET reported_at = CURRENT_TIMESTAMP "
                "WHERE id IN (%s)" % ','.join('?' * len(ids)),
                ids)

    def school_calendar_announced(self, user_id: str, calendar_id: int) -> bool:
        with self._connection() as conn:
            row = conn.execute(
                """SELECT 1 FROM school_calendar_announcements
                    WHERE user_id = ? AND calendar_id = ?""",
                (user_id, calendar_id)).fetchone()
            return bool(row)

    def stamp_school_calendar_announcement(self, user_id: str, calendar_id: int):
        with self._connection() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO school_calendar_announcements
                       (user_id, calendar_id) VALUES (?, ?)""",
                (user_id, calendar_id))

    def clear_school_calendar_announcements(self, calendar_id: int):
        with self._connection() as conn:
            conn.execute(
                "DELETE FROM school_calendar_announcements WHERE calendar_id = ?",
                (calendar_id,))

    def log_editor_action(self, user_id: str = None, user_email: str = None,
                          digest_history_id: int = None, item_kind: str = None,
                          item_id: str = None, action: str = '',
                          from_value: str = None, to_value: str = None,
                          reason_class: str = None) -> None:
        """Append one DURABLE digest-editor audit row (editor_actions). Records
        an APPLIED editor mutation (reattribute / hide / merge) for after-the-
        fact audit ONLY — never read back into any routing/learning decision
        (red-team CM1). Fail-soft: a logging failure must never affect a send."""
        if not action:
            return
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT INTO editor_actions "
                    "(user_id, user_email, digest_history_id, item_kind, "
                    " item_id, action, from_value, to_value, reason_class) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, user_email, digest_history_id, item_kind,
                     item_id, action, from_value, to_value, reason_class))
                conn.commit()
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[editor-actions] log skipped (non-fatal): {e}")

    def quality_events_summary(self, start_iso: str, end_iso: str) -> Dict:
        """Aggregate quality events in [start_iso, end_iso) (UTC days) for the
        daily 'digest health' section. Returns top-line counts per kind plus
        by-type breakdowns for auto_fixed and flagged."""
        out = {'auto_fixed': 0, 'hidden': 0, 'flagged': 0, 'held': 0,
               'sent': 0, 'flagged_by_type': {}, 'auto_fixed_by_type': {}}
        try:
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT kind, detail, COUNT(*) FROM digest_quality_events "
                    "WHERE date(created_at) >= ? AND date(created_at) < ? "
                    "GROUP BY kind, detail",
                    (start_iso, end_iso)).fetchall()
            for kind, detail, n in rows:
                n = int(n)
                if kind in out and isinstance(out[kind], int):
                    out[kind] += n
                if kind == 'flagged' and detail:
                    out['flagged_by_type'][detail] = \
                        out['flagged_by_type'].get(detail, 0) + n
                if kind == 'auto_fixed' and detail:
                    out['auto_fixed_by_type'][detail] = \
                        out['auto_fixed_by_type'].get(detail, 0) + n
        except Exception as e:                       # noqa: BLE001
            print(f"[quality-events] summary skipped (non-fatal): {e}")
        return out

    def render_contract_events_last_24h(self) -> Dict:
        """Count RENDER CONTRACT shadow findings (kind='render_contract') logged
        in the last 24 hours, for the founder's morning report. Returns
        {'count': int, 'rules': {rule: n}}. 'count' is the number of digests that
        tripped at least one rule; 'rules' is per-rule occurrence counts parsed
        from the JSON detail. Fail-soft: any error returns a zeroed dict so the
        report renders a clean line instead of blocking. Read-only telemetry."""
        out = {'count': 0, 'rules': {}}
        try:
            import json as _json
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT detail FROM digest_quality_events "
                    "WHERE kind = 'render_contract' "
                    "AND created_at >= datetime('now', '-24 hours')"
                ).fetchall()
            out['count'] = len(rows)
            for (detail,) in rows:
                if not detail:
                    continue
                try:
                    payload = _json.loads(detail)
                except (ValueError, TypeError):
                    continue
                for rule in (payload.get('rules') or []):
                    out['rules'][rule] = out['rules'].get(rule, 0) + 1
        except Exception as e:                        # noqa: BLE001 — fail-soft
            print(f"[render-contract] 24h count skipped (non-fatal): {e}")
        return out

    def date_conflict_events_last_24h(self) -> Dict:
        """Count DATE RECONCILE conflicts (kind='date_conflict') logged in the
        last 24 hours, for the founder's morning report. Returns
        {'count': int, 'recency': int, 'flag_only': int} — 'count' is total
        conflict groups, split by how they were decided ('recency' = a fresher
        source superseded a staler one; 'flag_only' = same-source multi-mint we
        only alarmed on). Fail-soft: any error returns a zeroed dict. Read-only
        telemetry."""
        out = {'count': 0, 'recency': 0, 'flag_only': 0}
        try:
            import json as _json
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT detail FROM digest_quality_events "
                    "WHERE kind = 'date_conflict' "
                    "AND created_at >= datetime('now', '-24 hours')"
                ).fetchall()
            out['count'] = len(rows)
            for (detail,) in rows:
                decided = ''
                if detail:
                    try:
                        decided = (_json.loads(detail) or {}).get('decided_by', '')
                    except (ValueError, TypeError):
                        decided = ''
                if decided == 'flag_only':
                    out['flag_only'] += 1
                else:
                    out['recency'] += 1
        except Exception as e:                        # noqa: BLE001 — fail-soft
            print(f"[date-conflict] 24h count skipped (non-fatal): {e}")
        return out

    def record_qa_findings(self, run_date: str, findings: List[Dict]) -> int:
        """Persist a batch of daily Digest Spot-Check QA findings (digest_qa.py).

        Each finding dict carries: user_email, bucket ('novel'|'known'|
        'most_important'), severity (may be None), check_id, message,
        digest_date ('Jun 10' label, may be None). Every finding from the run
        is stored — the email's _SECTION_CAP only caps DISPLAY, so the durable
        worklist keeps them all. Returns the count inserted. Fail-soft:
        additive telemetry must never affect a QA run's send outcome.
        """
        rows = list(findings or [])
        if not rows:
            return 0
        try:
            with self._connection() as conn:
                conn.executemany(
                    "INSERT INTO qa_findings "
                    "(run_date, user_email, bucket, severity, check_id, "
                    " message, digest_date) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(run_date, f.get('user_email'), f.get('bucket'),
                      f.get('severity'), f.get('check_id'), f.get('message'),
                      f.get('digest_date')) for f in rows])
                conn.commit()
            return len(rows)
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[qa-findings] record skipped (non-fatal): {e}")
            return 0

    def get_qa_findings(self, run_date: str) -> List[Dict]:
        """Return all persisted QA findings for a run_date (YYYY-MM-DD).

        Powers /admin/qa/findings so the overnight fixer agent can pull the
        full list, not just the ~10 the email rendered. Ordered by severity
        (catastrophic first) then user, so the most urgent lead. Read-only."""
        order = ("CASE severity WHEN 'catastrophic' THEN 0 WHEN 'high' THEN 1 "
                 "WHEN 'major' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 "
                 "ELSE 2 END")
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    f"SELECT id, run_date, user_email, bucket, severity, "
                    f"check_id, message, digest_date, created_at "
                    f"FROM qa_findings WHERE run_date = ? "
                    f"ORDER BY {order}, user_email",
                    (run_date,)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                       # noqa: BLE001
            print(f"[qa-findings] read skipped (non-fatal): {e}")
            return []

    def get_recent_qa_findings(self, hours: int = 30) -> List[Dict]:
        """Return QA findings persisted within the last `hours`, newest first.

        Powers the morning report's "found last night" section, which spans a
        single overnight sweep rather than a whole run_date. Ordered by
        created_at DESC so the most recent sweep leads, then severity so the
        worst within it surfaces first. Read-only; fail-soft to []."""
        order = ("CASE severity WHEN 'catastrophic' THEN 0 WHEN 'high' THEN 1 "
                 "WHEN 'major' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 "
                 "ELSE 2 END")
        try:
            cutoff = f"-{int(hours)} hours"
        except (TypeError, ValueError):
            cutoff = "-30 hours"
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    f"SELECT id, run_date, user_email, bucket, severity, "
                    f"check_id, message, digest_date, created_at "
                    f"FROM qa_findings "
                    f"WHERE created_at >= datetime('now', ?) "
                    f"ORDER BY created_at DESC, {order}, user_email",
                    (cutoff,)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                       # noqa: BLE001
            print(f"[qa-findings] recent read skipped (non-fatal): {e}")
            return []

    # -- Finding fingerprints (repeat-offender loop closure, 2026-07-16) --
    # A QA finding for the same underlying digest problem gets re-flagged every
    # night by run_digest_qa, but each night is a fresh qa_findings row with a
    # new created_at, so the morning report had no way to know "this is the same
    # thing you flagged three nights ago." A fingerprint (user + normalized
    # finding text) is stamped once per report build; the sighting history lets
    # the report age each finding and escalate persistent ones. Sightings live
    # in digest_quality_events (kind='finding_seen') so no new table is needed;
    # the (created_at, kind) index already covers the lookup.

    def record_finding_sighting(self, fingerprint: str, user_email: str = None,
                                text: str = None, digest_date: str = None,
                                run_date: str = None) -> bool:
        """Stamp that a fingerprinted finding was seen in TODAY's report. At
        most one sighting per fingerprint per UTC day (idempotent within a day),
        so a re-run of the morning report doesn't inflate the age count. Returns
        True if a new sighting row was written. Fail-soft: append-only telemetry
        must never block the report."""
        fp = (fingerprint or '').strip()
        if not fp:
            return False
        try:
            import json as _json
            with self._connection() as conn:
                # Already seen today? Then this is a re-run, not a new night.
                # Match on the compact-serialized fp fragment (no space after
                # the colon — the insert below uses compact separators).
                dup = conn.execute(
                    "SELECT 1 FROM digest_quality_events "
                    "WHERE kind = 'finding_seen' "
                    "AND date(created_at) = date('now') "
                    "AND detail LIKE ? LIMIT 1",
                    (f'%"fp":{_json.dumps(fp)},%',)).fetchone()
                if dup:
                    return False
                detail = _json.dumps({
                    'fp': fp,
                    'text': (text or '')[:500],
                    'digest_date': digest_date or '',
                    'run_date': run_date or '',
                }, default=str, separators=(',', ':'))[:2000]
                conn.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_email, kind, detail, severity) "
                    "VALUES (?, 'finding_seen', ?, 'info')",
                    (user_email, detail))
                conn.commit()
            return True
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[finding-fingerprint] sighting record skipped: {e}")
            return False

    def get_finding_sighting_history(self, fingerprints=None,
                                     lookback_days: int = 45) -> Dict:
        """For each fingerprint, return its sighting history within the lookback
        window: {fp: {'first_seen': 'YYYY-MM-DD', 'days': N (distinct UTC days
        seen), 'last_seen': 'YYYY-MM-DD'}}. `fingerprints` may be a set/list to
        scope the read; None returns all. Read-only; fail-soft to {}."""
        try:
            import json as _json
            want = None
            if fingerprints is not None:
                want = {(f or '').strip() for f in fingerprints if (f or '').strip()}
                if not want:
                    return {}
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT detail, date(created_at) AS d "
                    "FROM digest_quality_events "
                    "WHERE kind = 'finding_seen' "
                    "AND created_at >= datetime('now', ?)",
                    (f'-{int(lookback_days)} days',)).fetchall()
            hist = {}
            for detail, d in rows:
                if not detail:
                    continue
                try:
                    payload = _json.loads(detail) or {}
                except (ValueError, TypeError):
                    continue
                fp = (payload.get('fp') or '').strip()
                if not fp or (want is not None and fp not in want):
                    continue
                rec = hist.setdefault(fp, {'days_set': set(), 'text': ''})
                if d:
                    rec['days_set'].add(d)
                if not rec['text'] and payload.get('text'):
                    rec['text'] = payload['text']
            out = {}
            for fp, rec in hist.items():
                days = sorted(rec['days_set'])
                if not days:
                    continue
                out[fp] = {
                    'first_seen': days[0],
                    'last_seen': days[-1],
                    'days': len(days),
                    'text': rec.get('text', ''),
                }
            return out
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[finding-fingerprint] history read skipped: {e}")
            return {}

    def record_finding_repaired(self, fingerprint: str, note: str = None,
                                user_email: str = None) -> bool:
        """Mark a fingerprinted QA finding REPAIRED (repair-queue loop closure,
        2026-07-29). The spot-check reported nightly but nothing recorded that
        a flagged item was actually fixed, so the worklist could only grow and
        a lapsed repair habit was invisible. A repair event closes the loop:
        the finding leaves the open queue, and a LATER re-occurrence (a
        qa_findings row newer than the repair) re-opens it automatically —
        so a repair that didn't stick cannot stay silently 'done'. Lives in
        digest_quality_events (kind='finding_repaired'); no new table."""
        fp = (fingerprint or '').strip()
        if not fp:
            return False
        try:
            import json as _json
            detail = _json.dumps({
                'fp': fp,
                'note': (note or '')[:500],
            }, default=str, separators=(',', ':'))[:2000]
            with self._connection() as conn:
                conn.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_email, kind, detail, severity) "
                    "VALUES (?, 'finding_repaired', ?, 'info')",
                    (user_email, detail))
                conn.commit()
            return True
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[qa-repair] repair record skipped: {e}")
            return False

    def get_finding_repairs(self, lookback_days: int = 45) -> Dict:
        """{fingerprint: latest repaired_at ('YYYY-MM-DD HH:MM:SS')} within the
        lookback window. Read-only; fail-soft to {}."""
        try:
            import json as _json
            with self._connection() as conn:
                rows = conn.execute(
                    "SELECT detail, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind = 'finding_repaired' "
                    "AND created_at >= datetime('now', ?)",
                    (f'-{int(lookback_days)} days',)).fetchall()
            out = {}
            for detail, created_at in rows:
                try:
                    fp = ((_json.loads(detail) or {}).get('fp') or '').strip()
                except (ValueError, TypeError):
                    continue
                if fp and (fp not in out or str(created_at) > out[fp]):
                    out[fp] = str(created_at)
            return out
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[qa-repair] repairs read skipped: {e}")
            return {}

    def finding_fix_signals_since(self, lookback_days: int = 45) -> List[Dict]:
        """Return positive 'this got worked on' signals per user in the window,
        for the morning report's [FIXED since] disposition. A fix signal is a
        digest_quality_events row of kind admin_edit / deep_rescan_outcome /
        auto_fixed — i.e. someone (or the fixer agent) actually touched that
        user's items. Returns [{'user_email','kind','created_at'}], newest
        first. Conservative by construction: only positive-action kinds count;
        a mere re-flag is never a fix. Read-only; fail-soft to []."""
        kinds = ('admin_edit', 'deep_rescan_outcome', 'auto_fixed')
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                q = (
                    "SELECT user_email, kind, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind IN (%s) "
                    "AND created_at >= datetime('now', ?) "
                    "AND user_email IS NOT NULL AND user_email != '' "
                    "ORDER BY created_at DESC"
                    % ','.join('?' for _ in kinds))
                rows = conn.execute(
                    q, (*kinds, f'-{int(lookback_days)} days')).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[finding-fingerprint] fix-signal read skipped: {e}")
            return []

    # ============ SMS ============

    @staticmethod
    def _phone_last4(phone: str) -> str:
        digits = ''.join(c for c in (phone or '') if c.isdigit())
        return digits[-4:] if digits else ''

    def is_phone_opted_out(self, phone: str) -> bool:
        """True if this phone has an active STOP opt-out. Fail-CLOSED: any
        error returns True so we never text a number we can't verify."""
        if not phone:
            return True
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT 1 FROM sms_optouts WHERE phone = ? LIMIT 1",
                    (phone.strip(),)).fetchone()
            return row is not None
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] opt-out check failed, treating as opted-out: {e}")
            return True

    def add_sms_optout(self, phone: str, user_id: str = None) -> bool:
        """Persist a STOP opt-out. Idempotent (UNIQUE(phone))."""
        if not phone:
            return False
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO sms_optouts (phone, user_id) "
                    "VALUES (?, ?)", (phone.strip(), user_id))
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] add opt-out failed (non-fatal): {e}")
            return False

    def remove_sms_optout(self, phone: str) -> bool:
        """Clear an opt-out (START/UNSTOP). Idempotent."""
        if not phone:
            return False
        try:
            with self._connection() as conn:
                conn.execute("DELETE FROM sms_optouts WHERE phone = ?",
                             (phone.strip(),))
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] remove opt-out failed (non-fatal): {e}")
            return False

    def log_sms(self, direction: str, phone: str = '', body: str = '',
                status: str = '') -> None:
        """Append an SMS log row. Stores ONLY phone last-4 + a 40-char body
        preview — never the full number or full body. Fail-open."""
        try:
            with self._connection() as conn:
                conn.execute(
                    "INSERT INTO sms_log (direction, phone_last4, body_preview, status) "
                    "VALUES (?, ?, ?, ?)",
                    (direction, self._phone_last4(phone),
                     (body or '')[:40], status))
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] log write failed (non-fatal): {e}")

    def get_sms_log(self, limit: int = 100) -> List[Dict]:
        """Recent SMS log rows, newest first. Read-only, for /admin/sms/status."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT id, direction, phone_last4, body_preview, status, "
                    "created_at FROM sms_log ORDER BY id DESC LIMIT ?",
                    (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] log read failed (non-fatal): {e}")
            return []

    def set_user_sms_optin(self, user_id: str, phone: str) -> bool:
        """Record explicit SMS consent from the settings opt-in form: store the
        E.164 phone + stamp sms_opted_in_at (the consent record carriers require
        for toll-free verification). Also clears any prior STOP opt-out for this
        phone so a re-subscribe via the form takes effect. Returns True on write.
        """
        phone = (phone or '').strip()
        if not user_id or not phone:
            return False
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE users SET phone = ?, "
                    "sms_opted_in_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (phone, user_id))
                # A fresh explicit opt-in supersedes an earlier STOP.
                conn.execute("DELETE FROM sms_optouts WHERE phone = ?", (phone,))
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] set opt-in failed (non-fatal): {e}")
            return False

    def clear_user_sms_optin(self, user_id: str) -> bool:
        """Clear SMS consent (user unchecks / removes their number)."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE users SET sms_opted_in_at = NULL WHERE id = ?",
                    (user_id,))
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] clear opt-in failed (non-fatal): {e}")
            return False

    def attribute_sms_items_to_kid(self, user_id: str, source_email_id: str,
                                   kid_name: str,
                                   overwrite: bool = False) -> int:
        """Set child_name on the rows minted from ONE inbound SMS.

        Backs the optional "Which kid? Reply Jack, Lucie, or both." tag-on:
        the items are already committed, so this only refines attribution
        and never creates or deletes anything. Scoped to one source message
        so a stray name can't re-label unrelated rows. Returns rows updated.

        Default targets only kid-LESS rows (blank/Family/Unknown/both).
        overwrite=True also replaces a real prior name -- the correction
        path (red-team 2026-08-03: parser guessed Jack, she texted "Lucie"
        to fix it, and the fill-blanks-only update returned 0 so her
        correction was apologized at and the wrong kid persisted). Callers
        must keep overwrite scoped to the message she is actively
        answering about, never a broad sweep."""
        if not (user_id and source_email_id and (kid_name or '').strip()):
            return 0
        kid = kid_name.strip()
        n = 0
        blank_filter = ("AND (child_name IS NULL OR child_name = '' "
                        "     OR lower(child_name) IN "
                        "        ('family','unknown','both'))")
        try:
            with self._connection() as conn:
                for table in ('pending_events', 'action_items'):
                    # kid_write_source='user': she texted the kid's name
                    # herself, so the door-kid restamp sweep must never
                    # undo it (0027 lesson, Alembic 0034).
                    cur = conn.execute(
                        f"UPDATE {table} SET child_name = ?, "
                        f"kid_write_source = 'user' "
                        f"WHERE user_id = ? AND source_email_id = ? "
                        f"{'' if overwrite else blank_filter}",
                        (kid, user_id, source_email_id))
                    n += cur.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] kid attribution failed (non-fatal): {e}")
            return 0
        return n

    def undo_sms_source(self, user_id: str, source_email_id: str,
                        reason: str = 'user_undo') -> int:
        """Remove every row minted from ONE inbound message (the UNDO
        escape hatch, founder 2026-07-28).

        Uses the same recoverable HIDE the digest uses for filtered items
        rather than a hard delete — so an accidental UNDO (or a free-text
        correction misfire, reason='user_correction') is recoverable and
        the provenance trail survives. Scoped to a single source_email_id
        so it can never reach anything she did not just send. Returns rows
        affected."""
        if not (user_id and source_email_id):
            return 0
        n = 0
        try:
            with self._connection() as conn:
                for table in ('pending_events', 'action_items'):
                    cur = conn.execute(
                        f"UPDATE {table} SET hidden_at = CURRENT_TIMESTAMP, "
                        f"hidden_reason = ? "
                        f"WHERE user_id = ? AND source_email_id = ? "
                        f"AND hidden_at IS NULL",
                        (reason, user_id, source_email_id))
                    n += cur.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] undo failed (non-fatal): {e}")
            return 0
        return n

    def rename_sms_source_title(self, user_id: str, source_email_id: str,
                                new_title: str) -> int:
        """Rewrite the title/task of every un-hidden row minted from ONE
        inbound SMS (the free-text correction path, e.g. "it's not tie-dye
        day, it's just called X"). Same source_email_id scoping discipline
        as undo_sms_source — can never reach a row from a different
        message. Returns rows affected."""
        new_title = (new_title or '').strip()
        if not (user_id and source_email_id and new_title):
            return 0
        n = 0
        try:
            with self._connection() as conn:
                for table, col in (('pending_events', 'title'),
                                   ('action_items', 'task')):
                    cur = conn.execute(
                        f"UPDATE {table} SET {col} = ? "
                        f"WHERE user_id = ? AND source_email_id = ? "
                        f"AND hidden_at IS NULL",
                        (new_title, user_id, source_email_id))
                    n += cur.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] rename failed (non-fatal): {e}")
            return 0
        return n

    def get_sms_source_items(self, user_id: str,
                             source_email_id: str) -> List[Dict]:
        """Un-hidden rows minted from ONE inbound SMS, normalized to a
        common shape (kind/title/date/child_name), for the free-text
        correction classifier's prompt context. Never touches a different
        message's rows."""
        if not (user_id and source_email_id):
            return []
        out = []
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                for row in conn.execute(
                        "SELECT title, start_time AS date, child_name "
                        "FROM pending_events "
                        "WHERE user_id = ? AND source_email_id = ? "
                        "AND hidden_at IS NULL",
                        (user_id, source_email_id)).fetchall():
                    d = dict(row)
                    d['kind'] = 'event'
                    out.append(d)
                for row in conn.execute(
                        "SELECT task AS title, deadline AS date, child_name "
                        "FROM action_items "
                        "WHERE user_id = ? AND source_email_id = ? "
                        "AND hidden_at IS NULL",
                        (user_id, source_email_id)).fetchall():
                    d = dict(row)
                    d['kind'] = 'action'
                    out.append(d)
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] source items lookup failed (non-fatal): {e}")
            return []
        return out

    # ============ RIGHT-MOMENT SMS (SMS PRD Phase 1) ============

    def get_sms_optin_users(self) -> List[Dict]:
        """Active users who have personally opted into SMS (phone +
        consent stamp). This IS beta membership as of the 2026-07-18 open
        beta — the tick iterates this, never the whole user table."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT * FROM users WHERE is_active = 1 "
                    "AND phone IS NOT NULL AND phone != '' "
                    "AND sms_opted_in_at IS NOT NULL").fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] opt-in user query failed (non-fatal): {e}")
            return []

    def claim_sms_moment(self, user_id: str, local_date: str,
                         purpose: str = 'right_moment',
                         item_keys: str = '') -> bool:
        """Atomically claim tonight's moment slot for a user. Returns True if
        THIS call claimed it (we may send), False if already claimed (another
        tick got there first, or a DB error — fail toward NOT sending).
        The UNIQUE(user_id, local_date, purpose) constraint is the guard."""
        if not user_id or not local_date:
            return False
        try:
            with self._connection() as conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO sms_moments "
                    "(user_id, local_date, purpose, item_keys) "
                    "VALUES (?, ?, ?, ?)",
                    (user_id, local_date, purpose, item_keys or ''))
                return cur.rowcount == 1
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] claim failed (treating as claimed): {e}")
            return False

    def stamp_sms_moment(self, user_id: str, local_date: str,
                         status: str, purpose: str = 'right_moment') -> None:
        """Record the outcome ('sent' | 'failed') on tonight's claim."""
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE sms_moments SET status = ?, "
                    "sent_at = CASE WHEN ? = 'sent' THEN CURRENT_TIMESTAMP "
                    "ELSE sent_at END "
                    "WHERE user_id = ? AND local_date = ? AND purpose = ?",
                    (status, status, user_id, local_date, purpose))
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] stamp failed (non-fatal): {e}")

    def get_sms_moment(self, user_id: str, local_date: str,
                       purpose: str = 'right_moment') -> Optional[Dict]:
        """Tonight's claim row for a user, or None."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM sms_moments WHERE user_id = ? "
                    "AND local_date = ? AND purpose = ?",
                    (user_id, local_date, purpose)).fetchone()
            return dict(row) if row else None
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] get failed (non-fatal): {e}")
            return None

    def count_sent_sms_moments(self, user_id: str) -> int:
        """How many moment texts this user has ever been sent. 0 means the
        next one is their first ever (gets the one-time STOP suffix)."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT COUNT(*) FROM sms_moments "
                    "WHERE user_id = ? AND status = 'sent'",
                    (user_id,)).fetchone()
            return int(row[0]) if row else 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] count failed (non-fatal): {e}")
            return 0

    def get_last_digest_sent_at(self, user_id: str) -> Optional[str]:
        """MAX(sent_at) from digest_history for a user, or None if they have
        never been sent a digest. Feeds the already-surfaced rule: a moment
        text may only echo items the parent has already seen in a digest."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT MAX(sent_at) FROM digest_history WHERE user_id = ?",
                    (user_id,)).fetchone()
            return row[0] if row and row[0] else None
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] last-digest lookup failed (non-fatal): {e}")
            return None

    # ---- Inbound-SMS confirm-before-add hold (SMS inbound Phase 1) ----

    def add_sms_pending_confirm(self, message_sid: str, user_id: str,
                                owner_uid: str, payload: str) -> bool:
        """Park a parsed-but-unconfirmed SMS payload keyed by MessageSid.
        Idempotent on message_sid (UNIQUE) so a Twilio retry of the same
        inbound doesn't create a second hold. Returns True if THIS call
        inserted the row, False if it already existed or on error."""
        message_sid = (message_sid or '').strip()
        if not message_sid or not user_id:
            return False
        try:
            with self._connection() as conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO sms_pending_confirms "
                    "(message_sid, user_id, owner_uid, payload) "
                    "VALUES (?, ?, ?, ?)",
                    (message_sid, user_id, owner_uid, payload or ''))
                return cur.rowcount == 1
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-inbound] pending-confirm insert failed (non-fatal): {e}")
            return False

    def get_newest_pending_confirm(self, user_id: str,
                                   max_age_hours: int = 48) -> Optional[Dict]:
        """The newest still-pending (un-consumed, un-expired) confirm hold for
        a user, or None. Expiry is enforced here at read time: a payload older
        than max_age_hours is treated as gone (a stale YES commits nothing).
        Used when a plain 'YES' arrives — we commit the most recent thing they
        sent."""
        if not user_id:
            return None
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT * FROM sms_pending_confirms "
                    "WHERE user_id = ? AND status = 'pending' "
                    "AND created_at >= datetime('now', ?) "
                    "ORDER BY id DESC LIMIT 1",
                    (user_id, f'-{int(max_age_hours)} hours')).fetchone()
            return dict(row) if row else None
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-inbound] pending-confirm read failed (non-fatal): {e}")
            return None

    def mark_pending_confirm_consumed(self, confirm_id: int) -> bool:
        """Flip a confirm hold to 'consumed' after its payload is committed, so
        a second YES can't re-add the same items. Returns True on the write."""
        try:
            with self._connection() as conn:
                conn.execute(
                    "UPDATE sms_pending_confirms SET status = 'consumed', "
                    "consumed_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (int(confirm_id),))
            return True
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-inbound] pending-confirm consume failed (non-fatal): {e}")
            return False

    def get_moment_candidate_events(self, user_id: str,
                                    date_str: str) -> List[Dict]:
        """Live (not dismissed/hidden) events dated date_str (YYYY-MM-DD).
        date(start_time) handles both bare dates and ISO datetimes; malformed
        start_time yields NULL and simply doesn't match (precision > recall)."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT event_id, title, child_name, start_time, "
                    "created_at, source_email_id, thread_id "
                    "FROM pending_events WHERE user_id = ? "
                    "AND date(start_time) = ? "
                    "AND dismissed_at IS NULL AND hidden_at IS NULL "
                    "ORDER BY created_at, event_id",
                    (user_id, date_str)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] event query failed (non-fatal): {e}")
            return []

    def get_moment_candidate_actions(self, user_id: str,
                                     date_str: str) -> List[Dict]:
        """Live (not done/dismissed/hidden) action items due date_str."""
        try:
            with self._connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT item_id, task, child_name, item_type, deadline, "
                    "created_at, source_email_id, thread_id "
                    "FROM action_items WHERE user_id = ? "
                    "AND date(deadline) = ? AND done = 0 "
                    "AND dismissed_at IS NULL AND hidden_at IS NULL "
                    "ORDER BY created_at, item_id",
                    (user_id, date_str)).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:                        # noqa: BLE001
            print(f"[sms-moment] action query failed (non-fatal): {e}")
            return []
