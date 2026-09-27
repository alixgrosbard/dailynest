"""The 2026-09-26 rehearsal stopped on family_ledger: rows written before
2026-08-11 hold a raw email Date header ('... -0400 (EDT)') in a TIMESTAMP
column. SQLite kept the text; Postgres rejects it. The backfill now converts
that one shape, and the checker reads the source the same way, so the copy
lands and still verifies. Runs against a real local Postgres; skips if none."""
import json
import os
import sqlite3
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
        psycopg2.connect(PG_TEST_URL).close()
        return True
    except Exception:
        return False


def _db_name():
    return PG_TEST_URL.rsplit('/', 1)[-1]


RAW_HEADER = 'Sun, 02 Aug 2026 18:37:48 -0400 (EDT)'
UTC_HEADER = 'Mon, 3 Aug 2026 09:00:00 +0000 (UTC)'
ISO_VALUE = '2026-09-01T16:53:45.457815'


class TestHeaderConversion:
    def test_header_becomes_utc_naive_iso(self):
        assert pb.rfc2822_to_iso(RAW_HEADER) == '2026-08-02T22:37:48'

    def test_aware_column_keeps_the_offset(self):
        assert pb.rfc2822_to_iso(RAW_HEADER, aware=True) == '2026-08-02T22:37:48+00:00'

    def test_other_values_are_left_alone(self):
        for value in (ISO_VALUE, '2026-09-01 16:53:45', None, 42, '', 'soon', 'Sun'):
            assert pb.rfc2822_to_iso(value) is None


@pytest.mark.skipif(not _pg_reachable(),
                    reason="no local Postgres reachable at POSTGRES_BACKFILL_TEST_URL")
class TestFamilyLedgerCopies:
    @pytest.fixture
    def pg_conn(self):
        conn = psycopg2.connect(PG_TEST_URL)
        conn.autocommit = True
        cur = conn.cursor()
        for t in ('family_ledger', 'children', 'users', 'claude_calls'):
            cur.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
        cur.execute("""
            CREATE TABLE family_ledger (
                id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                user_id TEXT NOT NULL,
                evidence_date TIMESTAMP,
                seen_at TIMESTAMPTZ
            )
        """)
        yield conn
        cur.execute("DROP TABLE IF EXISTS family_ledger CASCADE")
        cur.close()
        conn.close()

    @pytest.fixture
    def sqlite_path(self, tmp_path):
        path = str(tmp_path / "source.db")
        conn = sqlite3.connect(path)
        conn.execute("""CREATE TABLE family_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
            evidence_date TIMESTAMP, seen_at TIMESTAMP)""")
        rows = [('u1', RAW_HEADER, RAW_HEADER),
                ('u1', UTC_HEADER, None),
                ('u2', ISO_VALUE, None),
                ('u2', None, None)]
        conn.executemany(
            "INSERT INTO family_ledger (user_id, evidence_date, seen_at) VALUES (?, ?, ?)",
            rows)
        conn.commit()
        conn.close()
        return path

    def _write_report(self, report, tmp_path):
        path = str(tmp_path / 'report.json')
        with open(path, 'w') as f:
            json.dump(report, f, default=str)
        return path

    def test_raw_headers_copy_and_verify_clean(self, pg_conn, sqlite_path, tmp_path):
        report = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=True,
                                 expect_db_name=_db_name())
        table = report['per_table']['family_ledger']
        assert table['unexpected_error_count'] == 0, report['skip_log']
        assert table['inserted_count'] == 4
        assert table['email_dates_converted'] == 3

        cur = pg_conn.cursor()
        cur.execute("SELECT evidence_date FROM family_ledger WHERE id = 1")
        assert cur.fetchone()[0].isoformat() == '2026-08-02T22:37:48'

        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(),
                                   self._write_report(report, tmp_path))
        assert result['clean'] is True, result
        assert result['content_mismatches'] == {}

    def test_rerun_after_the_failed_night_fills_only_the_missing_rows(
            self, pg_conn, sqlite_path, tmp_path):
        # What the practice copy holds after 2026-09-26: the rows Postgres
        # accepted (the ISO date and the empty one), not the header rows.
        cur = pg_conn.cursor()
        cur.execute("INSERT INTO family_ledger (id, user_id, evidence_date) "
                    "OVERRIDING SYSTEM VALUE VALUES (3, 'u2', %s), (4, 'u2', NULL)",
                    (ISO_VALUE,))

        report = pb.run_backfill(sqlite_path, PG_TEST_URL, execute=True,
                                 expect_db_name=_db_name())
        table = report['per_table']['family_ledger']
        assert table['unexpected_error_count'] == 0, report['skip_log']
        assert table['inserted_count'] == 2
        assert table['already_present_count'] == 2

        cur.execute("SELECT count(*) FROM family_ledger")
        assert cur.fetchone()[0] == 4
        result = verify.run_verify(sqlite_path, PG_TEST_URL, _db_name(),
                                   self._write_report(report, tmp_path))
        assert result['clean'] is True, result


@pytest.mark.skipif(not _pg_reachable(),
                    reason="no local Postgres reachable at POSTGRES_BACKFILL_TEST_URL")
class TestRetiredColumns:
    """The same night also flagged digest_history.subject_lead_type /
    subject_lead_consequence: columns a reverted June 13 experiment left in
    production SQLite. They are left behind on purpose; any other missing
    column still fails the run."""

    @pytest.fixture
    def pg_conn(self):
        conn = psycopg2.connect(PG_TEST_URL)
        conn.autocommit = True
        cur = conn.cursor()
        for t in ('family_ledger', 'digest_history', 'children', 'users', 'claude_calls'):
            cur.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
        cur.execute("CREATE TABLE digest_history (id TEXT PRIMARY KEY, subject TEXT)")
        yield conn
        cur.execute("DROP TABLE IF EXISTS digest_history CASCADE")
        cur.close()
        conn.close()

    def _sqlite(self, tmp_path, extra_col):
        path = str(tmp_path / "source.db")
        conn = sqlite3.connect(path)
        conn.execute(f"CREATE TABLE digest_history (id TEXT PRIMARY KEY, subject TEXT, "
                     f"subject_lead_type TEXT, subject_lead_consequence TEXT{extra_col})")
        conn.execute("INSERT INTO digest_history (id, subject) VALUES ('d1', 'Hi')")
        conn.commit()
        conn.close()
        return path

    def test_retired_columns_do_not_fail_the_run(self, pg_conn, tmp_path):
        report = pb.run_backfill(self._sqlite(tmp_path, ''), PG_TEST_URL,
                                 execute=True, expect_db_name=_db_name())
        table = report['per_table']['digest_history']
        assert table['dropped_columns_not_in_postgres'] == []
        assert table['inserted_count'] == 1
        assert report['retired_columns_not_copied'] == {
            'digest_history': ['subject_lead_type', 'subject_lead_consequence']}

    def test_any_other_missing_column_still_counts(self, pg_conn, tmp_path):
        report = pb.run_backfill(self._sqlite(tmp_path, ', new_thing TEXT'), PG_TEST_URL,
                                 execute=True, expect_db_name=_db_name())
        assert report['per_table']['digest_history']['dropped_columns_not_in_postgres'] == [
            'new_thing']
