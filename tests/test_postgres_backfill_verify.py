"""End-to-end tests for scripts/postgres_backfill_verify.py against a real
local Postgres. Proves the checker actually catches the things it claims to
catch: an unreconciled miss, a content mismatch, a bad sequence -- and that
it comes back clean on a genuinely clean run. Skips if no local Postgres."""
import json
import os
import sqlite3
import subprocess
import sys

import pytest

psycopg2 = pytest.importorskip("psycopg2")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import postgres_backfill as pb  # noqa: E402
import postgres_backfill_verify as verify  # noqa: E402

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
    cur.execute("DROP TABLE IF EXISTS children CASCADE")
    cur.execute("DROP TABLE IF EXISTS users CASCADE")
    cur.execute("DROP TABLE IF EXISTS claude_calls CASCADE")
    cur.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT)")
    cur.execute("CREATE TABLE children (id TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id), name TEXT)")
    cur.execute("CREATE TABLE claude_calls (id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, caller TEXT)")
    yield conn
    cur.close()
    conn.close()


@pytest.fixture
def sqlite_path(tmp_path):
    path = str(tmp_path / "source.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT)")
    conn.execute("CREATE TABLE children (id TEXT PRIMARY KEY, user_id TEXT, name TEXT)")
    conn.execute("CREATE TABLE claude_calls (id INTEGER PRIMARY KEY AUTOINCREMENT, caller TEXT)")
    conn.execute("INSERT INTO users VALUES ('u1', 'a@example.com')")
    conn.execute("INSERT INTO users VALUES ('u2', 'b@example.com')")
    conn.execute("INSERT INTO children VALUES ('c1', 'u1', 'Kid One')")
    conn.execute("INSERT INTO claude_calls (caller) VALUES ('parser')")
    conn.commit()
    conn.close()
    return path


def _run_backfill_for_real(sqlite_path, tmp_path):
    report_dir = str(tmp_path / "reports")
    result = subprocess.run(
        [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                       'postgres_backfill.py'),
         '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
         '--expect-db-name', _db_name(), '--no-snapshot', '--report-dir', report_dir],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    report_files = [f for f in os.listdir(report_dir) if f.endswith('.json')]
    assert len(report_files) == 1
    return os.path.join(report_dir, report_files[0])


