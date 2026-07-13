"""event_reconcile — "freshest source wins" date reconciliation.

THE CLASS (founder, 2026-07-13): blairfrosenberg had TWO 'Water Day (Week 3)'
pending_events sitting side by side — 7/16 minted June 8 from a season guide (an
old-parser off-by-one) and 7/15 minted June 11 from a camper-info email (correct).
Her digest showed the WRONG one. The rule the founder promised: "the newest source
always wins, and disagreement is an alarm."

reconcile_conflicting_dates groups a user's live pending_events by a normalized
title (org prefixes and '(Week N)' parentheticals stripped for the KEY only — the
rows themselves are never mutated except to hide a loser), with overlapping child
attribution, where the DATES DISAGREE and both are still upcoming. In each group
the row whose SOURCE EMAIL is NEWEST wins (created_at is the recency proxy); the
staler-source row(s) are RECOVERABLY hidden (reason 'superseded_by_fresher') so
they surface in the "We hid the following items" footer and can be added back.
Every decision is logged to digest_quality_events (kind='date_conflict').

Two deliberate refusals:
  * SAME-SOURCE pairs (same source_subject, same title, different date) are a
    parser multi-mint, not a source disagreement — we cannot know which date is
    right, so we only FLAG them (log kind='date_conflict', decided_by='flag_only')
    and hide NOTHING.
  * dismissed rows and user-kept (user_unhidden_at) rows are never touched —
    mark_event_hidden already refuses them, and we exclude them from the query.

Fail-open everywhere: any error leaves every row exactly as it was. Nothing here
ever deletes a row.
"""

import json
import re
import sqlite3
from datetime import datetime


# ---------------------------------------------------------------------------
# Title normalization for the grouping KEY (rows are never mutated by this)
# ---------------------------------------------------------------------------

# Leading org / sender prefix like "Ramapo Camp Office: ", "Camp Walden - ",
# "PS 158 | ". A short-ish leading segment terminated by a colon / dash / pipe.
_ORG_PREFIX_RE = re.compile(r'^\s*[^:\-\|]{1,40}?\s*[:\|]\s+')
# '(Week 3)', '(week 12)', 'Week 3' trailing/embedded parenthetical or bare token.
_WEEK_PAREN_RE = re.compile(r'\(\s*week\s*\d+\s*\)', re.IGNORECASE)
_WEEK_BARE_RE = re.compile(r'\bweek\s*\d+\b', re.IGNORECASE)


def normalize_title_key(title: str) -> str:
    """Collapse a title to the grouping key: casefold, drop a leading
    org/sender prefix ('Ramapo Camp Office:'), drop '(Week N)' parentheticals
    and bare 'Week N' tokens, strip possessives, collapse punctuation/space.
    Used ONLY to decide which rows are the same event — never written back."""
    if not title:
        return ''
    t = title.strip()
    # Strip one leading org/sender prefix segment.
    t = _ORG_PREFIX_RE.sub('', t, count=1)
    t = t.casefold()
    # Remove week markers (the whole point: 'Water Day (Week 3)' == 'Water Day').
    t = _WEEK_PAREN_RE.sub(' ', t)
    t = _WEEK_BARE_RE.sub(' ', t)
    # Drop possessive 's.
    t = re.sub(r"['’]s\b", '', t)
    # Collapse punctuation + whitespace.
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


# Child names that mean "not a specific kid" — a group with one of these on
# either side still counts as child-overlap (one is Family/Unknown).
_GENERIC_KIDS = {'', 'family', 'both', 'unknown', 'all', 'everyone'}


def _kid_key(child_name) -> str:
    return (child_name or '').strip().casefold()


def _kid_overlap(a, b) -> bool:
    """Two rows share a child if they name the SAME kid, or if either side is
    generic (Family/Unknown/blank)."""
    ka, kb = _kid_key(a), _kid_key(b)
    if ka in _GENERIC_KIDS or kb in _GENERIC_KIDS:
        return True
    return ka == kb


def _date_key(start_time) -> str:
    """YYYY-MM-DD prefix of a stored start_time (may be 'YYYY-MM-DD' or a full
    timestamp). Empty string if unparseable."""
    s = (start_time or '').strip()
    return s[:10] if len(s) >= 10 else ''


# ---------------------------------------------------------------------------
# Core reconcile
# ---------------------------------------------------------------------------

