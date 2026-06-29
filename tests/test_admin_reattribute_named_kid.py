"""ADD 1 — /admin/reattribute-named-kid retroactive correction route.

Corrects STORED pending_events + action_items (non-dismissed) whose own
title/task names EXACTLY ONE registered kid X while the current tag is a
DIFFERENT registered kid Y (or generic). Two-kid titles, no-kid titles, and
already-correct rows are NOT touched. Key-gated (404 on missing/wrong key). The
UPDATE is not auto-revertible, so the dry run + before_kid snapshot is the record.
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
    uid = 'uid-reattr'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        conn.commit()
    db.add_child(uid, 'Hannah')
    db.add_child(uid, 'Lily')
    db.add_child(uid, 'Jack')
    db.add_child(uid, 'Lucie')

    def _ac(iid, task, child):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, child_name) "
                "VALUES (?,?,?,?)", (iid, uid, task, child))
            conn.commit()

    def _ev(eid, title, child):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events (event_id, user_id, title, "
                "start_time, child_name) VALUES (?,?,?,?,?)",
                (eid, uid, title, '2026-07-08 00:00:00', child))
            conn.commit()

    # WRONG-KID: names exactly one kid (Hannah) but tagged Lily -> correct.
    _ac('a-hannah', "Upload Hannah's Inhaler Prescription Form", 'Lily')
    # TWO KIDS named -> not corrected (stays Lucie).
    _ev('e-twokid', "Bring Jack's cleats to Lucie's tryout", 'Lucie')
    # Already correctly tagged -> not touched.
    _ac('a-correct', "Sign Jack permission slip", 'Jack')
    # No registered kid named -> not touched.
    _ev('e-nokid', "5th Grade Celebration", 'Lily')
    # Generic (Family) tag naming one kid -> filled to Hannah.
    _ac('a-generic', "Hannah's field trip form", 'Family')
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _kid(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT child_name FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return r['child_name'] if r else None


# ----- auth -----

def test_404_without_key(client):
    assert client.get(
        '/admin/reattribute-named-kid?user=parent@x.com').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/reattribute-named-kid?key=wrong&user=parent@x.com'
    ).status_code == 404


# ----- dry run -----

def test_dry_finds_wrong_kid_only(client, admin_key):
    r = client.get(
        f'/admin/reattribute-named-kid?key={admin_key}&user=parent@x.com')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    assert body['not_auto_revertible'] is True
    by_id = {row['id']: row for row in body['rows']}
    assert set(by_id) == {'a-hannah', 'a-generic'}
    assert by_id['a-hannah']['before_kid'] == 'Lily'
    assert by_id['a-hannah']['after_kid'] == 'Hannah'
    assert by_id['a-generic']['before_kid'] == 'Family'
    assert by_id['a-generic']['after_kid'] == 'Hannah'
    assert body['found'] == 2


def test_dry_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/reattribute-named-kid?key={admin_key}&user=parent@x.com')
    assert _kid(db_path, 'action_items', 'item_id', 'a-hannah') == 'Lily'


def test_dry_skips_two_kid_correct_and_nokid(client, admin_key):
    r = client.get(
        f'/admin/reattribute-named-kid?key={admin_key}&user=parent@x.com')
    ids = {row['id'] for row in json.loads(r.data)['rows']}
    assert 'e-twokid' not in ids
    assert 'a-correct' not in ids
    assert 'e-nokid' not in ids


# ----- execute -----

def test_execute_corrects_wrong_kid(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/reattribute-named-kid?key={admin_key}&user=parent@x.com&execute=1')
    body = json.loads(r.data)
    assert body['corrected'] == 2
    assert _kid(db_path, 'action_items', 'item_id', 'a-hannah') == 'Hannah'
    assert _kid(db_path, 'action_items', 'item_id', 'a-generic') == 'Hannah'


def test_execute_leaves_two_kid_correct_and_nokid_untouched(client, admin_key,
                                                            seeded_db):
    db_path, _ = seeded_db
    client.get(
        f'/admin/reattribute-named-kid?key={admin_key}&user=parent@x.com&execute=1')
    assert _kid(db_path, 'pending_events', 'event_id', 'e-twokid') == 'Lucie'
    assert _kid(db_path, 'action_items', 'item_id', 'a-correct') == 'Jack'
    assert _kid(db_path, 'pending_events', 'event_id', 'e-nokid') == 'Lily'
