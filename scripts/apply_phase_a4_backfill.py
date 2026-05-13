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

UNGUARDED_TABLES = [
    'pending_events',
    'action_items',
    'extracted_entities',
    'child_history',
    'class_life_history',
]

UNIQUE_CONSTRAINTS = {
    'extracted_entities': ('user_id', 'child_name', 'entity_type', 'name_normalized'),
    'class_life_history': ('user_id', 'child_name', 'source_email_id'),
}

SENTINELS = ('family', 'both', 'unknown', '')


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


def plan_rename(cur, table: str, user_id: str, raw: str, canonical: str) -> dict:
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


def plan_user(cur, user_id: str, email: str) -> dict:
    children = get_user_children(cur, user_id)
    if not children:
        return {'email': email, 'user_id': user_id, 'plans': []}
    user_plan = {'email': email, 'user_id': user_id, 'plans': []}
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
                continue
            user_plan['plans'].append(plan_rename(cur, table, user_id, raw, canonical))
    return user_plan


def compute_full_plan(conn):
    cur = conn.cursor()
    cur.execute("SELECT id, email FROM users ORDER BY email")
    all_users = cur.fetchall()
    out = []
    for u in all_users:
        p = plan_user(cur, u['id'], u['email'])
        if p['plans']:
            out.append(p)
    return out


def summarize(plans):
    total_users = len(plans)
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
    for plan in plans:
        print(f"  {plan['email']}:")
        by_table = defaultdict(list)
        for r in plan['plans']:
            by_table[r['table']].append(r)
        for table in UNGUARDED_TABLES:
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
                    f"UPDATE {table} SET child_name = ? "
                    f"WHERE user_id = ? AND child_name = ?",
                    (canonical, uid, raw),
                )


def verify(conn, plans):
    """Returns dict of verification counters.
    After apply, no row in any unguarded table should still carry a
    loser-side raw name for the planned renames — they should all
    have moved to canonical (or been DELETEd as collisions)."""
    cur = conn.cursor()
    remaining_raw = 0
    keepers_present = 0
    expected_keeper_checks = 0
    for plan in plans:
        uid = plan['user_id']
        for r in plan['plans']:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM {r['table']} "
                f"WHERE user_id = ? AND child_name = ?",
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
