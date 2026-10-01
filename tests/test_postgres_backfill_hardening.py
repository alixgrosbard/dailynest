"""End-to-end tests for the 2026-09-01 hardening pass on
scripts/postgres_backfill.py: the target-database guard, the identity-
sequence fix for resumed tables, the snapshot helper, and the stricter
"NOT CLEAN" verdict on unexpected insert errors / dropped columns.

Runs against a REAL local Postgres (not mocked) -- these are exactly the
behaviors that only show up against a real backend (sequence state,
current_database(), a genuine constraint violation). Skips cleanly if no
local Postgres is reachable (CI without a Postgres service, a laptop
without one running) rather than failing the whole suite.

Uses its own tiny schema, not the full Alembic migration set -- this file
tests the SCRIPT's mechanics, not schema parity (that's
tests/test_schema_drift.py and the real rehearsal against
migrations/versions/).
"""
import os
import sqlite3
import subprocess
import sys

import pytest

psycopg2 = pytest.importorskip("psycopg2")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

import postgres_backfill as pb  # noqa: E402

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


@pytest.fixture
def pg_conn():
    conn = psycopg2.connect(PG_TEST_URL)
    conn.autocommit = True
    cur = conn.cursor()
    # Clean slate: drop and recreate every table this test suite might have
    # left behind, so tests don't depend on run order or leak state.
    cur.execute("DROP TABLE IF EXISTS children CASCADE")
    cur.execute("DROP TABLE IF EXISTS users CASCADE")
    cur.execute("DROP TABLE IF EXISTS claude_calls CASCADE")
    cur.execute("""
        CREATE TABLE users (
            id TEXT PRIMARY KEY,
            email TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE children (
            id TEXT PRIMARY KEY,
            user_id TEXT REFERENCES users(id),
            name TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE claude_calls (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            caller TEXT
        )
    """)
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
    conn.execute("INSERT INTO children VALUES ('c1', 'u1', 'Kid One')")
    conn.execute("INSERT INTO claude_calls (caller) VALUES ('parser')")
    conn.execute("INSERT INTO claude_calls (caller) VALUES ('scanner')")
    conn.commit()
    conn.close()
    return path


def _db_name_from_url(url):
    return url.rsplit('/', 1)[-1]


class TestTargetDatabaseGuard:
    def test_execute_without_expect_db_name_refuses(self, pg_conn, sqlite_path):
        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )
        assert result.returncode == 1
        assert 'expect-db-name' in (result.stdout + result.stderr).lower()
        # Nothing should have been written -- refusal happens before any table read.
        cur = pg_conn.cursor()
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 0

    def test_execute_with_wrong_expect_db_name_refuses(self, pg_conn, sqlite_path):
        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--expect-db-name', 'definitely_not_this_database',
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )
        assert result.returncode == 1
        assert 'refusing to run' in (result.stdout + result.stderr).lower()
        cur = pg_conn.cursor()
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 0

    def test_execute_with_correct_expect_db_name_proceeds(self, pg_conn, sqlite_path):
        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--expect-db-name', _db_name_from_url(PG_TEST_URL),
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        cur = pg_conn.cursor()
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 1

    def test_dry_run_without_expect_db_name_still_works(self, pg_conn, sqlite_path):
        report = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=False)
        assert report['mode'] == 'dry_run'


