"""The paused-drip backlog gets expired once, by itself.

The pause skips a due letter without marking it sent, so every row it
skipped is still due. 166 of them were pending on the mirror. Unpausing
with those in place fires all of them in one tick.
"""
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta

import pytest

import drip_scheduler


class _Conn:
    """Context-manager wrapper so a raw sqlite3 connection looks like the
    one Database._connection() hands out."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.conn = sqlite3.connect(self.path)
        return self.conn

    def __exit__(self, *a):
        self.conn.close()
        return False


class _FakeDB:
    def __init__(self, path):
        self.path = path

    def _connection(self):
        return _Conn(self.path)


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / 'drips.db')
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE user_drips (
        user_id TEXT NOT NULL, drip_number INTEGER NOT NULL,
        scheduled_at TIMESTAMP NOT NULL, sent_at TIMESTAMP,
        status TEXT DEFAULT 'pending',
        PRIMARY KEY (user_id, drip_number))""")
    old = (datetime.utcnow() - timedelta(days=40)).strftime('%Y-%m-%d %H:%M:%S')
    recent = (datetime.utcnow() - timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S')
    future = (datetime.utcnow() + timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S')
    rows = [
        ('u1', 1, old, 'pending'),
        ('u1', 4, old, 'pending'),
        ('u2', 5, old, 'pending'),
        ('u2', 6, recent, 'pending'),      # overdue too, just not July
        ('u3', 7, future, 'pending'),      # not due yet
        ('u4', 8, old, 'sent'),            # already sent
        ('u5', 9, old, 'skipped'),         # already expired
    ]
    conn.executemany(
        "INSERT INTO user_drips (user_id, drip_number, scheduled_at, status)"
        " VALUES (?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return _FakeDB(path)


def _statuses(db):
    with db._connection() as conn:
        return {(r[0], r[1]): r[2] for r in conn.execute(
            "SELECT user_id, drip_number, status FROM user_drips")}


def test_expires_every_overdue_pending_row_not_only_july(db):
    out = drip_scheduler.expire_backlog(db)
    assert out['expired'] == 4
    assert out['by_drip'] == {1: 1, 4: 1, 5: 1, 6: 1}
    s = _statuses(db)
    assert s[('u1', 1)] == 'skipped'
    assert s[('u2', 6)] == 'skipped'


def test_leaves_future_sent_and_already_skipped_rows_alone(db):
    drip_scheduler.expire_backlog(db)
    s = _statuses(db)
    assert s[('u3', 7)] == 'pending', 'a letter not yet due must stay due'
    assert s[('u4', 8)] == 'sent'
    assert s[('u5', 9)] == 'skipped'


def test_nothing_is_ever_marked_sent(db):
    """'skipped' is terminal and silent. 'sent' would claim we mailed it."""
    drip_scheduler.expire_backlog(db)
    with db._connection() as conn:
        newly = conn.execute(
            "SELECT count(*) FROM user_drips WHERE sent_at IS NOT NULL"
        ).fetchone()[0]
    assert newly == 0


# ------------------------------------------------------------------ #
# The one-shot token                                                  #
# ------------------------------------------------------------------ #

@pytest.fixture
def marker(tmp_path, monkeypatch):
    d = str(tmp_path / 'markers')
    os.makedirs(d, exist_ok=True)
    monkeypatch.setattr(drip_scheduler, '_expire_marker_dir', lambda: d)
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))
    return d


def test_no_token_means_no_run(db, marker, monkeypatch):
    monkeypatch.delenv('DRIP_BACKLOG_EXPIRE_NOW', raising=False)
    assert drip_scheduler.expire_backlog_tick(db) == {'ran': False}
    assert _statuses(db)[('u1', 1)] == 'pending'


def test_same_token_fires_exactly_once(db, marker, monkeypatch):
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep7')
    first = drip_scheduler.expire_backlog_tick(db)
    assert first['ran'] is True and first['expired'] == 4
    second = drip_scheduler.expire_backlog_tick(db)
    assert second == {'ran': False}, 'a restart must not spend a second run'


def test_a_new_token_value_fires_again(db, marker, monkeypatch):
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep7')
    drip_scheduler.expire_backlog_tick(db)
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep8')
    assert drip_scheduler.expire_backlog_tick(db)['ran'] is True


def test_unwritable_marker_refuses_rather_than_looping(db, marker, monkeypatch):
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep7')
    import app_state

    def boom(*args, **kwargs):
        raise RuntimeError('database unreachable')

    monkeypatch.setattr(app_state, 'claim', boom)
    assert drip_scheduler.expire_backlog_requested() is False


def test_a_token_spent_before_the_move_is_not_spent_again(db, marker, monkeypatch):
    """The value the old dot-file remembered is carried into app_state, so
    the deploy that moves the marker does not fire a spent token twice."""
    with open(os.path.join(marker, '.drip_backlog_expire_now'), 'w') as f:
        f.write('sep7')
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep7')
    assert drip_scheduler.expire_backlog_requested() is False
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep8')
    assert drip_scheduler.expire_backlog_requested() is True


# ------------------------------------------------------------------ #
# HTTP door — dry-run by default (2026-09-07)                         #
# ------------------------------------------------------------------ #

ADMIN_KEY = 'test-admin-key'


@pytest.fixture
def client(monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


def _wire(monkeypatch, db):
    import web_server
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)


def test_skip_overdue_no_key_leaves_rows_pending(client, db, monkeypatch):
    _wire(monkeypatch, db)
    r = client.get('/admin/drips/skip-overdue')
    assert r.status_code == 404
    assert _statuses(db)[('u1', 1)] == 'pending'


def test_skip_overdue_wrong_key_leaves_rows_pending(client, db, monkeypatch):
    _wire(monkeypatch, db)
    r = client.get('/admin/drips/skip-overdue?key=wrong')
    assert r.status_code == 404
    assert _statuses(db)[('u1', 1)] == 'pending'


def test_skip_overdue_unset_admin_key_fails_closed(client, db, monkeypatch):
    _wire(monkeypatch, db)
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    r = client.get(f'/admin/drips/skip-overdue?key={ADMIN_KEY}')
    assert r.status_code == 404
    assert _statuses(db)[('u1', 1)] == 'pending'


def test_skip_overdue_bare_get_is_dry_run(client, db, monkeypatch):
    """A preview click must not skip every overdue drip."""
    _wire(monkeypatch, db)
    r = client.get(f'/admin/drips/skip-overdue?key={ADMIN_KEY}')
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert body['would_skip'] == 4
    assert set(int(k) for k in body['by_drip']) == {1, 4, 5, 6}
    assert 'execute=1' in body['note']
    assert _statuses(db)[('u1', 1)] == 'pending'


def test_skip_overdue_execute_skips_overdue_only(client, db, monkeypatch):
    _wire(monkeypatch, db)
    r = client.get(f'/admin/drips/skip-overdue?key={ADMIN_KEY}&execute=1')
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is False
    assert body['skipped'] == 4
    assert {int(k): v for k, v in body['by_drip'].items()} == {1: 1, 4: 1, 5: 1, 6: 1}
    s = _statuses(db)
    assert s[('u1', 1)] == 'skipped'
    assert s[('u2', 6)] == 'skipped'
    assert s[('u3', 7)] == 'pending', 'a letter not yet due must stay due'
    assert s[('u4', 8)] == 'sent'
    assert s[('u5', 9)] == 'skipped'


def test_skip_overdue_execute_never_marks_sent(client, db, monkeypatch):
    """'skipped' is terminal and silent. 'sent' would claim we mailed it."""
    _wire(monkeypatch, db)
    client.get(f'/admin/drips/skip-overdue?key={ADMIN_KEY}&execute=1')
    with db._connection() as conn:
        newly = conn.execute(
            "SELECT count(*) FROM user_drips WHERE sent_at IS NOT NULL"
        ).fetchone()[0]
    assert newly == 0
