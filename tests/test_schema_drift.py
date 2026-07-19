"""Schema drift guard for the Postgres migration (see
docs/handoffs/POSTGRES_MIGRATION_PLAN.md §6).

The class bug this exists to catch: a table gets added to database.py's
_init_db() (SQLite) without a matching Alembic migration ever being
written. That happened for real on 2026-07-18 — sms_pending_confirms
landed in commit 6718462 while this migration project was mid-flight, and
nothing caught it until a manual pull-and-check found it by hand. This
test makes that automatic: it diffs the live SQLite schema against every
table any Alembic migration creates, and fails if they don't match.

No live Postgres required — this parses the migration SQL files directly
rather than applying them, so it runs in CI (which has no Postgres
service, see .github/workflows/tests.yml) exactly the same as anywhere
else.
"""

import glob
import os
import re
import sqlite3
import tempfile

from database import Database

_REPO_ROOT = os.path.join(os.path.dirname(__file__), '..')
_MIGRATIONS_SQL_DIR = os.path.join(_REPO_ROOT, 'migrations', 'sql')

# Tables that exist on one side by design and should never be expected to
# match on the other — not schema drift, just each engine's own bookkeeping.
_SQLITE_ONLY_INTERNAL = {'sqlite_sequence'}
_POSTGRES_ONLY_INTERNAL = {'alembic_version'}


def _live_sqlite_tables():
    """Every table a fresh Database() actually creates, read straight from
    sqlite_master — not from reading database.py's source, so this reflects
    what really gets created, including anything a migration's try/except
    guard might skip under some condition."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "drift_check.db")
        Database(db_path=db_path)
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        finally:
            conn.close()
    return {r[0] for r in rows} - _SQLITE_ONLY_INTERNAL


def _alembic_migration_tables():
    """Every table any migrations/sql/*.sql file creates. Static parse, not
    a live apply — deliberately CI-safe with no Postgres dependency. Assumes
    migrations are additive (no DROP TABLE in an upgrade path); if that ever
    changes, this needs to become a real apply-and-introspect check instead."""
    tables = set()
    for path in sorted(glob.glob(os.path.join(_MIGRATIONS_SQL_DIR, '*.sql'))):
        with open(path) as f:
            lines = f.readlines()
        stripped = []
        for line in lines:
            idx = line.find('--')
            stripped.append(line[:idx] + '\n' if idx != -1 else line)
        sql = ''.join(stripped)
        for m in re.finditer(r'CREATE TABLE\s+(\w+)', sql, re.IGNORECASE):
            tables.add(m.group(1))
    return tables - _POSTGRES_ONLY_INTERNAL


def test_every_sqlite_table_has_an_alembic_migration():
    """The direction that actually happened: sms_pending_confirms landed in
    database.py with no migration. This is the regression test for that."""
    sqlite_tables = _live_sqlite_tables()
    migration_tables = _alembic_migration_tables()
    missing_from_migrations = sqlite_tables - migration_tables
    assert not missing_from_migrations, (
        f"{len(missing_from_migrations)} table(s) exist in database.py's SQLite "
        f"schema but have no Alembic migration: {sorted(missing_from_migrations)}. "
        f"Add a migration under migrations/versions/ (see 0001/0002 for the "
        f"pattern) before this can pass — see "
        f"docs/handoffs/POSTGRES_MIGRATION_PLAN.md §2.1/§4 Phase 1."
    )


def test_no_orphaned_migrations():
    """The other direction, for completeness — a migration creating a table
    database.py no longer has (e.g. after a SQLite table gets dropped/renamed
    without a corresponding migration cleanup) is also drift worth flagging,
    just a lower-stakes one since it doesn't block a real backfill."""
    sqlite_tables = _live_sqlite_tables()
    migration_tables = _alembic_migration_tables()
    orphaned = migration_tables - sqlite_tables
    assert not orphaned, (
        f"{len(orphaned)} table(s) have an Alembic migration but no longer "
        f"exist in database.py's live SQLite schema: {sorted(orphaned)}. "
        f"Either the SQLite table was removed and the migration should be "
        f"noted as historical (not necessarily wrong, but worth a deliberate "
        f"look), or this is itself a drift signal worth investigating."
    )
