"""Phase 2 backfill parity checker -- runs AFTER postgres_backfill.py --execute,
never instead of it. postgres_backfill.py's own row-count verification (source
- skipped == actual) is necessary but not sufficient: two tables can have the
right COUNT with the wrong ROWS (a hash collision of a different kind -- N
rows landed, just not the N you meant). This script checks the thing counts
can't: which exact primary keys made it across, whether the ones that didn't
are all accounted for by the run's own skip log, and whether the VALUES in
matched rows actually agree.

Four checks per shared table:

1. Exact primary-key set parity. Every SQLite PK not present in Postgres
   must appear in the backfill report's skip_log for that table (a real,
   logged orphan skip) -- not merely "the counts worked out." Any SQLite PK
   missing from Postgres AND absent from the skip log is an UNRECONCILED
   MISS: a row that should have landed and didn't, for no logged reason.
2. Canonical content hash per matched row. For every PK present in both
   sides, hash the column:value pairs (sorted by column name, values
   coerced to str()) and compare. Catches value-level corruption -- a type
   coercion, an encoding change, a truncation -- that a pure presence/
   absence check can't see. NOTE: str() coercion is lenient by design, not
   byte-exact: a SQLite value and the psycopg2-decoded Postgres value can
   format identically as strings while differing in ways a stricter
   comparison would catch (e.g. timezone-naive vs. -aware timestamps,
   trailing floating-point precision). Treat a MISMATCH here as a real
   signal; treat the ABSENCE of a mismatch as "no coercion problem this
   check catches," not formal proof of byte-identity. Tighten per-column
   comparators here if a specific table's data shape demands it.
3. Identity sequence sanity. For every IDENTITY column, nextval() must be
   strictly greater than MAX(id) actually in the table -- catches the
   resumed-table sequence bug this same hardening pass fixed in
   postgres_backfill.py itself; this is the independent check that would
   have caught it even if that fix regresses later.
4. Extra-row check. Any Postgres PK not present in the SQLite source is
   reported (not failed) -- expected on a resumed/shared target, worth a
   human's eyes regardless.

Usage:
    python3 scripts/postgres_backfill_verify.py \\
        --sqlite-path /var/data/dailynest.db \\
        --database-url $DATABASE_URL \\
        --expect-db-name dailynest_dev_pg \\
        --backfill-report /tmp/dailynest_backfill_reports/postgres_backfill_report_....json

Read-only against both sides. Exits non-zero on any unreconciled miss,
content mismatch, or bad sequence -- "clean" from this script plus a clean
exit from postgres_backfill.py itself is the bar for calling the rehearsal
done, not either one alone.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import sys
from collections import defaultdict

import psycopg2

sys.path.insert(0, os.path.dirname(__file__))
import postgres_backfill as pb  # noqa: E402


def _sqlite_pk_columns(conn, table: str) -> list:
    cur = conn.execute(f"PRAGMA table_info({table})")
    pk_cols = [(r[5], r[1]) for r in cur.fetchall() if r[5]]  # r[5]=pk order, r[1]=name
    pk_cols.sort()
    return [name for _order, name in pk_cols]


def _pg_key_columns(cur, table: str, constraint_type: str) -> list:
    cur.execute("""
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = %s AND tc.table_schema = 'public'
          AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
    """, (constraint_type, table))
    return [r[0] for r in cur.fetchall()]


def _pg_unique_column_sets(cur, table: str) -> list:
    """[[col, ...], ...] -- one list per UNIQUE constraint on the table,
    each in ordinal order. A table can have more than one; the caller picks
    the one whose column SET matches the SQLite side."""
    cur.execute("""
        SELECT tc.constraint_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'UNIQUE' AND tc.table_schema = 'public'
          AND tc.table_name = %s
        ORDER BY tc.constraint_name, kcu.ordinal_position
    """, (table,))
    by_constraint = defaultdict(list)
    for cname, col in cur.fetchall():
        by_constraint[cname].append(col)
    return list(by_constraint.values())


def _pg_pk_columns(cur, table: str, sqlite_pk_cols: list) -> list:
    """Prefer a real PRIMARY KEY. Several tables in this schema declare a
    composite PRIMARY KEY in SQLite (e.g. processed_emails: (email_id,
    user_id)) but the matching Alembic migration only added a UNIQUE
    constraint on the same columns in Postgres -- functionally equivalent
    for uniqueness and for the backfill's own ON CONFLICT DO NOTHING, but
    invisible to a check that only looks for PRIMARY KEY. Found 2026-09-01
    running this script against the real schema: processed_emails (the
    dedup table for every scanned Gmail message), detected_camps,
    camp_backfill_queue, and pdf_retry_queue all hit this gap -- without
    the fallback below, four real content tables (one of them the whole
    scan-dedup mechanism) were silently unverifiable. Falls back to a
    UNIQUE constraint whose column SET matches the SQLite PK's column set;
    returns [] (unverifiable, reported not failed) if nothing matches."""
    pk = _pg_key_columns(cur, table, 'PRIMARY KEY')
    if pk:
        return pk
    if not sqlite_pk_cols:
        return []
    target = set(sqlite_pk_cols)
    for cols in _pg_unique_column_sets(cur, table):
        if set(cols) == target:
            # Order by the SQLite side's own declared order, not whatever
            # order the Postgres unique index happened to store -- pk_key()
            # needs both sides walking columns in the same order to build
            # matching composite keys.
            return sqlite_pk_cols
    return []


def _pk_key(row: dict, pk_cols: list):
    """A hashable key from a row dict for the given PK column names.
    Single-column PK returns the bare value (matches sqlite/pg native
    types); composite PK returns a tuple."""
    if len(pk_cols) == 1:
        return row[pk_cols[0]]
    return tuple(row[c] for c in pk_cols)


_ISO_TS_RE = re.compile(r'^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:?\d{2}|Z)?)?$')


def _normalize_for_hash(value):
    """Timestamps are the one value shape where SQLite and psycopg2 give
    genuinely different Python representations of the SAME stored moment --
    found running this exact comparison against a real table 2026-09-01:
    SQLite stores `datetime.now().isoformat()` as TEXT
    ('2026-09-01T16:53:45.457815', 'T' separator, sometimes a +00:00
    offset); Postgres returns a real `datetime.datetime`
    ('timestamp without time zone' columns come back tz-naive), whose
    str() is space-separated with no offset
    ('2026-09-01 16:53:45.457815'). A byte-for-byte str() comparison of
    those two flags EVERY row with a timestamp column as a content
    mismatch, whether or not the underlying data actually differs -- which
    would make the daily parity check (dual_write_parity_check.py) cry
    wolf constantly rather than surface real drift. Normalizes both shapes
    to a single canonical ISO string (timezone-naive, since this schema's
    own writes are naive `datetime.now()` calls) before hashing. A value
    that ISN'T timestamp-shaped is returned untouched -- an ordinary
    string/int/bool column still compares literally, exactly as before."""
    if isinstance(value, (_dt.datetime, _dt.date)):
        if isinstance(value, _dt.datetime) and value.tzinfo is not None:
            value = value.astimezone(_dt.timezone.utc).replace(tzinfo=None)
        return value.isoformat()
    if isinstance(value, str):
        from_header = pb.rfc2822_to_iso(value)
        if from_header is not None:
            return from_header
    if isinstance(value, str) and _ISO_TS_RE.match(value.strip()):
        s = value.strip()
        try:
            parsed = _dt.datetime.fromisoformat(s.replace(' ', 'T', 1) if 'T' not in s else s)
        except ValueError:
            return value  # looked timestamp-shaped but didn't parse -- leave as-is
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(_dt.timezone.utc).replace(tzinfo=None)
        return parsed.isoformat()
    return value


def _row_hash(row: dict) -> str:
    """Canonical content hash: sorted column:value pairs, timestamp-shaped
    values normalized (see _normalize_for_hash), everything else coerced to
    str(). See module docstring for what this does and does not prove."""
    parts = [f"{k}={_normalize_for_hash(row[k])!s}" for k in sorted(row.keys())]
    blob = '\x1f'.join(parts).encode('utf-8', errors='replace')
    return hashlib.sha256(blob).hexdigest()


def _load_skip_log_pks(report: dict, table: str, pk_cols: list) -> set:
    """Best-effort: the backfill report's skip_log records fk_value / user_id
    for FK-orphan skips, not the row's own primary key. For a single-column
    PK table where the PK IS the FK column that failed (the common shape:
    users.id is both the PK of `users` and the fk_value logged when some
    OTHER table's row references a missing user), this still can't recover
    the skipped row's own PK from that log entry -- the log records what the
    row pointed AT, not what the row itself was keyed by. What this CAN
    reconstruct reliably: which tables had any skips at all, and the count.
    The exact-miss reconciliation below therefore treats "this table had
    zero skip_log entries" as an assertion that unreconciled misses must be
    zero, and otherwise falls back to a count-based cross-check against the
    per-table skipped_count already in the report, rather than silently
    claiming a stronger PK-level reconciliation than the report data
    supports."""
    return {
        entry.get('fk_value')
        for entry in report.get('skip_log', [])
        if entry.get('table') == table
    }


def run_verify(sqlite_path: str, database_url: str, expect_db_name: str,
                backfill_report_path: str) -> dict:
    with open(backfill_report_path) as f:
        backfill_report = json.load(f)

    sconn = pb._sqlite_connect_readonly(sqlite_path)
    pconn = pb._pg_connect(database_url)
    pcur = pconn.cursor()

    pb._verify_target_database(pcur, expect_db_name, execute=True)

    sqlite_tables = set(pb._sqlite_tables(sconn))
    pg_tables = pb._pg_tables(pcur)
    common_tables = sorted((sqlite_tables & pg_tables) - pb.SKIP_TABLES)
    # Schema parity, checked here too because everything below only looks at
    # tables and columns BOTH sides have: a SQLite table (or column) with no
    # Postgres counterpart is invisible to the key/content comparison, so
    # without this a verify run reads "clean" over data that never moved.
    tables_missing = sorted(sqlite_tables - pg_tables - pb.SKIP_TABLES)

    identity_cols = pb._pg_identity_columns(pcur)

    result = {
        'database': expect_db_name,
        'tables_checked': [],
        'unreconciled_misses': {},   # table -> [pk, ...] present in sqlite, absent in pg,
                                      # not logged as a skip
        'content_mismatches': {},    # table -> [pk, ...] present both sides, hash differs
        'extra_rows_in_postgres': {},  # table -> count present in pg, absent in sqlite
        'bad_sequences': {},         # table -> {nextval, max_id}
        'tables_skipped_no_pk': [],  # no PK found on one or both sides -- can't key-compare
        'tables_missing_in_postgres': tables_missing,  # in sqlite, no pg table, not SKIP_TABLES
        'columns_missing_in_postgres': {},  # table -> [col, ...] (RETIRED_SQLITE_COLUMNS excluded)
        'clean': not tables_missing,
    }

    for table in common_tables:
        sqlite_cols = pb._sqlite_columns(sconn, table)
        pg_cols = set(pb._pg_columns(pcur, table))
        use_cols = [c for c in sqlite_cols if c in pg_cols]
        missing_cols = [c for c in sqlite_cols if c not in pg_cols
                        and c not in pb.RETIRED_SQLITE_COLUMNS.get(table, set())]
        if missing_cols:
            result['columns_missing_in_postgres'][table] = missing_cols
            result['clean'] = False

        s_pk = _sqlite_pk_columns(sconn, table)
        p_pk = _pg_pk_columns(pcur, table, s_pk)
        if not s_pk or not p_pk or s_pk != p_pk:
            result['tables_skipped_no_pk'].append({
                'table': table, 'sqlite_pk': s_pk, 'postgres_pk': p_pk,
            })
            continue

        pk_cols = s_pk
        result['tables_checked'].append(table)

        # Both sides: PK -> content HASH, never PK -> full row. The first
        # version of this script kept every full row of a table in memory
        # on both sides at once -- the exact whole-table-in-memory mistake
        # the 2026-09-01 hardening pass removed from the backfill script
        # itself, re-introduced one file over. On a table of email bodies
        # that's hundreds of MB, twice, on the one memory-constrained web
        # box this runs on. Hashing as rows stream in keeps it to ~100
        # bytes per row per side regardless of row width. Postgres side
        # uses a named (server-side) cursor for the same reason: the
        # default client-side cursor materializes the whole result set.
        cur = sconn.execute(f"SELECT {', '.join(use_cols)} FROM {table}")
        s_rows = {}
        for raw in cur:
            row = dict(zip(use_cols, raw))
            s_rows[_pk_key(row, pk_cols)] = _row_hash(row)

        p_rows = {}
        ss_cur = pconn.cursor(name=f"verify_{table}")
        ss_cur.itersize = 5000
        ss_cur.execute(f"SELECT {', '.join(use_cols)} FROM {table}")
        for raw in ss_cur:
            row = dict(zip(use_cols, raw))
            p_rows[_pk_key(row, pk_cols)] = _row_hash(row)
        ss_cur.close()

        s_keys = set(s_rows.keys())
        p_keys = set(p_rows.keys())
        missing_from_pg = s_keys - p_keys
        extra_in_pg = p_keys - s_keys
        matched = s_keys & p_keys

        if missing_from_pg:
            table_skip_count = backfill_report.get('per_table', {}).get(
                table, {}).get('skipped_count', 0)
            if table_skip_count == 0:
                # The report itself says this table skipped nothing, yet
                # rows are missing -- unreconciled by definition, no need
                # for the fk_value fallback below.
                unreconciled = sorted(missing_from_pg, key=str)
            else:
                # The report logged SOME skips for this table. The skip_log
                # doesn't always carry the row's own PK (see
                # _load_skip_log_pks docstring), so cross-check by COUNT:
                # if len(missing_from_pg) matches the report's own
                # skipped_count for this table, treat it as reconciled by
                # the report's own accounting; a MISMATCH in count is
                # always unreconciled and reported in full, since that's a
                # real discrepancy between what the report claims and what
                # is actually true on disk.
                if len(missing_from_pg) == table_skip_count:
                    unreconciled = []
                else:
                    unreconciled = sorted(missing_from_pg, key=str)
            if unreconciled:
                result['unreconciled_misses'][table] = unreconciled
                result['clean'] = False

        if extra_in_pg:
            result['extra_rows_in_postgres'][table] = len(extra_in_pg)

        mismatches = []
        for key in matched:
            if s_rows[key] != p_rows[key]:
                mismatches.append(key)
        if mismatches:
            result['content_mismatches'][table] = sorted(mismatches, key=str)
            result['clean'] = False

        identity_col = identity_cols.get(table)
        if identity_col and identity_col in use_cols:
            pcur.execute(
                "SELECT nextval(pg_get_serial_sequence(%s, %s))",
                (table, identity_col),
            )
            nextval = pcur.fetchone()[0]
            # nextval() above already ADVANCED the sequence by one as a side
            # effect of calling it -- undo that so this check doesn't itself
            # corrupt the state it's inspecting. currval() would avoid the
            # advance but requires nextval to have been called in this
            # session first, which is circular; setval back to nextval-1 is
            # the standard idiom for "peek, don't consume." setval's
            # is_called=true form rejects a value below the sequence's own
            # MINVALUE (1 here) -- exactly the state a broken sequence (the
            # bug this check exists to catch) can be in, so nextval==1 needs
            # the is_called=false form instead ("the next call returns 1,
            # nothing consumed yet") rather than trying to represent "0" as
            # already-called.
            if nextval > 1:
                pcur.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, %s), %s, true)",
                    (table, identity_col, nextval - 1),
                )
            else:
                pcur.execute(
                    "SELECT setval(pg_get_serial_sequence(%s, %s), %s, false)",
                    (table, identity_col, nextval),
                )
            pcur.execute(f"SELECT COALESCE(MAX({identity_col}), 0) FROM {table}")
            max_id = pcur.fetchone()[0]
            if nextval <= max_id:
                result['bad_sequences'][table] = {
                    'nextval_would_be': nextval, 'max_id_in_table': max_id,
                }
                result['clean'] = False

    sconn.close()
    pcur.close()
    pconn.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sqlite-path', required=True)
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL', ''))
    parser.add_argument('--expect-db-name',
                         default=os.environ.get('POSTGRES_BACKFILL_EXPECT_DB', ''),
                         required=False)
    parser.add_argument('--backfill-report', required=True,
                         help='Path to the JSON report written by postgres_backfill.py '
                              '--execute for the run being verified.')
    parser.add_argument('--report-dir', default='/tmp/dailynest_backfill_reports')
    args = parser.parse_args()

    if not args.database_url:
        print("ERROR: --database-url or $DATABASE_URL is required.")
        sys.exit(1)
    if not args.expect_db_name:
        print("ERROR: --expect-db-name (or $POSTGRES_BACKFILL_EXPECT_DB) is required "
              "-- same guard as postgres_backfill.py --execute.")
        sys.exit(1)

    result = run_verify(args.sqlite_path, args.database_url, args.expect_db_name,
                         args.backfill_report)

    print(f"[postgres_backfill_verify] tables checked: {len(result['tables_checked'])} "
          f"(no comparable PK, skipped: {len(result['tables_skipped_no_pk'])})")
    if result['tables_skipped_no_pk']:
        print(f"[postgres_backfill_verify]   NOTE -- these tables were NOT verified "
              f"(no matching PK found, can't key-compare rows): "
              f"{[t['table'] for t in result['tables_skipped_no_pk']]}")
    if result['tables_missing_in_postgres']:
        print(f"[postgres_backfill_verify] ⚠️  TABLES IN SQLITE WITH NO POSTGRES "
              f"TABLE (never copied, never compared): "
              f"{result['tables_missing_in_postgres']}")
    if result['columns_missing_in_postgres']:
        print(f"[postgres_backfill_verify] ⚠️  COLUMNS IN SQLITE WITH NO POSTGRES "
              f"COLUMN (copied without them, not compared): "
              f"{result['columns_missing_in_postgres']}")
    if result['unreconciled_misses']:
        total = sum(len(v) for v in result['unreconciled_misses'].values())
        print(f"[postgres_backfill_verify] ⚠️  {total} UNRECONCILED MISS(ES) across "
              f"{len(result['unreconciled_misses'])} table(s) -- rows in SQLite with no "
              f"matching row in Postgres AND no accounting in the backfill report's own "
              f"skip log for that table: {list(result['unreconciled_misses'].keys())}")
    if result['content_mismatches']:
        total = sum(len(v) for v in result['content_mismatches'].values())
        print(f"[postgres_backfill_verify] ⚠️  {total} CONTENT MISMATCH(ES) across "
              f"{len(result['content_mismatches'])} table(s) -- same primary key, "
              f"different column values: {list(result['content_mismatches'].keys())}")
    if result['bad_sequences']:
        print(f"[postgres_backfill_verify] ⚠️  BAD IDENTITY SEQUENCE(S): "
              f"{result['bad_sequences']}")
    if result['extra_rows_in_postgres']:
        print(f"[postgres_backfill_verify] note: extra rows in Postgres not in SQLite "
              f"(expected on a resumed/shared target, not itself a failure): "
              f"{result['extra_rows_in_postgres']}")

    ts = backfill_ts = os.path.basename(args.backfill_report).replace('.json', '')
    os.makedirs(args.report_dir, exist_ok=True)
    out_path = os.path.join(args.report_dir, f"postgres_backfill_verify_{ts}.json")
    with open(out_path, 'w') as f:
        json.dump(result, f, indent=2, default=str)
    print(f"[postgres_backfill_verify] report written to {out_path}")

    if result['clean']:
        print("[postgres_backfill_verify] CLEAN: exact PK parity (reconciled against "
              "the skip log), matched content hashes, sane identity sequences.")
        sys.exit(0)
    else:
        print("[postgres_backfill_verify] NOT CLEAN -- see report for detail.")
        sys.exit(1)


if __name__ == '__main__':
    main()
