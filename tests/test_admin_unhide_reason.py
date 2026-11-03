"""/admin/unhide-reason: give back the rows a machine hide took from one
family, by reason (default 'unproven', the AI-brownout floor)."""
import os
import sqlite3
from tests.neutral_db import connect_path as neutral_connect_path
import tempfile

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
    from datetime import datetime, timedelta
    db = Database(db_path)
    uid = 'uid-kristin'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'kristin@x.com', 'g', 'America/New_York'))
        conn.commit()
    recent = (datetime.utcnow() - timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S')
    old = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events (event_id, user_id, title, start_time,
               hidden_at, hidden_reason) VALUES (?,?,?,?,?,?)""",
            ('e-band', uid, 'First Band Concert of the Year',
             '2026-10-01 19:00:00', recent, 'unproven'))
        conn.execute(
            """INSERT INTO pending_events (event_id, user_id, title, start_time,
               hidden_at, hidden_reason) VALUES (?,?,?,?,?,?)""",
            ('e-old', uid, 'Old unproven row', '2026-08-01 00:00:00', old, 'unproven'))
        conn.execute(
            """INSERT INTO pending_events (event_id, user_id, title, start_time,
               hidden_at, hidden_reason) VALUES (?,?,?,?,?,?)""",
            ('e-mkt', uid, 'Gear 20% off', '2026-10-01 00:00:00', recent,
             'marketing_sender'))
        conn.execute(
            """INSERT INTO pending_events (event_id, user_id, title, start_time,
               hidden_at, hidden_reason, dismissed_at) VALUES (?,?,?,?,?,?,?)""",
            ('e-dis', uid, 'Dismissed by parent', '2026-10-01 00:00:00', recent,
             'unproven', recent))
        conn.execute(
            """INSERT INTO action_items (item_id, user_id, task, hidden_at,
               hidden_reason) VALUES (?,?,?,?,?)""",
            ('a-psat', uid, 'Register for the PSAT', recent, 'unproven'))
        conn.commit()
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _hidden(db_path, table, idcol, idval):
    with neutral_connect_path(db_path) as conn:
        r = conn.execute(f"SELECT hidden_at FROM {table} WHERE {idcol}=?",
                         (idval,)).fetchone()
    return r[0]


def test_404_without_key(client):
    assert client.get('/admin/unhide-reason?user=kristin@x.com').status_code == 404


def test_dry_lists_recent_unproven_only(client, admin_key, seeded_db):
    r = client.get(f'/admin/unhide-reason?key={admin_key}&user=kristin@x.com')
    assert r.status_code == 200
    body = r.get_json()
    ids = sorted(x['id'] for x in body['rows'])
    assert ids == ['a-psat', 'e-band']
    assert body['mode'] == 'dry' and body['restored'] == 0
    db_path, _ = seeded_db
    assert _hidden(db_path, 'pending_events', 'event_id', 'e-band') is not None


def test_execute_restores_and_never_touches_marketing_or_dismissed(
        client, admin_key, seeded_db):
    r = client.get(f'/admin/unhide-reason?key={admin_key}&user=kristin@x.com&execute=1')
    body = r.get_json()
    assert body['restored'] == 2
    db_path, _ = seeded_db
    assert _hidden(db_path, 'pending_events', 'event_id', 'e-band') is None
    assert _hidden(db_path, 'action_items', 'item_id', 'a-psat') is None
    assert _hidden(db_path, 'pending_events', 'event_id', 'e-mkt') is not None
    assert _hidden(db_path, 'pending_events', 'event_id', 'e-dis') is not None
    assert _hidden(db_path, 'pending_events', 'event_id', 'e-old') is not None


def test_marketing_reason_is_refused(client, admin_key):
    r = client.get(f'/admin/unhide-reason?key={admin_key}&user=kristin@x.com'
                   '&reason=marketing_sender&execute=1')
    assert r.status_code == 400
