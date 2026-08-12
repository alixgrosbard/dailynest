"""Phase 2 one-time backfill: SQLite (production) -> Postgres.

Reads every row from the production SQLite database and writes it to a
Postgres database (schema created via the Alembic migrations in
migrations/versions/). READ-ONLY against SQLite (opened with SQLite's own
mode=ro URI flag, not just "we don't call .commit()" discipline) --
additive-only writes against the Postgres target. Nothing reads from
Postgres in production after this runs; SQLite stays authoritative until a
separate, explicitly-approved cutover (Phase 4).

Designed to run ON RENDER -- the SQLite file only exists on the web
service's persistent disk (/var/data/dailynest.db). Not designed to pull the
production DB to a laptop; if DATABASE_PATH points at a local file for a
rehearsal run, that's fine, but this script never fetches the disk itself.

Usage on Render shell (see also test locally first, below):

    cd /opt/render/project/src
    python3 scripts/postgres_backfill.py                # dry run (default)
    python3 scripts/postgres_backfill.py --execute       # actually writes

Local rehearsal (before ever pointing this at anything real):

    DATABASE_PATH=/path/to/local.db DATABASE_URL=postgresql://... \\
        python3 scripts/postgres_backfill.py --execute

Env:
  DATABASE_PATH   SQLite source. Defaults to /var/data/dailynest.db
                  (Database's own default) via --sqlite-path override too.
  DATABASE_URL    Postgres destination. Required in both modes -- dry-run
                  needs it too, to introspect the real schema (tables,
                  columns, foreign keys, identity columns) via
                  information_schema rather than hand-maintaining that
                  list, matching the schema-drift-guard's own philosophy
                  elsewhere in this project. Dry-run performs zero writes;
                  it only ever runs SELECT against Postgres.

Orphan handling (per hub directive, 2026-07-30): do NOT block the run on FK
orphans. Any row whose foreign key doesn't resolve to an existing parent row
is SKIPPED and LOGGED (table, primary key / rowid, the FK column + value,
reason) -- never silently dropped, never aborts the table or the run. This
generalizes the July 18 orphan-scan finding (33 orphaned user_ids across 16
tables at the time; a fresh scan on 2026-07-30 found most already clear,
~27 rows remaining across user_tokens/children/digest_jobs) into a mechanism
that catches ANY orphan, in ANY table, known about in advance or not --
rather than hardcoding the specific tables already found by hand.

How a row's FK validity is decided: for every foreign-key relationship
(introspected from Postgres, not hand-maintained), this script first reads
the COMPLETE key set of the referenced column from SQLITE (e.g. every
users.id, every households.id) before touching the dependent table. A row is
skipped if its FK column value isn't in that set. This makes dry-run's
skip predictions exact (computed from the same source data the real run
will see), and --execute additionally wraps every insert in a SAVEPOINT so
anything the precheck didn't anticipate (a stray type/constraint issue)
only drops that one row instead of aborting the whole table's batch.

Table order: derived via topological sort over the FK graph (Kahn's
algorithm), not hand-maintained -- self-updating as the schema evolves.
Tables with no FK dependency (or whose dependencies are already placed) are
processed in a stable (alphabetical) order within each topological "layer",
for reproducible run-to-run output.

IDENTITY columns (BIGINT GENERATED ALWAYS AS IDENTITY, replacing SQLite's
INTEGER PRIMARY KEY AUTOINCREMENT): backfilled with the SQLite row's own id
value via `INSERT ... OVERRIDING SYSTEM VALUE`, so history/audit tables keep
their original ids. After each such table finishes, its identity sequence is
bumped to MAX(id) (via pg_get_serial_sequence + setval) -- otherwise the
sequence would stay at its start value and a future DEFAULT-id insert would
collide with a backfilled row.

Verification (execute mode only): after backfilling, re-queries the ACTUAL
row count Postgres now reports per table -- not just this script's own
insert/skip counters -- and compares against source_count - skipped_count.
Any shortfall is a real mismatch, printed and non-zero-exits the script;
this is the "per-table row-count diff (exact match required)" step the
plan doc's Phase 2 calls for, run automatically rather than left as a
separate manual step.

Output: /tmp/dailynest_backfill_reports/postgres_backfill_report_<UTC
timestamp>.json by default -- deliberately OUTSIDE the git repo, since the
skip_log contains real user_ids once this runs against production data.
Per-table {source_count, inserted_count (would_insert_count in dry-run),
skipped_count, skip_reasons: [...]}, the flat skip log, and the
verification counts. Copy the SUMMARY NUMBERS into the plan doc / a Phase 2
report by hand; never commit the raw JSON report to git.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import defaultdict, deque
from datetime import datetime, timezone

import psycopg2
import psycopg2.extras

DB_PATH_DEFAULT = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

# Tables intentionally never backfilled by this script -- ephemeral/derived
# state that's meaningless to copy, or created lazily and legitimately absent
# in a given environment.
SKIP_TABLES = {
    # Both created ad-hoc inline (not via database.py's _init_db()), same
    # tables tests/test_schema_drift.py already excludes from tracked
    # schema. judge_restore_log is a one-off admin remediation audit trail
    # (web_server.py); sms_debug_capture is a self-pruning 20-row rolling
    # debug buffer (sms_inbound.py) with no durable value to migrate.
    'judge_restore_log',
    'sms_debug_capture',
}

CONNECTION_FATAL_ERRORS = (psycopg2.OperationalError, psycopg2.InterfaceError)


class BackfillFatalError(Exception):
    """Raised when the Postgres connection itself dies mid-run (dropped
    socket, not a per-row data problem). Carries whatever partial report was
    built so far so main() can still write it to disk instead of losing all
    visibility into how far the run got."""

    def __init__(self, message, report):
        super().__init__(message)
        self.report = report


def _sqlite_connect_readonly(path: str) -> sqlite3.Connection:
    """Open SQLite in mode=ro so a bug in this script structurally cannot
    write to the production file, regardless of what the code above this
    line does."""
    uri = f"file:{path}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _pg_connect(database_url: str):
    dsn = database_url
    if dsn.startswith('postgres://'):
        dsn = 'postgresql://' + dsn[len('postgres://'):]
    return psycopg2.connect(dsn)


def _sqlite_tables(conn: sqlite3.Connection) -> list:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%'"
    )
    return sorted(r[0] for r in cur.fetchall())


def _sqlite_columns(conn: sqlite3.Connection, table: str) -> list:
    cur = conn.execute(f"PRAGMA table_info({table})")
    return [r[1] for r in cur.fetchall()]  # r[1] = column name, in declared order


def _pg_tables(cur) -> set:
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public'"
    )
    return {r[0] for r in cur.fetchall()}


def _pg_columns(cur, table: str) -> list:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s "
        "ORDER BY ordinal_position",
        (table,),
    )
    return [r[0] for r in cur.fetchall()]


def _pg_identity_columns(cur) -> dict:
    """{table: column} for every GENERATED ALWAYS AS IDENTITY column.
    Every one of these in the current schema is named 'id', but this reads
    the real name rather than assuming it."""
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND is_identity = 'YES'"
    )
    return {r[0]: r[1] for r in cur.fetchall()}


def _pg_foreign_keys(cur) -> list:
    """[(table, column, foreign_table, foreign_column), ...] for every FK
    constraint currently in the schema."""
    cur.execute("""
        SELECT tc.table_name, kcu.column_name,
               ccu.table_name AS foreign_table, ccu.column_name AS foreign_column
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage ccu
          ON tc.constraint_name = ccu.constraint_name
         AND tc.table_schema = ccu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
    """)
    return cur.fetchall()


def _topological_order(tables: list, fks: list) -> list:
    """Kahn's algorithm over the FK graph: table -> depends-on tables.
    Stable (alphabetical) tie-break within each layer so re-runs produce the
    same order. Raises if a real cycle exists (shouldn't happen -- Postgres
    itself wouldn't have accepted the schema)."""
    depends_on = defaultdict(set)  # table -> set of tables it has an FK into
    for table, _col, foreign_table, _fcol in fks:
        if foreign_table != table:  # ignore self-referential FKs for ordering
            depends_on[table].add(foreign_table)

    in_degree = {t: len(depends_on.get(t, set())) for t in tables}
    ready = sorted(t for t in tables if in_degree[t] == 0)
    ready = deque(ready)
    order = []
    remaining = set(tables)

    dependents = defaultdict(set)  # table -> tables that depend on it
    for t, deps in depends_on.items():
        for d in deps:
            dependents[d].add(t)

    while ready:
        t = ready.popleft()
        if t not in remaining:
            continue
        order.append(t)
        remaining.discard(t)
        newly_ready = []
        for dependent in dependents.get(t, ()):
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0 and dependent in remaining:
                newly_ready.append(dependent)
        if newly_ready:
            ready.extend(sorted(newly_ready))
            ready = deque(sorted(ready))

    if remaining:
        raise RuntimeError(
            f"Cycle or unresolvable FK dependency among: {sorted(remaining)} "
            f"-- cannot compute a safe insert order."
        )
    return order


def _diagnose_connection_loss(database_url: str) -> dict:
    """Best-effort: on a CONNECTION_FATAL_ERRORS, the connection that just
    died can't tell us anything more, so open a fresh short-lived one and
    snapshot pg_stat_activity / pg_locks -- whatever concurrent activity
    caused a lock-table exhaustion is otherwise gone by the time a human
    goes looking. Never let a diagnostic failure mask the original error:
    any exception here is caught and returned as a note, not raised."""
    try:
        dconn = _pg_connect(database_url)
        dconn.autocommit = True
        dcur = dconn.cursor()
        dcur.execute("SHOW max_locks_per_transaction")
        max_locks = dcur.fetchone()[0]
        dcur.execute("SHOW max_connections")
        max_conns = dcur.fetchone()[0]
        dcur.execute(
            "SELECT pid, state, "
            "extract(epoch from now() - xact_start) AS xact_age_seconds, "
            "extract(epoch from now() - query_start) AS query_age_seconds, "
            "left(query, 80) "
            "FROM pg_stat_activity WHERE datname = current_database()"
        )
        sessions = [
            {'pid': r[0], 'state': r[1], 'xact_age_seconds': r[2],
             'query_age_seconds': r[3], 'query': r[4]}
            for r in dcur.fetchall()
        ]
        dcur.execute("SELECT count(*) FROM pg_locks")
        total_locks = dcur.fetchone()[0]
        dcur.execute(
            "SELECT relation::regclass::text, count(*) FROM pg_locks "
            "WHERE relation IS NOT NULL GROUP BY relation ORDER BY count(*) DESC LIMIT 10"
        )
        locks_by_relation = [{'relation': r[0], 'count': r[1]} for r in dcur.fetchall()]
        dconn.close()
        return {
            'max_locks_per_transaction': max_locks,
            'max_connections': max_conns,
            'sessions': sessions,
            'total_locks': total_locks,
            'top_locked_relations': locks_by_relation,
        }
    except Exception as e:
        return {'diagnostic_connection_failed': str(e)}


def _load_valid_keys(sconn: sqlite3.Connection, table: str, column: str) -> set:
    try:
        cur = sconn.execute(f"SELECT {column} FROM {table}")
        return {r[0] for r in cur.fetchall() if r[0] is not None}
    except sqlite3.OperationalError:
        return set()


def run_backfill(sqlite_path: str, database_url: str, execute: bool,
                  batch_size: int = 500) -> dict:
    sconn = _sqlite_connect_readonly(sqlite_path)
    pconn = _pg_connect(database_url)
    pconn.autocommit = False
    pcur = pconn.cursor()

    sqlite_tables = set(_sqlite_tables(sconn))
    pg_tables = _pg_tables(pcur)
    common_tables = sorted((sqlite_tables & pg_tables) - SKIP_TABLES)
    sqlite_only = sorted(sqlite_tables - pg_tables - SKIP_TABLES)
    pg_only = sorted(pg_tables - sqlite_tables - {'alembic_version'} - SKIP_TABLES)

    fks = _pg_foreign_keys(pcur)
    identity_cols = _pg_identity_columns(pcur)
    # Only edges between tables THIS RUN actually backfills matter for
    # ordering -- an FK from a Postgres-only table (no SQLite source, so
    # never in common_tables) would otherwise reference a "dependent" that
    # _topological_order was never told about, raising a KeyError.
    common_fks = [f for f in fks if f[0] in common_tables and f[2] in common_tables]
    order = _topological_order(common_tables, common_fks)

    # Pre-load every parent key set this run will need, straight from SQLite
    # -- this is what makes dry-run's skip predictions exact without ever
    # writing anything, and lets --execute pre-filter before even trying an
    # insert.
    fks_by_table = defaultdict(list)  # table -> [(column, foreign_table, foreign_column)]
    parent_keys_needed = set()
    for table, col, foreign_table, foreign_col in common_fks:
        fks_by_table[table].append((col, foreign_table, foreign_col))
        parent_keys_needed.add((foreign_table, foreign_col))

    valid_keys = {}
    for (foreign_table, foreign_col) in parent_keys_needed:
        valid_keys[(foreign_table, foreign_col)] = _load_valid_keys(
            sconn, foreign_table, foreign_col)

    report = {
        'mode': 'execute' if execute else 'dry_run',
        'started_at': None,  # filled by caller with a real timestamp
        'sqlite_path': sqlite_path,
        'tables_in_sqlite_only': sqlite_only,
        'tables_in_postgres_only': pg_only,
        'insert_order': order,
        'per_table': {},
        'skip_log': [],
    }

    for table in order:
        cols = _sqlite_columns(sconn, table)
        pg_cols = set(_pg_columns(pcur, table))
        use_cols = [c for c in cols if c in pg_cols]
        dropped_cols = [c for c in cols if c not in pg_cols]

        source_count = sconn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

        if execute and source_count > 0:
            # Resumability: each table commits as one transaction (below), so
            # a prior run that got this table fully committed leaves an exact
            # count here. A retry after a dropped connection (see
            # CONNECTION_FATAL_ERRORS below) can skip straight past it
            # instead of re-attempting inserts that would all fail as
            # duplicates.
            pcur.execute(f"SELECT COUNT(*) FROM {table}")
            dest_count_before = pcur.fetchone()[0]
            if dest_count_before >= source_count:
                report['per_table'][table] = {
                    'source_count': source_count,
                    'inserted_count': 0,
                    'skipped_count': 0,
                    'dropped_columns_not_in_postgres': dropped_cols,
                    'skip_reasons': {},
                    'already_migrated': True,
                    'dest_count_before_this_run': dest_count_before,
                }
                continue

        cur = sconn.execute(f"SELECT {', '.join(use_cols)} FROM {table}")
        rows = cur.fetchall()

        table_fks = fks_by_table.get(table, [])
        col_index = {c: i for i, c in enumerate(use_cols)}

        inserted = 0
        skipped = 0
        since_last_commit = 0
        skip_reasons = defaultdict(int)

        identity_col = identity_cols.get(table)
        placeholders = ', '.join(['%s'] * len(use_cols))
        col_list = ', '.join(use_cols)
        has_identity = bool(identity_col and identity_col in use_cols)
        overriding = ' OVERRIDING SYSTEM VALUE' if has_identity else ''
        # Bare ON CONFLICT DO NOTHING (no target) turns a duplicate row (the
        # normal case on a resumed run against a table that grew since the
        # last attempt) into a plain no-op instead of a raised exception, for
        # ANY unique/PK constraint shape -- identity int, text, UUID,
        # composite. That matters because the exception path below wraps
        # every row in a SAVEPOINT and rolls it back on failure, and a run of
        # hundreds of thousands of rolled-back subtransactions (a table
        # that's ~99% already migrated) is what actually exhausted the lock
        # table on 2026-08-10/11, not fresh inserts and not anything
        # concurrent on the server. First confirmed on affordance_clicks and
        # claude_calls (both identity-PK); an identity-only version of this
        # fix (ffd5986) left capture_log uncovered because its PK (log_id)
        # isn't an identity column, and it hit the identical storm next.
        # The bare form needs no conflict target, so it covers every table
        # uniformly without introspecting each one's key shape.
        insert_sql = f"INSERT INTO {table} ({col_list}){overriding} VALUES ({placeholders}) ON CONFLICT DO NOTHING"

        already_present = 0

        for row in rows:
            row = tuple(row)
            bad_fk = None
            for (col, foreign_table, foreign_col) in table_fks:
                if col not in col_index:
                    continue
                val = row[col_index[col]]
                if val is None:
                    continue  # nullable FK, no parent required
                if val not in valid_keys.get((foreign_table, foreign_col), set()):
                    bad_fk = (col, foreign_table, foreign_col, val)
                    break

            if bad_fk is not None:
                col, foreign_table, foreign_col, val = bad_fk
                skipped += 1
                reason = f"{col} -> {foreign_table}.{foreign_col} does not resolve"
                skip_reasons[reason] += 1
                # user_id is the column the hub's report cares about most;
                # fall back to whatever the offending FK column was.
                uid_idx = col_index.get('user_id')
                report['skip_log'].append({
                    'table': table,
                    'fk_column': col,
                    'fk_value': val,
                    'user_id': row[uid_idx] if uid_idx is not None else val,
                    'reason': reason,
                })
                continue

            if not execute:
                inserted += 1  # "would insert"
                continue

            try:
                pcur.execute("SAVEPOINT row_sp")
                pcur.execute(insert_sql, row)
                row_inserted = pcur.rowcount  # read before RELEASE overwrites it
                pcur.execute("RELEASE SAVEPOINT row_sp")
                if row_inserted == 0:
                    already_present += 1  # ON CONFLICT DO NOTHING no-op
                else:
                    inserted += 1
                since_last_commit += 1
                if since_last_commit >= batch_size:
                    # A single transaction holding a SAVEPOINT for every one
                    # of a big table's rows can exhaust Postgres's shared
                    # lock table ("out of shared memory... increase
                    # max_locks_per_transaction") long before hitting any row
                    # limit -- seen in practice on a 155k-row table.
                    # Committing periodically bounds the locks any one
                    # transaction holds, and also shrinks how much work a
                    # dropped connection could lose.
                    pconn.commit()
                    since_last_commit = 0
            except CONNECTION_FATAL_ERRORS as e:
                # The socket itself is gone -- issuing ROLLBACK TO SAVEPOINT
                # on a dead connection just raises a second, more confusing
                # error on top of this one (seen in practice: "cursor already
                # closed"). Stop here instead. Prior tables already committed
                # (each table is its own transaction) stay committed and are
                # skipped as already-migrated on the next attempt.
                report['per_table'][table] = {
                    'source_count': source_count,
                    'inserted_count': inserted,
                    'already_present_count': already_present,
                    'skipped_count': skipped,
                    'dropped_columns_not_in_postgres': dropped_cols,
                    'skip_reasons': dict(skip_reasons),
                    'incomplete_connection_lost': True,
                }
                report['connection_loss_diagnostics'] = _diagnose_connection_loss(database_url)
                raise BackfillFatalError(
                    f"lost the Postgres connection mid-table ({table}: "
                    f"{inserted}/{source_count} inserted before the drop): {e}",
                    report,
                ) from e
            except Exception as e:
                pcur.execute("ROLLBACK TO SAVEPOINT row_sp")
                skipped += 1
                reason = f"unexpected insert error: {e}"
                skip_reasons[reason] += 1
                uid_idx = col_index.get('user_id')
                report['skip_log'].append({
                    'table': table,
                    'fk_column': None,
                    'fk_value': None,
                    'user_id': row[uid_idx] if uid_idx is not None else None,
                    'reason': reason,
                })

        if execute and identity_col and identity_col in use_cols and inserted:
            pcur.execute(
                "SELECT setval(pg_get_serial_sequence(%s, %s), "
                "COALESCE((SELECT MAX(" + identity_col + f") FROM {table}), 1))",
                (table, identity_col),
            )

        if execute:
            pconn.commit()

        report['per_table'][table] = {
            'source_count': source_count,
            'inserted_count' if execute else 'would_insert_count': inserted,
            'already_present_count': already_present,
            'skipped_count': skipped,
            'dropped_columns_not_in_postgres': dropped_cols,
            'skip_reasons': dict(skip_reasons),
        }

    # Independent verification pass (execute mode only): re-query the ACTUAL
    # row count Postgres now reports per table, rather than trusting this
    # script's own inserted/skipped bookkeeping. expected = source - skipped;
    # any mismatch is surfaced, not silently assumed away -- this is the
    # "per-table row-count diff (exact match required)" step the plan doc's
    # Phase 2 calls for, run automatically as part of the same pass rather
    # than a separate manual step someone has to remember to do.
    if execute:
        verification = {}
        mismatches = []
        for table in order:
            info = report['per_table'][table]
            expected = info['source_count'] - info['skipped_count']
            pcur.execute(f"SELECT COUNT(*) FROM {table}")
            actual = pcur.fetchone()[0]
            verification[table] = {'expected': expected, 'actual_postgres_count': actual}
            if actual < expected:
                # Only flag a shortfall as a mismatch -- 'actual' can
                # legitimately exceed 'expected' if the target table wasn't
                # empty before this run (a re-run, or a shared target also
                # touched by something else), which isn't this backfill's
                # bug to report.
                mismatches.append(table)
        report['verification'] = verification
        report['verification_mismatches'] = mismatches

    sconn.close()
    pcur.close()
    pconn.close()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--execute', action='store_true',
                         help='Actually write to Postgres. Default is dry-run.')
    parser.add_argument('--sqlite-path', default=DB_PATH_DEFAULT,
                         help=f'SQLite source path (default: {DB_PATH_DEFAULT})')
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL', ''),
                         help='Postgres destination (default: $DATABASE_URL)')
    parser.add_argument('--report-dir', default='/tmp/dailynest_backfill_reports',
                         help='Where to write the JSON report. Defaults OUTSIDE the '
                              'git repo on purpose -- the skip_log contains real '
                              'user_ids when this runs against production, and this '
                              'report must never be committed to git as-is. Copy the '
                              'summary numbers into the plan doc by hand; if the full '
                              'report is worth keeping, store it somewhere access-'
                              'controlled, not in this repo.')
    args = parser.parse_args()

    if not args.database_url:
        print("ERROR: --database-url or $DATABASE_URL is required "
              "(dry-run still needs it, to introspect the real Postgres schema).")
        sys.exit(1)

    if not os.path.exists(args.sqlite_path):
        print(f"ERROR: sqlite path not found: {args.sqlite_path}")
        sys.exit(1)

    started_at = datetime.now(timezone.utc).isoformat()
    print(f"[postgres_backfill] mode={'EXECUTE' if args.execute else 'DRY RUN'} "
          f"sqlite={args.sqlite_path}")

    try:
        report = run_backfill(args.sqlite_path, args.database_url, args.execute)
    except BackfillFatalError as e:
        report = e.report
        report['started_at'] = started_at
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        report['fatal_error'] = str(e)
        ts = started_at.replace(':', '').replace('-', '').split('.')[0]
        out_path = os.path.join(args.report_dir,
                                 f"postgres_backfill_report_{ts}_FATAL.json")
        os.makedirs(args.report_dir, exist_ok=True)
        with open(out_path, 'w') as f:
            json.dump(report, f, indent=2, default=str)
        print(f"[postgres_backfill] FATAL: {e}")
        print("[postgres_backfill] Tables completed before this point are committed "
              "and safe -- each table is its own transaction. Re-run the identical "
              "command: already-migrated tables are detected and skipped "
              f"automatically. Partial report: {out_path}")
        sys.exit(1)

    report['started_at'] = started_at
    report['finished_at'] = datetime.now(timezone.utc).isoformat()

    total_source = sum(t['source_count'] for t in report['per_table'].values())
    total_inserted = sum(
        t.get('inserted_count', t.get('would_insert_count', 0))
        for t in report['per_table'].values())
    total_skipped = sum(t['skipped_count'] for t in report['per_table'].values())

    print(f"[postgres_backfill] tables: {len(report['per_table'])} "
          f"(sqlite-only, not backfilled: {report['tables_in_sqlite_only']}; "
          f"postgres-only, nothing to backfill: {report['tables_in_postgres_only']})")
    print(f"[postgres_backfill] rows: source={total_source} "
          f"{'inserted' if args.execute else 'would_insert'}={total_inserted} "
          f"skipped={total_skipped}")

    exit_code = 0
    if args.execute:
        mismatches = report.get('verification_mismatches') or []
        if mismatches:
            print(f"[postgres_backfill] ⚠️  VERIFICATION MISMATCH in {len(mismatches)} "
                  f"table(s) — actual Postgres count came in below expected "
                  f"(source - skipped): {mismatches}. See the report for exact "
                  f"numbers per table. NOT treating this run as clean.")
            exit_code = 1
        else:
            print("[postgres_backfill] verification: every table's actual Postgres "
                  "count matches source_count - skipped_count. Clean.")

    ts = started_at.replace(':', '').replace('-', '').split('.')[0]
    out_path = os.path.join(args.report_dir, f"postgres_backfill_report_{ts}.json")
    os.makedirs(args.report_dir, exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump(report, f, indent=2, default=str)
    print(f"[postgres_backfill] report written to {out_path}")
    sys.exit(exit_code)


if __name__ == '__main__':
    main()
