"""Phase A.4 backfill apply: mutating companion to
scripts/dryrun_phase_a4_backfill.py.

Walks all users, all 5 unguarded tables. For each fragmented child_name
variant (matches a registered kid via exact / first-token / keyword
but isn't the canonical name), rewrites the rows to use the canonical
name. For UNIQUE-constraint-bearing tables (extracted_entities,
class_life_history), DELETEs loser-keyed collision rows first.

Re-computes the plan fresh against live DB and asserts the shape
matches operator-provided --expected-* flags. If shape diverges,
aborts BEFORE any write — re-run dryrun and pass the new numbers.

Order of operations per (user, table, rename):
  1. DELETE collision rows (only if UNIQUE constraint applies)
  2. UPDATE remaining rows SET child_name = canonical
     WHERE user_id = ? AND child_name = raw

Idempotent: re-running after COMMIT does nothing (no fragmented
variants left). Hard-stop will fire because expected counts won't
match; operator overrides if intentional.

Opens BEGIN IMMEDIATE, applies all writes, runs verification (zero
remaining fragmented variants for any affected user), then waits for
manual COMMIT or ROLLBACK.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/apply_phase_a4_backfill.py \\
        --expected-users N --expected-renames N \\
        --expected-updates N --expected-drops N

Flags:
  --yes  Skip interactive prompt; commit on all checks pass. CI ONLY.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

# (table_name, kid_column, unique_cols_or_None). Mirrors REFERENCE_TABLES
# in scripts/apply_phase2_consolidation.py and the matching constant in
# scripts/dryrun_phase_a4_backfill.py. sender_kid_bindings uses kid_name
# (not child_name); every other table here uses child_name.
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
    """Mirrors scripts/diagnose_kid_identity_fragmentation.py and the
    matching helper in scripts/dryrun_phase_a4_backfill.py.

    Scope-consistency rule: the backfill must skip the same string
    patterns the diagnostic excludes from real-fragmentation. The
    resolver would otherwise collapse parser-bug strings like
    'Emmie Senio,Myla Senio' -> 'Emmie' via first-token, silently
    losing the other kid's data. Parser bugs get their own ticket;
    this script doesn't try to fix them.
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


# ---------------------------------------------------------------------------
# Resolver logic mirrored from database.py:_resolve_to_existing_child
# (kept in sync with dryrun_phase_a4_backfill.py)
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


def get_user_children(cur, user_id: str) -> list[dict]:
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
    if not raw_name:
        return None
    raw = raw_name.strip()
    if not raw:
        return None
    raw_lower = raw.lower()
    raw_first = raw_lower.split()[0] if raw_lower.split() else ''

    for c in children:
        if (c.get('name') or '').strip().lower() == raw_lower:
            return c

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

    for c in children:
        for k in c.get('keywords') or []:
            if isinstance(k, str) and k.strip().lower() == raw_lower:
                return c
    return None


def plan_rename(cur, table: str, col: str, unique_cols: tuple,
                user_id: str, raw: str, canonical: str) -> dict:
    """Column name varies by table (sender_kid_bindings uses kid_name; every
    other unguarded table uses child_name). Caller passes the column name
    explicitly so the SQL stays uniform across the per-table loop."""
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