def reconcile_conflicting_dates(db, user_id, execute=False, today=None):
    """Find and (optionally) resolve same-event date conflicts for one user.

    A conflict group = live pending_events (not dismissed, not hidden, not
    user-kept) with the SAME normalized title, overlapping child, dates that
    DIFFER, and both dates >= today.

    execute=False (dry): computes groups, logs NOTHING, hides NOTHING; returns
        the would-be decisions.
    execute=True: for a genuine source disagreement, hides the staler-source
        loser(s) via db.mark_event_hidden(user_id, id, 'superseded_by_fresher')
        and logs a digest_quality_events row (kind='date_conflict',
        decided_by='recency'). For a SAME-SOURCE multi-mint it only logs
        (decided_by='flag_only') and hides nothing.

    Returns a dict:
        {
          'user_id': ...,
          'groups': [ {group summary}, ... ],   # only true conflict groups
          'hidden_event_ids': [...],            # losers recoverably hidden (execute)
          'flagged_only': [ {group summary}, ... ],  # same-source multi-mints
          'error': str | None,
        }

    Fail-open: on any error returns a zeroed result with 'error' set; no row is
    ever left half-modified (each hide + log is independent).
    """
    out = {
        'user_id': user_id,
        'groups': [],
        'hidden_event_ids': [],
        'flagged_only': [],
        'error': None,
    }
    today_str = today or datetime.now().strftime('%Y-%m-%d')
    try:
        rows = _load_live_events(db, user_id)
    except Exception as e:                                # noqa: BLE001 fail-open
        out['error'] = f'load-failed: {e}'
        return out

    # Bucket rows by normalized title.
    by_key = {}
    for r in rows:
        d = _date_key(r.get('start_time'))
        if not d or d < today_str:
            continue  # past or undated rows never participate
        key = normalize_title_key(r.get('title'))
        if not key:
            continue
        by_key.setdefault(key, []).append(r)

    for key, group in by_key.items():
        # Split into child-overlapping sub-clusters. A group only conflicts if
        # two rows overlap on child AND disagree on date.
        for cluster in _child_clusters(group):
            dates = {_date_key(r.get('start_time')) for r in cluster}
            if len(dates) < 2:
                continue  # all agree — no conflict
            _handle_conflict_cluster(
                db, user_id, key, cluster, execute, out)

    return out


def _child_clusters(group):
    """Partition a same-title group into clusters that mutually child-overlap.
    Simple union-find over the pairwise overlap relation. Family/Unknown rows
    overlap with everything, so they pull specific-kid rows together — which is
    what we want (a Family 'Water Day' and a Bodie 'Water Day' are the same
    event to reconcile)."""
    n = len(group)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    for i in range(n):
        for j in range(i + 1, n):
            if _kid_overlap(group[i].get('child_name'),
                            group[j].get('child_name')):
                union(i, j)

    clusters = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(group[i])
    return list(clusters.values())


def _handle_conflict_cluster(db, user_id, key, cluster, execute, out):
    """Decide + (if execute) act on a single conflicting cluster."""
    # SAME-SOURCE multi-mint check: if every row shares the same source_subject
    # (same email produced both dates), we cannot pick — flag only.
    subjects = {(r.get('source_subject') or '').strip().casefold()
                for r in cluster}
    same_source = len(subjects) == 1 and '' not in subjects

    # Newest source wins: sort by created_at descending. created_at is the
    # recency proxy for source email arrival.
    def _created_key(r):
        return (r.get('created_at') or '')

    ordered = sorted(cluster, key=_created_key, reverse=True)
    winner = ordered[0]
    losers = ordered[1:]

    summary = {
        'title_key': key,
        'winner': _row_brief(winner),
        'losers': [_row_brief(l) for l in losers],
        'same_source': same_source,
    }

    if same_source:
        # Parser multi-mint. Never auto-pick; just raise the alarm.
        summary['decided_by'] = 'flag_only'
        out['flagged_only'].append(summary)
        if execute:
            _log_conflict(db, user_id, summary, decided_by='flag_only')
        return

    summary['decided_by'] = 'recency'
    out['groups'].append(summary)
    if not execute:
        return

    # Hide each staler-source loser, recoverably. mark_event_hidden already
    # refuses dismissed / user-kept rows and is idempotent.
    for loser in losers:
        lid = loser.get('event_id')
        if not lid:
            continue
        try:
            ok = db.mark_event_hidden(user_id, lid, 'superseded_by_fresher')
            if ok:
                out['hidden_event_ids'].append(lid)
        except Exception as e:                            # noqa: BLE001 fail-open
            print(f"[date-reconcile] hide failed uid={user_id} id={lid}: {e}")
    _log_conflict(db, user_id, summary, decided_by='recency')


def _row_brief(r):
    return {
        'event_id': r.get('event_id'),
        'date': _date_key(r.get('start_time')),
        'title': r.get('title'),
        'child': r.get('child_name'),
        'source_subject': r.get('source_subject'),
        'created_at': r.get('created_at'),
    }


def _log_conflict(db, user_id, summary, decided_by):
    """Append one digest_quality_events row (kind='date_conflict'). Fail-soft."""
    if not hasattr(db, 'log_quality_event'):
        return
    winner = summary.get('winner') or {}
    losers = summary.get('losers') or []
    detail = {
        'title': summary.get('title_key'),
        'winner_date': winner.get('date'),
        'winner_source': winner.get('source_subject'),
        'loser_dates': [l.get('date') for l in losers],
        'loser_sources': [l.get('source_subject') for l in losers],
        'decided_by': decided_by,
    }
    try:
        db.log_quality_event(
            user_id=user_id,
            kind='date_conflict',
            detail=json.dumps(detail, ensure_ascii=False),
            severity='medium',
        )
    except Exception as e:                                # noqa: BLE001 fail-soft
        print(f"[date-reconcile] quality-event log skipped (non-fatal): {e}")


# ---------------------------------------------------------------------------
# DB read
# ---------------------------------------------------------------------------

def _load_live_events(db, user_id):
    """All non-dismissed, non-hidden, non-user-kept pending_events for a user.
    Only the columns reconcile needs. Read-only."""
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT event_id, title, start_time, child_name,
                      source_subject, source_email_id, created_at
               FROM pending_events
               WHERE user_id = ?
                 AND dismissed_at IS NULL
                 AND hidden_at IS NULL
                 AND user_unhidden_at IS NULL""",
            (user_id,),
        )
        return [dict(r) for r in cur.fetchall()]
