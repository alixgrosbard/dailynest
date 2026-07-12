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
import time
import uuid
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
    POSITIVE engagement action. UNION of two sources:

    1. attribution_corrections WHERE field_changed != 'removed'
       — Fix-It edits that re-attributed, re-dated, or otherwise
       modified the item. (Phase B positive signal.)
    2. engagement_events WHERE event_type IN ('assigned',
       'calendar_added', 'email_viewed', 'item_edited', 'restored',
       'marked_done') — positive signals. Assign is wired at the on-deck
       handlers; calendar_added is wired at /add. email_viewed and
       item_edited are wired at /track for the email + dashboard Edit
       affordances (added 2026-05-23). restored is wired at the
       Dismissed-items restore page — undoing a dismiss is a strong
       keep-visible signal. marked_done is wired at /done (the design-refresh
       Did-it button) — tapping done is the strongest keep signal there is.

    The UNION semantics: an item is positive if ANY of these signals
    fired. The aggregator uses positive_count to gate pattern
    promotion (no Active promotion if positive_count > 0 in window).
    """
    cutoff = (now - timedelta(days=window_days)).isoformat(sep=' ', timespec='seconds')
    keys: Set[Tuple[str, str]] = set()
    with db._connection() as conn:
        cur = conn.cursor()
        # Source 1 — Fix-It edits (existing).
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM attribution_corrections
               WHERE user_id = ?
                 AND created_at >= ?
                 AND field_changed != 'removed'""",
            (user_id, cutoff),
        )
        for row in cur.fetchall():
            keys.add((row[0], row[1]))
        # Source 2 — Positive engagement events (assign, calendar, email view, edit).
        # Event-type list MUST stay in sync with the whitelist in log_engagement_event (database.py).
        cur.execute(
            """SELECT DISTINCT item_kind, item_id FROM engagement_events
               WHERE user_id = ?
                 AND created_at >= ?
                 AND event_type IN ('assigned', 'calendar_added', 'email_viewed', 'item_edited', 'restored', 'marked_done')""",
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


# === Phase B.3 — State machine ============================================
#
# The state-machine layer. Pure decision logic: given a pattern's
# computed snapshot + its existing DB row + user-level signals, emit
# the persistence action B.4 should take.
#
# Phase B is capped at Candidate state. No promotion to Active until
# Phase C lands the missing positive signals (assign + +Calendar) —
# the 2026-05-16 panel review caught that promoting past Candidate
# without those signals would cause exactly the trust-damaging churn
# that killed A1.

# Promotion thresholds — locked by memory/lup_rate_based_promotion.md
# and the 2026-05-16 panel review.
MIN_EXPOSURE_FLOOR = 8       # ≥8 raw items matching the feature
MIN_RAW_RATE = 0.50          # ≥50% raw within-pattern dismiss rate
BASELINE_MULTIPLIER = 2.0    # ≥2× control-group baseline
COOLDOWN_DAYS_OBSERVED_TO_CANDIDATE = 3   # min days since first observation
COOLDOWN_DAYS_OBSERVED_TO_ACTIVE = 6      # stricter for Active promotion (2× Candidate)
ACTIVE_RAW_RATE = 0.80       # ≥80% raw rate required for Active (vs 50% Candidate)
HYSTERESIS_RATE = 0.70       # demote Candidate/Active→Observed only at <70%
SPARSE_USER_DISMISS_FLOOR = 5   # below this, no promotion ever. Lowered 2026-05-23 from 10 (was excluding ~half of all dismissers given current signal volume).


def _explain_no_promotion(
    exp_ok: bool, rate_ok: bool, baseline_ok: bool,
    no_pos_ok: bool, cooldown_ok: bool,
) -> str:
    """Build a plain-English reason string for the persisted reason
    field. Useful in the admin status endpoint."""
    if exp_ok and rate_ok and baseline_ok and no_pos_ok and cooldown_ok:
        return 'observed (promotable next cycle)'
    blocked_by = []
    if not exp_ok: blocked_by.append('exposure<8')
    if not rate_ok: blocked_by.append('within rate<50%')
    if not baseline_ok: blocked_by.append('not 2× baseline')
    if not no_pos_ok: blocked_by.append('positive engagement present')
    if not cooldown_ok: blocked_by.append(f'{COOLDOWN_DAYS_OBSERVED_TO_CANDIDATE}-day cool-down not met')
    return 'observed (' + ', '.join(blocked_by) + ')'


def decide_pattern_transition(
    snapshot_row: Dict,
    existing_pattern: Optional[Dict],
    user_total_dismisses: int,
    now: datetime,
) -> Dict:
    """Pure function. Given a pattern's current snapshot + its DB row
    (if any) + the user's total dismiss count, decide what to do.

    Returns:
      {
        'target_state': 'observed' | 'candidate' | 'active' | 'revoked',
        'action': 'insert' | 'update_counters' | 'promote' | 'demote' | 'no_op',
        'reason': str,
      }

    Phase B never returns 'active' as a target_state — that's a Phase C
    promotion. If an existing row is already 'active' (would have been
    set externally), this returns action='update_counters' to refresh
    its evidence without touching state.

    'revoked' is terminal — once a user revokes a pattern, this
    function returns action='no_op'. (The CRUD layer's
    update_pattern_state also guards against accidental resurrection.)
    """
    feature_type = snapshot_row['feature_type']

    # Architectural firewall — would have been caught earlier by
    # learned_patterns._validate_feature_type, but defense-in-depth
    # at the state-machine layer too.
    if feature_type == 'sender_domain':
        return {
            'target_state': 'observed',
            'action': 'no_op',
            'reason': 'sender_domain firewall — pattern dropped',
        }

    current_state = existing_pattern.get('state') if existing_pattern else None

    # Revoked is terminal. Never resurrect, regardless of new evidence.
    if current_state == 'revoked':
        return {
            'target_state': 'revoked',
            'action': 'no_op',
            'reason': 'pattern revoked by user — terminal state',
        }

    exposure_count = snapshot_row['exposure_count']
    within_rate = snapshot_row['within_pattern_rate']
    weighted_within_rate = snapshot_row['weighted_within_rate']
    baseline_rate = snapshot_row['baseline_dismiss_rate']
    positive_count = snapshot_row['positive_count']

    # Sparse-user gate — default silence below the dismiss floor.
    # Observed rows still get written (so we have evidence when the
    # user crosses the floor) but no promotion.
    if user_total_dismisses < SPARSE_USER_DISMISS_FLOOR:
        if existing_pattern is None:
            return {
                'target_state': 'observed',
                'action': 'insert',
                'reason': f'sparse user ({user_total_dismisses} total dismisses) — observed only',
            }
        if current_state == 'observed':
            return {
                'target_state': 'observed',
                'action': 'update_counters',
                'reason': f'sparse user ({user_total_dismisses} total dismisses) — no promotion',
            }
        # Already candidate (or active from a prior non-sparse period).
        # Hold state, refresh counters.
        return {
            'target_state': current_state,
            'action': 'update_counters',
            'reason': f'sparse user — holding {current_state} state',
        }

    # Engaged user — evaluate promotion math.
    days_since_first_observed = 0
    if existing_pattern and existing_pattern.get('first_observed_at'):
        first_ts = _parse_ts(existing_pattern['first_observed_at'])
        days_since_first_observed = max(0, (now - first_ts).days)

    meets_exposure = exposure_count >= MIN_EXPOSURE_FLOOR
    meets_raw_rate = within_rate >= MIN_RAW_RATE
    # Baseline test: when baseline is 0 (silent background), fall back
    # to the raw-rate floor — the 10× net_signal multiplier already
    # reflects "this is the only dismiss pattern this user has."
    if baseline_rate > 0:
        meets_baseline = weighted_within_rate >= BASELINE_MULTIPLIER * baseline_rate
    else:
        meets_baseline = within_rate >= MIN_RAW_RATE
    meets_no_positive = positive_count == 0
    meets_cooldown = days_since_first_observed >= COOLDOWN_DAYS_OBSERVED_TO_CANDIDATE

    meets_promotion = (
        meets_exposure and meets_raw_rate and meets_baseline
        and meets_no_positive and meets_cooldown
    )

    if current_state is None:
        # Brand-new bucket — always create as observed regardless of
        # current evidence strength. The cool-down can only start
        # counting once the row exists.
        return {
            'target_state': 'observed',
            'action': 'insert',
            'reason': 'new pattern bucket — created as observed',
        }

    if current_state == 'observed':
        if meets_promotion:
            return {
                'target_state': 'candidate',
                'action': 'promote',
                'reason': (
                    f'all thresholds met: exp={exposure_count}/{MIN_EXPOSURE_FLOOR}, '
                    f'rate={within_rate:.2f}, baseline={baseline_rate:.2f}, '
                    f'cool-down {days_since_first_observed}d/{COOLDOWN_DAYS_OBSERVED_TO_CANDIDATE}d'
                ),
            }
        return {
            'target_state': 'observed',
            'action': 'update_counters',
            'reason': _explain_no_promotion(
                meets_exposure, meets_raw_rate, meets_baseline,
                meets_no_positive, meets_cooldown,
            ),
        }

    if current_state == 'candidate':
        # First check demotion: rate collapsed, positive engagement
        # appeared, or exposure dropped below the floor.
        rate_collapsed = within_rate < HYSTERESIS_RATE
        positive_appeared = positive_count > 0
        exposure_dropped = exposure_count < MIN_EXPOSURE_FLOOR

        if rate_collapsed or positive_appeared or exposure_dropped:
            reasons = []
            if rate_collapsed:
                reasons.append(f'within rate {within_rate:.2f}<0.70')
            if positive_appeared:
                reasons.append(f'positive engagement appeared ({positive_count})')
            if exposure_dropped:
                reasons.append(f'exposure {exposure_count}<8')
            return {
                'target_state': 'observed',
                'action': 'demote',
                'reason': 'demoted: ' + ', '.join(reasons),
            }

        # Then check Active promotion (Phase C onward — Candidate cap
        # is lifted now that positive signals are wired).
        meets_active_rate = within_rate >= ACTIVE_RAW_RATE
        meets_active_cooldown = (
            days_since_first_observed >= COOLDOWN_DAYS_OBSERVED_TO_ACTIVE
        )
        if (meets_exposure and meets_active_rate and meets_baseline
                and meets_no_positive and meets_active_cooldown):
            return {
                'target_state': 'active',
                'action': 'promote',
                'reason': (
                    f'Candidate→Active: exp={exposure_count}, '
                    f'rate={within_rate:.2f}≥0.80, '
                    f'baseline={baseline_rate:.2f}, '
                    f'days={days_since_first_observed}/{COOLDOWN_DAYS_OBSERVED_TO_ACTIVE}'
                ),
            }
        return {
            'target_state': 'candidate',
            'action': 'update_counters',
            'reason': 'candidate state maintained (hysteresis floor not breached, Active not yet eligible)',
        }

    if current_state == 'active':
        # Active demotion uses the same 70% hysteresis floor + any
        # positive engagement → straight back to Observed. No mid-state
        # demotion to Candidate; the goal is "stop hiding immediately
        # if the signal weakens." Re-entering Active requires earning
        # it again through Candidate.
        rate_collapsed = within_rate < HYSTERESIS_RATE
        positive_appeared = positive_count > 0
        exposure_dropped = exposure_count < MIN_EXPOSURE_FLOOR
        if rate_collapsed or positive_appeared or exposure_dropped:
            reasons = []
            if rate_collapsed:
                reasons.append(f'within rate {within_rate:.2f}<0.70')
            if positive_appeared:
                reasons.append(f'positive engagement appeared ({positive_count})')
            if exposure_dropped:
                reasons.append(f'exposure {exposure_count}<8')
            return {
                'target_state': 'observed',
                'action': 'demote',
                'reason': 'Active→Observed: ' + ', '.join(reasons),
            }
        return {
            'target_state': 'active',
            'action': 'update_counters',
            'reason': 'active state maintained (still filtering)',
        }

    # Unknown state — log and skip.
    return {
        'target_state': current_state or 'observed',
        'action': 'no_op',
        'reason': f'unknown state {current_state!r} — skipped',
    }


def decide_user_pattern_transitions(
    db,
    user_id: str,
    snapshot: Dict,
    now: Optional[datetime] = None,
) -> List[Dict]:
    """For a user-level snapshot, fetch existing learned_patterns rows
    and emit per-pattern transition decisions that B.4 will persist.

    Each returned dict carries enough context for B.4 to call the
    right CRUD method:
      {
        'feature_type': str,
        'feature_value': str,
        'display_label': str,
        'snapshot': dict,                  # the snapshot stats from B.2
        'existing_pattern_id': int | None, # for update / promote / demote
        'target_state': 'observed' | 'candidate' | 'active' | 'revoked',
        'action': 'insert' | 'update_counters' | 'promote' | 'demote' | 'no_op',
        'reason': str,
      }
    """
    if now is None:
        now = datetime.utcnow()

    existing: Dict[Tuple[str, str], Dict] = {}
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            'SELECT * FROM learned_patterns WHERE user_id = ?',
            (user_id,),
        )
        for row in cur.fetchall():
            d = dict(row)
            existing[(d['feature_type'], d['feature_value'])] = d

    decisions: List[Dict] = []
    user_total_dismisses = snapshot['total_dismisses']

    for (ft, fv), snap_row in snapshot['pattern_snapshots'].items():
        existing_row = existing.get((ft, fv))
        decision = decide_pattern_transition(
            snap_row, existing_row, user_total_dismisses, now,
        )
        decisions.append({
            'feature_type': ft,
            'feature_value': fv,
            'display_label': snap_row['display_label'],
            'snapshot': snap_row,
            'existing_pattern_id': existing_row['id'] if existing_row else None,
            'target_state': decision['target_state'],
            'action': decision['action'],
            'reason': decision['reason'],
        })

    return decisions


