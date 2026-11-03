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

import pytest
import glob
import os
import re
import sqlite3
import tempfile

from database import Database
from tests.test_schema_parity_sqlite_postgres import ensure_runtime_schemas

_REPO_ROOT = os.path.join(os.path.dirname(__file__), '..')
_MIGRATIONS_SQL_DIR = os.path.join(_REPO_ROOT, 'migrations', 'sql')

# Tables that exist on one side by design and should never be expected to
# match on the other — not schema drift, just each engine's own bookkeeping.
_SQLITE_ONLY_INTERNAL = {'sqlite_sequence'}
_POSTGRES_ONLY_INTERNAL = {'alembic_version'}

# Table-level constraint clauses that share a CREATE TABLE body with column
# defs but are NOT columns. Matched on the first identifier of a
# comma-separated fragment (see _columns_from_create_body).
#
# `key` is deliberately NOT here: it is not a table-level constraint in
# SQLite or Postgres (only MySQL has a bare `KEY idx (...)`), and app_state
# (migration 0057) has a real column called `key`. `PRIMARY KEY (...)` and
# `FOREIGN KEY (...)` lead with their own first word, already listed.
_CONSTRAINT_KEYWORDS = {
    'primary', 'foreign', 'unique', 'check', 'constraint',
}

# KNOWN, DOCUMENTED column divergences to tolerate — {table: {column, ...}}.
# A column here is one that exists in database.py's live SQLite schema but has
# no Alembic migration, AND is a deliberate/accepted exception rather than a
# bug to fix in THIS test. Keep this as small as possible (empty is the goal).
#
# The two entries this guard originally shipped with (users.sms_beta_announce_
# sent_at, digest_history.subject — found 2026-07-19) closed via migration
# 0004 (2026-07-20) and were removed here in the same commit, per this dict's
# own intended lifecycle. Empty is the current, correct state — not a
# placeholder for "nothing to see here," an actively maintained invariant
# that test_known_column_divergences_are_still_real enforces going forward.
_KNOWN_COLUMN_DIVERGENCES = {}

# KNOWN, DOCUMENTED tables whose Alembic migration outlives the SQLite
# table it created — a table here is one that a migration creates but
# database.py's live schema no longer does, AND that removal was a
# deliberate product decision (a retired feature), not the drift
# test_no_orphaned_migrations exists to catch. Keep this as small as
# possible; test_known_retired_migration_tables_are_still_real enforces
# that every entry is still actually gone from SQLite (never a place a
# genuinely re-added table could hide).
#
# All three retired the same week (`a56c3f8b` "Delete retired Digest 1.0
# infrastructure" + `1fd15ca9` "Delete the retired Digest 1.0 cutover
# path", both 2026-09-16): Digest 1.0's cutover-grading board
# (oneshot_cutover_grades, oneshot_cutover_state, migration 0036) and THE
# WEEKLY NUMBER instrument (weekly_number_snapshots, migration 0023) were
# both Digest-1.0-era infrastructure with no place in the Digest-2.0-only
# product. The migrations stay as historical schema record (same
# don't-delete-old-migrations convention as every other retired table in
# this file's own git history) rather than being rewritten or deleted.
_KNOWN_RETIRED_MIGRATION_TABLES = {
    'oneshot_cutover_grades', 'oneshot_cutover_state', 'weekly_number_snapshots',
}


def _live_sqlite_tables():
    """Every table a fresh Database() actually creates, read straight from
    sqlite_master — not from reading database.py's source, so this reflects
    what really gets created, including anything a migration's try/except
    guard might skip under some condition.

    Several tables and columns are created lazily, outside _init_db()
    (texting_beta_requests inside a regular method; the Business Report
    modules' own ensure-schema functions). Without triggering them this
    helper would under-report what a running app actually creates, and the
    migrations that mirror them (0008, 0058) would misfire
    test_no_orphaned_migrations as false positives.
    tests/test_schema_parity_sqlite_postgres.ensure_runtime_schemas is the
    one list of those ensures; the temp DB is discarded either way."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "drift_check.db")
        db = Database(db_path=db_path)
        ensure_runtime_schemas(db)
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
        for m in re.finditer(
                r'CREATE TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)',
                sql, re.IGNORECASE):
            tables.add(m.group(1))
    return tables - _POSTGRES_ONLY_INTERNAL


# ---------------------------------------------------------------------------
# Column-level parity (extends the table-level guard above)
# ---------------------------------------------------------------------------
# The table-level guard would NOT have caught the C1 disposition columns
# (2026-07-19): they were added to an EXISTING table, so no CREATE TABLE was
# missing. This layer compares per-table COLUMN NAME sets. It compares names
# only — types deliberately differ between the engines (BIGINT vs INTEGER,
# DOUBLE PRECISION vs REAL, etc.; see 0001's translation-rules header), so a
# type diff is expected and out of scope here.

def _live_sqlite_columns():
    """{table: {column, ...}} from a fresh Database(), via PRAGMA table_info —
    the real created schema, not a source parse."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "drift_cols.db")
        ensure_runtime_schemas(Database(db_path=db_path))
        conn = sqlite3.connect(db_path)
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall() if r[0] not in _SQLITE_ONLY_INTERNAL]
            out = {}
            for t in tables:
                out[t] = {r[1] for r in conn.execute(
                    f'PRAGMA table_info("{t}")').fetchall()}
        finally:
            conn.close()
    return out


