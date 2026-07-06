"""
LUP — Learned User Patterns
===========================

Pure feature extraction for the Phase B aggregator. Given an item
(a `pending_events` or `action_items` row dict) plus the user's
context (registered children with grades), emits the
`(feature_type, feature_value, display_label)` tuples that the
item contributes evidence toward.

Pure functions only — no DB reads, no DB writes. The aggregator
(Phase B.2 onward) calls these to project each item into pattern
buckets, then writes the counters to `learned_patterns`.

Architectural firewall (enforced by assert): `feature_type` may
NEVER be 'sender_domain'. LUP learns the USER (item features),
never the SENDER. See `memory/lup_rate_based_promotion.md` and
the A1 incident (killed 2026-05-13).
"""

from __future__ import annotations
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple


# === Feature-type vocabulary =================================

# Closed set of feature_types the aggregator may promote patterns on.
# Adding a new type requires extending the appropriate `*_for(item)`
# helper below and adding a label map. sender_domain is intentionally
# absent — see firewall assert in _validate_feature_type().
VALID_FEATURE_TYPES = frozenset({
    'grade', 'activity_type', 'kid_match', 'item_type',
})


# === Activity-type labels ====================================
# Plain-English labels for each of the 13 parser-emitted buckets
# (source of truth for the bucket set: main.py:_VALID_ACTIVITY_TYPES).
ACTIVITY_TYPE_LABELS = {
    'school':       'School events',
    'sports':       'Sports events',
    'arts':         'Arts events',
    'academic':     'Academic events',
    'fundraising':  'Fundraising events',
    'medical':      'Medical appointments',
    'commerce':     'Order confirmations & receipts',
    'kid_party':    'Kid birthday parties',
    'other_social': 'Family & adult social events',
    'admin':        'Forms & paperwork',
    'camp':         'Camp programs',
    'religious':    'Religious / community events',
    'other':        'Other',
}


# === Grade labels ===========================================
# Pre-school stages live at negative ints per the children.grade
# convention (-3 = not-in-school-yet, -2 = daycare/preschool,
# -1 = Pre-K, 0 = K, 1-12 = grades). See web_server.py:GRADE_LABELS.
GRADE_LABELS_BY_INT = {
    -3: 'Not-in-school-yet events',
    -2: 'Daycare / preschool events',
    -1: 'Pre-K events',
     0: 'Kindergarten events',
     1: '1st grade events',
     2: '2nd grade events',
     3: '3rd grade events',
     4: '4th grade events',
     5: '5th grade events',
     6: '6th grade events',
     7: '7th grade events',
     8: '8th grade events',
     9: '9th grade events',
    10: '10th grade events',
    11: '11th grade events',
    12: '12th grade events',
}


# === Item-type labels =======================================
ITEM_TYPE_LABELS = {
    'event':        'Calendar events',
    'action':       'Action items',
    'announcement': 'Schedule changes & announcements',
}


# === Grade-parsing regexes ===================================
# Mirror the migration in database.py's A.2 class_identifier parse.
_PRE_K_RE     = re.compile(r'pre.?k|prek\b', re.IGNORECASE)
_NURSERY_RE   = re.compile(r'\bnursery\b', re.IGNORECASE)
_DAYCARE_RE   = re.compile(r'\b(daycare|pre.?school|preschool)\b', re.IGNORECASE)
_K_RE         = re.compile(r'\bkindergarten\b', re.IGNORECASE)
_GRADE_NUM_RE = re.compile(r'\b(\d{1,2})(?:st|nd|rd|th)?\s*grade\b', re.IGNORECASE)


# === Family / unknown-attribution constants ==================
# Strings the parser may emit in `child_name` that mean "no specific
# kid" rather than a kid name lookup miss. Anything OUTSIDE this set
# AND not matching a registered kid is flagged 'unattached' and
# excluded from pattern eligibility — designer panel review flagged
# that "kid_match: none" reads as a bug confession to users.
_FAMILY_TOKENS = frozenset({'family', 'both', 'all', 'unknown', ''})


# === Internal helpers ========================================

def _parse_grade_from_text(text: str) -> Optional[int]:
    """Return the grade implied by free-form text, or None.
    Vocabulary identical to children.grade (negative ints for
    pre-K stages, 0 for K, 1-12 for grades)."""
    if not text:
        return None
    s = text.strip()
    if _PRE_K_RE.search(s):
        return -1
    if _DAYCARE_RE.search(s) or _NURSERY_RE.search(s):
        return -2
    if _K_RE.search(s):
        return 0
    m = _GRADE_NUM_RE.search(s)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 12:
            return n
    return None


