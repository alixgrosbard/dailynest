"""End-to-end tests for scripts/dual_write_parity_check.py -- the daily
shadow-mode parity check (Task 2 of the 2026-09-01 Postgres session).
Proves it catches row-count drift and recent-window content mismatches
against a real local Postgres. Skips if no local Postgres."""
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

psycopg2 = pytest.importorskip("psycopg2")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import dual_write_parity_check as parity  # noqa: E402

PG_TEST_URL = os.environ.get(
    'POSTGRES_BACKFILL_TEST_URL',
    'postgresql://postgres:postgres@127.0.0.1:5432/dailynest_backfill_test',
)


def _pg_reachable():
    try:
        conn = psycopg2.connect(PG_TEST_URL)
        conn.close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _pg_reachable(),
    reason="no local Postgres reachable at POSTGRES_BACKFILL_TEST_URL",
)


def _db_name():
    return PG_TEST_URL.rsplit('/', 1)[-1]


@pytest.fixture
def pg_conn():
    conn = psycopg2.connect(PG_TEST_URL)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("DROP TABLE IF EXISTS claude_calls CASCADE")
    cur.execute("""
        CREATE TABLE claude_calls (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            caller TEXT,
            called_at TIMESTAMP
        )
    """)
    yield conn
    cur.close()
    conn.close()


@pytest.fixture
def sqlite_path(tmp_path):
    path = str(tmp_path / "source.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE claude_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                  "caller TEXT, called_at TIMESTAMP)")
    now = datetime.now(timezone.utc).isoformat()
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    conn.execute("INSERT INTO claude_calls (caller, called_at) VALUES ('parser', ?)", (now,))
    conn.execute("INSERT INTO claude_calls (caller, called_at) VALUES ('old_call', ?)", (old,))
    conn.commit()
    conn.close()
    return path


def _sync(sqlite_path, pg_conn):
    """Mirror sqlite_path's claude_calls rows into Postgres, matching ids."""
    conn = sqlite3.connect(sqlite_path)
    rows = conn.execute("SELECT id, caller, called_at FROM claude_calls").fetchall()
    conn.close()
    cur = pg_conn.cursor()
    for row_id, caller, called_at in rows:
        cur.execute(
            "INSERT INTO claude_calls (id, caller, called_at) OVERRIDING SYSTEM VALUE "
            "VALUES (%s, %s, %s)",
            (row_id, caller, called_at),
        )
    # Same bug class Task 1 fixed in the real backfill script: an explicit-id
    # insert via OVERRIDING SYSTEM VALUE doesn't move the identity sequence,
    # so a later plain INSERT (no id given) would collide with row id=1.
    cur.execute(
        "SELECT setval(pg_get_serial_sequence('claude_calls', 'id'), "
        "COALESCE((SELECT MAX(id) FROM claude_calls), 1))"
    )


class TestCleanIsClean:
    def test_matching_databases_are_clean(self, pg_conn, sqlite_path):
        _sync(sqlite_path, pg_conn)
        result = parity.run_parity_check(sqlite_path, PG_TEST_URL, _db_name(),
                                          window_hours=48)
        assert result['clean'] is True, result
        assert result['count_drift'] == {}
        assert result['content_mismatches'] == {}


class TestCatchesCountDrift:
    def test_extra_row_in_postgres_is_caught(self, pg_conn, sqlite_path):
        _sync(sqlite_path, pg_conn)
        cur = pg_conn.cursor()
        cur.execute("INSERT INTO claude_calls (caller, called_at) VALUES ('ghost', now())")
        result = parity.run_parity_check(sqlite_path, PG_TEST_URL, _db_name(),
                                          window_hours=48)
        assert result['clean'] is False
        assert 'claude_calls' in result['count_drift']
        assert result['count_drift']['claude_calls']['diff'] == 1


class TestCatchesContentMismatchInWindow:
    def test_recent_row_corrupted_is_caught(self, pg_conn, sqlite_path):
        _sync(sqlite_path, pg_conn)
        cur = pg_conn.cursor()
        cur.execute("UPDATE claude_calls SET caller = 'CORRUPTED' WHERE caller = 'parser'")
        result = parity.run_parity_check(sqlite_path, PG_TEST_URL, _db_name(),
                                          window_hours=48)
        assert result['clean'] is False
        assert 'claude_calls' in result['content_mismatches']

    def test_old_row_corrupted_outside_window_is_not_flagged(self, pg_conn, sqlite_path):
        # The whole point of a window: an old_call row corrupted outside
        # the 48h window shouldn't trip this daily check -- that's what
        # postgres_backfill_verify.py's full-table pass is for, run once
        # after the backfill, not every day forever.
        _sync(sqlite_path, pg_conn)
        cur = pg_conn.cursor()
        cur.execute("UPDATE claude_calls SET caller = 'CORRUPTED' WHERE caller = 'old_call'")
        result = parity.run_parity_check(sqlite_path, PG_TEST_URL, _db_name(),
                                          window_hours=48)
        assert result['clean'] is True, (
            "a row outside the window shouldn't fail the daily check -- "
            f"got: {result}"
        )


class TestUnknownColumnDegradesGracefully:
    def test_table_with_wrong_configured_column_reports_not_crashes(self, pg_conn, sqlite_path):
        # A TIMESTAMP_COLUMNS entry naming a column that doesn't actually
        # exist (schema drift, or a typo like the users/children ones this
        # script's own history caught) must degrade to count-only coverage,
        # not raise.
        original = dict(parity.TIMESTAMP_COLUMNS)
        parity.TIMESTAMP_COLUMNS['claude_calls'] = 'this_column_does_not_exist'
        try:
            _sync(sqlite_path, pg_conn)
            result = parity.run_parity_check(sqlite_path, PG_TEST_URL, _db_name(),
                                              window_hours=48)
            assert any('claude_calls' in t for t in result['tables_without_window_column'])
            assert result['clean'] is True
        finally:
            parity.TIMESTAMP_COLUMNS.clear()
            parity.TIMESTAMP_COLUMNS.update(original)


class TestTimestampColumnsAreReal:
    """Regression guard for the exact mistake found and fixed this session:
    a wrong guess (users.updated_at, children.updated_at, a nonexistent
    action_item_evidence table) silently degrades to count-only coverage
    instead of erroring -- which means a wrong entry can sit unnoticed
    indefinitely. This test catches that class of mistake against the real
    schema, not a synthetic one."""

    def test_every_configured_column_exists_in_real_schema(self, tmp_path):
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
        import database
        db_path = str(tmp_path / "schema_check.db")
        os.environ['DATABASE_PATH'] = db_path
        database.Database(db_path)  # runs the real _init_db()

        conn = sqlite3.connect(db_path)
        real_tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        bad = []
        for table, col in parity.TIMESTAMP_COLUMNS.items():
            if table not in real_tables:
                bad.append(f"{table}: table does not exist")
                continue
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                bad.append(f"{table}.{col}: column does not exist")
        conn.close()
        assert bad == [], f"TIMESTAMP_COLUMNS entries not matching the real schema: {bad}"
