"""Phase 2 cleanup dryrun — consolidates duplicate children + kid_profiles
rows for Josh Gold, Laura Jill Altman, Rachel Senio.

Read-only preview of what the apply script will do. Produces a full
per-user plan: keeper picks (with rationale + algorithmic sanity check),
field-by-field merges (longest-non-empty wins, most-recent-updated
tiebreaker), keyword populations on each keeper (closes the Phase 2A
resolver gap for Josh's Benji cluster), reference renames in 6 other
kid-string tables with UNIQUE-constraint collision detection, and
TATUM->Tatum normalization for Laura.

Read-only contract: opens the SQLite file in URI mode with
mode=ro&immutable=1; any write attempt fails. No INSERT, UPDATE, DELETE.

Cluster source of truth — USER_CLUSTERS config below. Hardcoded
because:

  - First-token clustering can't group Josh's Benjamin / Benjamin Gold
    / Benji into one cluster (Benji has a different first-token).
    The chatbot's analysis identified the cluster shape via human
    judgment; encoding it here makes the cleanup auditable.

  - The algorithm still runs as a sanity check inside each explicit
    cluster: scores each candidate's kid_profile by populated-field
    count, picks the highest, ties broken by updated_at DESC then
    name length DESC. Warns if the algorithmic pick disagrees with
    preferred_keeper. For tonight's data all 6 clusters should agree.
    A warning means data drifted between the May 11 diagnostic and
    this run — investigate, don't paper over.

Algorithm specifics:

  Field merge: per kid_profiles field and per children field, walk
              the cluster (keeper + losers) and take the longest
              non-empty value. Tiebreak on equal length by source
              row's updated_at (or created_at for children) DESC.

  Keywords:   add each loser_name (lowercased) to keeper.keywords if
              first_token(loser_name) != first_token(keeper_name).
              Only Josh's Benji cluster needs this (variants Benjamin,
              Benjamin Gold have first_token 'benjamin' != 'benji').
              Laura and Rachel are fully covered by first-token alone.

  Collisions: in each of the 6 string-keyed reference tables, count
              loser-name rows that would collide with a keeper-name
              row under the table's UNIQUE constraint. Default
              resolution: drop the loser row (don't UPDATE) — flagged
              in output so operator can override per case.

  TATUM:      Laura's UPPERCASE variant. Plan a separate
              normalization 'TATUM' -> 'Tatum' across action_items
              and child_history. No first-token logic; just a case
              fix.

Excluded scope (left alone, see commit context for rationale):
  - 'BDG917' (Josh): class code mis-extracted as kid name; separate
    parser-bug ticket.
  - 'Elle' (Laura): nickname class; documented gap in Commit 2's
    xfail-style test.
  - 'Emmie Senio,Myla Senio' (Rachel): comma-joined string; separate
    parser-bug ticket.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/dryrun_phase2_consolidation.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.

Output:
  - Stdout
  - File: scratch/2026-05-12-phase2-cleanup-dryrun.txt
"""

from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from typing import Optional

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')


# ---------------------------------------------------------------------------
# Cluster definitions per user. Source of truth — algorithm is a sanity
# check, not the decider. See module docstring for why.
# ---------------------------------------------------------------------------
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
    'school', 'class_identifier', 'keywords', 'allergies', 'activities',
)

# (table, kid-name column, UNIQUE-tuple cols incl. user_id+kid-name)
# kid_profiles is excluded — losers are DELETEd, never renamed.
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

EXCLUDED_NOTES = [
    ('joshgold@gmail.com',
     "'BDG917'",
     'class code mis-extracted as kid name; separate parser-bug ticket'),
    ('laurajill.altman@gmail.com',
     "'Elle'",
     "nickname class; tracked in Commit 2's negative-tripwire test"),
    ('rachel.senio@gmail.com',
     "'Emmie Senio,Myla Senio'",
     'comma-joined string from a parser bug; separate parser-bug ticket'),
]


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, 'scratch')
OUT_PATH = os.path.join(OUT_DIR, '2026-05-12-phase2-cleanup-dryrun.txt')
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
            try:
                st.flush()
            except ValueError:
                pass


