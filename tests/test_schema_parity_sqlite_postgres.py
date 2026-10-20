"""SQLite -> Postgres schema parity, measured against a LIVE Postgres.

The cutover (docs/postgres/CUTOVER_PLAN.md) copies a real SQLite file into a
Postgres whose schema comes ONLY from Alembic. If SQLite has a table or
column Alembic never created, scripts/postgres_backfill.py cannot copy it and
scripts/postgres_backfill_verify.py cannot check it.

tests/test_schema_drift.py already guards the static half (every table
database.py's _init_db() creates has a migration). It cannot see two things
this file exists for:

  1. Tables and columns created at RUNTIME by modules outside database.py
     (the Business Report modules, sms_debug_capture, ...), because it only
     builds `Database()` and reads sqlite_master.
  2. Whether the migrations, applied for real, actually produce the columns
     and unique constraints SQLite has (it parses SQL text instead).

So: build a fresh SQLite (Database() plus every runtime schema-ensure
function outside database.py), build a fresh Postgres by running
`alembic upgrade head` into a scratch database, and diff them.

Needs a reachable Postgres admin DSN (default the local dev instance on
:55432, override with PG_PARITY_ADMIN_URL); skips cleanly when there is none.
It creates one scratch database per session and drops it afterwards.
"""

import glob
import os
import re
import sqlite3
import sys
import uuid

import pytest

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

from database import Database

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.join(_ROOT, 'scripts'))
import postgres_backfill as _backfill  # noqa: E402

PG_ADMIN_URL = (os.environ.get('PG_PARITY_ADMIN_URL')
                or 'postgresql://postgres@localhost:55432/postgres')

# SQLite's own bookkeeping, never a schema table.
_SQLITE_INTERNAL_PREFIX = 'sqlite_'

# Tables that stay SQLite-only BY DESIGN. Reuses the backfill script's own
# skip list rather than restating it (judge_restore_log: one-off admin audit
# trail; sms_debug_capture: self-pruning 20-row debug buffer). Both are
# created lazily inside a route / helper, never by Database(), so they are
# normally absent from the built SQLite anyway; listing them here keeps the
# static scan below honest about why Postgres has no such table.
EXPECTED_SQLITE_ONLY_TABLES = set(_backfill.SKIP_TABLES)

# Columns that stay SQLite-only BY DESIGN: {table: {column, ...}}. Reuses the
# backfill script's retired-column list (production SQLite still carries
# digest_history.subject_lead_type / subject_lead_consequence from a feature
# reverted the same day it shipped; nothing reads or writes them, so
# Postgres deliberately never got them).
EXPECTED_SQLITE_ONLY_COLUMNS = {
    table: set(cols)
    for table, cols in _backfill.RETIRED_SQLITE_COLUMNS.items()
}

# Python modules that legitimately hold their own CREATE TABLE and are NOT
# the main database, so the static scan below ignores them:
#   letter_ledger_journal.py -- a separate SQLite journal file with its own
#   schema (shadow-only, never the customer database, never backfilled).
#   item_state_migration.py -- the item-state migration PLAN (slice 3): its
#   tables are created only by an explicit, not-yet-wired backfill call,
#   never at boot. Remove it from this set when the Alembic revision and
#   ensure-schema call land together.
_STATIC_SCAN_IGNORE = {'letter_ledger_journal.py', 'item_state_migration.py'}
_STATIC_SCAN_SKIP_DIRS = {'tests', 'migrations', 'scripts', 'docs', 'venv',
                          '.venv', 'node_modules', '.git', '__pycache__'}
# database.py is scanned too (a table created lazily inside a method, like
# texting_beta_requests, would otherwise be invisible); database_pg.py is
# Postgres-side and never creates schema.
_STATIC_SCAN_SKIP_FILES = {'database_pg.py'}


# ---------------------------------------------------------------------------
# SQLite side
# ---------------------------------------------------------------------------

def ensure_runtime_schemas(db):
    """(Also used by tests/test_schema_drift.py.) Call every schema-ensure function that lives OUTSIDE database.py's
    _init_db(). Add a line here when a module grows its own
    CREATE TABLE / ALTER TABLE; test_every_runtime_created_table_is_covered
    fails if you forget."""
    # Lazy table created inside a regular method, not during _init_db().
    db.record_texting_beta_request('parity@example.com', 'parity-phone')

    import business_report_prepare
    import business_report_quality
    import business_report_repairs
    business_report_prepare._ensure_lease_schema(db)
    business_report_quality._ensure_schema(db)
    business_report_repairs.ensure_schema(db)  # qa_findings columns + classes

    import fix_check
    fix_check._ensure_schema(db)


