"""
LUP aggregator — Phase B counter computation.

Loads in-window items + engagement signals from SQLite, projects each
item through `learned_patterns.extract_features()`, and emits a
per-(feature_type, feature_value) snapshot dict that Phase B.3's state
machine evaluates against the promotion thresholds.

This module is DB-touching by design — `learned_patterns.py` stays
pure (no DB imports) so it remains trivially unit-testable. The
aggregator orchestrates that purity by feeding loaded dicts in.

Math conventions (locked by 2026-05-16 3-agent panel review):
- Baseline = control-group dismiss rate on items NOT matching the
  pattern's feature value. Computed from raw dismiss_signals, never
  from learned_score (avoids the feedback-cycle the engineer panel
  flagged).
- Recency decay: exponential, 90-day halflife (`exp(-age/90)`), floored
  at 0.05 so very old evidence still contributes a tiny non-zero
  amount. Step-function decay was rejected as oscillation-prone.
- Raw integer counts (`exposure_count`, `dismiss_count`,
  `positive_count`) are what Phase D's Settings copy reads verbatim
  ("6 dismisses out of 8 events over 21 days"). Weighted rates
  (`weighted_within_rate`) are what the state machine in B.3
  evaluates against the promotion thresholds.
"""

from __future__ import annotations
import math
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set, Tuple

import learned_patterns as lp


# === Constants ===============================================
DEFAULT_WINDOW_DAYS = 180
RECENCY_HALFLIFE_DAYS = 90
RECENCY_FLOOR = 0.05


# === Recency decay ==========================================
def recency_decay(age_days: int) -> float:
    """Exponential decay with 90-day halflife, floored at 0.05.
    A 0-day-old item weighs 1.0; a 90-day-old item weighs ~0.5;
    a 180-day-old item weighs ~0.25; a 365-day-old item floors
    at 0.05. The floor keeps decade-old behavior from going to
    zero and reintroducing step-function oscillation at the edge."""
    if age_days <= 0:
        return 1.0
    val = math.exp(-age_days / RECENCY_HALFLIFE_DAYS)
    return max(val, RECENCY_FLOOR)


# === Timestamp parsing =======================================
def _parse_ts(s: Optional[str]) -> datetime:
    """SQLite TIMESTAMP parse, tolerant of fractional seconds and
    'T' or ' ' separators. Returns now() if the string is empty
    or unparseable so a malformed row degrades to "as recent as
    possible" instead of nuking the aggregator."""
    if not s:
        return datetime.utcnow()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S.%f'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return datetime.utcnow()


# === DB loaders ==============================================

def _load_user_context(db, user_id: str) -> Dict:
    """Load the user-context dict that learned_patterns expects.
    `children` already arrives with nicknames deserialized + the
    `grade` integer per the A.2 schema."""
    children = db.get_user_children(user_id) or []
    return {'user_id': user_id, 'children': children}


def _load_items_in_window(
    db,
    user_id: str,
    window_days: int,
    now: datetime,
) -> List[Dict]:
    """Load pending_events + action_items for the user in window.
    Each row gets item_kind ('event' | 'action') tagged + a parsed
    created_at_dt for age computation."""
    cutoff = (now - timedelta(days=window_days)).isoformat(sep=' ', timespec='seconds')
    items: List[Dict] = []
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT event_id AS item_id, title, description, child_name,
                      source_subject, source_sender, activity_type, memory_type,
                      created_at, dismissed_at, source_email_id
               FROM pending_events
               WHERE user_id = ? AND created_at >= ?""",
            (user_id, cutoff),
        )
        for row in cur.fetchall():
            d = dict(row)
            d['item_kind'] = 'event'
            d['created_at_dt'] = _parse_ts(d.get('created_at'))
            items.append(d)
        cur.execute(
            """SELECT item_id, task, child_name, source_subject,
                      activity_type, item_type, created_at, dismissed_at,
                      source_email_id
               FROM action_items
               WHERE user_id = ? AND created_at >= ?""",
            (user_id, cutoff),
        )
        for row in cur.fetchall():
            d = dict(row)
            d['item_kind'] = 'action'
            d['created_at_dt'] = _parse_ts(d.get('created_at'))
            items.append(d)
    return items


def _load_dismissed_item_keys(
    db,
    user_id: str,
    window_days: int,
    now: datetime,
) -> Set[Tuple[str, str]]:
    """Return the set of (item_kind, item_id) the user has dismissed
    in the window. Uses dismiss_signals (the raw event log) — never
    a derived field. Engineer panel review: baseline must be defined
    against raw user action, not learned_score, to avoid feedback
    cycles."""
    cutoff = (now - timedelta(days=window_days)).isoformat(sep=' ', timespec='seconds')
    keys: Set[Tuple[str, str]] = set()
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM dismiss_signals
               WHERE user_id = ? AND dismissed_at >= ?""",
            (user_id, cutoff),
        )
        for row in cur.fetchall():
            keys.add((row[0], row[1]))
    return keys


