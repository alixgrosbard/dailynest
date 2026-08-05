"""/admin/review-wrong-date-orphans — the one-time DATA REVIEW for the
existing bad rows left behind by Cause A of the 2026-08-04 WRONG_DATE fix
(part 6 of that fix; NOT part of the flag-gated code change).

Candidates: pending_events rows with `date_authority IS NULL AND
source_sender IS NULL` — minted directly by the child_history backfill with
no source email to ground the date against. Dry-run by default; &execute=1
hides them (recoverable, never deletes); rows already dismissed or hidden are
excluded from the candidate list and refused by db.mark_event_hidden's own
guard either way.
"""
import sqlite3
import uuid

import pytest


def _mk_user(db, email='parent@example.com'):
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Parent')


def _insert_pending_event(db, user_id, title, start_time, *,
                           date_authority=None, source_sender=None,
                           created_at=None, hidden_at=None,
                           dismissed_at=None):
    event_id = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, start_time, all_day, child_name,
                date_authority, source_sender, created_at, hidden_at,
                hidden_reason, dismissed_at)
               VALUES (?, ?, ?, ?, 1, 'Family', ?, ?,
                       COALESCE(?, CURRENT_TIMESTAMP), ?, ?, ?)""",
            (event_id, user_id, title, start_time, date_authority,
             source_sender, created_at, hidden_at,
             ('admin_manual' if hidden_at else None), dismissed_at))
        conn.commit()
    return event_id


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


def _get(client, admin_key, **params):
    qs = '&'.join(f'{k}={v}' for k, v in params.items())
    url = f'/admin/review-wrong-date-orphans?key={admin_key}'
    if qs:
        url += f'&{qs}'
    return client.get(url)


# ----- key gate -----

def test_404_without_key(client):
    assert client.get('/admin/review-wrong-date-orphans').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/review-wrong-date-orphans?key=nope').status_code == 404


# ----- candidate selection -----

def test_dry_run_finds_the_unattributed_no_authority_row(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    eid = _insert_pending_event(
        temp_db, uid, 'Mystery camp date', '2026-08-01',
        date_authority=None, source_sender=None)

    r = _get(client, admin_key)
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    ids = {row['event_id'] for row in body['rows']}
    assert eid in ids
    assert body['candidates_found'] == 1


def test_row_with_source_sender_is_not_a_candidate(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Field Day', '2026-08-01',
        date_authority=None, source_sender='teacher@school.org')
    body = _get(client, admin_key).get_json()
    assert body['candidates_found'] == 0


def test_row_with_date_authority_is_not_a_candidate(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Field Day', '2026-08-01',
        date_authority=2, source_sender=None)
    body = _get(client, admin_key).get_json()
    assert body['candidates_found'] == 0


def test_row_older_than_window_is_excluded(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Old orphan', '2026-01-01',
        date_authority=None, source_sender=None,
        created_at='2026-01-01 00:00:00')
    body = _get(client, admin_key, days=45).get_json()
    assert body['candidates_found'] == 0


def test_days_param_widens_window(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Old orphan', '2026-01-01',
        date_authority=None, source_sender=None,
        created_at='2026-01-01 00:00:00')
    body = _get(client, admin_key, days=3650).get_json()
    assert body['candidates_found'] == 1


# ----- refusing already-touched rows -----

def test_dismissed_row_is_excluded_from_candidates(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Already dismissed', '2026-08-01',
        date_authority=None, source_sender=None,
        dismissed_at='2026-08-02 00:00:00')
    body = _get(client, admin_key).get_json()
    assert body['candidates_found'] == 0
    assert body['already_touched_skipped'] == 1


def test_already_hidden_row_is_excluded_from_candidates(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    _insert_pending_event(
        temp_db, uid, 'Already hidden', '2026-08-01',
        date_authority=None, source_sender=None,
        hidden_at='2026-08-02 00:00:00')
    body = _get(client, admin_key).get_json()
    assert body['candidates_found'] == 0
    assert body['already_touched_skipped'] == 1


# ----- dry run persists nothing -----

def test_dry_run_persists_nothing(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    eid = _insert_pending_event(
        temp_db, uid, 'Mystery camp date', '2026-08-01',
        date_authority=None, source_sender=None)
    _get(client, admin_key)
    with temp_db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT hidden_at FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()
    assert row['hidden_at'] is None


# ----- execute hides candidates, recoverably -----

def test_execute_hides_the_candidate_recoverably(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    eid = _insert_pending_event(
        temp_db, uid, 'Mystery camp date', '2026-08-01',
        date_authority=None, source_sender=None)

    body = _get(client, admin_key, execute=1).get_json()
    assert body['dry_run'] is False
    assert body['hidden'] == 1
    assert body['refused'] == 0

    with temp_db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT hidden_at, hidden_reason, dismissed_at "
            "FROM pending_events WHERE event_id=?", (eid,)).fetchone()
    assert row['hidden_at'] is not None
    assert row['hidden_reason'] == 'unattributed_date_review'
    assert row['dismissed_at'] is None   # recoverable, never deleted


def test_execute_never_touches_a_row_outside_the_window(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    eid = _insert_pending_event(
        temp_db, uid, 'Old orphan', '2026-01-01',
        date_authority=None, source_sender=None,
        created_at='2026-01-01 00:00:00')
    _get(client, admin_key, execute=1, days=1)
    with temp_db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT hidden_at FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()
    assert row['hidden_at'] is None


def test_execute_never_touches_a_grounded_row(client, admin_key, temp_db):
    uid = _mk_user(temp_db)
    eid = _insert_pending_event(
        temp_db, uid, 'Field Day', '2026-08-01',
        date_authority=None, source_sender='teacher@school.org')
    _get(client, admin_key, execute=1)
    with temp_db._connection() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT hidden_at FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()
    assert row['hidden_at'] is None
