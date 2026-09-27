"""The two pre-flight guards added 2026-09-20 to scripts/postgres_backfill.py,
after a read-only look at the real rehearsal target showed it would have
eaten the next quiet window.

`dailynest_dev_pg` was sitting at Alembic 0028 against a repo head of 0054
(26 migrations, 17 tables behind) and still holding 76 users / 1,383
digest_history / 169,328 claude_calls from the August attempts. Neither
condition was checked. The second is the dangerous one: run_backfill treats
a table as already-migrated when `dest_count >= source_count`, so those
leftovers make a run skip real tables and copy nothing into them.

Both guards block only on --execute and merely warn on a dry run, because a
dry run's whole job is to surface this before the window is spent.

Runs against a REAL local Postgres -- the point is the live
`current_database()` / `alembic_version` / primary-key reads, none of which
a mock would exercise. Skips cleanly when no Postgres is reachable.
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
SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'scripts',
                      'postgres_backfill.py')
REPORT_DIR = '/tmp/dailynest_backfill_reports_test'


def _pg_reachable():
    try:
        psycopg2.connect(PG_TEST_URL).close()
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
    cur.execute("DROP TABLE IF EXISTS seeded_meta CASCADE")
    cur.execute("DROP TABLE IF EXISTS alembic_version CASCADE")
    cur.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT)")
    cur.execute("CREATE TABLE children (id TEXT PRIMARY KEY, "
                "user_id TEXT REFERENCES users(id), name TEXT)")
    # Stands in for trial_experiment_meta: a row a migration seeds into an
    # otherwise-untouched database, and that SQLite's own _init_db seeds too.
    cur.execute("CREATE TABLE seeded_meta (experiment TEXT PRIMARY KEY, n INT)")
    cur.execute("INSERT INTO seeded_meta VALUES ('trial_card_required', 0)")
    yield conn
    cur.close()
    conn.close()


@pytest.fixture
def sqlite_path(tmp_path):
    path = str(tmp_path / "source.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT)")
    conn.execute("CREATE TABLE children (id TEXT PRIMARY KEY, user_id TEXT, name TEXT)")
    conn.execute("CREATE TABLE seeded_meta (experiment TEXT PRIMARY KEY, n INT)")
    conn.execute("INSERT INTO users VALUES ('u1', 'a@example.com')")
    conn.execute("INSERT INTO users VALUES ('u2', 'b@example.com')")
    conn.execute("INSERT INTO children VALUES ('c1', 'u1', 'Kid One')")
    conn.execute("INSERT INTO seeded_meta VALUES ('trial_card_required', 0)")
    conn.commit()
    conn.close()
    return path


def _run(sqlite_path, *extra, execute=True, expect_db=True):
    args = [sys.executable, SCRIPT, '--sqlite-path', sqlite_path,
            '--database-url', PG_TEST_URL, '--no-snapshot',
            '--report-dir', REPORT_DIR]
    if execute:
        args.append('--execute')
    if expect_db:
        args += ['--expect-db-name', _db_name()]
    args += list(extra)
    return subprocess.run(args, capture_output=True, text=True)


def _stamp(pg_conn, version):
    cur = pg_conn.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS alembic_version "
                "(version_num VARCHAR(32) NOT NULL)")
    cur.execute("DELETE FROM alembic_version")
    cur.execute("INSERT INTO alembic_version VALUES (%s)", (version,))


class TestSchemaVersionGuard:
    def test_repo_head_resolves_to_exactly_one_revision(self):
        """The head is derived from the migration files, not from alembic --
        this script runs standalone on Render. A chain that doesn't resolve
        to one head would silently disable the guard, so pin that it does."""
        head = pb._repo_alembic_head()
        assert head, "could not resolve a single Alembic head from migrations/versions"

    def test_head_detection_fails_open_on_unreadable_chain(self, tmp_path):
        """Never block a rehearsal because a directory was missing or a
        regex didn't match. An empty answer means 'skip the check'."""
        assert pb._repo_alembic_head(str(tmp_path / 'nope')) == ''
        (tmp_path / 'two.py').write_text("")
        assert pb._repo_alembic_head(str(tmp_path)) == ''

    def test_execute_refuses_when_target_is_behind_head(self, pg_conn, sqlite_path):
        _stamp(pg_conn, '0001_ancient')
        result = _run(sqlite_path)
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert '0001_ancient' in out and 'refusing to run' in out.lower()
        cur = pg_conn.cursor()
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 0, "refusal must happen before any write"

    def test_dry_run_warns_but_continues_when_behind(self, pg_conn, sqlite_path):
        _stamp(pg_conn, '0001_ancient')
        result = _run(sqlite_path, execute=False)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert 'WARNING' in out and '0001_ancient' in out
        assert 'would_insert' in out, "dry run must still report its preview"

    def test_target_at_head_proceeds(self, pg_conn, sqlite_path):
        _stamp(pg_conn, pb._repo_alembic_head())
        result = _run(sqlite_path)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert 'at Alembic head' in out

    def test_unstamped_target_is_not_blocked(self, pg_conn, sqlite_path):
        """A target with no alembic_version says nothing either way. Report
        it, don't refuse -- the hardening suite's own tiny schema is exactly
        this shape."""
        result = _run(sqlite_path)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert 'no alembic_version' in out


