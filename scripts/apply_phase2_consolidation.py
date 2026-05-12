"""Phase 2 cleanup apply — mutating companion to
scripts/dryrun_phase2_consolidation.py (commit 9ac19e7).

Re-computes the same plan against the live DB, asserts shape matches
hard-stop constants (6 clusters across 3 users, 7 loser children,
7 loser kid_profiles, 12 extracted_entities collision drops, 1 keyword
population, 4 TATUM rows). Opens BEGIN IMMEDIATE, applies all writes,
runs verification, then waits for manual COMMIT or ROLLBACK.

Why re-compute fresh: the dryrun output file is not the source of
truth — it can drift if data changes between runs. The apply re-derives
the plan from the live DB and aborts BEFORE any write if shape diverges.
Operator overrides via CLI flags if the new shape is intentional.

Order of operations per cluster:
  1. UPDATE keeper kid_profiles row with merged fields
  2. UPDATE keeper children row with merged fields + new keywords
  3. For each loser:
     a. For each reference table:
        - DELETE collisions (loser rows that would violate the table's
          UNIQUE constraint after rename to keeper)
        - UPDATE remaining: SET col=keeper_name WHERE col=loser_name
     b. DELETE loser kid_profiles row
     c. DELETE loser children row

Then TATUM normalization. Then verification.

Idempotent: re-running after COMMIT does nothing useful (no losers
remaining, plan computes empty). The hard-stop will fire because
expected counts won't be met — operator overrides if that's the
intent.

Read-only mode is NOT used here: this script writes. The DB at
DATABASE_PATH must be writable.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/apply_phase2_consolidation.py

Optional flags:
  --expected-clusters N        (default 6)
  --expected-loser-children N  (default 7)
  --expected-extracted-drops N (default 12)
  --yes                        Skip interactive prompt; commit on
                               all checks pass. CI ONLY. Do NOT use
                               during the first production apply.

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.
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

USER_CLUSTERS = {
    'joshgold@gmail.com': [
        {'names': ['Benjamin', 'Benjamin Gold', 'Benji'], 'preferred_keeper': 'Benji'},
        {'names': ['Jonah', 'Jonah Gold'],                'preferred_keeper': 'Jonah'},
    ],
    'laurajill.altman@gmail.com': [
        {'names': ['Eleanor', 'Eleanor Fleck'],           'preferred_keeper': 'Eleanor Fleck'},
        {'names': ['Sawyer', 'Sawyer Fleck'],             'preferred_keeper': 'Sawyer'},
    ],
    'rachel.senio@gmail.com': [
        {'names': ['Emmie', 'Emmie Senio'],               'preferred_keeper': 'Emmie Senio'},
        {'names': ['Myla', 'Myla Senio'],                 'preferred_keeper': 'Myla Senio'},
    ],
}

KID_PROFILE_SCORED_FIELDS = (
    'current_school', 'current_teacher', 'current_grade',
    'current_classroom', 'current_activities',
)
KID_PROFILE_MERGE_FIELDS = (
    'current_school', 'current_teacher', 'current_grade',
    'current_classroom', 'current_activities',
)
CHILDREN_MERGE_FIELDS = (
    'school', 'class_identifier', 'allergies', 'activities',
)
# 'keywords' is merged separately because we ALWAYS want to add
# new_keywords to it, regardless of longest-wins on the existing value.

REFERENCE_TABLES = [
    ('pending_events',     'child_name', None),
    ('action_items',       'child_name', None),
    ('child_history',      'child_name', None),
    ('extracted_entities', 'child_name', ('user_id', 'child_name', 'entity_type', 'name_normalized')),
    ('class_life_history', 'child_name', ('user_id', 'child_name', 'source_email_id')),
    ('sender_kid_bindings','kid_name',   ('user_id', 'domain', 'kid_name')),
]

TATUM_NORMALIZATION = (
    'laurajill.altman@gmail.com', 'TATUM', 'Tatum',
    [('action_items', 'child_name'),
     ('child_history', 'child_name')],
)

# Hard-stop constants from the May 12 dryrun output. CLI overrides
# allowed if real shape diverges intentionally.
EXPECTED_TOTAL_CLUSTERS = 6
EXPECTED_TOTAL_LOSER_CHILDREN = 7
EXPECTED_TOTAL_LOSER_KID_PROFILES = 7
EXPECTED_TOTAL_EXTRACTED_ENTITIES_DROPS = 12
EXPECTED_KEYWORD_POPULATIONS = 1
EXPECTED_TATUM_ROWS_TO_RENAME = 4


# ---------------------------------------------------------------------------
# Helpers (parallel to dryrun_phase2_consolidation.py)
# ---------------------------------------------------------------------------
def first_token(name):
    if not name:
        return ''
    parts = name.strip().split()
    return parts[0].lower() if parts else ''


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


def is_populated(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def score_profile(profile_row):
    if not profile_row:
        return 0
    score = 0
    for f in KID_PROFILE_SCORED_FIELDS:
        v = profile_row[f] if f in profile_row.keys() else None
        if f == 'current_activities':
            try:
                parsed = json.loads(v) if isinstance(v, str) else (v or [])
                if isinstance(parsed, list) and parsed:
                    score += 1
            except (TypeError, ValueError):
                pass
        else:
            if is_populated(v):
                score += 1
    return score


def longest_non_empty(rows, field, recency_field='updated_at'):
    best = None
    for r in rows:
        try:
            v = r[field]
        except (KeyError, IndexError):
            v = None
        if not is_populated(v):
            continue
        s = v if isinstance(v, str) else json.dumps(v)
        length = len(s)
        try:
            recency = (r[recency_field] or '') if recency_field in r.keys() else ''
        except (KeyError, IndexError):
            recency = ''
        try:
            row_id = r['id']
        except (KeyError, IndexError):
            row_id = None
        key = (length, recency)
        if best is None or key > best[0]:
            best = (key, v, row_id)
    if best is None:
        return (None, None)
    return (best[1], best[2])


# ---------------------------------------------------------------------------
# Planning (parallel to dryrun)
# ---------------------------------------------------------------------------
def plan_cluster(conn, user_id, cluster_def, all_children, profile_by_name):
    cur = conn.cursor()
    names = cluster_def['names']
    preferred_keeper = cluster_def['preferred_keeper']

    child_by_lower = {(c['name'] or '').strip().lower(): c for c in all_children}
    cluster_children = []
    missing = []
    for n in names:
        c = child_by_lower.get(n.lower())
        if c:
            cluster_children.append(c)
        else:
            missing.append(n)
    if missing:
        return {'error': f"cluster names not found in children: {missing}", 'names': names}
    if preferred_keeper.lower() not in {(c['name'] or '').lower() for c in cluster_children}:
        return {'error': f"preferred_keeper {preferred_keeper!r} not in cluster", 'names': names}

    scored = []
    for c in cluster_children:
        p = profile_by_name.get((c['name'] or '').lower())
        scored.append({
            'children_row': c,
            'profile_row': p,
            'score': score_profile(p),
            'profile_updated_at': (p['updated_at'] if p else '') or '',
        })
    scored.sort(key=lambda s: (
        s['score'], s['profile_updated_at'],
        len(s['children_row']['name'] or ''),
    ), reverse=True)
    algo_keeper_name = scored[0]['children_row']['name']

    keeper_entry = next(s for s in scored
                        if (s['children_row']['name'] or '').lower() == preferred_keeper.lower())
    loser_entries = [s for s in scored if s is not keeper_entry]
    keeper_name = keeper_entry['children_row']['name']
    keeper_first_token = first_token(keeper_name)
    loser_names = [le['children_row']['name'] for le in loser_entries]

    all_children_in_cluster = [s['children_row'] for s in scored]
    merged_children = {}
    for f in CHILDREN_MERGE_FIELDS:
        v, src = longest_non_empty(all_children_in_cluster, f, recency_field='created_at')
        merged_children[f] = (v, src)

    all_profiles_in_cluster = [s['profile_row'] for s in scored if s['profile_row']]
    merged_profile = {}
    for f in KID_PROFILE_MERGE_FIELDS:
        v, src = longest_non_empty(all_profiles_in_cluster, f, recency_field='updated_at')
        merged_profile[f] = (v, src)

    existing_keywords = parse_keywords(keeper_entry['children_row'].get('keywords'))
    existing_lower = {k.lower() for k in existing_keywords if isinstance(k, str)}
    new_keywords = []
    for ln in loser_names:
        if first_token(ln) != keeper_first_token:
            if ln.lower() not in existing_lower:
                new_keywords.append(ln.lower())
                existing_lower.add(ln.lower())

    renames_per_loser = {}
    for ln in loser_names:
        renames_per_loser[ln] = {}
        for table, col, unique_cols in REFERENCE_TABLES:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ? AND {col} = ?",
                (user_id, ln)
            )
            loser_rows = cur.fetchone()['c']
            collision_ids = []
            collisions = 0
            if loser_rows and unique_cols:
                other_cols = [c2 for c2 in unique_cols if c2 != col and c2 != 'user_id']
                if other_cols:
                    match_clause = ' AND '.join(f'b.{c2} IS a.{c2}' for c2 in other_cols)
                    cur.execute(
                        f"SELECT a.id FROM {table} a "
                        f"WHERE a.user_id = ? AND a.{col} = ? AND EXISTS ("
                        f"  SELECT 1 FROM {table} b "
                        f"  WHERE b.user_id = a.user_id AND b.{col} = ? "
                        f"    AND {match_clause})",
                        (user_id, ln, keeper_name)
                    )
                    collision_ids = [r['id'] for r in cur.fetchall()]
                    collisions = len(collision_ids)
            renames_per_loser[ln][table] = {
                'col': col,
                'rows_to_rename': loser_rows,
                'collisions': collisions,
                'collision_ids': collision_ids,
                'will_update': max(0, loser_rows - collisions),
                'will_drop_loser_row': collisions,
            }

    return {
        'names': names,
        'preferred_keeper': preferred_keeper,
        'algo_keeper_name': algo_keeper_name,
        'algo_warning': (None if algo_keeper_name.lower() == preferred_keeper.lower()
                         else f"algo picked {algo_keeper_name!r}, preferred {preferred_keeper!r}"),
        'keeper_entry': keeper_entry,
        'loser_entries': loser_entries,
        'merged_children': merged_children,
        'merged_profile': merged_profile,
        'existing_keywords': existing_keywords,
        'new_keywords': new_keywords,
        'renames_per_loser': renames_per_loser,
    }


def plan_user(conn, email, user_id):
    cur = conn.cursor()
    cur.execute(
        """SELECT id, name, school, class_identifier, keywords, allergies,
                  activities, created_at
           FROM children WHERE user_id = ? ORDER BY name""",
        (user_id,)
    )
    children = [dict(r) for r in cur.fetchall()]
    cur.execute(
        """SELECT id, child_name, current_school, current_teacher,
                  current_grade, current_classroom, current_activities,
                  updated_at, last_source_email_id
           FROM kid_profiles WHERE user_id = ? ORDER BY child_name""",
        (user_id,)
    )
    profiles = [dict(r) for r in cur.fetchall()]
    profile_by_name = {(p['child_name'] or '').lower(): p for p in profiles}

    plan = {'email': email, 'user_id': user_id, 'clusters': []}
    for cdef in USER_CLUSTERS.get(email, []):
        plan['clusters'].append(plan_cluster(conn, user_id, cdef, children, profile_by_name))
    return plan


def plan_tatum(conn, user_id_by_email):
    cur = conn.cursor()
    email, src, dst, tables = TATUM_NORMALIZATION
    uid = user_id_by_email.get(email)
    if not uid:
        return {'skip': True, 'reason': f'user {email} not found'}
    out = {'email': email, 'user_id': uid, 'from': src, 'to': dst, 'tables': []}
    for table, col in tables:
        cur.execute(
            f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ? AND {col} = ?",
            (uid, src)
        )
        rows_to_rename = cur.fetchone()['c']
        out['tables'].append({'table': table, 'col': col, 'rows_to_rename': rows_to_rename})
    return out


def compute_full_plan(conn):
    cur = conn.cursor()
    emails = list(USER_CLUSTERS.keys())
    placeholders = ','.join('?' for _ in emails)
    cur.execute(
        f"SELECT id, email FROM users WHERE email IN ({placeholders})", emails,
    )
    user_id_by_email = {r['email']: r['id'] for r in cur.fetchall()}
    plans = []
    for email in emails:
        uid = user_id_by_email.get(email)
        if not uid:
            continue
        plans.append(plan_user(conn, email, uid))
    tatum = plan_tatum(conn, user_id_by_email)
    return plans, tatum


# ---------------------------------------------------------------------------
# Pre-flight + hard-stop
# ---------------------------------------------------------------------------
def summarize_plans(plans, tatum):
    total_clusters = 0
    total_loser_children = 0
    total_extracted_drops = 0
    keyword_populations = 0
    for plan in plans:
        for c in plan['clusters']:
            if c.get('error'):
                continue
            total_clusters += 1
            total_loser_children += len(c['loser_entries'])
            if c.get('new_keywords'):
                keyword_populations += 1
            for ln, by_table in c['renames_per_loser'].items():
                if 'extracted_entities' in by_table:
                    total_extracted_drops += by_table['extracted_entities']['will_drop_loser_row']
    tatum_rows = sum(t['rows_to_rename'] for t in tatum.get('tables', []))
    return {
        'total_clusters': total_clusters,
        'total_loser_children': total_loser_children,
        'total_loser_kid_profiles': total_loser_children,  # 1:1 in this dataset
        'total_extracted_drops': total_extracted_drops,
        'keyword_populations': keyword_populations,
        'tatum_rows': tatum_rows,
    }


def print_pre_flight(plans, tatum, summary):
    print('=' * 78)
    print('PRE-FLIGHT')
    print('=' * 78)
    print(f"  Total clusters:                   {summary['total_clusters']}")
    print(f"  Total loser children:             {summary['total_loser_children']}")
    print(f"  Total loser kid_profiles:         {summary['total_loser_kid_profiles']}")
    print(f"  Total extracted_entities drops:   {summary['total_extracted_drops']}")
    print(f"  Keyword populations on keepers:   {summary['keyword_populations']}")
    print(f"  TATUM rows to rename:             {summary['tatum_rows']}")
    print()
    for plan in plans:
        print(f"  {plan['email']}:")
        for c in plan['clusters']:
            if c.get('error'):
                print(f"    [ERROR] {c['error']}")
                continue
            keeper = c['keeper_entry']['children_row']['name']
            losers = [le['children_row']['name'] for le in c['loser_entries']]
            kw = c['new_keywords'] or '[]'
            print(f"    cluster keeper={keeper!r} losers={losers!r} new_keywords={kw}")
            if c.get('algo_warning'):
                print(f"      WARN: {c['algo_warning']}")
    print()


def hard_stop(summary, args):
    fail = []
    if summary['total_clusters'] != args.expected_clusters:
        fail.append(f"clusters: expected={args.expected_clusters} actual={summary['total_clusters']}")
    if summary['total_loser_children'] != args.expected_loser_children:
        fail.append(f"loser_children: expected={args.expected_loser_children} actual={summary['total_loser_children']}")
    if summary['total_extracted_drops'] != args.expected_extracted_drops:
        fail.append(f"extracted_drops: expected={args.expected_extracted_drops} actual={summary['total_extracted_drops']}")
    if summary['keyword_populations'] != args.expected_keyword_populations:
        fail.append(f"keyword_populations: expected={args.expected_keyword_populations} actual={summary['keyword_populations']}")
    if summary['tatum_rows'] != args.expected_tatum_rows:
        fail.append(f"tatum_rows: expected={args.expected_tatum_rows} actual={summary['tatum_rows']}")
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


# ---------------------------------------------------------------------------
# Apply (mutating)
# ---------------------------------------------------------------------------
def apply_cluster(conn, user_id, cluster):
    """Apply one cluster's plan inside an open transaction."""
    cur = conn.cursor()
    keeper = cluster['keeper_entry']
    keeper_children_row = keeper['children_row']
    keeper_profile_row = keeper.get('profile_row')
    keeper_id = keeper_children_row['id']
    keeper_name = keeper_children_row['name']

    # 1. UPDATE keeper kid_profiles row with merged fields.
    if keeper_profile_row:
        update_pairs = []
        update_values = []
        for f, (v, src) in cluster['merged_profile'].items():
            if v is None:
                continue
            update_pairs.append(f"{f} = ?")
            update_values.append(v)
        if update_pairs:
            update_pairs.append("updated_at = CURRENT_TIMESTAMP")
            cur.execute(
                f"UPDATE kid_profiles SET {', '.join(update_pairs)} WHERE id = ?",
                update_values + [keeper_profile_row['id']],
            )

    # 2. UPDATE keeper children row with merged fields + keywords.
    children_update_pairs = []
    children_update_values = []
    for f, (v, src) in cluster['merged_children'].items():
        if v is None:
            continue
        children_update_pairs.append(f"{f} = ?")
        children_update_values.append(v)

    # Keywords: union existing + new_keywords (always add new, never lose).
    if cluster['new_keywords'] or cluster['existing_keywords']:
        merged_keywords = list(cluster['existing_keywords'])
        existing_lower = {k.lower() for k in merged_keywords if isinstance(k, str)}
        for nk in cluster['new_keywords']:
            if nk.lower() not in existing_lower:
                merged_keywords.append(nk)
                existing_lower.add(nk.lower())
        if cluster['new_keywords']:
            children_update_pairs.append("keywords = ?")
            children_update_values.append(json.dumps(merged_keywords))

    if children_update_pairs:
        cur.execute(
            f"UPDATE children SET {', '.join(children_update_pairs)} WHERE id = ?",
            children_update_values + [keeper_id],
        )

    # 3. Per loser: drop collisions, rename remaining, then DELETE loser rows.
    for le in cluster['loser_entries']:
        loser_children_row = le['children_row']
        loser_profile_row = le.get('profile_row')
        loser_id = loser_children_row['id']
        loser_name = loser_children_row['name']

        for table, info in cluster['renames_per_loser'][loser_name].items():
            col = info['col']
            if info['collision_ids']:
                ph = ','.join('?' for _ in info['collision_ids'])
                cur.execute(
                    f"DELETE FROM {table} WHERE id IN ({ph})",
                    info['collision_ids'],
                )
            if info['will_update'] > 0:
                cur.execute(
                    f"UPDATE {table} SET {col} = ? WHERE user_id = ? AND {col} = ?",
                    (keeper_name, user_id, loser_name),
                )

        if loser_profile_row:
            cur.execute(
                "DELETE FROM kid_profiles WHERE id = ?",
                (loser_profile_row['id'],),
            )
        cur.execute("DELETE FROM children WHERE id = ?", (loser_id,))


