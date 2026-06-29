"""PART 2 — /admin/unhide-judge-fulfill recovery route.

Recovers rows ALREADY hidden under reason 'judge_relevance' whose own title/task
+ description carries a fulfill signal. Non-fulfill judge_relevance hides and
non-judge_relevance hides are NOT touched. Past-dated rows are skipped. Un-hide
stamps user_unhidden_at (recovery-proof). Key-gated (404 on missing/wrong key).
"""
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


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


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    uid = 'uid-fulfill'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        conn.commit()

    def _ev(eid, title, desc, reason, dt='2026-12-08 00:00:00', sender=''):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, description, source_sender,
                    start_time, hidden_at, hidden_reason, dismissed_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (eid, uid, title, desc, sender, dt,
                 '2026-06-20 00:00:00' if reason else None, reason, None))
            conn.commit()

    def _ac(iid, task, reason, dl='2026-12-08'):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, deadline, hidden_at, hidden_reason)
                   VALUES (?,?,?,?,?,?)""",
                (iid, uid, task, dl, '2026-06-20 00:00:00', reason))
            conn.commit()

    # FALSE POSITIVES: judge_relevance hide carrying a fulfill signal + context.
    _ev('e-form', 'Medical Form Submission Deadline', 'due first day',
        'judge_relevance')                                  # medical self-context
    _ev('e-closure', 'No camp - July 3rd', '', 'judge_relevance')   # camp context
    _ev('e-sender', 'Spirit Day Thursday', '', 'judge_relevance',
        sender='news@sunshinecamp.com')                      # sender = context
    _ac('a-pack', 'Pack a snack for camp each day', 'judge_relevance')  # camp ctx
    # NOT recoverable: judge_relevance hide with NO fulfill token (correct drop).
    _ev('e-join', 'Register your child for Fall soccer', 'sign up',
        'judge_relevance')
    _ev('e-marker', 'Week 3 begins', '', 'judge_relevance')
    # NOT recoverable: fulfill token but COLD-JOIN veto (register for the bus).
    _ev('e-coldbus', 'Register for the camp bus', '', 'judge_relevance')
    # NOT recoverable: fulfill token but RETAIL veto.
    _ev('e-retail', 'Camp store curbside pickup', '', 'judge_relevance')
    # NOT recoverable: fulfill signal but a DIFFERENT reason (out of scope).
    _ev('e-mkt', 'Spirit Day at camp', '', 'marketing_sender')
    # NOT recoverable: fulfill signal + judge_relevance but PAST-dated.
    _ev('e-past', 'Pajama Day at camp', '', 'judge_relevance',
        dt='2026-01-05 00:00:00')
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _state(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, user_unhidden_at FROM {table} WHERE {idcol}=?",
            (idval,)).fetchone()
    return dict(r) if r else None


# ----- auth -----

def test_404_without_key(client):
    r = client.get('/admin/unhide-judge-fulfill?user=parent@x.com')
    assert r.status_code == 404


def test_404_wrong_key(client):
    r = client.get('/admin/unhide-judge-fulfill?key=wrong&user=parent@x.com')
    assert r.status_code == 404


# ----- dry run -----

def test_dry_finds_fulfill_judge_relevance_only(client, admin_key):
    r = client.get(
        f'/admin/unhide-judge-fulfill?key={admin_key}&user=parent@x.com')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    ids = {row['id'] for row in body['rows']}
    assert ids == {'e-form', 'e-closure', 'e-sender', 'a-pack'}
    assert 'e-join' not in ids       # no fulfill token (correct drop)
    assert 'e-marker' not in ids     # bare marker (correct drop)
    assert 'e-coldbus' not in ids    # bus + cold-join veto
    assert 'e-retail' not in ids     # retail veto
    assert 'e-mkt' not in ids        # marketing reason, out of scope
    assert 'e-past' not in ids       # past-dated -> skipped
    assert body['found'] == 4
    assert body['skipped_past'] == 1


def test_dry_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/unhide-judge-fulfill?key={admin_key}&user=parent@x.com')
    st = _state(db_path, 'pending_events', 'event_id', 'e-form')
    assert st['hidden_at'] is not None
    assert st['user_unhidden_at'] is None


# ----- execute -----

def test_execute_unhides_and_stamps(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/unhide-judge-fulfill?key={admin_key}&user=parent@x.com&execute=1')
    body = json.loads(r.data)
    assert body['unhidden'] == 4
    st = _state(db_path, 'pending_events', 'event_id', 'e-form')
    assert st['hidden_at'] is None
    assert st['user_unhidden_at'] is not None
    ac = _state(db_path, 'action_items', 'item_id', 'a-pack')
    assert ac['hidden_at'] is None
    assert ac['user_unhidden_at'] is not None


def test_execute_leaves_non_fulfill_and_out_of_scope_hidden(client, admin_key,
                                                            seeded_db):
    db_path, _ = seeded_db
    client.get(
        f'/admin/unhide-judge-fulfill?key={admin_key}&user=parent@x.com&execute=1')
    for eid in ('e-join', 'e-marker', 'e-coldbus', 'e-retail', 'e-mkt', 'e-past'):
        st = _state(db_path, 'pending_events', 'event_id', eid)
        assert st['hidden_at'] is not None, eid
        assert st['user_unhidden_at'] is None, eid