@pytest.fixture(scope='module')
def sqlite_schema(tmp_path_factory):
    """({table: [columns]}, {table: set(frozenset(unique column sets))})"""
    path = str(tmp_path_factory.mktemp('parity') / 'parity.db')
    db = Database(db_path=path)
    ensure_runtime_schemas(db)
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")
            if not r[0].startswith(_SQLITE_INTERNAL_PREFIX)]
        columns, uniques = {}, {}
        for table in tables:
            info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            columns[table] = [r[1] for r in info]
            sets = set()
            pk = frozenset(r[1] for r in info if r[5])
            if pk:
                sets.add(pk)
            for idx in conn.execute(f'PRAGMA index_list("{table}")').fetchall():
                if not idx[2]:           # not unique
                    continue
                cols = [c[2] for c in conn.execute(
                    f'PRAGMA index_info("{idx[1]}")').fetchall()]
                if cols and None not in cols:   # skip expression indexes
                    sets.add(frozenset(cols))
            uniques[table] = sets
    finally:
        conn.close()
    return columns, uniques


# ---------------------------------------------------------------------------
# Postgres side
# ---------------------------------------------------------------------------

def _dsn_for(dbname):
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(PG_ADMIN_URL)
    return urlunsplit((parts.scheme, parts.netloc, '/' + dbname,
                       parts.query, ''))


@pytest.fixture(scope='module')
def pg_schema():
    """({table: {columns}}, {table: set(frozenset(unique column sets))}) of a
    scratch database at `alembic upgrade head`. Skips when unreachable."""
    if psycopg2 is None:
        pytest.skip('psycopg2 not installed')
    try:
        admin = psycopg2.connect(PG_ADMIN_URL, connect_timeout=3)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f'no Postgres reachable at the parity admin DSN: {exc}')
    admin.autocommit = True
    name = f'dn_parity_{uuid.uuid4().hex[:12]}'
    cur = admin.cursor()
    # UTF8 explicitly: some local clusters default to SQL_ASCII.
    cur.execute(f"CREATE DATABASE {name} ENCODING 'UTF8' LC_COLLATE 'C' "
                "LC_CTYPE 'C' TEMPLATE template0")
    try:
        from alembic import command
        from alembic.config import Config
        config = Config(os.path.join(_ROOT, 'alembic.ini'))
        config.set_main_option('script_location',
                               os.path.join(_ROOT, 'migrations'))
        url = _dsn_for(name)
        config.set_main_option('sqlalchemy.url', url.replace('%', '%%'))
        saved = os.environ.pop('DATABASE_URL', None)  # env.py would win
        try:
            command.upgrade(config, 'head')
        finally:
            if saved is not None:
                os.environ['DATABASE_URL'] = saved

        conn = psycopg2.connect(url)
        try:
            k = conn.cursor()
            k.execute("SELECT table_name, column_name "
                      "FROM information_schema.columns "
                      "WHERE table_schema = 'public'")
            columns = {}
            for table, column in k.fetchall():
                columns.setdefault(table, set()).add(column)
            k.execute("""
                SELECT t.relname, array_agg(a.attname::text)
                FROM pg_index i
                JOIN pg_class t ON t.oid = i.indrelid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                JOIN pg_attribute a ON a.attrelid = t.oid
                     AND a.attnum = ANY(i.indkey)
                WHERE n.nspname = 'public' AND i.indisunique
                      AND i.indpred IS NULL AND i.indexprs IS NULL
                GROUP BY t.relname, i.indexrelid""")
            uniques = {}
            for table, cols in k.fetchall():
                uniques.setdefault(table, set()).add(frozenset(cols))
        finally:
            conn.close()
        yield columns, uniques
    finally:
        cur.execute(f'DROP DATABASE IF EXISTS {name} WITH (FORCE)')
        admin.close()


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------

def test_every_sqlite_table_exists_in_postgres(sqlite_schema, pg_schema):
    sqlite_cols, _ = sqlite_schema
    pg_cols, _ = pg_schema
    missing = sorted(set(sqlite_cols) - set(pg_cols)
                     - EXPECTED_SQLITE_ONLY_TABLES)
    assert not missing, (
        f'{len(missing)} table(s) exist in SQLite (database.py + runtime '
        f'schema-ensure functions) but not in Postgres at alembic head: '
        f'{missing}. The backfill cannot copy them. Add a migration '
        f'(migrations/versions + migrations/sql), or, if the table truly '
        f'stays SQLite-only, add it to EXPECTED_SQLITE_ONLY_TABLES with a '
        f'reason.')