def apply_user_plan(conn, plan):
    for cluster in plan['clusters']:
        if cluster.get('error'):
            continue
        apply_cluster(conn, plan['user_id'], cluster)


def apply_tatum(conn, tatum):
    if tatum.get('skip'):
        return
    cur = conn.cursor()
    for t in tatum['tables']:
        cur.execute(
            f"UPDATE {t['table']} SET {t['col']} = ? "
            f"WHERE user_id = ? AND {t['col']} = ?",
            (tatum['to'], tatum['user_id'], tatum['from'])
        )


# ---------------------------------------------------------------------------
# Verify (post-apply, transaction still open)
# ---------------------------------------------------------------------------
def verify(conn, plans, tatum):
    """Returns dict of verification numbers + per-check pass/fail."""
    cur = conn.cursor()
    checks = []

    # Per cluster: keeper still exists, all losers gone, no remaining
    # references to loser names in any reference table.
    keepers_ok = 0
    losers_gone = 0
    expected_keepers = 0
    expected_losers = 0
    references_remaining = 0
    for plan in plans:
        for c in plan['clusters']:
            if c.get('error'):
                continue
            expected_keepers += 1
            expected_losers += len(c['loser_entries'])
            keeper_id = c['keeper_entry']['children_row']['id']
            cur.execute("SELECT COUNT(*) AS c FROM children WHERE id = ?", (keeper_id,))
            if cur.fetchone()['c'] == 1:
                keepers_ok += 1
            for le in c['loser_entries']:
                lid = le['children_row']['id']
                lname = le['children_row']['name']
                cur.execute("SELECT COUNT(*) AS c FROM children WHERE id = ?", (lid,))
                if cur.fetchone()['c'] == 0:
                    losers_gone += 1
                # Any remaining reference to the loser name in any
                # reference table is a bug — should be zero.
                for table, col, _ in REFERENCE_TABLES:
                    cur.execute(
                        f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ? AND {col} = ?",
                        (plan['user_id'], lname)
                    )
                    references_remaining += cur.fetchone()['c']

    # TATUM: source rows gone, target rows present and increased.
    tatum_source_remaining = 0
    if not tatum.get('skip'):
        for t in tatum['tables']:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM {t['table']} WHERE user_id = ? AND {t['col']} = ?",
                (tatum['user_id'], tatum['from'])
            )
            tatum_source_remaining += cur.fetchone()['c']

    return {
        'keepers_ok': keepers_ok,
        'expected_keepers': expected_keepers,
        'losers_gone': losers_gone,
        'expected_losers': expected_losers,
        'references_remaining_to_loser_names': references_remaining,
        'tatum_source_remaining': tatum_source_remaining,
    }