# === Phase B.4 — Orchestration + resumability =============================
#
# Applies the B.3 decisions via the database CRUD layer. Wraps each
# per-user sweep in a lup_aggregator_runs row so partial cron runs
# don't redo work, and so the admin status endpoint (B.5) has data
# to surface.
#
# Phase B does NOT update learned_score on items — only patterns
# that reach Active state should affect scores, and Phase B is
# capped at Candidate. So the engineer-flagged "5000 UPDATEs per
# user" risk doesn't materialize here. Phase D wires that in.

def apply_pattern_decision(
    db,
    user_id: str,
    decision: Dict,
    now: datetime,
) -> Optional[int]:
    """Persist one B.3 decision via the right CRUD path.

    Returns the pattern_id touched, or None if the decision was a no-op
    or failed.
    """
    action = decision['action']
    snap = decision['snapshot']
    feature_type = decision['feature_type']
    feature_value = decision['feature_value']
    display_label = decision['display_label']
    target_state = decision['target_state']

    if action == 'no_op':
        return None

    if action == 'insert':
        pid = db.insert_learned_pattern(
            user_id=user_id,
            feature_type=feature_type,
            feature_value=feature_value,
            state=target_state,
            exposure_count=snap['exposure_count'],
            dismiss_count=snap['dismiss_count'],
            positive_count=snap['positive_count'],
            baseline_dismiss_rate=snap['baseline_dismiss_rate'],
            net_signal=snap['net_signal'],
        )
        if pid:
            db.update_pattern_evidence(
                pid,
                display_label=display_label,
                evidence_dismisses=snap['dismiss_count'],
                evidence_exposures=snap['exposure_count'],
                evidence_window_days=DEFAULT_WINDOW_DAYS,
            )
        return pid

    pid = decision.get('existing_pattern_id')
    if pid is None:
        return None  # nothing to update

    if action in ('promote', 'demote'):
        db.update_pattern_state(pid, target_state)

    # Always refresh the rate snapshot + evidence triplet when we
    # touched the pattern (promote / demote / update_counters all
    # share this).
    db.update_pattern_counters(
        pid,
        exposure_count=snap['exposure_count'],
        dismiss_count=snap['dismiss_count'],
        positive_count=snap['positive_count'],
        baseline_dismiss_rate=snap['baseline_dismiss_rate'],
        net_signal=snap['net_signal'],
    )
    db.update_pattern_evidence(
        pid,
        display_label=display_label,
        evidence_dismisses=snap['dismiss_count'],
        evidence_exposures=snap['exposure_count'],
        evidence_window_days=DEFAULT_WINDOW_DAYS,
    )
    return pid


