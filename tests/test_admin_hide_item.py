"""/admin/hide-item — generic single-row recoverable hide (2026-07-14 item 3).

Mirror of /admin/unhide-item. Hides ONE event or action (sets hidden_at +
hidden_reason). Dry-run by default; &execute=1 applies. Key-gated (404 on
missing/wrong key). Recoverable: mark_action_hidden/mark_event_hidden refuse a
dismissed row, so an explicit user dismissal can never be overridden.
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
    uid = 'uid-hide'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        conn.commit()

    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events (event_id, user_id, title, start_time)
               VALUES (?,?,?,?)""",
            ('e-1', uid, 'Spring concert', '2099-07-08 00:00:00'))
        conn.execute(
            """INSERT INTO action_items (item_id, user_id, task)
               VALUES (?,?,?)""",
            ('a-1', uid, 'Check portal for new message'))
        # Already-dismissed action: hide must be refused (recoverable-only).
        conn.execute(
            """INSERT INTO action_items (item_id, user_id, task, dismissed_at)
               VALUES (?,?,?,?)""",
            ('a-dismissed', uid, 'A dismissed task', '2026-06-01 00:00:00'))
        conn.commit()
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
            f"SELECT hidden_at, hidden_reason FROM {table} WHERE {idcol}=?",
            (idval,)).fetchone()
    return dict(r) if r else None


# ----- auth -----

def test_404_without_key(client):
    r = client.get('/admin/hide-item?user=parent@x.com&kind=action&id=a-1')
    assert r.status_code == 404


def test_404_wrong_key(client):
    r = client.get('/admin/hide-item?key=wrong&user=parent@x.com&kind=action&id=a-1')
    assert r.status_code == 404


# ----- bad params -----

def test_400_missing_params(client, admin_key):
    r = client.get(f'/admin/hide-item?key={admin_key}&user=parent@x.com')
    assert r.status_code == 400


def test_404_unknown_user(client, admin_key):
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=nobody@x.com&kind=action&id=a-1')
    assert r.status_code == 404


def test_404_unknown_row(client, admin_key):
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=parent@x.com&kind=action&id=nope')
    assert r.status_code == 404


# ----- dry run -----

def test_dry_run_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=parent@x.com&kind=action&id=a-1')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    assert body['reason'] == 'admin_manual'
    st = _state(db_path, 'action_items', 'item_id', 'a-1')
    assert st['hidden_at'] is None


# ----- execute -----

def test_execute_hides_action(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=parent@x.com&kind=action&id=a-1'
        '&reason=duplicate_todo&execute=1')
    body = json.loads(r.data)
    assert body['dry_run'] is False
    assert body['hidden'] is True
    st = _state(db_path, 'action_items', 'item_id', 'a-1')
    assert st['hidden_at'] is not None
    assert st['hidden_reason'] == 'duplicate_todo'


def test_execute_hides_event(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=parent@x.com&kind=event&id=e-1'
        '&execute=1')
    body = json.loads(r.data)
    assert body['hidden'] is True
    st = _state(db_path, 'pending_events', 'event_id', 'e-1')
    assert st['hidden_at'] is not None
    assert st['hidden_reason'] == 'admin_manual'


def test_execute_refuses_dismissed_row(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/hide-item?key={admin_key}&user=parent@x.com&kind=action'
        '&id=a-dismissed&execute=1')
    body = json.loads(r.data)
    assert body['hidden'] is False
    st = _state(db_path, 'action_items', 'item_id', 'a-dismissed')
    assert st['hidden_at'] is None