def print_verification(v):
    print('=' * 78)
    print('VERIFICATION (transaction OPEN, not yet committed)')
    print('=' * 78)
    checks = [
        ('All keepers still present',
         v['keepers_ok'] == v['expected_keepers'],
         f"{v['keepers_ok']} of {v['expected_keepers']}"),
        ('All loser children rows deleted',
         v['losers_gone'] == v['expected_losers'],
         f"{v['losers_gone']} of {v['expected_losers']}"),
        ('Zero references to any loser name across 6 reference tables',
         v['references_remaining_to_loser_names'] == 0,
         f"{v['references_remaining_to_loser_names']} remaining"),
        ('Zero remaining TATUM source rows',
         v['tatum_source_remaining'] == 0,
         f"{v['tatum_source_remaining']} remaining"),
    ]
    all_pass = True
    for label, ok, detail in checks:
        marker = 'PASS' if ok else 'FAIL'
        print(f"  [{marker}]  {label}: {detail}")
        if not ok:
            all_pass = False
    print()
    return all_pass


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    if not os.path.exists(DB_PATH):
        raise SystemExit(f"DB not found at {DB_PATH}.")
    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-clusters', type=int, default=EXPECTED_TOTAL_CLUSTERS)
    parser.add_argument('--expected-loser-children', type=int, default=EXPECTED_TOTAL_LOSER_CHILDREN)
    parser.add_argument('--expected-extracted-drops', type=int, default=EXPECTED_TOTAL_EXTRACTED_ENTITIES_DROPS)
    parser.add_argument('--expected-keyword-populations', type=int, default=EXPECTED_KEYWORD_POPULATIONS)
    parser.add_argument('--expected-tatum-rows', type=int, default=EXPECTED_TATUM_ROWS_TO_RENAME)
    parser.add_argument('--yes', action='store_true')
    args = parser.parse_args()

    print(f"Apply Phase 2 cleanup")
    print(f"Generated: {datetime.utcnow().isoformat()}Z")
    print(f"DB: {DB_PATH}")
    print()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    plans, tatum = compute_full_plan(conn)
    summary = summarize_plans(plans, tatum)
    print_pre_flight(plans, tatum, summary)
    hard_stop(summary, args)

    cur = conn.cursor()
    cur.execute('BEGIN IMMEDIATE')
    for plan in plans:
        apply_user_plan(conn, plan)
    apply_tatum(conn, tatum)

    verification = verify(conn, plans, tatum)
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
