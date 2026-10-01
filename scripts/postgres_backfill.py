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
separate manual step. Row counts alone are NOT sufficient to call a run
clean -- see scripts/postgres_backfill_verify.py for the exact-key-set,
content-hash and identity-sequence checks that run as a separate pass
after --execute.

Target guard (added 2026-09-01, after the Sep 1 rehearsal review): --execute
REFUSES to run unless --expect-db-name (or $POSTGRES_BACKFILL_EXPECT_DB)
names the Postgres database this run must be pointed at, checked against
Postgres's own current_database() BEFORE any table is touched. This is the
one guard against a mistyped or stale $DATABASE_URL landing on production --
this script holds no list of "known prod" hosts (this session is chartered
never to hold that), so the only trustworthy check is the operator stating
the target out loud and the script proving the live connection matches.
Dry-run does not require it (zero writes either way) but prints a loud
warning if omitted, since a dry-run against the wrong database produces
numbers that look real and aren't.

Snapshot (added 2026-09-01): by default, --execute takes a consistent
point-in-time copy of the SQLite source via SQLite's own online backup API
(Connection.backup(), the same mechanism `.backup` CLI command uses) before
reading anything, so a multi-hour run against a database that's still being
written by the live app can't see a torn/inconsistent state (Table A read at
minute 5, Table B read at minute 90 -- both must reflect the same instant).
Skippable with --no-snapshot for a fast local rehearsal against a file
that's already static. The copy is a temp file, deleted when the run ends
(including on a fatal error).

Unexpected insert errors and dropped columns are NOT swallowed into "clean":
an unexpected per-row insert error (a real bug this script's FK precheck
didn't anticipate) or a column present in SQLite but missing in Postgres
(a schema-drift gap) each force a non-zero exit and a "NOT CLEAN" verdict,
separate from and in addition to the row-count verification above -- both
used to be recorded in the JSON report but silently pass the row-count math
(an unexpected-error skip reduces `expected` by the same amount it reduces
`actual`), so a run with real, unexplained data loss could still print
"Clean." Fixed 2026-09-01 per Codex's review of the first version of this
hardening pass.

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
import shutil
import sqlite3
import re
import sys
import tempfile
from collections import defaultdict, deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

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
    # fix_check.py's overnight scratch (2026-10-01): one frozen checklist,
    # one result row per letter read, and a run lease, all keyed to a single
    # report night and rebuilt the next night. Nothing to carry across a
    # cutover; the module creates them on first use.
    'fix_check_checklists',
    'fix_check_results',
    'fix_check_leases',
}

