"""Tests for /admin/unhide-critic-falsepos — recover critic-sweep
false-positive duplicate hides (the Ramapo distinct-theme-day bug).

A distinct theme day hidden under a 'critic_cleanup:...duplicate...' reason
whose distinctive token is absent from every live sibling row is un-hidden
(via db.unhide_event/unhide_action, which stamp user_unhidden_at so it's
recovery-proof). A genuine duplicate (token present in a live sibling) is left
hidden. Key-gated like every admin route (404 on missing/wrong key)."""
import json
import os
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
    uid = 'test-uid-critic-fp'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO users (id, email, google_id, timezone)
               VALUES (?, ?, ?, ?)""",
            (uid, 'alixgrosbard@gmail.com', 'fake-google-id', 'America/New_York'))

        def _ev(eid, title, hidden_reason=None, dismissed=False):
            cur.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, hidden_at,
                    hidden_reason, dismissed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (eid, uid, title, '2026-07-08 00:00:00',
                 '2026-06-20 00:00:00' if hidden_reason else None,
                 hidden_reason,
                 '2026-06-21 00:00:00' if dismissed else None))

        # 1. FALSE POSITIVE: distinct theme day hidden as a "duplicate", no live
        #    sibling shares "superhero" -> should be un-hidden.
        _ev('ev-superhero', 'Week 5: Superhero Day',
            hidden_reason='critic_cleanup:duplicate of another item')
        # 2. GENUINE DUP: hidden "Magic Show" AND a LIVE "Magic Show" sibling
        #    sharing the distinctive token -> must stay hidden.
        _ev('ev-magic-hidden', 'Magic Show (Week 5)',
            hidden_reason='critic_cleanup:duplicate magic show')
        _ev('ev-magic-live', 'Ramapo Camp Magic Show')   # live sibling
        # 3. Non-duplicate critic_cleanup reason -> untouched.
        _ev('ev-festival', 'Camp Flog Gnaw Carnival',
            hidden_reason='critic_cleanup:festival')
        # Action-side false positive ("camouflage" absent from live siblings).
        cur.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, deadline, hidden_at, hidden_reason,
                dismissed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('ac-camo', uid, 'Week 6: Camouflage Day', None,
             '2026-06-20 00:00:00', 'critic_cleanup:dup theme day', None))
        conn.commit()
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _hidden_state(db_path, table, idcol, idval):
    from database import Database
    import sqlite3
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, user_unhidden_at FROM {table} "
            f"WHERE {idcol} = ?", (idval,)).fetchone()
    return dict(r) if r else None


# ----- auth ------------------------------------------------------

def test_404_without_key(client):
    r = client.get('/admin/unhide-critic-falsepos?user=alixgrosbard@gmail.com')
    assert r.status_code == 404


def test_404_with_wrong_key(client):
    r = client.get(
        '/admin/unhide-critic-falsepos?key=wrong&user=alixgrosbard@gmail.com')
    assert r.status_code == 404


def test_400_missing_user(client, admin_key):
    r = client.get(f'/admin/unhide-critic-falsepos?key={admin_key}')
    assert r.status_code == 400


def test_404_unknown_user(client, admin_key):
    r = client.get(
        f'/admin/unhide-critic-falsepos?key={admin_key}&user=nobody@x.com')
    assert r.status_code == 404


# ----- dry run ---------------------------------------------------

def test_dry_run_finds_false_positives_only(client, admin_key):
    r = client.get(
        f'/admin/unhide-critic-falsepos?key={admin_key}'
        f'&user=alixgrosbard@gmail.com')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['dry_run'] is True
    ids = {row['id'] for row in body['rows']}
    # Superhero (event) + Camouflage (action) are phantom duplicates.
    assert ids == {'ev-superhero', 'ac-camo'}
    # Genuine duplicate + festival + live sibling are NOT listed.
    assert 'ev-magic-hidden' not in ids
    assert 'ev-festival' not in ids
    assert body['found'] == 2


def test_dry_run_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(
        f'/admin/unhide-critic-falsepos?key={admin_key}'
        f'&user=alixgrosbard@gmail.com')
    st = _hidden_state(db_path, 'pending_events', 'event_id', 'ev-superhero')
    assert st['hidden_at'] is not None
    assert st['user_unhidden_at'] is None


# ----- execute ---------------------------------------------------

def test_execute_unhides_false_positive_recoverable(client, admin_key,
                                                     seeded_db):
    db_path, _ = seeded_db
    r = client.get(
        f'/admin/unhide-critic-falsepos?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&execute=1')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['execute'] is True
    assert body['unhidden'] == 2

    # Superhero event un-hidden + user_unhidden_at stamped (recovery-proof).
    st = _hidden_state(db_path, 'pending_events', 'event_id', 'ev-superhero')
    assert st['hidden_at'] is None
    assert st['user_unhidden_at'] is not None
    # Camouflage action un-hidden too.
    ac = _hidden_state(db_path, 'action_items', 'item_id', 'ac-camo')
    assert ac['hidden_at'] is None
    assert ac['user_unhidden_at'] is not None


def test_execute_leaves_genuine_duplicate_hidden(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(
        f'/admin/unhide-critic-falsepos?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&execute=1')
    # The genuine duplicate (live "Magic Show" sibling present) stays hidden.
    st = _hidden_state(db_path, 'pending_events', 'event_id', 'ev-magic-hidden')
    assert st['hidden_at'] is not None
    assert st['user_unhidden_at'] is None
    # Festival (non-duplicate reason) untouched.
    fe = _hidden_state(db_path, 'pending_events', 'event_id', 'ev-festival')
    assert fe['hidden_at'] is not None
