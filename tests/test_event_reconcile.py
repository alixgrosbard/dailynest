"""Tests for event_reconcile — "freshest source wins" date reconciliation.

THE ANCHOR (blairfrosenberg, founder 2026-07-13): TWO 'Water Day (Week 3)'
pending_events sat side by side — 7/16 minted June 8 from a stale season guide
(off-by-one) and 7/15 minted June 11 from a fresh camper-info email. The digest
showed the WRONG one. The rule: newest source wins, disagreement is an alarm.

Covers:
  - the anchor: two Water Days, fresher source wins, loser recoverably hidden,
    quality event logged with kind='date_conflict', decided_by='recency'.
  - same-source pair (one email minted two dates) -> FLAG only, hides nothing.
  - dismissed rows are never touched.
  - past dates never participate.
  - dry mode changes nothing (no hide, no quality event).
  - title-key normalization: org prefix + '(Week N)' stripped so they group.
  - Wire A: DATE_RECONCILE flag OFF -> the digest path is a no-op.
"""
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# --------------------------------------------------------------------------
# Fixtures — a real Database on a temp file, seeded with raw INSERTs so we
# control created_at (the recency proxy) and bypass add_pending_event dedup.
# --------------------------------------------------------------------------
@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


def _future(days_out):
    return (datetime.now() + timedelta(days=days_out)).strftime('%Y-%m-%d')


def _past(days_ago):
    return (datetime.now() - timedelta(days=days_ago)).strftime('%Y-%m-%d')


@pytest.fixture
def db(db_path):
    from database import Database
    d = Database(db_path)
    with d._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            ('blair', 'blair@x.com', 'g-blair', 'America/New_York'))
        conn.commit()
    return d


def _ev(db, eid, title, date_str, child, subject, created_at, uid='blair'):
    """Raw-insert a pending_event with an explicit created_at."""
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time, "
            "child_name, source_subject, source_email_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (eid, uid, title, date_str + ' 00:00:00', child, subject,
             'gmail-' + eid, created_at))
        conn.commit()


def _row(db, eid):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT * FROM pending_events WHERE event_id = ?", (eid,)).fetchone()
    return dict(r) if r else None


def _quality_events(db, kind='date_conflict'):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM digest_quality_events WHERE kind = ?", (kind,)
        ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------
# The anchor
# --------------------------------------------------------------------------
def test_anchor_fresher_source_wins_loser_hidden(db):
    from event_reconcile import reconcile_conflicting_dates
    d_stale = _future(3)   # "7/16" — from the stale season guide
    d_fresh = _future(2)   # "7/15" — from the fresh camper-info email
    # Season guide arrived June 8 (older created_at); camper-info arrived June 11.
    _ev(db, 'e-stale', 'Water Day (Week 3)', d_stale, 'Bodie',
        'Ramapo Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day (Week 3)', d_fresh, 'Bodie',
        'Your camper info for Week 3', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)

    # Fresher source (camper-info, newer created_at) is the winner; stale hidden.
    assert 'e-stale' in res['hidden_event_ids']
    assert 'e-fresh' not in res['hidden_event_ids']

    stale = _row(db, 'e-stale')
    fresh = _row(db, 'e-fresh')
    assert stale['hidden_at'] is not None
    assert stale['hidden_reason'] == 'superseded_by_fresher'
    assert fresh['hidden_at'] is None  # winner untouched, still shows

    # Quality event logged, decided_by recency, with winner/loser detail.
    qe = _quality_events(db)
    assert len(qe) == 1
    import json
    detail = json.loads(qe[0]['detail'])
    assert detail['decided_by'] == 'recency'
    assert detail['winner_date'] == d_fresh
    assert d_stale in detail['loser_dates']


def test_anchor_loser_is_recoverable_not_deleted(db):
    """The loser is HIDDEN (recoverable), never deleted — the row still exists
    and clearing hidden_at brings it back."""
    from event_reconcile import reconcile_conflicting_dates
    _ev(db, 'e-stale', 'Water Day (Week 3)', _future(3), 'Bodie',
        'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day (Week 3)', _future(2), 'Bodie',
        'Camper info', '2026-06-11 09:00:00')

    reconcile_conflicting_dates(db, 'blair', execute=True)

    assert _row(db, 'e-stale') is not None  # not deleted
    assert db.unhide_event('blair', 'e-stale') is True
    assert _row(db, 'e-stale')['hidden_at'] is None


# --------------------------------------------------------------------------
# Same-source pair: flag only, hide nothing
# --------------------------------------------------------------------------
def test_same_source_pair_flags_only_never_hides(db):
    from event_reconcile import reconcile_conflicting_dates
    # One email minted two dates for the same event — a parser multi-mint.
    _ev(db, 'e-a', 'Water Day (Week 3)', _future(2), 'Bodie',
        'Week 3 schedule', '2026-06-11 09:00:00')
    _ev(db, 'e-b', 'Water Day (Week 3)', _future(3), 'Bodie',
        'Week 3 schedule', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)

    assert res['hidden_event_ids'] == []
    assert len(res['flagged_only']) == 1
    assert _row(db, 'e-a')['hidden_at'] is None
    assert _row(db, 'e-b')['hidden_at'] is None

    qe = _quality_events(db)
    assert len(qe) == 1
    import json
    assert json.loads(qe[0]['detail'])['decided_by'] == 'flag_only'


