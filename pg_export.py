"""Copy the live Postgres database into a SQLite file, for the off-site backup.

After the cutover the nightly backup (`backup_service.py`) has no SQLite file
to snapshot. Rather than a second backup format, it exports Postgres into a
SQLite file with the app's own schema (`Database._init_db`), so:

  * the restore drill is unchanged (open it, integrity check, count users);
  * the file can be opened by the old SQLite code as an emergency rollback;
  * it can be copied back into a fresh Postgres with the same tool that did
    the cutover (`scripts/postgres_backfill.py`).

One read-only REPEATABLE READ transaction, so every table is read at the same
instant. Rows are streamed in batches through a server-side cursor; nothing
holds a whole table in memory. Nothing is ever written to Postgres.

Values become what SQLite itself would have stored: timestamps as
'YYYY-MM-DD HH:MM:SS[.ffffff]' text, booleans as 0/1, JSON as text,
decimals as floats.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import json
import os
import sqlite3
from typing import Dict, List, Optional

BATCH_ROWS = 2000

# Postgres-only bookkeeping, never part of the app's data.
SKIP_TABLES = {'alembic_version'}


def _sqlite_value(v):
    if isinstance(v, bool):
        return int(v)
    if v is None or isinstance(v, (int, float, str, bytes)):
        return v
    if isinstance(v, _dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(_dt.timezone.utc).replace(tzinfo=None)
        return v.isoformat(sep=' ')
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, memoryview):
        return bytes(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return str(v)


def _quote(name: str) -> str:
    return '"%s"' % name.replace('"', '""')


def _pg_tables(cur) -> List[str]:
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE' "
        "ORDER BY table_name")
    return [r[0] for r in cur.fetchall() if r[0] not in SKIP_TABLES]


def _pg_columns(cur, table: str) -> List[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = %s "
        "ORDER BY ordinal_position", (table,))
    return [r[0] for r in cur.fetchall()]


def _build_sqlite_schema(dst_path: str) -> None:
    """The app's own SQLite schema, then emptied (`_init_db` seeds a few rows
    that Postgres carries itself)."""
    from database import Database

    class _SnapshotDatabase(Database):
        """A subclass, so DATABASE_BACKEND=postgres cannot redirect it."""

    _SnapshotDatabase(db_path=dst_path)
    conn = sqlite3.connect(dst_path)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'")]
        for name in names:
            conn.execute('DELETE FROM %s' % _quote(name))
        conn.commit()
    finally:
        conn.close()


def _copy_table(pg, out, table: str, pg_cols: List[str], cursor_name: str,
                batch_rows: int, typed: bool) -> int:
    """Copy one table and commit it. `typed` keeps the app's SQLite table
    (adding any column Postgres has and it lacks); otherwise the table is
    replaced by a plain one with Postgres's columns and no constraints."""
    have = {r[1] for r in out.execute(
        'PRAGMA table_info(%s)' % _quote(table))}
    if not typed and have:
        out.execute('DROP TABLE %s' % _quote(table))
        have = set()
    if not have:
        out.execute('CREATE TABLE %s (%s)' % (
            _quote(table), ', '.join(_quote(c) for c in pg_cols)))
    else:
        for col in pg_cols:
            if col not in have:
                out.execute('ALTER TABLE %s ADD COLUMN %s' % (
                    _quote(table), _quote(col)))
    cols_sql = ', '.join(_quote(c) for c in pg_cols)
    insert = 'INSERT INTO %s (%s) VALUES (%s)' % (
        _quote(table), cols_sql, ', '.join('?' * len(pg_cols)))
    rows = pg.cursor(name=cursor_name)
    rows.itersize = batch_rows
    n = 0
    try:
        rows.execute('SELECT %s FROM %s' % (cols_sql, _quote(table)))
        while True:
            batch = rows.fetchmany(batch_rows)
            if not batch:
                break
            out.executemany(insert, [
                tuple(_sqlite_value(v) for v in r) for r in batch])
            n += len(batch)
    finally:
        rows.close()
    out.commit()
    return n


def export_to_sqlite(dst_path: str, dsn: Optional[str] = None,
                     batch_rows: int = BATCH_ROWS) -> Dict:
    """Write every Postgres table into a new SQLite file at `dst_path`.

    Returns {'tables': n, 'rows': n, 'per_table': {table: rows}}. Raises on
    any failure; the caller (the backup) records it.
    """
    import psycopg2

    dsn = dsn or os.environ.get('DATABASE_URL')
    if not dsn:
        raise RuntimeError('DATABASE_URL is not set')
    if os.path.exists(dst_path) and os.path.getsize(dst_path) > 0:
        raise RuntimeError('refusing to export over a non-empty file: %s'
                           % dst_path)

    _build_sqlite_schema(dst_path)
    out = sqlite3.connect(dst_path)
    out.execute('PRAGMA foreign_keys=OFF')
    out.execute('PRAGMA journal_mode=OFF')
    out.execute('PRAGMA synchronous=OFF')

    pg = psycopg2.connect(dsn, connect_timeout=15)
    per_table: Dict[str, int] = {}
    untyped: List[str] = []
    try:
        pg.set_session(isolation_level='REPEATABLE READ', readonly=True)
        meta = pg.cursor()
        tables = _pg_tables(meta)
        for i, table in enumerate(tables):
            pg_cols = _pg_columns(meta, table)
            try:
                per_table[table] = _copy_table(pg, out, table, pg_cols,
                                               'export_%d' % i, batch_rows,
                                               typed=True)
            except sqlite3.IntegrityError as e:
                # The app's SQLite schema refused a row Postgres accepted
                # (a constraint that drifted). Never drop the row: copy this
                # table again into a plain table with no constraints.
                out.rollback()
                print('[pg-export] %s: %s; copying it without constraints'
                      % (table, e))
                per_table[table] = _copy_table(pg, out, table, pg_cols,
                                               'export_%d_plain' % i,
                                               batch_rows, typed=False)
                untyped.append(table)
    finally:
        try:
            pg.rollback()
        finally:
            pg.close()
            out.close()
    return {'tables': len(per_table), 'rows': sum(per_table.values()),
            'per_table': per_table, 'untyped_tables': untyped}