class TestIdentitySequenceOnResume:
    def test_resumed_table_gets_sequence_bumped(self, pg_conn, sqlite_path):
        db_name = _db_name_from_url(PG_TEST_URL)
        # First run: inserts both claude_calls rows for real.
        report1 = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=True,
                                   expect_db_name=db_name)
        assert report1['per_table']['claude_calls']['inserted_count'] == 2

        # Break the sequence on purpose, simulating what the pre-fix bug
        # left behind: a resumed run that skips the table entirely without
        # ever touching the sequence.
        cur = pg_conn.cursor()
        cur.execute("SELECT setval(pg_get_serial_sequence('claude_calls', 'id'), 1, false)")

        # Second run against the SAME source: claude_calls is already fully
        # migrated (2 >= 2), so it takes the `continue` / already_migrated
        # branch. The fix must still bump the sequence there.
        report2 = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=True,
                                   expect_db_name=db_name)
        assert report2['per_table']['claude_calls']['already_migrated'] is True

        cur.execute("SELECT nextval(pg_get_serial_sequence('claude_calls', 'id'))")
        next_id = cur.fetchone()[0]
        # Must be past the backfilled max (2), proving the resumed branch
        # bumped it -- pre-fix this would come back as 2 (the broken reset).
        assert next_id > 2, (
            f"identity sequence was not bumped on the already_migrated branch "
            f"(got nextval={next_id}, expected > 2)"
        )


class TestUnexpectedErrorsAreNotClean:
    def test_unexpected_insert_error_flips_exit_code(self, pg_conn, sqlite_path):
        # Make children.name NOT NULL after the sqlite source has a NULL
        # name in one row -- this is not an FK-orphan skip (which the
        # precheck catches before ever trying an insert), it's a genuine
        # constraint violation only Postgres can catch, exactly the
        # "unexpected insert error" class this hardening targets.
        conn = sqlite3.connect(sqlite_path)
        conn.execute("INSERT INTO users VALUES ('u2', 'b@example.com')")
        conn.execute("INSERT INTO children VALUES ('c2', 'u2', NULL)")
        conn.commit()
        conn.close()

        cur = pg_conn.cursor()
        cur.execute("ALTER TABLE children ALTER COLUMN name SET NOT NULL")

        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--expect-db-name', _db_name_from_url(PG_TEST_URL),
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )
        combined = result.stdout + result.stderr
        assert result.returncode == 1, combined
        assert 'UNEXPECTED INSERT ERRORS' in combined
        # The good row (c1) should still have landed -- one bad row doesn't
        # abort the table, it's isolated by its own SAVEPOINT.
        cur.execute("SELECT count(*) FROM children WHERE id = 'c1'")
        assert cur.fetchone()[0] == 1


class TestDroppedColumnsAreNotClean:
    def test_dropped_column_flips_exit_code(self, pg_conn, sqlite_path):
        # Add a column to SQLite that Postgres doesn't have -- a real
        # schema-drift shape (a migration landed in database.py's inline
        # _init_db() but the matching Alembic migration wasn't written).
        conn = sqlite3.connect(sqlite_path)
        conn.execute("ALTER TABLE users ADD COLUMN phone TEXT")
        conn.commit()
        conn.close()

        result = subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--expect-db-name', _db_name_from_url(PG_TEST_URL),
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )
        combined = result.stdout + result.stderr
        assert result.returncode == 1, combined
        assert 'MISSING IN' in combined.upper() or 'DROPPED' in combined.upper()


