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


def test_unwritable_marker_refuses_rather_than_looping(db, monkeypatch):
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'sep7')
    monkeypatch.setattr(drip_scheduler, '_expire_marker_dir',
                        lambda: '/proc/nonexistent-dir')
    assert drip_scheduler.expire_backlog_requested() is False