class TestForeignRowGuard:
    def test_execute_refuses_when_target_holds_rows_from_elsewhere(
            self, pg_conn, sqlite_path):
        """The exact 2026-09-20 shape: leftovers whose keys are not in the
        source. Without this the run would report those tables as
        already-migrated and copy nothing into them."""
        cur = pg_conn.cursor()
        cur.execute("INSERT INTO users VALUES ('stale-1', 'old@example.com'), "
                    "('stale-2', 'older@example.com')")
        result = _run(sqlite_path)
        out = result.stdout + result.stderr
        assert result.returncode == 1, out
        assert 'did not come from this source' in out
        assert 'users=2' in out
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 2, "refusal must happen before any write"

    def test_migration_seeded_row_does_not_trip_the_guard(
            self, pg_conn, sqlite_path):
        """A freshly migrated target is NOT empty -- migration 0040 seeds a
        row into trial_experiment_meta and SQLite seeds the same key. An
        emptiness test would refuse every honest run; a key comparison
        doesn't, and needs no hand-maintained list of seeded tables."""
        result = _run(sqlite_path)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert "no rows this source can't account for" in out
        cur = pg_conn.cursor()
        cur.execute("SELECT count(*) FROM users")
        assert cur.fetchone()[0] == 2

    def test_genuine_resume_is_never_blocked(self, pg_conn, sqlite_path):
        """Rows a previous run of THIS source put there share its keys, so a
        real retry after a dropped connection passes without --resume. That
        matters: the guard must not cost us the resumability the script was
        hardened for."""
        first = _run(sqlite_path)
        assert first.returncode == 0, first.stdout + first.stderr
        second = _run(sqlite_path)
        out = second.stdout + second.stderr
        assert second.returncode == 0, out
        assert "no rows this source can't account for" in out

    def test_resume_flag_overrides_the_refusal(self, pg_conn, sqlite_path):
        """The escape hatch, for resuming against a newer source snapshot
        where some destination rows legitimately have no match."""
        cur = pg_conn.cursor()
        cur.execute("INSERT INTO users VALUES ('stale-1', 'old@example.com')")
        result = _run(sqlite_path, '--resume')
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert '--resume given' in out

    def test_dry_run_warns_but_continues_on_foreign_rows(
            self, pg_conn, sqlite_path):
        cur = pg_conn.cursor()
        cur.execute("INSERT INTO users VALUES ('stale-1', 'old@example.com')")
        result = _run(sqlite_path, execute=False)
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        assert 'WARNING' in out and 'did not come from this source' in out
        assert 'would_insert' in out

    def test_findings_are_recorded_in_the_report(self, pg_conn, sqlite_path):
        """A refusal is loud, but the run that proceeds should still carry
        what the guards saw -- the report is what gets pasted into the
        checkpoint."""
        report = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=False)
        assert 'target_schema' in report
        assert 'target_foreign_rows' in report
        assert report['target_foreign_rows']['foreign_row_tables'] == []
