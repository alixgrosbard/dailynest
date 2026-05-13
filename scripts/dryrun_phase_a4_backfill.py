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

# (table_name, kid_column, unique_cols_or_None). Mirrors REFERENCE_TABLES
# in scripts/apply_phase2_consolidation.py so the column-name and UNIQUE-
# constraint info live in one place per table. sender_kid_bindings uses
# kid_name (not child_name); every other table here uses child_name.
#
# Audit on 2026-05-13 confirmed: 6 tables hold per-user kid identity by
# string. sender_kid_bindings was missing from the original Ship 1
# Phase A.4 scope; patched in by this commit so the backfill covers
# every string-keyed kid identity surface in one pass.
UNGUARDED_TABLES = [
    ('pending_events',      'child_name', None),
    ('action_items',        'child_name', None),
    ('extracted_entities',  'child_name', ('user_id', 'child_name', 'entity_type', 'name_normalized')),
    ('child_history',       'child_name', None),
    ('class_life_history',  'child_name', ('user_id', 'child_name', 'source_email_id')),
    ('sender_kid_bindings', 'kid_name',   ('user_id', 'domain', 'kid_name')),
]

SENTINELS = ('family', 'both', 'unknown', '')


def _is_parser_bug_string(name: str) -> bool:
    """Mirrors scripts/diagnose_kid_identity_fragmentation.py:
    _is_parser_bug_string. Patterns covered:
      - Single-char truncation: 'H'
      - Comma-joined multi-kid concat: 'Charlie,Eddie,Louie',
        'Emmie Senio,Myla Senio'
      - Plus-joined concat: 'M+O'
      - Parser hedge: 'Charlie or Charles'
      - Class-code mis-extraction: short all-caps alphanumeric like
        'BDG917' — heuristic: <=8 chars, contains a digit, no spaces,
        no lowercase alpha. Conservative on purpose.

    Scope-consistency rule: the backfill must skip the same string
    patterns the diagnostic excludes from the real-fragmentation
    count. Otherwise the resolver collapses parser-bug strings
    (e.g., 'Emmie Senio,Myla Senio' -> 'Emmie') to single canonical
    kids, which is silent data loss for the other kid named in the
    bug string. Parser bugs get their own ticket; this script
    doesn't try to fix them.
    """
    if not name:
        return False
    n = name.strip()
    if len(n) <= 1:
        return True
    if ',' in n or '+' in n:
        return True
    if ' or ' in n.lower():
        return True
    if (len(n) <= 8 and any(ch.isdigit() for ch in n)
            and ' ' not in n and n == n.upper() and any(ch.isalpha() for ch in n)):
        return True
    return False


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
def plan_rename(table: str, col: str, unique_cols: tuple,
                 user_id: str, raw: str, canonical: str) -> dict:
    """Count rows-to-rename and (for tables with UNIQUE constraints) the
    collision rows that need to be DELETEd before the UPDATE.

    Column name varies by table (sender_kid_bindings uses kid_name; every
    other unguarded table uses child_name). Caller passes the column name
    explicitly so the SQL stays uniform across the per-table loop.
    """
    cur.execute(
        f"SELECT COUNT(*) AS c FROM {table} "
        f"WHERE user_id = ? AND {col} = ?",
        (user_id, raw),
    )
    rows = cur.fetchone()['c']
    collisions = 0
    collision_ids: list = []

    if rows and unique_cols:
        other_cols = [c for c in unique_cols
                      if c not in ('user_id', col)]
        match_clause = ' AND '.join(f'b.{c} IS a.{c}' for c in other_cols)
        cur.execute(
            f"SELECT a.id FROM {table} a "
            f"WHERE a.user_id = ? AND a.{col} = ? AND EXISTS ("
            f"  SELECT 1 FROM {table} b "
            f"  WHERE b.user_id = a.user_id AND b.{col} = ? "
            f"    AND {match_clause})",
            (user_id, raw, canonical),
        )
        collision_ids = [r['id'] for r in cur.fetchall()]
        collisions = len(collision_ids)

    return {
        'table': table,
        'col': col,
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
        return {
            'email': email, 'user_id': user_id,
            'plans': [], 'parser_bug_skipped': {},
        }

    user_plan = {
        'email': email, 'user_id': user_id,
        'plans': [],
        # {table_name: count} for this user — number of variants
        # filtered out by _is_parser_bug_string. Reported in the
        # per-table coverage block.
        'parser_bug_skipped': {},
    }
    for table, col, unique_cols in UNGUARDED_TABLES:
        cur.execute(
            f"SELECT DISTINCT {col} FROM {table} "
            f"WHERE user_id = ? "
            f"  AND {col} IS NOT NULL "
            f"  AND TRIM({col}) != ''",
            (user_id,),
        )
        for row in cur.fetchall():
            raw = (row[col] or '').strip()
            if not raw or raw.lower() in SENTINELS:
                continue
            # Skip parser-bug strings BEFORE the resolver runs.
            # Otherwise the first-token tier would collapse them to
            # single canonical kids (e.g., 'Emmie Senio,Myla Senio'
            # -> 'Emmie'), which is silent data loss for the other
            # kid named in the bug string. Parser bugs are out of
            # Ship 1 scope; tracked separately.
            if _is_parser_bug_string(raw):
                user_plan['parser_bug_skipped'][table] = (
                    user_plan['parser_bug_skipped'].get(table, 0) + 1
                )
                continue
            matched = resolve_to_existing_child(children, raw)
            if not matched:
                continue
            canonical = (matched.get('name') or '').strip()
            if canonical.lower() == raw.lower():
                continue  # already canonical
            user_plan['plans'].append(
                plan_rename(table, col, unique_cols, user_id, raw, canonical)
            )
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
missing = [t for (t, _c, _u) in UNGUARDED_TABLES if t not in existing]
if missing:
    print(f"NOTE: tables not present in this DB will be skipped: {missing}")
    print()

cur.execute("SELECT id, email FROM users ORDER BY email")
all_users = cur.fetchall()

# Per-table coverage counters. Initialized to zero for every table in
# UNGUARDED_TABLES so a table that gets ZERO renames still shows in the
# coverage block. Catches the failure mode where a future iteration
# silently drops a table from the list — operator sees the table missing
# from the coverage report.
table_scanned: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
table_renames: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
table_skipped: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}