report_file = open(OUT_PATH, 'w')
sys.stdout = Tee(sys.__stdout__, report_file)

uri = f"file:{DB_PATH}?mode=ro&immutable=1"
conn = sqlite3.connect(uri, uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def first_token(name: str) -> str:
    if not name:
        return ''
    parts = name.strip().split()
    return parts[0].lower() if parts else ''


def parse_keywords(raw) -> list:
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


def is_populated(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return len(value) > 0
    return True


def score_profile(profile_row) -> int:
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


def longest_non_empty(rows: list, field: str, recency_field: str = 'updated_at'):
    """Return (winning_value, source_row_id) for the longest non-empty
    value of `field` across rows. Tiebreak by recency_field DESC.
    Returns (None, None) if no row has a non-empty value."""
    best = None  # (sort_key, value, row_id)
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
        # Sort key: bigger is better. Primary length DESC, secondary
        # recency DESC. Tuple comparison naturally does this with
        # `key > best[0]`.
        key = (length, recency)
        if best is None or key > best[0]:
            best = (key, v, row_id)
    if best is None:
        return (None, None)
    return (best[1], best[2])


# ---------------------------------------------------------------------------
# Per-cluster planning
# ---------------------------------------------------------------------------
def plan_cluster(user_id: str, cluster_def: dict, all_children: list,
                 profile_by_name: dict) -> dict:
    """Plan one explicit cluster. Returns a dict the print routine
    consumes. Includes algorithmic-keeper warning if the algo's pick
    differs from preferred_keeper."""
    names = cluster_def['names']
    preferred_keeper = cluster_def['preferred_keeper']

    # Lookup children rows for the named members. Case-insensitive.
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
        return {
            'error': f"cluster names not found in children: {missing}",
            'preferred_keeper': preferred_keeper,
            'names': names,
        }

    if preferred_keeper.lower() not in {(c['name'] or '').lower() for c in cluster_children}:
        return {
            'error': f"preferred_keeper {preferred_keeper!r} not in cluster",
            'names': names,
        }

    # Algorithmic keeper: highest profile score; ties by updated_at DESC,
    # then by name length DESC.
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
        s['score'],
        s['profile_updated_at'],
        len(s['children_row']['name'] or ''),
    ), reverse=True)
    algo_keeper_name = scored[0]['children_row']['name']
    algo_warning = (
        None if algo_keeper_name.lower() == preferred_keeper.lower()
        else f"algorithm picked {algo_keeper_name!r}, preferred is {preferred_keeper!r}"
    )

    # Build keeper / loser entries using the PREFERRED keeper (not algo).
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

    # Keywords to populate on keeper.
    existing_keywords = parse_keywords(keeper_entry['children_row'].get('keywords'))
    existing_lower = {k.lower() for k in existing_keywords if isinstance(k, str)}
    new_keywords = []
    for ln in loser_names:
        if first_token(ln) != keeper_first_token:
            if ln.lower() not in existing_lower:
                new_keywords.append(ln.lower())
                existing_lower.add(ln.lower())

    # Reference renames per loser per table.
    renames_per_loser = {}
    for ln in loser_names:
        renames_per_loser[ln] = {}
        for table, col, unique_cols in REFERENCE_TABLES:
            cur.execute(
                f"SELECT COUNT(*) AS c FROM {table} "
                f"WHERE user_id = ? AND {col} = ?",
                (user_id, ln)
            )
            loser_rows = cur.fetchone()['c']
            collisions = 0
            if loser_rows and unique_cols:
                other_cols = [c2 for c2 in unique_cols if c2 != col and c2 != 'user_id']
                if other_cols:
                    match_clause = ' AND '.join(
                        f'b.{c2} IS a.{c2}' for c2 in other_cols
                    )
                    cur.execute(
                        f"SELECT COUNT(*) AS c FROM {table} a "
                        f"WHERE a.user_id = ? AND a.{col} = ? AND EXISTS ("
                        f"  SELECT 1 FROM {table} b "
                        f"  WHERE b.user_id = a.user_id AND b.{col} = ? "
                        f"    AND {match_clause})",
                        (user_id, ln, keeper_name)
                    )
                    collisions = cur.fetchone()['c']
            renames_per_loser[ln][table] = {
                'rows_to_rename': loser_rows,
                'collisions': collisions,
                'will_update': max(0, loser_rows - collisions),
                'will_drop_loser_row': collisions,
            }

    return {
        'names': names,
        'preferred_keeper': preferred_keeper,
        'algo_keeper_name': algo_keeper_name,
        'algo_warning': algo_warning,
        'scored': scored,
        'keeper_entry': keeper_entry,
        'loser_entries': loser_entries,
        'merged_children': merged_children,
        'merged_profile': merged_profile,
        'existing_keywords': existing_keywords,
        'new_keywords': new_keywords,
        'renames_per_loser': renames_per_loser,
    }