def _match_registered_kid(name: str, children: List[Dict]) -> Optional[Dict]:
    """Find a registered kid by case-insensitive match against
    `name` or any `nicknames`. Returns the matching child dict
    (including its `id`) or None."""
    if not name:
        return None
    name_l = name.strip().lower()
    if not name_l:
        return None
    for child in children:
        if (child.get('name') or '').strip().lower() == name_l:
            return child
        nns = child.get('nicknames') or []
        if isinstance(nns, list):
            for nn in nns:
                if nn and str(nn).strip().lower() == name_l:
                    return child
    return None


def _validate_feature_type(feature_type: str) -> None:
    """Architectural firewall. `sender_domain` is NEVER a pattern
    feature.

    Uses `raise ValueError` (not `assert`) so the firewall holds
    even when Python is run with `-O` (which strips asserts). The
    panel review of Phase D explicitly called this out as a single
    flag-flip away from disabling the A1-recurrence guard.

    Killed-feature reference: A1 silently blocked school senders
    when dismiss-count crossed a threshold; mothers missed
    permission slips. LUP replaces it by learning USER features
    only. The firewall lives at the schema level
    (learned_patterns has no sender_domain column) AND here
    (feature-extraction code path)."""
    if feature_type == 'sender_domain':
        raise ValueError(
            "Architectural firewall: sender_domain cannot be a "
            "pattern feature. LUP learns item features, not senders. "
            "See memory/lup_rate_based_promotion.md and the A1 "
            "incident."
        )
    if feature_type not in VALID_FEATURE_TYPES:
        raise ValueError(
            f"Unknown feature_type {feature_type!r}. Add to "
            f"VALID_FEATURE_TYPES and extend the corresponding "
            f"*_for() helper before emitting it."
        )


# === Public API: per-feature extractors =====================

def kid_match_for(
    item: Dict,
    user_context: Dict,
) -> Tuple[str, Optional[str]]:
    """Compute kid_match for an item.

    Returns `(feature_value, display_label)` where feature_value is
    one of:
      - `'kid:<child_id>'` — item is attributed to a registered kid.
        display_label is e.g. 'Events for Emma'.
      - `'family'` — item is for the whole family / all kids.
        display_label is 'Family events'.
      - `'unattached'` — parser tagged the item with a name we don't
        recognize as a registered kid. display_label is None and the
        aggregator MUST exclude these from pattern eligibility
        (designer panel review: "kid_match: none" reads as a bug
        confession in user-facing copy).
    """
    child_name = (item.get('child_name') or item.get('child') or '').strip()
    children = user_context.get('children') or []

    if not child_name or child_name.lower() in _FAMILY_TOKENS:
        # "Events not tied to a specific kid" is honest about what this
        # bucket captures: items the parser tagged with Family/Both/
        # Unknown OR couldn't attribute to a registered kid. Designer
        # panel review caught that the prior label "Family events"
        # read as "we're filtering events for the whole family"
        # — wrong framing and revoke-bait.
        return ('family', "Events not tied to a specific kid")

    # Multi-kid value (shared-camp fanout: 'Benjamin,Jonah'): not tied to ONE
    # kid, so bucket it as the shared/family signal rather than letting it fall
    # through to _match_registered_kid, which fails the exact match and returns
    # 'unattached' — a value the aggregator drops on the floor and which reads
    # as a bug confession in user-facing copy. 2026-07-06.
    if ',' in child_name:
        return ('family', "Events not tied to a specific kid")

    matched = _match_registered_kid(child_name, children)
    if matched:
        kid_id = matched.get('id') or matched.get('name') or 'unknown'
        kid_name = matched.get('name') or 'this kid'
        return (f'kid:{kid_id}', f'Events for {kid_name}')

    # Parser-attributed to a name we don't know — excluded from
    # patterns. The aggregator drops these on the floor.
    return ('unattached', None)


def grade_for(item: Dict) -> Tuple[Optional[int], Optional[str]]:
    """Find the grade implied by an item's title / description /
    source_subject / task. Returns `(grade_int, display_label)`
    or `(None, None)` if no grade is inferable.

    The aggregator dispatches grade patterns by absolute grade
    value, not by distance-from-user's-kids. Distance/relevance
    is the dismissal-rate aggregator's job to discover, not this
    function's to encode."""
    haystack = ' '.join([
        str(item.get('title') or ''),
        str(item.get('task') or ''),
        str(item.get('description') or ''),
        str(item.get('source_subject') or ''),
    ])
    g = _parse_grade_from_text(haystack)
    if g is None:
        return (None, None)
    return (g, GRADE_LABELS_BY_INT.get(g, f'Grade {g} events'))