def test_every_sqlite_column_exists_in_postgres(sqlite_schema, pg_schema):
    sqlite_cols, _ = sqlite_schema
    pg_cols, _ = pg_schema
    offenders = {}
    for table in sorted(set(sqlite_cols) & set(pg_cols)):
        missing = (set(sqlite_cols[table]) - pg_cols[table]
                   - EXPECTED_SQLITE_ONLY_COLUMNS.get(table, set()))
        if missing:
            offenders[table] = sorted(missing)
    assert not offenders, (
        f'column(s) present in SQLite but missing in Postgres at alembic '
        f'head: {offenders}. Add ALTER TABLE ... ADD COLUMN IF NOT EXISTS in '
        f'a new migration, or list a deliberately SQLite-only column in '
        f'EXPECTED_SQLITE_ONLY_COLUMNS with a reason.')


def test_every_sqlite_unique_key_exists_in_postgres(sqlite_schema, pg_schema):
    """ON CONFLICT (...) targets only resolve when Postgres has a primary
    key / unique index on exactly those columns, so a SQLite UNIQUE the
    migration dropped turns a working upsert into a runtime error."""
    sqlite_cols, sqlite_unique = sqlite_schema
    pg_cols, pg_unique = pg_schema
    offenders = {}
    for table in sorted(set(sqlite_unique) & set(pg_cols)):
        missing = []
        for cols in sqlite_unique[table]:
            if cols <= EXPECTED_SQLITE_ONLY_COLUMNS.get(table, set()):
                continue
            # A Postgres unique key on a SUBSET of the columns is stricter,
            # not weaker, but ON CONFLICT needs the exact set: require it.
            if cols not in pg_unique.get(table, set()):
                missing.append(sorted(cols))
        if missing:
            offenders[table] = sorted(missing)
    assert not offenders, (
        f'unique/primary key(s) present in SQLite with no identical key in '
        f'Postgres at alembic head: {offenders}. Add the constraint or '
        f'UNIQUE INDEX in a migration.')


def test_expected_sqlite_only_sets_are_not_stale(sqlite_schema, pg_schema):
    """Keep the exception lists honest: an entry that Postgres now has is
    stale and must be deleted, so real drift can't hide behind it."""
    sqlite_cols, _ = sqlite_schema
    pg_cols, _ = pg_schema
    stale = {t for t in EXPECTED_SQLITE_ONLY_TABLES if t in pg_cols}
    stale_cols = {
        t: sorted(c for c in cols if c in pg_cols.get(t, set()))
        for t, cols in EXPECTED_SQLITE_ONLY_COLUMNS.items()
        if any(c in pg_cols.get(t, set()) for c in cols)
    }
    assert not stale and not stale_cols, (
        f'stale exception entries (Postgres has them now): tables={sorted(stale)}, '
        f'columns={stale_cols}')


@pytest.mark.sqlite_only("statically scans database.py's SQLite CREATE TABLE statements")
def test_every_runtime_created_table_is_covered(sqlite_schema):
    """Guard on the enumeration itself: any module that does
    `CREATE TABLE IF NOT EXISTS <name> (` must show up in the SQLite schema
    this file builds (so its table is compared) or be an explicit
    SQLite-only exception. Otherwise a new runtime table would be invisible
    to the comparison, which is the gap this file closes."""
    sqlite_cols, _ = sqlite_schema
    known = set(sqlite_cols) | EXPECTED_SQLITE_ONLY_TABLES
    pattern = re.compile(
        r'CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)\s*\(', re.IGNORECASE)
    found = {}
    for path in glob.glob(os.path.join(_ROOT, '**', '*.py'), recursive=True):
        rel = os.path.relpath(path, _ROOT)
        parts = set(rel.split(os.sep)[:-1])
        base = os.path.basename(path)
        if (parts & _STATIC_SCAN_SKIP_DIRS or base in _STATIC_SCAN_IGNORE
                or base in _STATIC_SCAN_SKIP_FILES):
            continue
        with open(path, encoding='utf-8', errors='replace') as f:
            for name in pattern.findall(f.read()):
                found.setdefault(name, set()).add(rel)
    uncovered = {t: sorted(files) for t, files in found.items()
                 if t not in known}
    assert not uncovered, (
        f'table(s) created at runtime that this parity test never builds: '
        f'{uncovered}. Call the module\'s ensure-schema function from '
        f'ensure_runtime_schemas(), or list the table in '
        f'EXPECTED_SQLITE_ONLY_TABLES / _STATIC_SCAN_IGNORE with a reason.')