def _strip_sql_comments(sql):
    return '\n'.join(
        (line[:line.find('--')] if '--' in line else line)
        for line in sql.splitlines())


def _split_top_level_commas(body):
    """Split a CREATE TABLE body on commas that are NOT inside parentheses, so
    a composite `UNIQUE(a, b)` clause stays one fragment."""
    parts, depth, cur = [], 0, ''
    for ch in body:
        if ch == '(':
            depth += 1
            cur += ch
        elif ch == ')':
            depth -= 1
            cur += ch
        elif ch == ',' and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _first_identifier(fragment):
    """The leading identifier of a CREATE-TABLE fragment, with quotes and any
    trailing `(...)` removed — so `UNIQUE(a,` and `UNIQUE (a)` both yield
    'UNIQUE', and `"my col" TEXT` yields 'my col' → we take the bare token."""
    toks = fragment.strip().split()
    if not toks:
        return ''
    return toks[0].split('(')[0].strip('"')


def _columns_from_create_body(body):
    """Column names declared in a CREATE TABLE (...) body: the first identifier
    of each top-level comma fragment whose leading token is NOT a table-level
    constraint keyword."""
    cols = set()
    for frag in _split_top_level_commas(body):
        if not frag.strip():
            continue
        ident = _first_identifier(frag)
        if not ident or ident.lower() in _CONSTRAINT_KEYWORDS:
            continue
        cols.add(ident)
    return cols


def _alembic_migration_columns():
    """{table: {column, ...}} accumulated across every migrations/sql/*.sql
    file: CREATE TABLE column defs plus ALTER TABLE ... ADD COLUMN additions.
    Static parse — CI-safe, no Postgres. Names only."""
    tables = {}
    for path in sorted(glob.glob(os.path.join(_MIGRATIONS_SQL_DIR, '*.sql'))):
        with open(path) as f:
            sql = _strip_sql_comments(f.read())
        for m in re.finditer(
                r'CREATE TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)\s*\((.*?)\)\s*;', sql,
                re.IGNORECASE | re.DOTALL):
            name = m.group(1)
            tables.setdefault(name, set()).update(
                _columns_from_create_body(m.group(2)))
        for m in re.finditer(
                r'ALTER TABLE\s+(\w+)\s+ADD COLUMN(?:\s+IF NOT EXISTS)?\s+(\w+)',
                sql, re.IGNORECASE):
            tables.setdefault(m.group(1), set()).add(m.group(2))
    tables.pop('alembic_version', None)
    return tables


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


@pytest.mark.sqlite_only("compares Alembic against the live SQLite schema built by database.py (PRAGMA / sqlite_master)")
def test_no_orphaned_migrations():
    """The other direction, for completeness — a migration creating a table
    database.py no longer has (e.g. after a SQLite table gets dropped/renamed
    without a corresponding migration cleanup) is also drift worth flagging,
    just a lower-stakes one since it doesn't block a real backfill."""
    sqlite_tables = _live_sqlite_tables()
    migration_tables = _alembic_migration_tables()
    orphaned = migration_tables - sqlite_tables - _KNOWN_RETIRED_MIGRATION_TABLES
    assert not orphaned, (
        f"{len(orphaned)} table(s) have an Alembic migration but no longer "
        f"exist in database.py's live SQLite schema: {sorted(orphaned)}. "
        f"Either the SQLite table was removed and the migration should be "
        f"noted as historical (not necessarily wrong, but worth a deliberate "
        f"look and an entry in _KNOWN_RETIRED_MIGRATION_TABLES), or this is "
        f"itself a drift signal worth investigating."
    )