def activity_type_for(item: Dict) -> Tuple[Optional[str], Optional[str]]:
    """Pass-through of the parser-set activity_type column. Returns
    `(activity_type, display_label)` or `(None, None)` if the parser
    hasn't tagged this item yet (pre-A.3 rows are NULL)."""
    at = (item.get('activity_type') or '').strip().lower()
    if not at or at not in ACTIVITY_TYPE_LABELS:
        return (None, None)
    return (at, ACTIVITY_TYPE_LABELS[at])


def item_type_for(item: Dict) -> Tuple[Optional[str], Optional[str]]:
    """Derive the item_type feature. pending_events with
    memory_type='schedule_change' bucket as 'announcement';
    everything else from pending_events is 'event'. action_items
    bucket as 'action' regardless of their internal item_type
    column (which is 'action' / 'bring' / etc — too granular for
    LUP)."""
    if 'task' in item:
        it = 'action'
    else:
        mt = (item.get('memory_type') or 'durable').strip().lower()
        it = 'announcement' if mt == 'schedule_change' else 'event'
    if it in ITEM_TYPE_LABELS:
        return (it, ITEM_TYPE_LABELS[it])
    return (None, None)


# === Public API: aggregate extractor ========================

# === Phase D scoring constants ==============================
#
# A score in [0, 1] is computed per item against the user's active
# patterns. Items below HIDE_THRESHOLD get silently filtered out of
# the digest by Phase D.1's renderer pass. Math-protected items
# (priority, kid_match=registered kid) get floor scores that keep
# them above the threshold by construction — they CANNOT be hidden
# regardless of how many patterns match.

DEFAULT_SCORE = 0.5
HIDE_THRESHOLD = 0.25
NEGATIVE_PATTERN_WEIGHT = 0.30

PRIORITY_FLOOR = 0.5      # parser-flagged priority or urgency=high or deadline-imminent
KID_MATCH_FLOOR = 0.3     # items attributed to a registered kid — almost never hidden

# Items with a deadline / date within this many days are treated as
# priority-floor protected. Closes the gap where the parser's
# `priority` flag isn't reliably present on dicts pulled from the DB
# pending_events table (column wasn't persisted in earlier phases).
PROTECTED_DEADLINE_WINDOW_DAYS = 7


def _item_is_high_priority(item: Dict, now: Optional[datetime] = None) -> bool:
    """Multi-source priority check. Returns True if ANY of:
      - item.get('priority') is truthy (parser-emitted flag)
      - item.get('urgency') == 'high' (action_items.urgency)
      - the item has a date/deadline within
        PROTECTED_DEADLINE_WINDOW_DAYS from now

    All three pathways floor the LUP score at PRIORITY_FLOOR (0.5)
    in score_item — well above HIDE_THRESHOLD (0.25). This is the
    structural guarantee that permission slips, time-sensitive
    items, and parser-flagged priorities can NEVER be silently
    hidden, regardless of how many Active patterns match."""
    if item.get('priority'):
        return True
    urgency = (item.get('urgency') or '').strip().lower()
    if urgency == 'high':
        return True
    # Deadline / date check — pending_events uses 'date' (parser)
    # or 'start_time' (DB column); action_items uses 'deadline'.
    raw = (
        item.get('deadline')
        or item.get('date')
        or item.get('start_time')
        or ''
    )
    if not raw:
        return False
    raw = str(raw).strip()[:10]  # 'YYYY-MM-DD' prefix
    if len(raw) < 10:
        return False
    try:
        d = datetime.strptime(raw, '%Y-%m-%d')
    except ValueError:
        return False
    if now is None:
        now = datetime.utcnow()
    # Past or today counts as imminent (it might still need action).
    # Future items: protect if within the configured window.
    delta_days = (d - now).days
    return delta_days <= PROTECTED_DEADLINE_WINDOW_DAYS


