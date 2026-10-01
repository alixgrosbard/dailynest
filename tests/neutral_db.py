"""Engine-neutral raw database access for tests (Postgres cutover item 4).

A lot of older tests reach under `Database` to set up or read back one row
with `sqlite3.connect(str(db.db_path))`. That is the one thing that cannot
follow the app to Postgres, and it is incidental: the test is about what the
APP does with the row. `connect(db)` hands back the same sqlite3-style
connection (`execute` with `?` placeholders, `commit`, `close`, `row_factory`,
rows indexable by position and by name) on whichever engine `db` is, so those
tests run on both without being rewritten.

    from tests.neutral_db import connect
    conn = connect(db)
    conn.execute("UPDATE users SET is_active = ? WHERE id = ?", (1, uid))
    conn.commit(); conn.close()

SQLite: a plain `sqlite3.connect` on the Database's file, exactly as before.
Postgres: a dedicated autocommit psycopg2 connection to the same DSN wrapped
in `pg_compat.CompatConnection` (which gives `?` placeholders and sqlite3.Row
style rows; tuple-equal like sqlite3's default rows) that returns timestamp and
date columns as the text SQLite would have stored. The one SQLite idiom it
translates is `datetime('now'[, '-N units' | ?])` (`pg_sql`); `strftime`,
`PRAGMA`, `date(...)` and the rest are not, so a test that needs those either
builds the value in Python (`ago(...)`) or is SQLite-only by design.

`is_pg(db)` is for the odd assertion that genuinely differs by engine.
SUNSET: delete with the SQLite backend.
"""

import re
import sqlite3
from datetime import datetime, timedelta


def _database_of(obj):
    """The Database behind `obj`. Stores that sit on top of one (the briefing
    Checkpoints, the attachment TranscriptStore) expose it as `_database()`;
    they also carry a `db_path`, which on Postgres is only the path the suite
    mapped to its worker database."""
    getter = getattr(obj, '_database', None)
    return getter() if callable(getter) else obj


def is_pg(db):
    return not hasattr(_database_of(db), 'db_path')


_NOW = "(NOW() AT TIME ZONE 'UTC')"
_DATETIME_NOW = re.compile(
    r"datetime\(\s*'now'\s*(?:,\s*('[^']*'|\?)\s*)?\)", re.I)


def pg_sql(sql):
    """The one SQLite idiom tests use for 'a moment relative to now',
    `datetime('now'[, '-N units' | ?])`, in Postgres: UTC now plus an
    interval. Everything else passes through untouched."""
    def _sub(m):
        mod = m.group(1)
        if mod is None:
            return _NOW
        if mod == '?':
            return '(%s + CAST(? AS INTERVAL))' % _NOW
        return "(%s + INTERVAL %s)" % (_NOW, mod)
    return _DATETIME_NOW.sub(_sub, sql)


class _TranslatingCursor:
    """CompatCursor whose `execute` also understands `datetime('now', ..)`."""

    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=None):
        if params is None:
            self._cur.execute(pg_sql(sql))
        else:
            self._cur.execute(pg_sql(sql), params)
        return self

    def executemany(self, sql, seq):
        self._cur.executemany(pg_sql(sql), seq)
        return self

    def __iter__(self):
        return iter(self._cur)

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _PgTestConnection:
    """sqlite3-style connection on a dedicated autocommit psycopg2 session."""

    def __init__(self, dsn):
        import psycopg2
        import psycopg2.extensions as ext
        from pg_compat import CompatConnection
        raw = psycopg2.connect(dsn)
        raw.autocommit = True
        # SQLite stored these columns as text and handed text back; do the
        # same for timestamp / date so `row['hidden_at'] == '2026-08-03 14:22:10'`
        # style assertions read identically on both engines.
        as_text = ext.new_type((1114, 1082), 'TS_AS_TEXT',
                               lambda value, cur: value)
        ext.register_type(as_text, raw)
        self._conn = CompatConnection(raw)

    @property
    def row_factory(self):
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, value):
        self._conn.row_factory = value

    def execute(self, sql, params=None):
        if params is None:
            return self._conn.execute(pg_sql(sql))
        return self._conn.execute(pg_sql(sql), params)

    def executemany(self, sql, seq):
        return self._conn.executemany(pg_sql(sql), seq)

    def cursor(self, *args, **kwargs):
        return _TranslatingCursor(self._conn.cursor(*args, **kwargs))

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def connect(db):
    db = _database_of(db)
    if not is_pg(db):
        return sqlite3.connect(str(db.db_path))
    return _PgTestConnection(db.dsn)


def table_columns(conn, table):
    """Column names of `table`, in table order, on either engine (`conn` is
    whatever `db._connection()` / `connect(db)` / `session(db)` handed out).
    The portable stand-in for `PRAGMA table_info`."""
    if isinstance(conn, sqlite3.Connection):
        return [r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)]
    return [r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = ? "
        "ORDER BY ordinal_position", (table,))]


def ensure_user(conn, user_id):
    """A bare users row for `user_id` if there is none. SQLite never enforced
    the foreign keys Postgres does, so a test that writes child rows for a
    made-up uuid needs the parent row there (INSERT .. ON CONFLICT DO NOTHING
    is valid on both engines)."""
    conn.execute(
        'INSERT INTO users (id, email, google_id) VALUES (?, ?, ?) '
        'ON CONFLICT DO NOTHING',
        (user_id, '%s@neutral-db.test' % user_id, 'neutral-' + str(user_id)))


def reopen(db):
    """A fresh Database object on the same store (a 'restart' that reuses the
    already-migrated schema): the same SQLite file, or a new connection pool
    on the same Postgres DSN."""
    if not is_pg(db):
        from database import Database
        return Database(db_path=str(db.db_path))
    return type(db)(dsn=db.dsn)


def connect_path(path):
    """For tests that only hold the database FILE PATH (a `db_path` fixture
    that also feeds DATABASE_PATH): sqlite3 on that file under SQLite, the
    suite's worker Postgres database under Postgres (every `Database()`
    there lands on DATABASE_URL, whatever path it was given)."""
    import os
    import db_backend
    if db_backend.is_postgres():
        return _PgTestConnection(os.environ['DATABASE_URL'])
    return sqlite3.connect(str(path))


def session(db):
    """`with session(db) as conn:` -- the engine's own `db._connection()` on
    SQLite (commit on success, always closes), a translating autocommit
    session on Postgres. Use where the test body is
    `with db._connection() as conn: conn.execute("... datetime('now', ..)")`."""
    db = _database_of(db)
    if not is_pg(db):
        return db._connection()
    return _PgTestConnection(db.dsn)


def ago(**delta):
    """A UTC 'YYYY-MM-DD HH:MM:SS' string `delta` in the past (what SQLite's
    datetime('now', '-N days') produced), usable as a parameter on either
    engine. `ago(days=3)`, `ago(minutes=45)`; negative values go forward."""
    return (datetime.utcnow() - timedelta(**delta)).strftime('%Y-%m-%d %H:%M:%S')
