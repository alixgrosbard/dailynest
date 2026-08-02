"""camp_week_authority.py — cross-item contradiction guard for camp
week-number claims.

THE CLASS (Aug 1 punch list Fix 2, allisonrothbart): a camp's weekly
newsletter stamps its OWN camp-wide week count ("Week 6 Spirit Day") onto
every family on its mailing list, regardless of when any individual family's
session actually starts. When a family's session hasn't started yet, that
newsletter's claim is asserted onto them anyway. allisonrothbart's own
registration email (an early, authoritative, family-specific fact: "First
Day of Hampton Country Day Camp" on Aug 15) sat right next to a newsletter-
derived item ("Week 6 Spirit Day", HCDC t-shirt reminder) dated Aug 5 — TEN
DAYS BEFORE her own first day. Camp can't be in "Week 6" for a family that
hasn't started camp yet; the two stored items flatly contradict each other.

This module compares ONE STORED ITEM against ANOTHER (not a title in
isolation): it looks for a "First Day of {camp}" anchor event — the friendly
milestone title `attribution_rules.camp_milestone_title` already mints for a
first-day extraction — and, for every OTHER unhidden event about that SAME
camp AND the SAME kid attribution, flags any row dated BEFORE that anchor
whose own text asserts a camp-wide week-number / in-session claim. Those rows
are unreliable for this family specifically (the newsletter's week-count
doesn't apply to them yet), so the caller hides them RECOVERABLY (never
deletes).

SAME-KID SCOPING (dn-principal review, 2026-08-02): a two-kid household can
have each kid on a DIFFERENT session at a same-named camp — Kid A's "First Day
of Sunshine Day Camp" anchor on Aug 15 does not make Kid B's genuinely correct
"Week 6, pack a raincoat" (Kid B's own session actually started earlier) a
contradiction. Matching on camp name alone, ignoring WHO each item is about,
produced exactly that false positive. An anchor only reconciles a candidate
row that is about the SAME kid, or where BOTH are Family/whole-household
attributed (neither is kid-specific) — a kid-specific candidate is never
compared against a differently-kid-specific or generic anchor, and vice
versa. This trades a narrow false-negative (a genuinely blank/family-tagged
row that IS actually about the anchor's kid, mis-scoped as generic) for never
silently hiding a different kid's correct item — the safer direction.

Pure + side-effect-free except `enabled()` (reads an env var). No DB, no
model call. Fail-open: `find_contradictions` never raises; on any
unexpected input shape it returns an empty list rather than guess.
"""
import os
import re

# "First Day of {camp}" — the exact literal format
# attribution_rules.camp_milestone_title mints for a first-day extraction.
_FIRST_DAY_RE = re.compile(r'^\s*first\s+day\s+of\s+(.+?)\s*$', re.IGNORECASE)

# A camp-wide week-number or in-session assertion ("Week 6", "week 12",
# "camp is in session"). Deliberately narrow — this only fires on an
# explicit week/session claim, never on ordinary camp logistics text.
_WEEK_ASSERT_RE = re.compile(r'\bweek\s*\d+\b|\bin\s+session\b', re.IGNORECASE)

# Camp names are always multi-word program names in practice; require a
# reasonably long compressed key so a short/generic anchor can't false-match
# unrelated text (mirrors the >=4/>=6 length guards used elsewhere in
# attribution_rules.py's camp matching).
_MIN_CAMP_KEY_LEN = 6

# Generic / whole-household attribution values — collapsed to one bucket
# ('') so two GENERIC rows about the same camp can still reconcile against
# each other. Anything else is treated as a specific, named kid.
_GENERIC_KID_VALUES = ('', 'family', 'both', 'unknown', 'none')


def _compress(s):
    return re.sub(r'[^a-z0-9]', '', (s or '').lower())


def _text(item):
    return ' '.join(
        str(item.get(k) or '') for k in ('title', 'task', 'description')
    ).strip()


def _event_date(item):
    return (item.get('start_time') or item.get('date') or '')[:10]


def _kid_key(item):
    """Normalized attribution key for SAME-KID scoping. Every generic/
    whole-household value collapses to '' so two generic rows can still
    reconcile against each other; any other value is a specific kid name and
    only matches an identical specific-kid value (never a generic one)."""
    raw = (item.get('child') or item.get('child_name') or '').strip().lower()
    return '' if raw in _GENERIC_KID_VALUES else raw


def enabled() -> bool:
    """CAMP_WEEK_AUTHORITY_GUARD_ENABLED. Default OFF; read at call time.
    OFF = the caller never invokes find_contradictions, so behavior is
    byte-identical to today."""
    v = (os.environ.get('CAMP_WEEK_AUTHORITY_GUARD_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def find_contradictions(events):
    """Pure. `events` is a list of event-shaped dicts (title, description,
    start_time/date, event_id, child/child_name). Returns a list of dicts:
        {'event_id', 'camp_name', 'anchor_date', 'event_date'}
    naming every event that (a) mentions the SAME camp as a known
    'First Day of {camp}' anchor row, (b) is about the SAME kid as that
    anchor (or both are Family/whole-household attributed — see _kid_key),
    (c) is dated strictly BEFORE the anchor's date, and (d) asserts a
    camp-wide week-number/in-session claim. An anchor row itself is never
    flagged. Fail-open: any unexpected shape is skipped, never raised."""
    try:
        if not events:
            return []
        # Pass 1: collect anchors — (camp_key, kid_key) -> (earliest_date, display_name).
        anchors = {}
        for e in events:
            if not isinstance(e, dict):
                continue
            title = (e.get('title') or '').strip()
            m = _FIRST_DAY_RE.match(title)
            if not m:
                continue
            camp_name = m.group(1).strip()
            camp_key = _compress(camp_name)
            if len(camp_key) < _MIN_CAMP_KEY_LEN:
                continue
            d = _event_date(e)
            if not d:
                continue
            key = (camp_key, _kid_key(e))
            prev = anchors.get(key)
            if prev is None or d < prev[0]:
                anchors[key] = (d, camp_name)
        if not anchors:
            return []

        # Pass 2: any OTHER event mentioning the same camp AND the same kid
        # attribution as an anchor, dated before it, asserting a week-number/
        # in-session claim.
        out = []
        for e in events:
            if not isinstance(e, dict):
                continue
            title = (e.get('title') or '').strip()
            if _FIRST_DAY_RE.match(title):
                continue  # never touch an anchor row itself
            blob = _compress(_text(e))
            if not blob:
                continue
            d = _event_date(e)
            if not d:
                continue
            kid_key = _kid_key(e)
            for (camp_key, anchor_kid_key), (anchor_date, camp_name) in anchors.items():
                if anchor_kid_key != kid_key:
                    continue  # different kid (or generic vs specific) -> not comparable
                if camp_key not in blob:
                    continue
                if d >= anchor_date:
                    continue  # not before the family's known first day -> fine
                if not _WEEK_ASSERT_RE.search(_text(e)):
                    continue  # no week/session claim -> nothing contradictory
                out.append({
                    'event_id': e.get('event_id'),
                    'camp_name': camp_name,
                    'anchor_date': anchor_date,
                    'event_date': d,
                })
                break  # one contradiction reason is enough per row
        return out
    except Exception as exc:
        print(f"[camp-week-authority] skipped (non-fatal): {exc}")
        return []