# Columns production SQLite still carries from a feature that was reverted,
# so no code reads or writes them and Postgres deliberately never got them.
# They are left behind and listed in the report, not flagged as schema drift.
# Anything NOT named here that is missing in Postgres still fails the run.
RETIRED_SQLITE_COLUMNS = {
    # Consequence-aware subject lead (b097b039), reverted the same day,
    # 2026-06-13 (9cab94e5). The ALTER TABLE had already run in prod.
    'digest_history': {'subject_lead_type', 'subject_lead_consequence'},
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


def snapshot_sqlite(path: str, snapshot_dir: str | None = None) -> str:
    """Take a consistent, point-in-time copy of (possibly live) SQLite via
    the engine's own online backup API -- safe to run against a database
    the production app is actively writing to, and gives every table this
    run reads a snapshot of the SAME instant, not whatever instant each
    table's own SELECT happened to land on over a multi-hour run. Returns
    the path to the copy; caller deletes it when done (see
    _cleanup_snapshot). Read-only against the source: opens it with the
    same mode=ro URI as the rest of this script.

    WHERE the copy goes matters on Render: the first version of this wrote
    to the system temp dir, which on the web service is the instance's
    small ephemeral root filesystem, not the 5 GB persistent disk the
    database lives on -- a full copy of a multi-GB database there would
    fill it or fail partway. Default is now the SOURCE FILE'S OWN
    DIRECTORY (the persistent disk), overridable with --snapshot-dir, and
    the copy is refused up front if free space there is under 1.1x the
    database's size, rather than discovering that at the 90% mark."""
    src_size = os.path.getsize(path)
    target_dir = snapshot_dir or os.path.dirname(os.path.abspath(path))
    free = shutil.disk_usage(target_dir).free
    needed = int(src_size * 1.1)
    if free < needed:
        raise SystemExit(
            f"[postgres_backfill] ERROR: not enough free space in {target_dir} for a "
            f"snapshot: database is {src_size / 1e9:.2f} GB, need ~{needed / 1e9:.2f} GB "
            f"free, have {free / 1e9:.2f} GB. Pass --snapshot-dir pointing somewhere "
            f"with room, or --no-snapshot (only if the source file is static).")
    src = _sqlite_connect_readonly(path)
    try:
        fd, tmp_path = tempfile.mkstemp(
            suffix='.sqlite3', prefix='dailynest_backfill_snapshot_', dir=target_dir)
        os.close(fd)
        os.remove(tmp_path)  # backup() creates the destination file itself
        dest = sqlite3.connect(tmp_path)
        try:
            src.backup(dest)
        finally:
            dest.close()
        return tmp_path
    finally:
        src.close()


def _cleanup_snapshot(path: str | None) -> None:
    """Remove the snapshot AND its SQLite sidecar files. The source
    database runs in WAL mode, the backup copy inherits it, and opening
    the copy (even read-only) materializes `<path>-wal` / `<path>-shm`
    next to it -- the first version of this deleted only the base file and
    left a pair of sidecars behind on every run (found 2026-09-01 by
    counting files before/after a run: 6 -> 8). Harmless in size, but on
    the persistent disk they'd accumulate forever, and "cleanup that misses
    the sidecars" is the kind of thing that turns into a real problem the
    day someone snapshots a table-sized file instead of a 32 KB one."""
    if not path:
        return
    for suffix in ('', '-wal', '-shm', '-journal'):
        try:
            os.remove(path + suffix)
        except OSError:
            pass


def _pg_connect(database_url: str):
    dsn = database_url
    if dsn.startswith('postgres://'):
        dsn = 'postgresql://' + dsn[len('postgres://'):]
    # TCP keepalives: a multi-hour run over a connection that goes idle
    # between big tables (Postgres itself isn't idle -- the socket is) can
    # sit behind a NAT/LB that drops silently-idle connections without
    # either side seeing a FIN. keepalives_idle=30 means the OS starts
    # probing after 30s of silence rather than the platform default (often
    # 2 hours), so a genuinely dead socket surfaces as the CONNECTION_FATAL
    # path below within tens of seconds instead of hanging until the next
    # write times out.
    return psycopg2.connect(
        dsn,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=5,
    )


def _verify_target_database(pcur, expect_db_name: str, execute: bool) -> None:
    """The one guard against a mistyped or stale DATABASE_URL pointing this
    run at the wrong Postgres database. This script deliberately holds no
    list of "known prod" hosts (the migration charter says this session
    never holds prod credentials), so the only thing it CAN check is that
    the live connection's own current_database() matches what the operator
    said out loud before the run started. Raises SystemExit (not caught by
    BackfillFatalError -- this is a refusal-to-start, not a mid-run
    failure) if execute mode is missing the flag or it doesn't match."""
    pcur.execute("SELECT current_database()")
    actual_name = pcur.fetchone()[0]
    if not expect_db_name:
        if execute:
            print("[postgres_backfill] ERROR: --execute requires --expect-db-name "
                  "(or $POSTGRES_BACKFILL_EXPECT_DB) naming the exact Postgres "
                  f"database this run must write to. Connected database is "
                  f"'{actual_name}' -- pass --expect-db-name {actual_name} "
                  "if that's really the intended target.")
            sys.exit(1)
        print(f"[postgres_backfill] WARNING: no --expect-db-name given. Dry-run "
              f"makes zero writes, but connected database is '{actual_name}' -- "
              "confirm that's the one you meant before trusting these numbers.")
        return
    if actual_name != expect_db_name:
        print(f"[postgres_backfill] ERROR: --expect-db-name said '{expect_db_name}' "
              f"but the live connection's current_database() is '{actual_name}'. "
              "Refusing to run -- fix DATABASE_URL or --expect-db-name.")
        sys.exit(1)
    print(f"[postgres_backfill] target confirmed: current_database() = '{actual_name}'")


# How many destination rows to key-check per table when asking whether the
# target holds data this source can't account for. Stale data is stale
# wholesale, so a foreign key shows up in the first handful if there is one;
# this cap keeps the guard cheap on a table with millions of rows.
FOREIGN_ROW_SAMPLE = 5000


def _repo_alembic_head(versions_dir: str = '') -> str:
    """The revision this repo's migration chain currently ends at, worked out
    from the migration files themselves rather than by importing alembic --
    this script runs standalone on Render with only psycopg2 guaranteed.

    The head is the one revision that nothing else names as its
    down_revision. Returns '' if the chain can't be read or doesn't resolve
    to exactly one head: this guard fails OPEN by design, because refusing
    to start a rehearsal over a regex that didn't match would be a worse
    failure than the one it exists to catch."""
    if not versions_dir:
        versions_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'migrations', 'versions')
    if not os.path.isdir(versions_dir):
        return ''
    rev_re = re.compile(r"""^revision(?::\s*str)?\s*=\s*['"]([^'"]+)['"]""", re.M)
    down_re = re.compile(
        r"""^down_revision(?::\s*[^=\n]+)?\s*=\s*(?:['"]([^'"]+)['"]|None)""", re.M)
    revisions, parents = set(), set()
    try:
        for name in sorted(os.listdir(versions_dir)):
            if not name.endswith('.py') or name.startswith('__'):
                continue
            with open(os.path.join(versions_dir, name), 'r', encoding='utf-8') as fh:
                text = fh.read()
            match = rev_re.search(text)
            if not match:
                continue
            revisions.add(match.group(1))
            for down in down_re.finditer(text):
                if down.group(1):
                    parents.add(down.group(1))
    except OSError:
        return ''
    heads = revisions - parents
    return heads.pop() if len(heads) == 1 else ''


