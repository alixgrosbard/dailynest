"""Daily parity check for Phase 3 dual-write SHADOW mode -- the check Task 2
of the 2026-09-01 Postgres session was asked to build. Different job from
scripts/postgres_backfill_verify.py: that one verifies a ONE-TIME backfill
run against a database it assumes started empty. This one runs REPEATEDLY
(daily, while dual-write is live) against two databases that are both
continuously being written by real traffic, and has to be cheap enough to
run on a schedule without hammering either database or the one gunicorn
worker.

Why dual_write.py's own in-memory divergence log isn't enough on its own
(per the 2026-09-01 review): `DualWriteDatabase.divergences` lives only in
that process's memory and is gone on the next restart -- and this app
restarts on every deploy, several times a week. A week of shadow running
could leave zero durable evidence of what diverged. This script is the
durable, independent second opinion: it doesn't trust either side's own
bookkeeping, it re-derives drift by actually reading both databases.

Two tiers, not a full-table hash of every table every day (this schema has
tables with hundreds of thousands of rows; a daily content-hash of all of
them would be a real cost on the single live worker):

1. ROW COUNT, every shared table, every run. Cheap (COUNT(*) both sides).
   Catches "this table is drifting further apart," even without knowing
   which rows.
2. CONTENT HASH on a RECENT WINDOW, tables where a recognizable
   updated-at-ish column exists (checked against a fixed list of the
   column names actually used in this schema, not guessed generically) --
   only rows from the last `--window-hours` (default 48) are pulled and
   hashed. This is deliberately narrower than the full-table check in
   postgres_backfill_verify.py: while dual-write is live, only recent
   writes are what dual_write.py could plausibly have gotten wrong; older
   rows haven't been touched since the last time they matched.

Honesty about what this does NOT prove: a table with no recognizable
timestamp column gets row-count checking only (tier 1) -- content drift
inside such a table without a corresponding count change wouldn't be
caught by this daily job. Tables in TIMESTAMP_COLUMNS below are the ones
this script actually knows how to window; if a table's real "when this
changed" column isn't in that list, either add it or accept the coverage
gap consciously, don't assume it's covered.

Usage (once dual-write is enabled and this is wired into a cron -- see
docs/postgres/DUAL_WRITE_ENABLE_PLAN.md):

    python3 scripts/dual_write_parity_check.py \\
        --sqlite-path /var/data/dailynest.db \\
        --database-url $DATABASE_URL \\
        --expect-db-name dailynest_dev_pg \\
        --window-hours 48

Read-only against both sides. Exits non-zero on any count drift beyond
--count-tolerance or any content mismatch in the recent window.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))
import postgres_backfill as pb  # noqa: E402
import postgres_backfill_verify as verify  # noqa: E402

# The "this row changed recently" column per table, for every table this
# script knows how to window -- hand-curated against the real schema, not
# guessed by a generic "any column named *_at" heuristic (several tables
# have multiple *_at columns where only one reflects a genuine write-time,
# e.g. hidden_at/dismissed_at/user_unhidden_at on pending_events, none of
# which is "when this row last changed" on its own). Deliberately partial;
# see module docstring on what a table NOT in this dict gets (count-only).
TIMESTAMP_COLUMNS = {
    # Verified 2026-09-01 against a real database.py-built SQLite schema
    # (PRAGMA table_info per table) -- an earlier draft of this dict guessed
    # 'updated_at' for users/children (neither table has that column; both
    # only have created_at, so a genuine update wouldn't move this script's
    # window at all) and invented an action_item_evidence table that
    # doesn't exist. Re-verify against a real schema before trusting a new
    # entry here, the same way these were checked -- a wrong column name
    # doesn't error, it just silently degrades that table to count-only
    # coverage (see the "not found" fallback in run_parity_check below).
    'pending_events': 'created_at',
    'action_items': 'created_at',
    'processed_emails': 'processed_at',
    'digest_history': 'sent_at',
    'digest_jobs': 'created_at',
    'claude_calls': 'called_at',
    'user_tokens': 'updated_at',
    'digest_recipients': 'created_at',
    'watched_senders': 'created_at',
}


def _recent_cutoff(window_hours: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=window_hours)).isoformat()


def run_parity_check(sqlite_path: str, database_url: str, expect_db_name: str,
                      window_hours: int = 48, count_tolerance: int = 0) -> dict:
    sconn = pb._sqlite_connect_readonly(sqlite_path)
    pconn = pb._pg_connect(database_url)
    pcur = pconn.cursor()

    pb._verify_target_database(pcur, expect_db_name, execute=True)

    sqlite_tables = set(pb._sqlite_tables(sconn))
    pg_tables = pb._pg_tables(pcur)
    common_tables = sorted((sqlite_tables & pg_tables) - pb.SKIP_TABLES)

    cutoff = _recent_cutoff(window_hours)
    result = {
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'window_hours': window_hours,
        'database': expect_db_name,
        'count_drift': {},       # table -> {sqlite, postgres, diff}
        'content_mismatches': {},  # table -> [pk, ...] (recent window only)
        'tables_without_window_column': [],
        'clean': True,
    }

    for table in common_tables:
        s_count = sconn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        pcur.execute(f"SELECT COUNT(*) FROM {table}")
        p_count = pcur.fetchone()[0]
        diff = abs(s_count - p_count)
        if diff > count_tolerance:
            result['count_drift'][table] = {
                'sqlite': s_count, 'postgres': p_count, 'diff': diff,
            }
            result['clean'] = False

        ts_col = TIMESTAMP_COLUMNS.get(table)
        if not ts_col:
            result['tables_without_window_column'].append(table)
            continue

        sqlite_cols = set(pb._sqlite_columns(sconn, table))
        pg_cols = set(pb._pg_columns(pcur, table))
        if ts_col not in sqlite_cols or ts_col not in pg_cols:
            # Column named in TIMESTAMP_COLUMNS doesn't actually exist on
            # one side (schema drift since this dict was written) --
            # report it as a coverage gap, don't silently skip.
            result['tables_without_window_column'].append(
                f"{table} (configured column '{ts_col}' not found)")
            continue

        s_pk = verify._sqlite_pk_columns(sconn, table)
        p_pk = verify._pg_pk_columns(pcur, table, s_pk)
        if not s_pk or not p_pk or s_pk != p_pk:
            continue  # same "can't key-compare" gap as postgres_backfill_verify.py

        use_cols = [c for c in pb._sqlite_columns(sconn, table) if c in pg_cols]

        s_recent = sconn.execute(
            f"SELECT {', '.join(use_cols)} FROM {table} WHERE {ts_col} >= ?",
            (cutoff,),
        )
        s_rows = {}
        for raw in s_recent:
            row = dict(zip(use_cols, raw))
            s_rows[verify._pk_key(row, s_pk)] = row

        if not s_rows:
            continue  # nothing recent on the SQLite side to compare

        pcur.execute(
            f"SELECT {', '.join(use_cols)} FROM {table} WHERE {ts_col} >= %s",
            (cutoff,),
        )
        p_rows = {}
        for raw in pcur.fetchall():
            row = dict(zip(use_cols, raw))
            p_rows[verify._pk_key(row, p_pk)] = row

        mismatches = []
        for key, s_row in s_rows.items():
            p_row = p_rows.get(key)
            if p_row is None:
                mismatches.append(key)  # present recently in sqlite, absent in pg
            elif verify._row_hash(s_row) != verify._row_hash(p_row):
                mismatches.append(key)
        if mismatches:
            result['content_mismatches'][table] = sorted(mismatches, key=str)
            result['clean'] = False

    sconn.close()
    pcur.close()
    pconn.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--sqlite-path', default=os.environ.get('DATABASE_PATH',
                                                                  '/var/data/dailynest.db'))
    parser.add_argument('--database-url', default=os.environ.get('DATABASE_URL', ''))
    parser.add_argument('--expect-db-name',
                         default=os.environ.get('POSTGRES_BACKFILL_EXPECT_DB', ''),
                         required=False)
    parser.add_argument('--window-hours', type=int, default=48)
    parser.add_argument('--count-tolerance', type=int, default=0,
                         help='Row-count difference to tolerate before flagging drift '
                              '-- 0 by default. A small positive value can absorb the '
                              'ordinary race between "count both sides" and a write '
                              'landing on one side mid-check; start at 0 and only '
                              'raise it if that proves noisy in practice.')
    parser.add_argument('--report-dir', default='/tmp/dailynest_backfill_reports')
    args = parser.parse_args()

    if not args.database_url:
        print("ERROR: --database-url or $DATABASE_URL is required.")
        sys.exit(1)
    if not args.expect_db_name:
        print("ERROR: --expect-db-name (or $POSTGRES_BACKFILL_EXPECT_DB) is required.")
        sys.exit(1)

    result = run_parity_check(args.sqlite_path, args.database_url, args.expect_db_name,
                               window_hours=args.window_hours,
                               count_tolerance=args.count_tolerance)

    print(f"[dual_write_parity] checked {args.window_hours}h window against "
          f"'{args.expect_db_name}'")
    if result['count_drift']:
        print(f"[dual_write_parity] ⚠️  ROW COUNT DRIFT in {len(result['count_drift'])} "
              f"table(s): {result['count_drift']}")
    if result['content_mismatches']:
        total = sum(len(v) for v in result['content_mismatches'].values())
        print(f"[dual_write_parity] ⚠️  {total} CONTENT MISMATCH(ES) in the recent window "
              f"across {len(result['content_mismatches'])} table(s): "
              f"{list(result['content_mismatches'].keys())}")
    if result['tables_without_window_column']:
        print(f"[dual_write_parity] note: {len(result['tables_without_window_column'])} "
              f"table(s) checked on row count only, no recent-window content check "
              f"(no configured timestamp column) -- see TIMESTAMP_COLUMNS in this script.")

    ts = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')
    os.makedirs(args.report_dir, exist_ok=True)
    out_path = os.path.join(args.report_dir, f"dual_write_parity_{ts}.json")
    with open(out_path, 'w') as f:
        json.dump(result, f, indent=2, default=str)
    print(f"[dual_write_parity] report written to {out_path}")

    if result['clean']:
        print("[dual_write_parity] CLEAN.")
        sys.exit(0)
    else:
        print("[dual_write_parity] NOT CLEAN -- see report.")
        sys.exit(1)


if __name__ == '__main__':
    main()