class TestCleanRunVerifiesClean:
    def test_clean_backfill_passes_verify(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is True, result
        assert 'users' in result['tables_checked']
        assert 'children' in result['tables_checked']
        assert result['unreconciled_misses'] == {}
        assert result['content_mismatches'] == {}
        assert result['bad_sequences'] == {}


class TestCatchesSchemaGaps:
    def test_table_that_never_reached_postgres_is_not_clean(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        conn = sqlite3.connect(sqlite_path)
        conn.execute("CREATE TABLE runtime_only (id TEXT PRIMARY KEY)")
        conn.commit()
        conn.close()
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is False
        assert result['tables_missing_in_postgres'] == ['runtime_only']

    def test_skip_listed_table_is_not_a_gap(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        conn = sqlite3.connect(sqlite_path)
        conn.execute("CREATE TABLE sms_debug_capture (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.commit()
        conn.close()
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is True, result
        assert result['tables_missing_in_postgres'] == []

    def test_column_missing_in_postgres_is_not_clean(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        conn = sqlite3.connect(sqlite_path)
        conn.execute("ALTER TABLE users ADD COLUMN phone TEXT")
        conn.commit()
        conn.close()
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is False
        assert result['columns_missing_in_postgres'] == {'users': ['phone']}


class TestCatchesContentMismatch:
    def test_value_level_corruption_is_caught(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        # Simulate corruption AFTER a clean backfill: hand-edit one row's
        # value in Postgres so it no longer matches the SQLite source, the
        # exact shape a type-coercion or encoding bug would produce.
        cur = pg_conn.cursor()
        cur.execute("UPDATE users SET email = 'CORRUPTED' WHERE id = 'u1'")
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is False
        assert 'users' in result['content_mismatches']
        assert 'u1' in result['content_mismatches']['users']


class TestCatchesUnreconciledMiss:
    def test_row_missing_with_no_skip_log_entry_is_unreconciled(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        # Simulate a row that silently failed to land despite the report
        # claiming zero skips for that table -- delete it straight from
        # Postgres after a clean run, which is exactly what "landed short
        # of what the report claims" looks like.
        cur = pg_conn.cursor()
        cur.execute("DELETE FROM users WHERE id = 'u2'")
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is False
        assert 'users' in result['unreconciled_misses']
        assert 'u2' in result['unreconciled_misses']['users']


class TestCompositeKeyViaUniqueConstraint:
    """Found running the hardened scripts against the real DailyNest schema
    2026-09-01: processed_emails, detected_camps, camp_backfill_queue, and
    pdf_retry_queue all declare a composite PRIMARY KEY in SQLite but only
    a UNIQUE constraint on the same columns in Postgres (the Alembic
    migrations never added an explicit composite PK). Without a fallback,
    _pg_pk_columns returned [] for all four and this checker silently
    skipped them -- including processed_emails, the entire scan-dedup
    table. This test reproduces that exact shape with a minimal table so
    the fallback stays covered without depending on the real schema."""

    def test_unique_constraint_matching_sqlite_composite_pk_is_used(self, pg_conn, sqlite_path):
        conn = sqlite_path
        import sqlite3
        s = sqlite3.connect(conn)
        s.execute("""
            CREATE TABLE processed_emails (
                email_id TEXT, user_id TEXT, subject TEXT,
                PRIMARY KEY (email_id, user_id)
            )
        """)
        s.execute("INSERT INTO processed_emails VALUES ('e1', 'u1', 'Subject A')")
        s.commit()
        s.close()

        cur = pg_conn.cursor()
        cur.execute("DROP TABLE IF EXISTS processed_emails")
        cur.execute("""
            CREATE TABLE processed_emails (
                email_id TEXT, user_id TEXT, subject TEXT,
                UNIQUE (email_id, user_id)
            )
        """)
        cur.execute("INSERT INTO processed_emails VALUES ('e1', 'u1', 'Subject A')")

        pcur = pg_conn.cursor()
        s_pk = verify._sqlite_pk_columns(sqlite3.connect(conn), 'processed_emails')
        p_pk = verify._pg_pk_columns(pcur, 'processed_emails', s_pk)
        assert p_pk == ['email_id', 'user_id']

    def test_no_matching_unique_constraint_stays_unverifiable(self, pg_conn, sqlite_path):
        import sqlite3
        s = sqlite3.connect(sqlite_path)
        s.execute("CREATE TABLE loose_table (a TEXT, b TEXT, PRIMARY KEY (a, b))")
        s.commit()
        s.close()

        cur = pg_conn.cursor()
        cur.execute("DROP TABLE IF EXISTS loose_table")
        # No PK, no matching UNIQUE -- Postgres genuinely can't key-match here.
        cur.execute("CREATE TABLE loose_table (a TEXT, b TEXT)")

        pcur = pg_conn.cursor()
        s_pk = ['a', 'b']
        p_pk = verify._pg_pk_columns(pcur, 'loose_table', s_pk)
        assert p_pk == []


class TestCatchesBadSequence:
    def test_sequence_stuck_below_max_id_is_caught(self, pg_conn, sqlite_path, tmp_path):
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        cur = pg_conn.cursor()
        # Break it the exact way the pre-fix resumed-table bug would have
        # left it: sequence reset to 1 while a row with id > 1 exists.
        cur.execute("INSERT INTO claude_calls (caller) VALUES ('extra')")
        cur.execute("SELECT setval(pg_get_serial_sequence('claude_calls', 'id'), 1, false)")
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result['clean'] is False
        assert 'claude_calls' in result['bad_sequences']

    def test_peeking_nextval_does_not_consume_it(self, pg_conn, sqlite_path, tmp_path):
        # The check calls nextval() to read the sequence, which advances it
        # as a side effect -- must restore it, or running verify twice in a
        # row would report a false failure the second time from its own
        # prior peek.
        report_path = _run_backfill_for_real(sqlite_path, tmp_path)
        result1 = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        result2 = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(), report_path)
        assert result1['clean'] is True
        assert result2['clean'] is True
        assert result1['bad_sequences'] == result2['bad_sequences'] == {}
