"""Small helpers so SQL written outside the two backends runs on both engines.

Postgres cutover item 2 (docs/postgres/CUTOVER_PLAN.md). `pg_compat.py` makes
the connection API look like sqlite3's; this module covers the handful of
things it cannot, in one place instead of fifty:

  * `utc_stamp(days=..)`   a cutoff computed in Python and passed as a
                           parameter, instead of SQLite's `datetime('now', ..)`
  * `ts(expr)`             "normalize this text/timestamp column" -- SQLite
                           `datetime(x)` / Postgres `CAST(x AS TIMESTAMP)`
  * `day(expr)`            same for a calendar day
  * `begin_write(conn)`    SQLite `BEGIN IMMEDIATE`; on Postgres the
                           transaction is already open, so the "nobody else
                           may write between my read and my write" promise
                           becomes a transaction-scoped advisory lock
  * `table_exists` / `table_columns`   replace `sqlite_master` / `PRAGMA`
  * `db_errors()` etc.     the exception classes of BOTH engines, imported
                           lazily so SQLite-only environments never need
                           psycopg2
  * `insertion_order_column(obj)`   the "newest first" tie-breaker

Dialect is read off the object handed in (a `Database`, a
`PostgresDatabase`, a raw sqlite3 connection or a `CompatConnection`); an
object it cannot place falls back to `db_backend.is_postgres()`.

This module is the one place that is allowed to speak both dialects, so it is
the dialect shim the guard (tests/test_postgres_portable_sql.py) should skip,
the same way it skips the two backends.

SUNSET: deleted together with `pg_compat.py` once SQLite is removed.
"""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import db_backend

STAMP_FORMAT = '%Y-%m-%d %H:%M:%S'

_PG_NAMES = frozenset({'PostgresDatabase', 'CompatConnection', 'CompatCursor'})


def is_postgres(obj=None) -> bool:
    """True when `obj` (a database, connection or cursor) is the Postgres
    side. `None` or an unrecognised object follows `DATABASE_BACKEND`."""
    if obj is not None:
        if isinstance(obj, (sqlite3.Connection, sqlite3.Cursor)):
            return False
        name = type(obj).__name__
        if name in _PG_NAMES:
            return True
        if hasattr(obj, 'db_path'):
            return False
        if hasattr(obj, 'dsn'):
            return True
    return db_backend.is_postgres()


# ---------------------------------------------------------------------------
# time
# ---------------------------------------------------------------------------

def utc_stamp(days=0, hours=0, minutes=0, seconds=0, now=None) -> str:
    """UTC 'YYYY-MM-DD HH:MM:SS', `delta` before now (or before `now`).

    Same text SQLite's `datetime('now', '-N days')` produces, so a string
    comparison against a `CURRENT_TIMESTAMP` column matches byte for byte;
    on Postgres the same string is an ordinary timestamp literal."""
    base = now if now is not None else datetime.now(timezone.utc)
    if base.tzinfo is not None:
        base = base.astimezone(timezone.utc).replace(tzinfo=None)
    return (base - timedelta(days=days, hours=hours, minutes=minutes,
                             seconds=seconds)).strftime(STAMP_FORMAT)


def ts(expr: str, obj=None) -> str:
    """SQL that turns a stored timestamp (a TIMESTAMP column or ISO text) into
    something comparable and orderable. SQLite's `datetime()` accepts the
    legacy space format and ISO 'T' values alike; Postgres needs a cast."""
    if is_postgres(obj):
        return 'CAST(%s AS TIMESTAMP)' % expr
    return 'datetime(%s)' % expr


def day(expr: str, obj=None) -> str:
    """SQL for the calendar day of a stored timestamp."""
    if is_postgres(obj):
        return 'CAST(%s AS DATE)' % expr
    return 'date(%s)' % expr


# ---------------------------------------------------------------------------
# errors (both engines, lazily)
# ---------------------------------------------------------------------------

def _psycopg2():
    try:
        import psycopg2
        return psycopg2
    except ImportError:
        return None