all_plans = []
all_skipped = []  # users with parser_bug_skipped > 0 but no renames — surface in skip report
for u in all_users:
    plan = plan_user(u['id'], u['email'])
    # Count distinct variants scanned per table for THIS user, even if
    # zero renames resulted. Re-runs the same SELECT plan_user did, but
    # without the resolver short-circuit, so we get the raw variant
    # count per table for coverage reporting.
    children = get_user_children(u['id'])
    if children:
        for table, col, _unique in UNGUARDED_TABLES:
            if table not in existing:
                continue
            cur.execute(
                f"SELECT COUNT(DISTINCT {col}) AS c FROM {table} "
                f"WHERE user_id = ? "
                f"  AND {col} IS NOT NULL AND TRIM({col}) != ''",
                (u['id'],),
            )
            table_scanned[table] += cur.fetchone()['c']
    for r in plan['plans']:
        table_renames[r['table']] += 1
    for table, count in (plan.get('parser_bug_skipped') or {}).items():
        table_skipped[table] = table_skipped.get(table, 0) + count
    if plan['plans']:
        all_plans.append(plan)
    elif plan.get('parser_bug_skipped'):
        all_skipped.append(plan)

# Per-user output
for plan in all_plans:
    print(f"  ----- {plan['email']}  (user_id={plan['user_id']}) -----")
    by_table = defaultdict(list)
    for p in plan['plans']:
        by_table[p['table']].append(p)
    for table, _col, _unique in UNGUARDED_TABLES:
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

# Per-table coverage. Confirms every unguarded table was scanned, even
# if zero renames resulted. Catches the "silently skipped a table"
# regression (which is exactly what triggered the May 13 audit that
# added sender_kid_bindings to this list).
#
# variants_skipped = variants matched by _is_parser_bug_string and
# excluded from the resolver. These are NOT planned for rename;
# tracked separately so the operator can see the parser-bug surface
# the backfill is leaving alone.
print('=' * 78)
print('PER-TABLE COVERAGE')
print('=' * 78)
for table, col, unique_cols in UNGUARDED_TABLES:
    present = '   ' if table in existing else ' (table not in this DB) '
    uniq_note = f"  UNIQUE={unique_cols}" if unique_cols else ''
    print(
        f"  {table:24s}{present}"
        f"col={col:11s}  variants_scanned={table_scanned.get(table, 0):>4}  "
        f"variants_skipped={table_skipped.get(table, 0):>3}  "
        f"renames_planned={table_renames.get(table, 0):>3}"
        f"{uniq_note}"
    )
print()

# Parser-bug skip report. Lists every user × table where one or more
# variants were filtered out as parser bugs (and thus left in the data
# as-is). Surfaces the parser-bug surface area without touching it.
if all_skipped or any(p.get('parser_bug_skipped') for p in all_plans):
    print('=' * 78)
    print('PARSER-BUG STRINGS SKIPPED (left in data, not rewritten)')
    print('=' * 78)
    for plan in (all_plans + all_skipped):
        skipped = plan.get('parser_bug_skipped') or {}
        if not skipped:
            continue
        print(f"  {plan['email']}  (user_id={plan['user_id']})")
        for table, count in sorted(skipped.items()):
            # Re-fetch the actual skipped variant strings so the
            # operator can see exactly what was filtered, not just a
            # count.
            col = next((c for (t, c, _u) in UNGUARDED_TABLES if t == table), 'child_name')
            cur.execute(
                f"SELECT DISTINCT {col} FROM {table} "
                f"WHERE user_id = ? "
                f"  AND {col} IS NOT NULL AND TRIM({col}) != ''",
                (plan['user_id'],),
            )
            bug_variants = []
            for row in cur.fetchall():
                val = (row[col] or '').strip()
                if val and val.lower() not in SENTINELS and _is_parser_bug_string(val):
                    bug_variants.append(val)
            print(f"    {table:24s}  count={count}  variants={bug_variants}")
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
total_sender_kid_drops = sum(
    r['will_drop'] for p in all_plans for r in p['plans']
    if r['table'] == 'sender_kid_bindings'
)

print('=' * 78)
print('PRE-FLIGHT SUMMARY')
print('=' * 78)
print(f"  Users affected:                 {total_users_affected}")
print(f"  Distinct (table, variant) renames: {total_renames}")
print(f"  Rows to UPDATE (rename in place):  {total_rows_to_update}")
print(f"  Rows to DROP (UNIQUE collisions):  {total_rows_to_drop}")
print(f"    of which extracted_entities:     {total_extracted_drops}")
print(f"    of which sender_kid_bindings:    {total_sender_kid_drops}")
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