def plan_user(cur, user_id: str, email: str) -> dict:
    children = get_user_children(cur, user_id)
    if not children:
        return {
            'email': email, 'user_id': user_id,
            'plans': [], 'parser_bug_skipped': {},
        }
    user_plan = {
        'email': email, 'user_id': user_id,
        'plans': [],
        # {table_name: count} for this user — variants filtered by
        # _is_parser_bug_string. Surfaced in print_pre_flight's
        # per-table coverage block so the operator can see how many
        # parser-bug strings were left in the data.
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
                continue
            user_plan['plans'].append(
                plan_rename(cur, table, col, unique_cols, user_id, raw, canonical)
            )
    return user_plan


def compute_full_plan(conn):
    """Return every user whose plan has at least one rename OR at least
    one parser-bug skip. The skip-only users contribute zero work to
    apply_plans but show up in print_pre_flight's coverage block so the
    operator can see what's being filtered."""
    cur = conn.cursor()
    cur.execute("SELECT id, email FROM users ORDER BY email")
    all_users = cur.fetchall()
    out = []
    for u in all_users:
        p = plan_user(cur, u['id'], u['email'])
        if p['plans'] or p.get('parser_bug_skipped'):
            out.append(p)
    return out


def summarize(plans):
    # Count only users with at least one rename in the summary. Users
    # who appear only because they had parser-bug skips don't count
    # toward --expected-users; the hard-stop matches the dryrun's
    # rename-only user count.
    total_users = sum(1 for p in plans if p['plans'])
    total_renames = sum(1 for p in plans for r in p['plans'] if r['rows'])
    total_updates = sum(r['will_update'] for p in plans for r in p['plans'])
    total_drops = sum(r['will_drop'] for p in plans for r in p['plans'])
    return {
        'users': total_users,
        'renames': total_renames,
        'updates': total_updates,
        'drops': total_drops,
    }


def print_pre_flight(plans, summary):
    print('=' * 78)
    print('PRE-FLIGHT')
    print('=' * 78)
    print(f"  Users affected:        {summary['users']}")
    print(f"  Renames planned:       {summary['renames']}")
    print(f"  Rows to UPDATE:        {summary['updates']}")
    print(f"  Rows to DROP (UNIQUE): {summary['drops']}")
    print()
    # Per-table coverage. Mirrors the dryrun's coverage block so the
    # operator can confirm every table in UNGUARDED_TABLES contributed
    # to the plan (or shows zero, intentionally). Catches the "silently
    # skipped a table" regression the 2026-05-13 audit caught for
    # sender_kid_bindings.
    #
    # skipped = variants matched by _is_parser_bug_string and filtered
    # out before the resolver runs. Surfaced so the operator sees the
    # parser-bug surface area the backfill is intentionally leaving
    # alone.
    renames_by_table: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
    drops_by_table: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
    updates_by_table: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
    skipped_by_table: dict = {t: 0 for (t, _c, _u) in UNGUARDED_TABLES}
    for plan in plans:
        for r in plan['plans']:
            renames_by_table[r['table']] += 1
            drops_by_table[r['table']] += r['will_drop']
            updates_by_table[r['table']] += r['will_update']
        for t, count in (plan.get('parser_bug_skipped') or {}).items():
            skipped_by_table[t] = skipped_by_table.get(t, 0) + count
    print('  Per-table coverage:')
    for table, col, unique_cols in UNGUARDED_TABLES:
        uniq_note = ' UNIQUE' if unique_cols else ''
        print(
            f"    {table:24s} col={col:11s} "
            f"renames={renames_by_table[table]:>3}  "
            f"updates={updates_by_table[table]:>4}  "
            f"drops={drops_by_table[table]:>3}  "
            f"skipped={skipped_by_table[table]:>3}{uniq_note}"
        )
    print()
    for plan in plans:
        # Only print users that actually contribute renames. Skip-only
        # users are already counted in the per-table coverage above;
        # printing them here would clutter the per-user block.
        if not plan['plans']:
            continue
        print(f"  {plan['email']}:")
        by_table = defaultdict(list)
        for r in plan['plans']:
            by_table[r['table']].append(r)
        for table, _col, _unique in UNGUARDED_TABLES:
            items = by_table.get(table, [])
            for r in items:
                tag = '[ok  ]' if not r['collisions'] else '[WARN]'
                print(
                    f"    {tag}  {table:22s} "
                    f"{r['raw']!r:25s} -> {r['canonical']!r:25s}  "
                    f"upd={r['will_update']:>3}  drop={r['will_drop']:>2}"
                )
    print()


def hard_stop(summary, args):
    fail = []
    if summary['users'] != args.expected_users:
        fail.append(f"users: expected={args.expected_users} actual={summary['users']}")
    if summary['renames'] != args.expected_renames:
        fail.append(f"renames: expected={args.expected_renames} actual={summary['renames']}")
    if summary['updates'] != args.expected_updates:
        fail.append(f"updates: expected={args.expected_updates} actual={summary['updates']}")
    if summary['drops'] != args.expected_drops:
        fail.append(f"drops: expected={args.expected_drops} actual={summary['drops']}")
    if fail:
        print('=' * 78)
        print('STOP — pre-flight shape diverges from expected')
        print('=' * 78)
        for f in fail:
            print(f"  {f}")
        print()
        print("Aborting BEFORE any write. Re-run dryrun first; if shape is")
        print("intentionally different, override with the matching --expected-* flags.")
        sys.exit(1)


def apply_plans(conn, plans):
    cur = conn.cursor()
    for plan in plans:
        uid = plan['user_id']
        for r in plan['plans']:
            table = r['table']
            col = r['col']
            raw = r['raw']
            canonical = r['canonical']
            if r['collision_ids']:
                ph = ','.join('?' for _ in r['collision_ids'])
                cur.execute(
                    f"DELETE FROM {table} WHERE id IN ({ph})",
                    r['collision_ids'],
                )
            if r['will_update'] > 0:
                cur.execute(
                    f"UPDATE {table} SET {col} = ? "
                    f"WHERE user_id = ? AND {col} = ?",
                    (canonical, uid, raw),
                )


def verify(conn, plans):
    """Returns dict of verification counters.
    After apply, no row in any unguarded table should still carry a
    loser-side raw name for the planned renames — they should all
    have moved to canonical (or been DELETEd as collisions).

    Column name varies per row (sender_kid_bindings uses kid_name;
    every other unguarded table uses child_name)."""
    cur = conn.cursor()
    remaining_raw = 0
    keepers_present = 0
    expected_keeper_checks = 0
    for plan in plans:
        uid = plan['user_id']
        for r in plan['plans']:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM {r['table']} "
                f"WHERE user_id = ? AND {r['col']} = ?",
                (uid, r['raw']),
            )
            remaining_raw += cur.fetchone()['c']
            # Sanity: the canonical kid should still exist in children
            cur.execute(
                "SELECT COUNT(*) AS c FROM children "
                "WHERE user_id = ? AND name = ?",
                (uid, r['canonical']),
            )
            expected_keeper_checks += 1
            if cur.fetchone()['c'] >= 1:
                keepers_present += 1
    return {
        'remaining_raw': remaining_raw,
        'keepers_present': keepers_present,
        'expected_keeper_checks': expected_keeper_checks,
    }