def _target_alembic_version(pcur) -> str:
    """What the destination database thinks its schema version is. '' when it
    has no alembic_version table (never migrated) or the read fails."""
    try:
        pcur.execute("SELECT version_num FROM alembic_version")
        row = pcur.fetchone()
        return row[0] if row else ''
    except Exception:
        try:
            pcur.connection.rollback()
        except Exception:
            pass
        return ''


def _check_target_schema_version(pcur, execute: bool) -> dict:
    """Refuse to backfill into a database whose schema is behind the repo's
    Alembic head.

    Measured 2026-09-20: dailynest_dev_pg sat at 0028 while the repo head was
    0054 -- 26 migrations and 17 tables behind. The backfill would have run,
    listed those 17 tables as "sqlite-only, nothing to backfill" in a line
    nobody reads closely, and produced a rehearsal that proved nothing about
    them. A silently incomplete run is worse than a loud refusal.

    Fails open: an unreadable chain or an unstamped target is reported, never
    blocked."""
    repo_head = _repo_alembic_head()
    target_head = _target_alembic_version(pcur)
    state = {'repo_head': repo_head, 'target_head': target_head, 'matched': None}
    if not repo_head:
        print("[postgres_backfill] NOTE: couldn't resolve this repo's Alembic head "
              "from migrations/versions -- skipping the schema-version check.")
        return state
    if not target_head:
        print("[postgres_backfill] NOTE: target has no alembic_version row (repo "
              f"head is {repo_head}) -- skipping the schema-version check. If this "
              "database was supposed to be built by Alembic, that is itself worth "
              "a look before you trust the run.")
        return state
    state['matched'] = (target_head == repo_head)
    if state['matched']:
        print(f"[postgres_backfill] target schema at Alembic head {target_head}.")
        return state
    msg = (f"target database is at Alembic {target_head}, but this repo's head is "
           f"{repo_head}. Tables added since {target_head} do not exist there, so "
           "they would be reported as 'sqlite-only' and silently left out of the "
           "run. Bring the target up first: "
           "DATABASE_URL=... python3 -m alembic upgrade head")
    if execute:
        print(f"[postgres_backfill] ERROR: {msg}")
        print("[postgres_backfill] Refusing to run -- an incomplete backfill that "
              "reports itself as clean is exactly what this check exists to stop.")
        sys.exit(1)
    print(f"[postgres_backfill] WARNING: {msg}")
    print("[postgres_backfill] Dry-run continues, but the table list below is NOT "
          "what a real run would copy. Fix this before spending a quiet window.")
    return state