def score_item(
    item: Dict,
    user_context: Dict,
    active_patterns: List[Dict],
) -> float:
    """Compute a 0-1 learned_score for one item against the user's
    active patterns. Pure function — no DB reads.

    `active_patterns` is a list of dicts (typically the output of
    db.get_active_patterns(user_id)). Each must carry 'feature_type'
    and 'feature_value' at minimum; other columns are ignored here.

    Score formula:
      base = 0.5
      score = base - 0.30 × min(1, matching_pattern_count)
      Floors applied last:
        - if item.get('priority'): floor 0.5
        - if kid_match=registered kid: floor 0.3
      Clamped to [0, 1].

    The min(1, ...) cap on matching patterns means multi-pattern
    matches don't compound — a single Active pattern is enough to
    drag a non-protected item to 0.20, below the HIDE_THRESHOLD of
    0.25. Adding more matches doesn't make the item "more hidden"
    because hiding is binary.

    The math-protection floors are the structural guarantee that
    Phase D's silent-hiding can NEVER drop:
      - a permission slip (priority=True)
      - an item attributed to a registered kid
    Even if every pattern in the user's account matches the item.
    """
    base = DEFAULT_SCORE

    features = extract_features(item, user_context)
    feature_set = {(ft, fv) for (ft, fv, _) in features}

    matching_count = sum(
        1 for p in active_patterns
        if (p.get('feature_type'), p.get('feature_value')) in feature_set
    )
    score = base - NEGATIVE_PATTERN_WEIGHT * min(1, matching_count)

    # Math protection #1 — high-priority items (3 pathways: parser
    # priority flag, urgency='high', or deadline-imminent within
    # PROTECTED_DEADLINE_WINDOW_DAYS). Any one of these triggers the
    # PRIORITY_FLOOR. Multi-source so that schema/dict-shape changes
    # in any one upstream path can't take down the protection.
    if _item_is_high_priority(item):
        score = max(score, PRIORITY_FLOOR)

    # Math protection #2 — registered-kid attribution.
    km_value, _ = kid_match_for(item, user_context)
    if km_value.startswith('kid:'):
        score = max(score, KID_MATCH_FLOOR)

    return max(0.0, min(1.0, score))


def should_hide_item(
    item: Dict,
    user_context: Dict,
    active_patterns: List[Dict],
) -> Tuple[bool, float, List[Tuple[str, str]]]:
    """Convenience wrapper around score_item that also returns:
      - the score
      - the list of (feature_type, feature_value) tuples that matched

    Returns (should_hide: bool, score: float, matched_patterns: list).

    Phase D.1's renderer uses this to log filtered items + the
    patterns that triggered the filter (for the Settings audit page).
    """
    features = extract_features(item, user_context)
    feature_set = {(ft, fv) for (ft, fv, _) in features}
    matched = [
        (p.get('feature_type'), p.get('feature_value'))
        for p in active_patterns
        if (p.get('feature_type'), p.get('feature_value')) in feature_set
    ]
    s = score_item(item, user_context, active_patterns)
    return (s < HIDE_THRESHOLD, s, matched)


def extract_features(
    item: Dict,
    user_context: Dict,
) -> List[Tuple[str, str, str]]:
    """Project an item into the
    `(feature_type, feature_value, display_label)` tuples the
    aggregator will tally as pattern evidence.

    Returns an empty list for items that contribute no usable
    evidence (e.g. attribution miss with no grade, no activity,
    and no item_type — unlikely but possible).

    Each tuple's `display_label` is a frozen plain-English string
    suitable for direct rendering in the Settings audit page +
    the digest activation footer. Phase B persists the label on
    the learned_patterns row at first observation so it doesn't
    drift if e.g. a kid ages up mid-pattern.
    """
    features: List[Tuple[str, str, str]] = []

    # kid_match — emit unless the parser couldn't identify any kid
    km_value, km_label = kid_match_for(item, user_context)
    if km_value != 'unattached' and km_label:
        _validate_feature_type('kid_match')
        features.append(('kid_match', km_value, km_label))

    # grade — emit only when a grade is inferable from the item text
    g_value, g_label = grade_for(item)
    if g_value is not None and g_label:
        _validate_feature_type('grade')
        features.append(('grade', str(g_value), g_label))

    # activity_type — emit when the parser tagged one of the 13 buckets
    at_value, at_label = activity_type_for(item)
    if at_value and at_label:
        _validate_feature_type('activity_type')
        features.append(('activity_type', at_value, at_label))

    # item_type — always emittable
    it_value, it_label = item_type_for(item)
    if it_value and it_label:
        _validate_feature_type('item_type')
        features.append(('item_type', it_value, it_label))

    return features
