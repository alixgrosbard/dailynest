"""Phase 2 consolidation diagnostic: cascading effects of merging
duplicate children + kid_profiles rows for Josh, Laura Jill, Rachel.

Read-only. Three queries packaged together so the operator runs one
command and gets all the data Phase 2 design needs:

  Query 1  Per-user side-by-side state of children + kid_profiles.
           For each duplicate variant, dump every non-empty column so we
           can pick the keeper (most-populated row).
  Query 2  Schema audit. Walks every table in sqlite_master, finds
           columns whose names match kid-identity patterns
           (child_name, kid_name, child_id, kid_id), and reports them.
           Tells us every place a kid identity is stored.
  Query 3  Per name-variant row counts. For each affected user, for
           each kid-referencing column found in Query 2, group by the
           stored value and count. Quantifies how much data needs to
           move when we merge variants.

Read-only contract: opens the SQLite file in URI mode with mode=ro&
immutable=1; any accidental write attempt fails. No INSERT, UPDATE,
DELETE, or migration calls.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/diagnose_phase2_consolidation.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.

Output:
  - Stdout
  - File: scratch/2026-05-12-phase2-diagnostic.txt (identical content)
"""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

# The 3 users with confirmed children-table duplication from Query A/B
# the night the kid-identity scope was sized. Hardcoded — this script is
# a one-off Phase 2 diagnostic, not a generic tool.
AFFECTED_EMAILS = [
    'joshgold@gmail.com',
    'laurajill.altman@gmail.com',
    'rachel.senio@gmail.com',
]

# Column-name patterns that indicate a kid identity. SQLite has no
# foreign-key declarations to children.id in any current table (verified
# via grep on database.py at script-write time), so identity is stored
# entirely as strings under these column names.
KID_IDENTITY_COLUMNS = {'child_name', 'kid_name', 'child_id', 'kid_id'}


if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, 'scratch')
OUT_PATH = os.path.join(OUT_DIR, '2026-05-12-phase2-diagnostic.txt')
os.makedirs(OUT_DIR, exist_ok=True)


class Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams
    def write(self, s):
        for st in self.streams:
            st.write(s)
        return len(s)
    def flush(self):
        for st in self.streams:
            st.flush()


report_file = open(OUT_PATH, 'w')
sys.stdout = Tee(sys.__stdout__, report_file)

uri = f"file:{DB_PATH}?mode=ro&immutable=1"
conn = sqlite3.connect(uri, uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

print("=" * 78)
print("Phase 2 consolidation diagnostic")
print(f"Generated: {datetime.utcnow().isoformat()}Z")
print(f"DB: {DB_PATH}")
print(f"Report file: {OUT_PATH}")
print("=" * 78)
print()

# Resolve target users.
placeholders = ','.join('?' for _ in AFFECTED_EMAILS)
cur.execute(
    f"SELECT id, email FROM users WHERE email IN ({placeholders})",
    AFFECTED_EMAILS,
)
user_rows = cur.fetchall()
USER_ID_BY_EMAIL = {r['email']: r['id'] for r in user_rows}
USER_EMAIL_BY_ID = {r['id']: r['email'] for r in user_rows}

if len(USER_ID_BY_EMAIL) != len(AFFECTED_EMAILS):
    missing = set(AFFECTED_EMAILS) - set(USER_ID_BY_EMAIL.keys())
    print(f"WARNING: could not resolve user_id for: {missing}")
    print()


# ---------------------------------------------------------------------------
# QUERY 1 — children + kid_profiles side-by-side per affected user
# ---------------------------------------------------------------------------
print("=" * 78)
print("QUERY 1 — children + kid_profiles per affected user")
print("Picks the keeper candidate for each duplicate pair (most-populated row)")
print("=" * 78)


def _dump_row(label: str, row: sqlite3.Row, skip_cols=('user_id',)) -> None:
    populated = []
    for k in row.keys():
        if k in skip_cols:
            continue
        v = row[k]
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        populated.append(f"{k}={v!r}")
    print(f"    {label}: {' | '.join(populated)}")


for email in AFFECTED_EMAILS:
    uid = USER_ID_BY_EMAIL.get(email)
    if not uid:
        continue
    print()
    print(f"  ----- {email}  (user_id={uid}) -----")

    print("  children:")
    cur.execute(
        "SELECT * FROM children WHERE user_id = ? ORDER BY name", (uid,)
    )
    for r in cur.fetchall():
        _dump_row(f"id={r['id']}", r)

    print("  kid_profiles:")
    cur.execute(
        "SELECT * FROM kid_profiles WHERE user_id = ? ORDER BY child_name",
        (uid,),
    )
    for r in cur.fetchall():
        _dump_row(f"id={r['id']}", r)

print()

# ---------------------------------------------------------------------------
# QUERY 2 — schema audit: which tables/columns hold kid identity?
# ---------------------------------------------------------------------------
print("=" * 78)
print("QUERY 2 — schema audit (kid-identity columns)")
print("Tables/columns matching: " + ', '.join(sorted(KID_IDENTITY_COLUMNS)))
print("=" * 78)
print()

cur.execute(
    "SELECT name FROM sqlite_master WHERE type='table' "
    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
)
all_tables = [r['name'] for r in cur.fetchall()]

# (table, column) pairs found.
kid_columns_found = []  # list of (table_name, column_name)
for table in all_tables:
    cur.execute(f"PRAGMA table_info({table})")
    cols = cur.fetchall()
    for c in cols:
        col_name = c['name']
        if col_name.lower() in KID_IDENTITY_COLUMNS:
            kid_columns_found.append((table, col_name))

if not kid_columns_found:
    print("(no matching columns found — schema may have changed)")
else:
    by_table = defaultdict(list)
    for table, col in kid_columns_found:
        by_table[table].append(col)
    for table in sorted(by_table.keys()):
        cur.execute(f"SELECT COUNT(*) AS c FROM {table}")
        total_rows = cur.fetchone()['c']
        print(f"  {table:<30}  cols=[{', '.join(by_table[table])}]  total_rows={total_rows}")
print()

# ---------------------------------------------------------------------------
# QUERY 3 — per-name-variant row counts across every kid-referencing
# (table, column) for each affected user.
# ---------------------------------------------------------------------------
print("=" * 78)
print("QUERY 3 — row counts per name variant per (table, column) per user")
print("Quantifies how much data needs to move when we merge variants")
print("=" * 78)


def _table_has_user_id(table: str) -> bool:
    cur.execute(f"PRAGMA table_info({table})")
    return any(c['name'] == 'user_id' for c in cur.fetchall())


for email in AFFECTED_EMAILS:
    uid = USER_ID_BY_EMAIL.get(email)
    if not uid:
        continue
    print()
    print(f"  ----- {email}  (user_id={uid}) -----")

    for table, col in kid_columns_found:
        if not _table_has_user_id(table):
            # No user_id column -> table can't be scoped to one user
            # (e.g. a global lookup table). Skip — won't be touched by
            # the per-user consolidation.
            continue
        cur.execute(
            f"SELECT COALESCE({col}, '<NULL>') AS variant, COUNT(*) AS cnt "
            f"FROM {table} WHERE user_id = ? "
            f"GROUP BY {col} ORDER BY cnt DESC",
            (uid,),
        )
        rows = cur.fetchall()
        if not rows:
            continue
        print(f"    {table}.{col}:")
        for r in rows:
            v = r['variant']
            print(f"      {r['cnt']:>5}  {v!r}")

print()
print("=" * 78)
print("END")
print("=" * 78)

report_file.close()
sys.stdout = sys.__stdout__