def _pg_pk_columns(pcur, table: str) -> list:
    """Primary-key columns of a Postgres table, in ordinal order. [] if the
    table has no declared primary key."""
    pcur.execute("""
        SELECT kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = 'public'
          AND tc.table_name = %s
        ORDER BY kcu.ordinal_position
    """, (table,))
    return [r[0] for r in pcur.fetchall()]


def _check_target_has_no_foreign_rows(sconn, pcur, tables: list, execute: bool,
                                      allow_resume: bool) -> dict:
    """Refuse to start against a destination holding rows that did not come
    from this source, unless the operator explicitly said this is a resume.

    This is the trap that would have eaten the 2026-09-20 rehearsal window.
    run_backfill treats a table as already-migrated when
    `dest_count >= source_count` -- exactly right when retrying a run whose
    connection dropped, and exactly wrong when the rows sitting there are
    leftovers from a rehearsal six weeks earlier. Reproduced before writing
    this: a target seeded with 9 stale `users` rows, backfilled from a source
    holding 5 real ones, inserted ZERO users and then failed every table with
    a foreign key into users.

    The test is deliberately "are these rows FOREIGN", not "is this table
    empty". A freshly migrated target is not empty -- migration 0040 seeds a
    row into `trial_experiment_meta`, and SQLite's own `_init_db` seeds the
    same key -- so an emptiness test would refuse every honest run. Comparing
    primary keys against the source answers the question that actually
    matters and needs no hand-maintained list of seeded tables.

    Big tables are sampled rather than fully scanned: stale data is stale
    wholesale, so a foreign key turns up immediately if there is one. Tables
    with no declared primary key fall back to the count comparison, which is
    the only signal available for them.

    Reports findings either way; only blocks on --execute."""
    findings = []
    for table in tables:
        try:
            pcur.execute('SELECT COUNT(*) FROM "%s"' % table)
            dest_count = pcur.fetchone()[0]
        except Exception:
            try:
                pcur.connection.rollback()
            except Exception:
                pass
            continue
        if not dest_count:
            continue
        try:
            source_count = sconn.execute(
                'SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
        except sqlite3.Error:
            source_count = 0

        pk_cols = _pg_pk_columns(pcur, table)
        sqlite_cols = set(_sqlite_columns(sconn, table))
        if pk_cols and all(c in sqlite_cols for c in pk_cols):
            quoted = ', '.join('"%s"' % c for c in pk_cols)
            try:
                source_keys = {
                    tuple(str(v) for v in row)
                    for row in sconn.execute(
                        'SELECT %s FROM "%s"' % (quoted, table))
                }
            except sqlite3.Error:
                source_keys = set()
            try:
                pcur.execute('SELECT %s FROM "%s" LIMIT %s'
                             % (quoted, table, FOREIGN_ROW_SAMPLE))
                dest_keys = [tuple(str(v) for v in row)
                             for row in pcur.fetchall()]
            except Exception:
                try:
                    pcur.connection.rollback()
                except Exception:
                    pass
                continue
            foreign = [k for k in dest_keys if k not in source_keys]
            if foreign:
                findings.append({
                    'table': table,
                    'dest_count': dest_count,
                    'source_count': source_count,
                    'foreign_in_sample': len(foreign),
                    'sampled': len(dest_keys),
                    'basis': 'primary key',
                })
        elif dest_count > source_count:
            findings.append({
                'table': table,
                'dest_count': dest_count,
                'source_count': source_count,
                'foreign_in_sample': None,
                'sampled': None,
                'basis': 'row count (no usable primary key)',
            })

    findings.sort(key=lambda f: -f['dest_count'])
    state = {'foreign_row_tables': findings, 'allow_resume': allow_resume}
    if not findings:
        print("[postgres_backfill] target holds no rows this source can't "
              "account for.")
        return state
    top = ', '.join('%s=%s' % (f['table'], format(f['dest_count'], ','))
                    for f in findings[:6])
    more = '' if len(findings) <= 6 else ' (+%d more)' % (len(findings) - 6)
    msg = ("target holds rows that did not come from this source, in %d "
           "table(s): %s%s. A table whose destination count already meets or "
           "beats the source is treated as already-migrated and SKIPPED, so "
           "these leftovers make this run copy nothing into them."
           % (len(findings), top, more))
    if allow_resume:
        print("[postgres_backfill] --resume given: %s" % msg)
        print("[postgres_backfill] Proceeding on the operator's word that these "
              "rows came from an interrupted run against THIS source.")
        return state
    if execute:
        print("[postgres_backfill] ERROR: %s" % msg)
        print("[postgres_backfill] Refusing to run. Either reset the target "
              "(DROP SCHEMA public CASCADE; CREATE SCHEMA public; then alembic "
              "upgrade head) or pass --resume if you are genuinely continuing "
              "an interrupted run against this same source.")
        sys.exit(1)
    print("[postgres_backfill] WARNING: %s" % msg)
    print("[postgres_backfill] Dry-run continues, but --execute will refuse "
          "until the target is reset or --resume is passed.")
    return state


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


_RFC2822_RE = re.compile(
    r'^\s*(?:[A-Za-z]{3},\s*)?\d{1,2}\s+[A-Za-z]{3}\s+\d{2,4}\s+\d{1,2}:\d{2}')


def rfc2822_to_iso(value, aware: bool = False):
    """An email Date header ('Sun, 02 Aug 2026 18:37:48 -0400 (EDT)') as an
    ISO string Postgres accepts, or None if `value` is not one.

    SQLite stores whatever text it is handed in a TIMESTAMP column; Postgres
    rejects this shape outright on the trailing zone name. family_ledger rows
    written before 2026-08-11 hold raw headers, and the 2026-09-26 rehearsal
    stopped on exactly them. The moment is converted to UTC, naive for a
    `timestamp without time zone` column so the stored wall time is not the
    sender's local time with the offset silently dropped. ISO text and
    anything else is left for Postgres to judge as before."""
    if not isinstance(value, str) or not _RFC2822_RE.match(value):
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    return dt.isoformat() if aware else dt.replace(tzinfo=None).isoformat()


def _pg_timestamp_columns(cur, table: str) -> dict:
    """{column: True if timezone-aware} for every timestamp column."""
    cur.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s "
        "AND data_type IN ('timestamp without time zone', 'timestamp with time zone')",
        (table,),
    )
    return {r[0]: r[1] == 'timestamp with time zone' for r in cur.fetchall()}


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
                  batch_size: int = 500, expect_db_name: str = '',
                  allow_resume: bool = False) -> dict:
    sconn = _sqlite_connect_readonly(sqlite_path)
    pconn = _pg_connect(database_url)
    pconn.autocommit = False
    pcur = pconn.cursor()

    _verify_target_database(pcur, expect_db_name, execute)
    schema_state = _check_target_schema_version(pcur, execute)

    sqlite_tables = set(_sqlite_tables(sconn))
    pg_tables = _pg_tables(pcur)
    common_tables = sorted((sqlite_tables & pg_tables) - SKIP_TABLES)
    sqlite_only = sorted(sqlite_tables - pg_tables - SKIP_TABLES)
    pg_only = sorted(pg_tables - sqlite_tables - {'alembic_version'} - SKIP_TABLES)
    target_state = _check_target_has_no_foreign_rows(
        sconn, pcur, common_tables, execute, allow_resume)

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
        'target_schema': schema_state,
        'target_foreign_rows': target_state,
        'per_table': {},
        'skip_log': [],
    }

    for table in order:
        cols = _sqlite_columns(sconn, table)
        pg_cols = set(_pg_columns(pcur, table))
        use_cols = [c for c in cols if c in pg_cols]
        retired = RETIRED_SQLITE_COLUMNS.get(table, set())
        retired_cols = [c for c in cols if c not in pg_cols and c in retired]
        dropped_cols = [c for c in cols if c not in pg_cols and c not in retired]
        if retired_cols:
            report.setdefault('retired_columns_not_copied', {})[table] = retired_cols

        source_count = sconn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        identity_col = identity_cols.get(table)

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
                # A table this run is resuming past still needs its identity
                # sequence bumped -- the loop below (where that normally
                # happens) never runs for a table that hits this branch.
                # Fixed 2026-09-01 alongside the same fix for the normal
                # path; see the comment further down for why this matters.
                if identity_col and identity_col in use_cols:
                    pcur.execute(
                        "SELECT setval(pg_get_serial_sequence(%s, %s), "
                        "COALESCE((SELECT MAX(" + identity_col + f") FROM {table}), 1))",
                        (table, identity_col),
                    )
                    pconn.commit()
                report['per_table'][table] = {
                    'source_count': source_count,
                    'inserted_count': 0,
                    'skipped_count': 0,
                    'unexpected_error_count': 0,
                    'dropped_columns_not_in_postgres': dropped_cols,
                    'skip_reasons': {},
                    'already_migrated': True,
                    'dest_count_before_this_run': dest_count_before,
                }
                continue

        # Stream rows one at a time from SQLite's own C-level statement
        # instead of fetchall()-ing the whole table into a Python list --
        # a large table (email bodies, claude_calls) shouldn't have to fit
        # in this process's memory just to be copied through it. sqlite3's
        # cursor already pulls incrementally when iterated directly; only
        # fetchall() forces full materialization.
        cur = sconn.execute(f"SELECT {', '.join(use_cols)} FROM {table}")
        rows = cur  # iterate directly below, no fetchall()

        table_fks = fks_by_table.get(table, [])
        col_index = {c: i for i, c in enumerate(use_cols)}
        ts_cols = [(col_index[c], aware)
                   for c, aware in _pg_timestamp_columns(pcur, table).items()
                   if c in col_index]
        coerced_dates = 0

        inserted = 0
        skipped = 0
        unexpected_errors = 0
        since_last_commit = 0
        skip_reasons = defaultdict(int)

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
            if ts_cols:
                fixed = list(row)
                for idx, aware in ts_cols:
                    iso = rfc2822_to_iso(fixed[idx], aware=aware)
                    if iso is not None:
                        fixed[idx] = iso
                        coerced_dates += 1
                row = tuple(fixed)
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
                    'unexpected_error_count': unexpected_errors,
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
                unexpected_errors += 1
                reason = f"unexpected insert error: {e}"
                skip_reasons[reason] += 1
                uid_idx = col_index.get('user_id')
                report['skip_log'].append({
                    'table': table,
                    'fk_column': None,
                    'fk_value': None,
                    'user_id': row[uid_idx] if uid_idx is not None else None,
                    'reason': reason,
                    'unexpected': True,
                })

        # Bump the identity sequence whenever the table has one, regardless
        # of whether THIS run inserted anything -- MAX(id) is read straight
        # from Postgres, so it's correct whether the rows landed just now or
        # in an earlier attempt this run resumed past. Only skipping this
        # when `inserted` was truthy (the pre-2026-09-01 behavior) left the
        # sequence at its start value on any table a resumed run detected as
        # already fully migrated (the `continue` above, before reaching this
        # point at all) -- invisible during the rehearsal itself, but the
        # first real DEFAULT-id insert after cutover would collide with a
        # backfilled row. Fixed 2026-09-01.
        if execute and identity_col and identity_col in use_cols:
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
            'unexpected_error_count': unexpected_errors,
            'dropped_columns_not_in_postgres': dropped_cols,
            'skip_reasons': dict(skip_reasons),
            'email_dates_converted': coerced_dates,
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

    # Two more conditions that make a run NOT CLEAN even when the row-count
    # verification above passes -- neither is visible in that math, because
    # an unexpected-error skip reduces `expected` by exactly the same amount
    # it reduces `actual`, and a dropped column never shows up in a row
    # count at all (the row still landed, just missing data).
    report['tables_with_unexpected_errors'] = sorted(
        t for t, info in report['per_table'].items()
        if info.get('unexpected_error_count', 0) > 0
    )
    report['tables_with_dropped_columns'] = {
        t: info['dropped_columns_not_in_postgres']
        for t, info in report['per_table'].items()
        if info.get('dropped_columns_not_in_postgres')
    }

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
    parser.add_argument('--expect-db-name',
                         default=os.environ.get('POSTGRES_BACKFILL_EXPECT_DB', ''),
                         help='The exact Postgres database name (current_database()) '
                              'this run must be pointed at, e.g. dailynest_dev_pg. '
                              'REQUIRED with --execute -- refuses to run on a mismatch. '
                              'The one guard against a mistyped or stale DATABASE_URL.')
    parser.add_argument('--resume', action='store_true',
                         help='Continue an interrupted run against a target that '
                              'already holds rows from it. Without this, --execute '
                              'REFUSES to start on a non-empty target, because a '
                              'table whose destination count already meets the '
                              'source is treated as already-migrated and skipped -- '
                              'so leftovers from an older rehearsal silently make '
                              'this run copy nothing into them. Only pass this if '
                              'you know the rows there came from an interrupted run '
                              'against THIS same source; otherwise reset the target '
                              'and start clean.')
    parser.add_argument('--no-snapshot', action='store_true',
                         help='Skip taking a point-in-time SQLite snapshot before '
                              'reading. Only safe when --sqlite-path is already static '
                              '(a local rehearsal file, not the live production disk) -- '
                              'default with --execute is to snapshot, so a multi-hour run '
                              "against a database the app is still writing to can't read "
                              'one table at minute 5 and another at minute 90. Dry-run '
                              'never snapshots (its numbers are a preview, not the record).')
    parser.add_argument('--snapshot-dir', default=None,
                         help='Where the snapshot copy is written. Defaults to the source '
                              "database's own directory (on Render, the persistent disk) "
                              '-- NOT the system temp dir, which on the web service is the '
                              'small ephemeral root filesystem. Refuses to start if free '
                              "space there is under 1.1x the database's size.")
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

    if args.execute and not args.expect_db_name:
        print("ERROR: --execute requires --expect-db-name (or "
              "$POSTGRES_BACKFILL_EXPECT_DB) -- the exact Postgres database name "
              "this run must write to. This is the only guard this script has "
              "against a mistyped or stale DATABASE_URL.")
        sys.exit(1)

    started_at = datetime.now(timezone.utc).isoformat()
    print(f"[postgres_backfill] mode={'EXECUTE' if args.execute else 'DRY RUN'} "
          f"sqlite={args.sqlite_path}")

    snapshot_path = None
    run_sqlite_path = args.sqlite_path
    if args.execute and not args.no_snapshot:
        print("[postgres_backfill] taking a point-in-time SQLite snapshot before reading "
              "(pass --no-snapshot to skip -- only safe against an already-static file)...")
        snapshot_path = snapshot_sqlite(args.sqlite_path, args.snapshot_dir)
        run_sqlite_path = snapshot_path
        print(f"[postgres_backfill] snapshot ready: {snapshot_path} "
              f"({os.path.getsize(snapshot_path) / 1e9:.2f} GB)")

    try:
        try:
            report = run_backfill(run_sqlite_path, args.database_url, args.execute,
                                   expect_db_name=args.expect_db_name,
                                   allow_resume=args.resume)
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
    finally:
        _cleanup_snapshot(snapshot_path)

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
        unexpected_tables = report.get('tables_with_unexpected_errors') or []
        dropped_col_tables = report.get('tables_with_dropped_columns') or {}
        if mismatches:
            print(f"[postgres_backfill] ⚠️  VERIFICATION MISMATCH in {len(mismatches)} "
                  f"table(s) — actual Postgres count came in below expected "
                  f"(source - skipped): {mismatches}. See the report for exact "
                  f"numbers per table. NOT treating this run as clean.")
            exit_code = 1
        if unexpected_tables:
            # Deliberately checked independently of the row-count math above:
            # an unexpected-error skip reduces `expected` by the same amount
            # it reduces `actual`, so this condition is invisible to
            # verification_mismatches even though it represents real,
            # unexplained data loss the FK precheck didn't anticipate.
            print(f"[postgres_backfill] ⚠️  UNEXPECTED INSERT ERRORS in "
                  f"{len(unexpected_tables)} table(s): {unexpected_tables}. These are "
                  "NOT orphan-FK skips -- see skip_log entries with 'unexpected': "
                  "true for the exact error per row. NOT treating this run as clean.")
            exit_code = 1
        sqlite_only_tables = report.get('tables_in_sqlite_only') or []
        if sqlite_only_tables:
            # The table-level twin of the dropped-column check below: a
            # table in SQLite with no Postgres counterpart (and not in
            # SKIP_TABLES) was never copied at all, which used to be a
            # line in the summary and a clean exit code. Found 2026-10-01:
            # three Business Report tables created at runtime on SQLite had
            # no Alembic migration (0058).
            print(f"[postgres_backfill] ⚠️  TABLES PRESENT IN SQLITE BUT MISSING IN "
                  f"POSTGRES: {sqlite_only_tables}. None of their rows were copied "
                  "-- a schema-drift gap (no Alembic migration), or a table that "
                  "should be in SKIP_TABLES. NOT treating this run as clean.")
            exit_code = 1
        if dropped_col_tables:
            print(f"[postgres_backfill] ⚠️  COLUMNS PRESENT IN SQLITE BUT MISSING IN "
                  f"POSTGRES for {len(dropped_col_tables)} table(s): "
                  f"{dropped_col_tables}. Every row in these tables landed without "
                  "this data -- a schema-drift gap between database_pg.py's Alembic "
                  "migrations and database.py's SQLite schema, not something for this "
                  "script to paper over. NOT treating this run as clean.")
            exit_code = 1
        if exit_code == 0:
            print("[postgres_backfill] verification: every table's actual Postgres "
                  "count matches source_count - skipped_count, no unexpected insert "
                  "errors, no dropped columns. Clean on this script's own checks -- "
                  "still run scripts/postgres_backfill_verify.py for the independent "
                  "exact-key-set / content-hash / identity-sequence pass before "
                  "calling the rehearsal done.")

    ts = started_at.replace(':', '').replace('-', '').split('.')[0]
    out_path = os.path.join(args.report_dir, f"postgres_backfill_report_{ts}.json")
    os.makedirs(args.report_dir, exist_ok=True)
    with open(out_path, 'w') as f:
        json.dump(report, f, indent=2, default=str)
    print(f"[postgres_backfill] report written to {out_path}")
    sys.exit(exit_code)


if __name__ == '__main__':
    main()