def print_verification(v):
    print('=' * 78)
    print('VERIFICATION (transaction OPEN, not yet committed)')
    print('=' * 78)
    checks = [
        ('Zero remaining rows under any planned loser-side raw name',
         v['remaining_raw'] == 0,
         f"{v['remaining_raw']} remaining"),
        ('All canonical keeper children still present',
         v['keepers_present'] == v['expected_keeper_checks'],
         f"{v['keepers_present']} of {v['expected_keeper_checks']}"),
    ]
    all_pass = True
    for label, ok, detail in checks:
        marker = 'PASS' if ok else 'FAIL'
        print(f"  [{marker}]  {label}: {detail}")
        if not ok:
            all_pass = False
    print()
    return all_pass


def main():
    if not os.path.exists(DB_PATH):
        raise SystemExit(f"DB not found at {DB_PATH}.")
    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-users', type=int, required=True)
    parser.add_argument('--expected-renames', type=int, required=True)
    parser.add_argument('--expected-updates', type=int, required=True)
    parser.add_argument('--expected-drops', type=int, required=True)
    parser.add_argument('--yes', action='store_true')
    args = parser.parse_args()

    print(f"Phase A.4 backfill apply")
    print(f"Generated: {datetime.utcnow().isoformat()}Z")
    print(f"DB: {DB_PATH}")
    print()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    plans = compute_full_plan(conn)
    summary = summarize(plans)
    print_pre_flight(plans, summary)
    hard_stop(summary, args)

    cur = conn.cursor()
    cur.execute('BEGIN IMMEDIATE')
    apply_plans(conn, plans)

    verification = verify(conn, plans)
    all_pass = print_verification(verification)

    if not all_pass:
        print('=' * 78)
        print('VERIFICATION FAILED — automatically ROLLING BACK')
        print('=' * 78)
        conn.rollback()
        conn.close()
        sys.exit(2)

    if args.yes:
        conn.commit()
        print('=' * 78)
        print('COMMITTED (--yes; all checks passed)')
        print('=' * 78)
        conn.close()
        return

    print('=' * 78)
    print('All verifications passed. Transaction OPEN, awaiting decision.')
    print('=' * 78)
    print()
    print('Type COMMIT to apply, ROLLBACK (or anything else) to undo:')
    try:
        ans = input('> ').strip().upper()
    except EOFError:
        ans = ''
    if ans == 'COMMIT':
        conn.commit()
        print('\nCOMMITTED.')
    else:
        conn.rollback()
        print(f'\nROLLED BACK (you typed: {ans!r}).')
    conn.close()


if __name__ == '__main__':
    main()