def test_known_retired_migration_tables_are_still_real():
    """Keep _KNOWN_RETIRED_MIGRATION_TABLES honest: an entry that is no
    longer actually orphaned (the table came back to SQLite, or its
    migration was removed) is stale and must be deleted, so this list can't
    quietly grow into a place where real drift hides."""
    sqlite_tables = _live_sqlite_tables()
    migration_tables = _alembic_migration_tables()
    stale = sorted(
        t for t in _KNOWN_RETIRED_MIGRATION_TABLES
        if not (t in migration_tables and t not in sqlite_tables)
    )
    assert not stale, (
        f"_KNOWN_RETIRED_MIGRATION_TABLES has stale entries (no longer "
        f"actually orphaned): {stale}. Remove them."
    )


def test_every_sqlite_column_has_an_alembic_migration():
    """Column-level parity — the layer that WOULD have caught the C1
    disposition columns (which were added to an existing table, so the
    table-level guard above stayed green while the two backends drifted).

    For every table present in BOTH schemas, every SQLite column must either
    appear in the accumulated migration SQL or be listed in
    _KNOWN_COLUMN_DIVERGENCES. Names only (types legitimately differ per
    engine)."""
    sqlite_cols = _live_sqlite_columns()
    migration_cols = _alembic_migration_columns()

    offenders = {}
    for table in sorted(set(sqlite_cols) & set(migration_cols)):
        missing = sqlite_cols[table] - migration_cols[table]
        missing -= _KNOWN_COLUMN_DIVERGENCES.get(table, set())
        if missing:
            offenders[table] = sorted(missing)

    assert not offenders, (
        "Column(s) exist in database.py's SQLite schema but have no Alembic "
        f"migration: {offenders}. Add them to the appropriate migration SQL "
        "(a new migrations/versions/ revision + sql/ file, ALTER TABLE ADD "
        "COLUMN for an existing table — see 0003 for the pattern), OR, if the "
        "divergence is deliberate, add it to _KNOWN_COLUMN_DIVERGENCES with a "
        "one-line reason. This is the guard that catches the C1 class of "
        "SQLite/Postgres column drift."
    )


def test_known_column_divergences_are_still_real():
    """Keep _KNOWN_COLUMN_DIVERGENCES honest: an entry that no longer
    represents actual drift (its migration landed, or the SQLite column was
    removed) is stale and must be deleted, so the exceptions list can't quietly
    grow into a place where real drift hides. Fails if any listed column is
    NOT actually SQLite-only anymore."""
    sqlite_cols = _live_sqlite_columns()
    migration_cols = _alembic_migration_columns()

    stale = {}
    for table, cols in _KNOWN_COLUMN_DIVERGENCES.items():
        for col in cols:
            in_sqlite = col in sqlite_cols.get(table, set())
            in_migration = col in migration_cols.get(table, set())
            # Still a real divergence only if SQLite has it and migration
            # doesn't. Anything else means the entry is stale.
            if not (in_sqlite and not in_migration):
                stale.setdefault(table, []).append(col)

    assert not stale, (
        f"_KNOWN_COLUMN_DIVERGENCES has stale entries (no longer real drift): "
        f"{stale}. Remove them — either the migration landed or the SQLite "
        f"column is gone. Leaving stale exceptions lets real drift hide."
    )


def test_no_duplicate_alembic_revision_ids():
    """Two revision FILES declaring the same `revision` id makes
    ScriptDirectory warn "Revision NNNN is present more than once" and return
    two identical heads, after which `alembic upgrade head` cannot resolve and
    the ENTIRE chain is unusable -- no pending column lands on Postgres.

    Not hypothetical: two concurrent branches both numbered their new revision
    0025 (2026-08-07). The column-parity guard above stays green straight
    through it, because the .sql file exists; it simply can never be applied.
    Renumber the newer one and point its down_revision at the older.

    Deliberately a FILE SCAN, not ScriptDirectory: a feature branch can
    legitimately carry a revision whose parent lands only at merge, which
    makes the real revision map raise before it can tell us anything. Duplicate
    ids are detectable either way, and duplicates are the failure class.
    """
    versions = os.path.join(os.path.dirname(__file__), '..', 'migrations',
                            'versions')
    seen = {}
    for path in sorted(glob.glob(os.path.join(versions, '*.py'))):
        with open(path) as f:
            m = re.search(r"^revision(?::\s*str)?\s*=\s*['\"]([^'\"]+)['\"]",
                          f.read(), re.M)
        if m:
            seen.setdefault(m.group(1), []).append(os.path.basename(path))

    dupes = {rev: files for rev, files in seen.items() if len(files) > 1}
    assert not dupes, (
        f"duplicate alembic revision id(s): {dupes}. Two files claiming one id "
        f"gives alembic two heads and makes `upgrade head` unresolvable, so "
        f"NOTHING in the chain can be applied. Renumber the newer file "
        f"(revision + down_revision + _SQL_PATH + its .sql name)."
    )