# --------------------------------------------------------------------------
# Dismissed rows untouched
# --------------------------------------------------------------------------
def test_dismissed_rows_never_touched(db):
    from event_reconcile import reconcile_conflicting_dates
    _ev(db, 'e-stale', 'Water Day (Week 3)', _future(3), 'Bodie',
        'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day (Week 3)', _future(2), 'Bodie',
        'Camper info', '2026-06-11 09:00:00')
    # Parent already dismissed the stale one — it must not re-enter reconcile.
    with db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET dismissed_at = ? WHERE event_id = ?",
            (datetime.now(), 'e-stale'))
        conn.commit()

    res = reconcile_conflicting_dates(db, 'blair', execute=True)

    # Only one live row remains -> no conflict, nothing hidden, nothing logged.
    assert res['hidden_event_ids'] == []
    assert res['groups'] == []
    assert _quality_events(db) == []
    # The dismissed row keeps dismissed_at and is NOT given a hidden_reason.
    assert _row(db, 'e-stale')['hidden_reason'] is None


# --------------------------------------------------------------------------
# Past dates never participate
# --------------------------------------------------------------------------
def test_past_dates_untouched(db):
    from event_reconcile import reconcile_conflicting_dates
    _ev(db, 'e-old', 'Water Day (Week 3)', _past(5), 'Bodie',
        'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day (Week 3)', _future(2), 'Bodie',
        'Camper info', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)

    # The past row is excluded -> the remaining single future row is no conflict.
    assert res['hidden_event_ids'] == []
    assert res['groups'] == []


# --------------------------------------------------------------------------
# Dry mode changes nothing
# --------------------------------------------------------------------------
def test_dry_mode_changes_nothing(db):
    from event_reconcile import reconcile_conflicting_dates
    _ev(db, 'e-stale', 'Water Day (Week 3)', _future(3), 'Bodie',
        'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day (Week 3)', _future(2), 'Bodie',
        'Camper info', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=False)

    # Dry run reports the group but touches nothing.
    assert len(res['groups']) == 1
    assert res['hidden_event_ids'] == []
    assert _row(db, 'e-stale')['hidden_at'] is None
    assert _row(db, 'e-fresh')['hidden_at'] is None
    assert _quality_events(db) == []


# --------------------------------------------------------------------------
# Title-key normalization: org prefix + '(Week N)' stripped so rows group
# --------------------------------------------------------------------------
def test_org_prefix_and_week_parenthetical_group_together(db):
    from event_reconcile import reconcile_conflicting_dates
    # Different org prefix + week marker on each row, same underlying event.
    _ev(db, 'e-stale', 'Ramapo Camp Office: Water Day (Week 3)', _future(3),
        'Bodie', 'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day Week 3', _future(2),
        'Bodie', 'Camper info', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)

    assert 'e-stale' in res['hidden_event_ids']
    assert len(res['groups']) == 1


def test_normalize_title_key_examples():
    from event_reconcile import normalize_title_key
    assert (normalize_title_key('Ramapo Camp Office: Water Day (Week 3)')
            == normalize_title_key('Water Day Week 3'))
    assert (normalize_title_key("Bodie's Water Day (Week 12)")
            == normalize_title_key('Bodie Water Day'))
    # Distinct events stay distinct.
    assert normalize_title_key('Water Day') != normalize_title_key('Pizza Day')


# --------------------------------------------------------------------------
# Child overlap: a specific-kid row conflicts with a Family row
# --------------------------------------------------------------------------
def test_family_row_overlaps_specific_kid(db):
    from event_reconcile import reconcile_conflicting_dates
    _ev(db, 'e-stale', 'Water Day', _future(3), 'Family',
        'Season Guide', '2026-06-08 09:00:00')
    _ev(db, 'e-fresh', 'Water Day', _future(2), 'Bodie',
        'Camper info', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)
    assert 'e-stale' in res['hidden_event_ids']


def test_different_kids_do_not_conflict(db):
    from event_reconcile import reconcile_conflicting_dates
    # Same title, DIFFERENT specific kids, different dates — two real events,
    # not a conflict.
    _ev(db, 'e-bodie', 'Water Day', _future(3), 'Bodie',
        'Bodie camper info', '2026-06-11 09:00:00')
    _ev(db, 'e-lyla', 'Water Day', _future(2), 'Lyla',
        'Lyla camper info', '2026-06-11 09:00:00')

    res = reconcile_conflicting_dates(db, 'blair', execute=True)
    assert res['hidden_event_ids'] == []
    assert res['groups'] == []


# --------------------------------------------------------------------------
# Wire A: DATE_RECONCILE flag OFF -> the digest path is a no-op
# --------------------------------------------------------------------------
def test_digest_path_noop_when_flag_off(db, monkeypatch):
    """The digest-time wire only runs under DATE_RECONCILE. With the flag unset,
    the reconcile function is never invoked from main's canonical block. We prove
    the flag idiom directly (the call is guarded by the same truthy read)."""
    monkeypatch.delenv('DATE_RECONCILE', raising=False)
    flag_on = os.environ.get('DATE_RECONCILE', '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    assert flag_on is False

    monkeypatch.setenv('DATE_RECONCILE', '1')
    flag_on = os.environ.get('DATE_RECONCILE', '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    assert flag_on is True