def _load_positive_item_keys(
    db,
    user_id: str,
    window_days: int,
    now: datetime,
) -> Set[Tuple[str, str]]:
    """Return the set of (item_kind, item_id) where the user took a
    POSITIVE engagement action — a Fix-It edit that re-attributed,
    re-dated, or otherwise modified the item (not a 'removed' field
    change, which is a dismiss alias).

    NOTE: Phase B's positive signal is edit-only. Assign and
    +Calendar are deferred to Phase C per the panel-review decision
    to cap Phase B at Candidate state."""
    cutoff = (now - timedelta(days=window_days)).isoformat(sep=' ', timespec='seconds')
    keys: Set[Tuple[str, str]] = set()
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM attribution_corrections
               WHERE user_id = ?
                 AND created_at >= ?
                 AND field_changed != 'removed'""",
            (user_id, cutoff),
        )
        for row in cur.fetchall():
            keys.add((row[0], row[1]))
    return keys


# === Per-user snapshot =======================================

def compute_user_pattern_snapshot(
    db,
    user_id: str,
    window_days: int = DEFAULT_WINDOW_DAYS,
    now: Optional[datetime] = None,
) -> Dict:
    """Single-pass aggregator for one user.

    Returns:
      {
        'user_id': str,
        'window_days': int,
        'total_items': int,        # in-window item count
        'total_dismisses': int,    # in-window items the user dismissed
        'total_positives': int,    # in-window items with positive edits
        'user_baseline_rate': float,  # for the sparse-user gate in B.4
        'pattern_snapshots': {
          (feature_type, feature_value): {
            'feature_type': str,
            'feature_value': str,
            'display_label': str,
            'exposure_count': int,         # raw, for Settings copy
            'dismiss_count': int,          # raw, for Settings copy
            'positive_count': int,         # raw
            'within_pattern_rate': float,  # raw dismiss/exposure
            'weighted_within_rate': float, # decay-weighted, for thresholds
            'baseline_dismiss_rate': float,# control-group rate
            'net_signal': float,           # weighted_within / baseline (capped)
          }
        }
      }

    Math protections: this function computes the snapshot. It does
    NOT decide promotion or persist anything — those are Phase B.3
    (state machine) and Phase B.4 (orchestration) respectively.
    """
    if now is None:
        now = datetime.utcnow()

    user_context = _load_user_context(db, user_id)
    items = _load_items_in_window(db, user_id, window_days, now)
    dismissed_keys = _load_dismissed_item_keys(db, user_id, window_days, now)
    positive_keys = _load_positive_item_keys(db, user_id, window_days, now)

    feature_data = defaultdict(lambda: {
        'matching_keys': set(),
        'matching_dismisses': 0,
        'matching_positives': 0,
        'exposure_weight': 0.0,
        'dismiss_weight': 0.0,
        'display_label': None,
    })

    total_items = 0
    total_dismisses = 0
    total_positives = 0

    for item in items:
        item_key = (item['item_kind'], item['item_id'])
        is_dismissed = item_key in dismissed_keys
        had_positive = item_key in positive_keys
        age_days = max(0, (now - item['created_at_dt']).days)
        decay = recency_decay(age_days)

        total_items += 1
        if is_dismissed:
            total_dismisses += 1
        if had_positive:
            total_positives += 1

        features = lp.extract_features(item, user_context)
        for (ft, fv, label) in features:
            d = feature_data[(ft, fv)]
            d['matching_keys'].add(item_key)
            d['exposure_weight'] += decay
            if is_dismissed:
                d['matching_dismisses'] += 1
                d['dismiss_weight'] += decay
            if had_positive:
                d['matching_positives'] += 1
            if d['display_label'] is None:
                d['display_label'] = label

    pattern_snapshots: Dict[Tuple[str, str], Dict] = {}
    for (ft, fv), d in feature_data.items():
        matching_count = len(d['matching_keys'])
        non_matching_count = total_items - matching_count
        non_matching_dismisses = total_dismisses - d['matching_dismisses']

        within_rate = (
            d['matching_dismisses'] / matching_count
            if matching_count else 0.0
        )
        weighted_within_rate = (
            d['dismiss_weight'] / d['exposure_weight']
            if d['exposure_weight'] > 0 else 0.0
        )
        baseline_rate = (
            non_matching_dismisses / non_matching_count
            if non_matching_count else 0.0
        )

        if baseline_rate > 0:
            net_signal = weighted_within_rate / baseline_rate
        else:
            # No control-group data — emphasize raw within-pattern
            # rate (10× multiplier signals "strong pattern over a
            # silent background"). State machine in B.3 still gates
            # on absolute exposure + raw rate, so a single dismiss
            # in a silent user can't promote on this alone.
            net_signal = weighted_within_rate * 10.0

        pattern_snapshots[(ft, fv)] = {
            'feature_type': ft,
            'feature_value': fv,
            'display_label': d['display_label'],
            'exposure_count': matching_count,
            'dismiss_count': d['matching_dismisses'],
            'positive_count': d['matching_positives'],
            'within_pattern_rate': within_rate,
            'weighted_within_rate': weighted_within_rate,
            'baseline_dismiss_rate': baseline_rate,
            'net_signal': net_signal,
        }

    user_baseline_rate = (
        total_dismisses / total_items if total_items else 0.0
    )

    return {
        'user_id': user_id,
        'window_days': window_days,
        'total_items': total_items,
        'total_dismisses': total_dismisses,
        'total_positives': total_positives,
        'user_baseline_rate': user_baseline_rate,
        'pattern_snapshots': pattern_snapshots,
    }