def plan_user(email: str, user_id: str) -> dict:
    plan = {'email': email, 'user_id': user_id, 'clusters': [],
            'singletons': []}
    cur.execute(
        """SELECT id, name, school, class_identifier, keywords,
                  allergies, activities, created_at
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

    cluster_member_lower = set()
    for cdef in USER_CLUSTERS.get(email, []):
        plan['clusters'].append(plan_cluster(user_id, cdef, children, profile_by_name))
        cluster_member_lower.update(n.lower() for n in cdef['names'])

    for c in children:
        if (c['name'] or '').lower() not in cluster_member_lower:
            plan['singletons'].append(c)
    return plan


def plan_tatum(user_id_by_email: dict) -> dict:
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
        cur.execute(
            f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ? AND {col} = ?",
            (uid, dst)
        )
        existing_target = cur.fetchone()['c']
        out['tables'].append({
            'table': table, 'col': col,
            'rows_to_rename': rows_to_rename,
            'existing_target_rows': existing_target,
        })
    return out


# ---------------------------------------------------------------------------
# Pretty-print
# ---------------------------------------------------------------------------
def fmt_value(v) -> str:
    if v is None:
        return '∅'
    s = v if isinstance(v, str) else json.dumps(v)
    if len(s) > 70:
        return repr(s[:67] + '...')
    return repr(s)


def print_cluster(cluster: dict) -> None:
    if cluster.get('error'):
        print(f"  ERROR: {cluster['error']}  names={cluster.get('names')}")
        return

    keeper = cluster['keeper_entry']
    keeper_name = keeper['children_row']['name']
    print()
    print(f"  CLUSTER  names={cluster['names']!r}")
    print(f"    preferred_keeper:  {cluster['preferred_keeper']!r}")
    print(f"    algorithmic_pick:  {cluster['algo_keeper_name']!r}")
    if cluster['algo_warning']:
        print(f"    ⚠ WARN: {cluster['algo_warning']}")
    else:
        print(f"    sanity check:      ok (algo agrees with preferred)")
    print()
    print("    candidate scoring (highest score = algo keeper):")
    for s in cluster['scored']:
        marker = '←' if s['children_row']['name'] == keeper_name else ' '
        print(f"      {marker} {s['children_row']['name']!r:<22}  "
              f"score={s['score']}  "
              f"profile_updated_at={s['profile_updated_at']!r}")

    print()
    print("    children field merge (longest-non-empty + recency tiebreak):")
    for f, (v, src) in cluster['merged_children'].items():
        print(f"      {f:<20} -> {fmt_value(v):<60}  src_row={src}")

    print()
    print("    kid_profiles field merge:")
    for f, (v, src) in cluster['merged_profile'].items():
        print(f"      {f:<22} -> {fmt_value(v):<60}  src_row={src}")

    print()
    print("    keyword population on keeper:")
    if not cluster['new_keywords']:
        print(f"      keeper={keeper_name!r}  existing={cluster['existing_keywords']!r}  "
              f"new=[]  (first-token covers all variants)")
    else:
        print(f"      keeper={keeper_name!r}  existing={cluster['existing_keywords']!r}")
        print(f"      ADD KEYWORDS: {cluster['new_keywords']!r}")
        print(f"      (closes Phase 2A resolver gap for this user)")

    print()
    print("    reference renames per loser:")
    any_rename = False
    for ln in [le['children_row']['name'] for le in cluster['loser_entries']]:
        by_table = cluster['renames_per_loser'][ln]
        printed_loser_header = False
        for table, info in by_table.items():
            if info['rows_to_rename'] == 0:
                continue
            if not printed_loser_header:
                print(f"      from {ln!r} -> to {keeper_name!r}:")
                printed_loser_header = True
            tag = 'WARN' if info['collisions'] else 'ok  '
            print(f"        [{tag}]  {table:<20}  "
                  f"rows_to_rename={info['rows_to_rename']:<3}  "
                  f"collisions={info['collisions']:<3}  "
                  f"will_update={info['will_update']:<3}  "
                  f"will_drop_loser={info['will_drop_loser_row']}")
            any_rename = True
    if not any_rename:
        print("      (no rows to rename across any reference table)")


def print_user_plan(plan: dict) -> None:
    print()
    print('=' * 78)
    print(f"USER: {plan['email']}  (user_id={plan['user_id']})")
    print('=' * 78)
    if not plan['clusters']:
        print("  no clusters defined for this user")
    for c in plan['clusters']:
        print_cluster(c)
    print()
    print("  SINGLETON children (not consolidated):")
    if not plan['singletons']:
        print("    (none)")
    else:
        for c in plan['singletons']:
            print(f"    {c['name']!r}  id={c['id']}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
print('=' * 78)
print('Phase 2 cleanup dryrun')
print(f'Generated: {datetime.utcnow().isoformat()}Z')
print(f'DB: {DB_PATH}')
print(f'Report file: {OUT_PATH}')
print('=' * 78)

emails = list(USER_CLUSTERS.keys())
placeholders = ','.join('?' for _ in emails)
cur.execute(
    f"SELECT id, email FROM users WHERE email IN ({placeholders})",
    emails,
)
user_id_by_email = {r['email']: r['id'] for r in cur.fetchall()}
if len(user_id_by_email) != len(emails):
    missing = set(emails) - set(user_id_by_email.keys())
    print(f"WARNING: could not resolve user_id for: {missing}")

for email in emails:
    uid = user_id_by_email.get(email)
    if not uid:
        continue
    print_user_plan(plan_user(email, uid))

print()
print('=' * 78)
print('SPECIAL-CASE NORMALIZATIONS')
print('=' * 78)
tatum = plan_tatum(user_id_by_email)
if tatum.get('skip'):
    print(f"  TATUM: skipped ({tatum['reason']})")
else:
    print(f"  TATUM normalization for {tatum['email']}:")
    print(f"    {tatum['from']!r} -> {tatum['to']!r}")
    for t in tatum['tables']:
        print(f"    {t['table']}.{t['col']}: "
              f"rows_to_rename={t['rows_to_rename']}  "
              f"existing_target_rows={t['existing_target_rows']}")

print()
print('=' * 78)
print('EXCLUDED FROM SCOPE (intentionally not migrated)')
print('=' * 78)
for email, value, reason in EXCLUDED_NOTES:
    print(f"  {email}")
    print(f"    {value}: {reason}")

print()
print('=' * 78)
print('END')
print('=' * 78)

report_file.close()
sys.stdout = sys.__stdout__