def _tally_user_pattern_states(db, user_id: str) -> Dict[str, int]:
    """Count learned_patterns rows by state for one user. Output
    keys: patterns_observed / patterns_candidate / patterns_active /
    patterns_revoked. Used to populate the lup_aggregator_runs row."""
    out = {
        'patterns_observed': 0,
        'patterns_candidate': 0,
        'patterns_active': 0,
        'patterns_revoked': 0,
    }
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        try:
            cur.execute(
                """SELECT state, COUNT(*) AS c
                   FROM learned_patterns
                   WHERE user_id = ?
                   GROUP BY state""",
                (user_id,),
            )
            for row in cur.fetchall():
                key = f'patterns_{row["state"]}'
                if key in out:
                    out[key] = int(row['c'] or 0)
        except Exception as e:
            print(f"[_tally_user_pattern_states] failed: {e}")
    return out


def recompute_user_patterns(
    db,
    user_id: str,
    run_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Dict:
    """End-to-end Phase B pipeline for one user.

    1. Open a lup_aggregator_runs row (in_progress).
    2. Compute the snapshot (B.2).
    3. Decide transitions (B.3).
    4. Apply decisions via CRUD (this layer).
    5. Tally final states + close the run row.

    Returns a stats dict suitable for logging + B.5's admin status:
      {
        'user_id': str,
        'run_id': str,
        'status': 'completed' | 'failed',
        'patterns_observed': int,
        'patterns_candidate': int,
        'patterns_active': int,
        'patterns_revoked': int,
        'items_in_window': int,
        'duration_ms': int,
        'error': str | None,
      }

    Partial-update tolerance: individual CRUD writes are idempotent
    and the aggregator is convergent. A crash mid-user leaves some
    patterns updated and others stale; the next nightly run
    reconciles. This is by-design — wrapping all writes in one big
    transaction would block other writers (digest sends, dismiss
    handlers) for an unacceptably long time."""
    if now is None:
        now = datetime.utcnow()
    if run_id is None:
        run_id = uuid.uuid4().hex

    start_time = time.time()
    run_row_id = db.start_aggregator_run(run_id, user_id)

    stats: Dict = {
        'patterns_observed': 0,
        'patterns_candidate': 0,
        'patterns_active': 0,
        'patterns_revoked': 0,
        'items_in_window': 0,
        'duration_ms': 0,
    }

    try:
        snapshot = compute_user_pattern_snapshot(db, user_id, now=now)
        stats['items_in_window'] = snapshot['total_items']

        decisions = decide_user_pattern_transitions(
            db, user_id, snapshot, now=now,
        )
        for decision in decisions:
            apply_pattern_decision(db, user_id, decision, now)

        # Tally end-state counts after all writes have landed
        state_counts = _tally_user_pattern_states(db, user_id)
        stats.update(state_counts)

        stats['duration_ms'] = int((time.time() - start_time) * 1000)
        if run_row_id is not None:
            db.complete_aggregator_run(
                run_row_id, 'completed', stats, error=None,
            )

        return {
            'user_id': user_id,
            'run_id': run_id,
            'status': 'completed',
            **stats,
        }

    except Exception as e:
        stats['duration_ms'] = int((time.time() - start_time) * 1000)
        if run_row_id is not None:
            db.complete_aggregator_run(
                run_row_id, 'failed', stats, error=str(e),
            )
        return {
            'user_id': user_id,
            'run_id': run_id,
            'status': 'failed',
            'error': str(e),
            **stats,
        }