def db_errors() -> tuple:
    """Every database error class: `except db_errors():`."""
    pg = _psycopg2()
    return (sqlite3.Error,) + ((pg.Error,) if pg else ())


def integrity_errors() -> tuple:
    pg = _psycopg2()
    return (sqlite3.IntegrityError,) + ((pg.IntegrityError,) if pg else ())


def operational_errors() -> tuple:
    pg = _psycopg2()
    return (sqlite3.OperationalError,) + ((pg.OperationalError,) if pg else ())


def is_missing_table_error(exc) -> bool:
    """True for "that table does not exist" on either engine."""
    text = str(exc).lower()
    return 'no such table' in text or (
        'relation' in text and 'does not exist' in text)


# ---------------------------------------------------------------------------
# transactions and schema probes
# ---------------------------------------------------------------------------

def begin_write(conn, key: str = 'db_portable') -> None:
    """Take the write lock before a read-then-write sequence.

    SQLite: `BEGIN IMMEDIATE`. Postgres: the transaction is already open, so
    serialise on a transaction-scoped advisory lock named by `key` (released
    at commit/rollback). Callers pass the same key for the same critical
    section, e.g. the table or lease family they are guarding."""
    if is_postgres(conn):
        conn.execute('SELECT pg_advisory_xact_lock(hashtext(?))', (key,))
    else:
        conn.execute('BEGIN IMMEDIATE')


def enable_foreign_keys(conn) -> None:
    """SQLite enforces foreign keys (and ON DELETE CASCADE) only when asked,
    per connection, outside a transaction. Postgres always does."""
    if not is_postgres(conn):
        conn.execute('PRAGMA foreign_keys=ON')


def table_exists(conn, name: str) -> bool:
    if is_postgres(conn):
        row = conn.execute(
            'SELECT 1 FROM information_schema.tables '
            'WHERE table_name = ? AND table_schema = current_schema()',
            (name,)).fetchone()
    else:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone()
    return bool(row)


def table_columns(conn, name: str) -> set:
    """Column names of `name` (empty set when the table does not exist)."""
    if is_postgres(conn):
        rows = conn.execute(
            'SELECT column_name FROM information_schema.columns '
            'WHERE table_name = ? AND table_schema = current_schema()',
            (name,)).fetchall()
        return {r[0] for r in rows}
    return {r[1] for r in conn.execute('PRAGMA table_info(%s)' % name)}


def open_readonly_main(sqlite_path=None):
    """A read-only handle on the MAIN database, for code that has to be able
    to prove it cannot write (the Ledger shadow reader). The caller closes it.

    SQLite: the file at `sqlite_path`, opened `mode=ro` with `query_only` --
    deliberately not `Database()`, whose boot-time migrations would write.
    Postgres: a dedicated (not pooled) connection in a read-only session,
    wrapped so `conn.execute(sql, ?-params)` and row access read the same."""
    if db_backend.is_postgres():
        import psycopg2
        from pg_compat import CompatConnection
        dsn = os.environ.get('DATABASE_URL') or ''
        if dsn.startswith('postgres://'):
            dsn = 'postgresql://' + dsn[len('postgres://'):]
        raw = psycopg2.connect(dsn)
        raw.set_session(readonly=True)
        return CompatConnection(raw)
    path = Path(sqlite_path).resolve()
    conn = sqlite3.connect('file:' + quote(str(path)) + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    return conn


def autoincrement_pk(obj=None) -> str:
    """Column definition for a self-numbering integer primary key."""
    if is_postgres(obj):
        return 'BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY'
    return 'INTEGER PRIMARY KEY AUTOINCREMENT'


def insertion_order_column(obj=None, pk: str = 'id') -> str:
    """The column that breaks a created-at tie newest-first: SQLite's implicit
    `rowid` (insertion order), or the table's own key on Postgres, whose
    timestamps carry microseconds so a tie does not arise in practice."""
    return pk if is_postgres(obj) else 'rowid'
