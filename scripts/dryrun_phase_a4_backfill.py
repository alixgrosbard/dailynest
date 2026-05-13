"""Phase A.4 backfill dryrun: rewrite existing fragmented child_name
rows across all users to use registered canonical names.

Phase A.1-A.3 protect future writes via the resolver. Old rows in the
5 unguarded tables remain fragmented until rewritten. This script is
the read-only preview of what the apply step will do.

For each user, for each of the 5 unguarded tables, the script:

  1. SELECTs distinct child_name values (excluding sentinels).
  2. For each variant, runs the same 3-tier match logic as
     Database._resolve_to_existing_child (exact, first-token,
     keyword) against the user's registered children.
  3. If the match returns a child whose name differs from the
     variant, plans a rename.
  4. For extracted_entities specifically, counts UNIQUE-constraint
     collisions on (user_id, child_name, entity_type, name_normalized)
     so the apply step can DELETE the loser-keyed rows before
     UPDATEing the rest. Without this, the UPDATE would violate
     the index and fail.

Same shape as the Phase 2 scripts: read-only, opens with
mode=ro&immutable=1; any accidental write attempt fails.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/dryrun_phase_a4_backfill.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.

Output:
  - Stdout
  - File: scratch/{YYYY-MM-DD}-phase-a4-backfill-dryrun.txt
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

UNGUARDED_TABLES = [
    'pending_events',
    'action_items',
    'extracted_entities',
    'child_history',
    'class_life_history',
]

# Tables where renames can violate a UNIQUE constraint (same destination
# row already exists). For these, the apply step deletes loser-keyed
# collision rows before UPDATEing the rest. Mirrors REFERENCE_TABLES in
# apply_phase2_consolidation.py.
UNIQUE_CONSTRAINTS = {
    'extracted_entities': ('user_id', 'child_name', 'entity_type', 'name_normalized'),
    'class_life_history': ('user_id', 'child_name', 'source_email_id'),
}

SENTINELS = ('family', 'both', 'unknown', '')


if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, 'scratch')
OUT_PATH = os.path.join(
    OUT_DIR,
    f'{datetime.utcnow().strftime("%Y-%m-%d")}-phase-a4-backfill-dryrun.txt',
)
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


# ---------------------------------------------------------------------------
# Resolver logic mirrored from database.py:_resolve_to_existing_child
# Mirror not import: this script is read-only, doesn't instantiate Database
# (which would run _init_db migrations and need write access).
# ---------------------------------------------------------------------------
def parse_keywords(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            v = json.loads(raw)
            return v if isinstance(v, list) else []
        except (TypeError, ValueError):
            return [k.strip() for k in raw.split(',') if k.strip()]
    return []


def get_user_children(user_id: str) -> list[dict]:
    cur.execute(
        "SELECT * FROM children WHERE user_id = ? ORDER BY name", (user_id,)
    )
    out = []
    for r in cur.fetchall():
        d = dict(r)
        d['keywords'] = parse_keywords(d.get('keywords'))
        out.append(d)
    return out


def resolve_to_existing_child(children: list[dict], raw_name: str):
    """Returns the matching children row dict, or None. Mirrors
    Database._resolve_to_existing_child (exact > first-token > keyword)."""
    if not raw_name:
        return None
    raw = raw_name.strip()
    if not raw:
        return None
    raw_lower = raw.lower()
    raw_tokens = raw_lower.split()
    raw_first = raw_tokens[0] if raw_tokens else ''

    # 1. Exact (case-insensitive) name match
    for c in children:
        if (c.get('name') or '').strip().lower() == raw_lower:
            return c

    # 2. First-token match (deterministic tiebreaker: created_at DESC,
    #    name length DESC, name ASC)
    ft = []
    for c in children:
        n = (c.get('name') or '').strip().lower()
        n_first = n.split()[0] if n else ''
        if n_first and raw_first and n_first == raw_first:
            ft.append(c)
    if ft:
        ft.sort(key=lambda c: (c.get('name') or '').lower())
        ft.sort(key=lambda c: -(len(c.get('name') or '')))
        ft.sort(key=lambda c: c.get('created_at') or '', reverse=True)
        return ft[0]

    # 3. Keyword match
    for c in children:
        for k in c.get('keywords') or []:
            if isinstance(k, str) and k.strip().lower() == raw_lower:
                return c
    return None


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------
def plan_rename(table: str, user_id: str, raw: str, canonical: str) -> dict:
    """Count rows-to-rename and (for tables with UNIQUE constraints) the
    collision rows that need to be DELETEd before the UPDATE."""
    cur.execute(
        f"SELECT COUNT(*) AS c FROM {table} "
        f"WHERE user_id = ? AND child_name = ?",
        (user_id, raw),
    )
    rows = cur.fetchone()['c']
    collisions = 0
    collision_ids: list = []

    unique_cols = UNIQUE_CONSTRAINTS.get(table)
    if rows and unique_cols:
        other_cols = [c for c in unique_cols
                      if c not in ('user_id', 'child_name')]
        match_clause = ' AND '.join(f'b.{c} IS a.{c}' for c in other_cols)
        cur.execute(
            f"SELECT a.id FROM {table} a "
            f"WHERE a.user_id = ? AND a.child_name = ? AND EXISTS ("
            f"  SELECT 1 FROM {table} b "
            f"  WHERE b.user_id = a.user_id AND b.child_name = ? "
            f"    AND {match_clause})",
            (user_id, raw, canonical),
        )
        collision_ids = [r['id'] for r in cur.fetchall()]
        collisions = len(collision_ids)

    return {
        'table': table,
        'raw': raw,
        'canonical': canonical,
        'rows': rows,
        'collisions': collisions,
        'collision_ids': collision_ids,
        'will_update': max(0, rows - collisions),
        'will_drop': collisions,
    }


def plan_user(user_id: str, email: str) -> dict:
    children = get_user_children(user_id)
    if not children:
        return {'email': email, 'user_id': user_id, 'plans': [], 'skipped': True}

    user_plan = {'email': email, 'user_id': user_id, 'plans': [], 'skipped': False}
    for table in UNGUARDED_TABLES:
        cur.execute(
            f"SELECT DISTINCT child_name FROM {table} "
            f"WHERE user_id = ? "
            f"  AND child_name IS NOT NULL "
            f"  AND TRIM(child_name) != ''",
            (user_id,),
        )
        for row in cur.fetchall():
            raw = (row['child_name'] or '').strip()
            if not raw or raw.lower() in SENTINELS:
                continue
            matched = resolve_to_existing_child(children, raw)
            if not matched:
                continue
            canonical = (matched.get('name') or '').strip()
            if canonical.lower() == raw.lower():
                continue  # already canonical
            user_plan['plans'].append(plan_rename(table, user_id, raw, canonical))
    return user_plan


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
print('=' * 78)
print('Phase A.4 backfill dryrun')
print(f'Generated: {datetime.utcnow().isoformat()}Z')
print(f'DB: {DB_PATH}')
print(f'Report file: {OUT_PATH}')
print('=' * 78)
print()

# Confirm expected tables exist
cur.execute(
    "SELECT name FROM sqlite_master WHERE type='table' "
    "AND name NOT LIKE 'sqlite_%'"
)
existing = {r['name'] for r in cur.fetchall()}
missing = [t for t in UNGUARDED_TABLES if t not in existing]
if missing:
    print(f"NOTE: tables not present in this DB will be skipped: {missing}")
    print()

cur.execute("SELECT id, email FROM users ORDER BY email")
all_users = cur.fetchall()

all_plans = []
for u in all_users:
    plan = plan_user(u['id'], u['email'])
    if plan['plans']:
        all_plans.append(plan)

# Per-user output
for plan in all_plans:
    print(f"  ----- {plan['email']}  (user_id={plan['user_id']}) -----")
    by_table = defaultdict(list)
    for p in plan['plans']:
        by_table[p['table']].append(p)
    for table in UNGUARDED_TABLES:
        items = by_table.get(table, [])
        if not items:
            continue
        print(f"    {table}:")
        for p in items:
            tag = '[ok  ]'
            if p['collisions']:
                tag = '[WARN]'
            print(
                f"      {tag}  {p['raw']!r:25s} -> {p['canonical']!r:25s}  "
                f"rows={p['rows']:>3}  collisions={p['collisions']:>2}  "
                f"will_update={p['will_update']:>3}  will_drop={p['will_drop']:>2}"
            )
    print()

# Pre-flight summary
total_users_affected = len(all_plans)
total_renames = sum(1 for p in all_plans for r in p['plans'] if r['rows'])
total_rows_to_update = sum(r['will_update'] for p in all_plans for r in p['plans'])
total_rows_to_drop = sum(r['will_drop'] for p in all_plans for r in p['plans'])
total_extracted_drops = sum(
    r['will_drop'] for p in all_plans for r in p['plans']
    if r['table'] == 'extracted_entities'
)

print('=' * 78)
print('PRE-FLIGHT SUMMARY')
print('=' * 78)
print(f"  Users affected:                 {total_users_affected}")
print(f"  Distinct (table, variant) renames: {total_renames}")
print(f"  Rows to UPDATE (rename in place):  {total_rows_to_update}")
print(f"  Rows to DROP (UNIQUE collisions):  {total_rows_to_drop}")
print(f"    of which extracted_entities:     {total_extracted_drops}")
print()
print("Pass these numbers to apply_phase_a4_backfill.py via:")
print(f"  --expected-users {total_users_affected}")
print(f"  --expected-renames {total_renames}")
print(f"  --expected-updates {total_rows_to_update}")
print(f"  --expected-drops {total_rows_to_drop}")
print()
print('=' * 78)
print('END')
print('=' * 78)

report_file.close()
sys.stdout = sys.__stdout__