class TestSqliteOnlyTablesAreNotClean:
    def _run(self, sqlite_path):
        return subprocess.run(
            [sys.executable, os.path.join(os.path.dirname(__file__), '..', 'scripts',
                                           'postgres_backfill.py'),
             '--execute', '--sqlite-path', sqlite_path, '--database-url', PG_TEST_URL,
             '--expect-db-name', _db_name_from_url(PG_TEST_URL),
             '--no-snapshot', '--report-dir', '/tmp/dailynest_backfill_reports_test'],
            capture_output=True, text=True,
        )

    def test_table_missing_in_postgres_flips_exit_code(self, pg_conn, sqlite_path):
        # A table created only on SQLite (the business_report_* class that
        # 0058 closed): none of its rows are copied, so the run is not clean.
        conn = sqlite3.connect(sqlite_path)
        conn.execute("CREATE TABLE runtime_only (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO runtime_only VALUES ('r1')")
        conn.commit()
        conn.close()
        result = self._run(sqlite_path)
        combined = result.stdout + result.stderr
        assert result.returncode == 1, combined
        assert 'TABLES PRESENT IN SQLITE BUT MISSING IN POSTGRES' in combined.upper()
        assert 'runtime_only' in combined

    def test_skip_listed_table_is_still_clean(self, pg_conn, sqlite_path):
        conn = sqlite3.connect(sqlite_path)
        conn.execute("CREATE TABLE sms_debug_capture (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.commit()
        conn.close()
        result = self._run(sqlite_path)
        assert result.returncode == 0, result.stdout + result.stderr


class TestSnapshot:
    def test_snapshot_is_independent_readable_copy(self, sqlite_path):
        snap_path = pb.snapshot_sqlite(sqlite_path)
        try:
            assert snap_path != sqlite_path
            conn = sqlite3.connect(snap_path)
            rows = conn.execute("SELECT id, email FROM users").fetchall()
            conn.close()
            assert rows == [('u1', 'a@example.com')]

            # Mutate the ORIGINAL after the snapshot was taken -- the copy
            # must not see it, proving it's a real point-in-time copy and
            # not e.g. a symlink or a lazily-opened handle to the same file.
            live = sqlite3.connect(sqlite_path)
            live.execute("INSERT INTO users VALUES ('u3', 'c@example.com')")
            live.commit()
            live.close()

            conn = sqlite3.connect(snap_path)
            count = conn.execute("SELECT count(*) FROM users").fetchone()[0]
            conn.close()
            assert count == 1, "snapshot changed after being taken -- not a real copy"
        finally:
            pb._cleanup_snapshot(snap_path)
        assert not os.path.exists(snap_path)

    def test_cleanup_removes_wal_and_shm_sidecars(self, sqlite_path):
        # The real source DB is in WAL mode; a backup inherits it, and merely
        # opening the copy creates -wal/-shm files beside it. Cleanup must
        # take those too, or every run leaves two files behind on the disk
        # (found by counting: 6 -> 8 across one execute run, 2026-09-01).
        conn = sqlite3.connect(sqlite_path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.commit()
        conn.close()
        snap_path = pb.snapshot_sqlite(sqlite_path)
        # Open the snapshot the way the backfill does, which materializes
        # the sidecars for a WAL-mode file.
        c = pb._sqlite_connect_readonly(snap_path)
        c.execute("SELECT count(*) FROM users").fetchone()
        c.close()
        pb._cleanup_snapshot(snap_path)
        leftovers = [snap_path + s for s in ('', '-wal', '-shm', '-journal')
                     if os.path.exists(snap_path + s)]
        assert leftovers == [], f"snapshot cleanup left files behind: {leftovers}"

    def test_snapshot_lands_beside_source_not_in_system_tmp(self, sqlite_path):
        # On Render the system temp dir is the small ephemeral root fs, not
        # the persistent disk the database lives on. Default must be the
        # source file's own directory.
        snap_path = pb.snapshot_sqlite(sqlite_path)
        try:
            assert os.path.dirname(snap_path) == os.path.dirname(os.path.abspath(sqlite_path))
        finally:
            pb._cleanup_snapshot(snap_path)

    def test_snapshot_refuses_when_disk_too_full(self, sqlite_path, monkeypatch):
        import collections
        Usage = collections.namedtuple('usage', 'total used free')
        monkeypatch.setattr(pb.shutil, 'disk_usage', lambda _p: Usage(100, 100, 0))
        with pytest.raises(SystemExit):
            pb.snapshot_sqlite(sqlite_path)

    def test_cleanup_snapshot_handles_none(self):
        pb._cleanup_snapshot(None)  # must not raise

    def test_cleanup_snapshot_handles_already_deleted(self, sqlite_path):
        snap_path = pb.snapshot_sqlite(sqlite_path)
        os.remove(snap_path)
        pb._cleanup_snapshot(snap_path)  # must not raise on double-delete
