"""Kid-identity fragmentation diagnostic for Ship 1 sizing.

For each user, count how many distinct kid-name variants appear in the 5
kid-keyed tables that currently bypass _resolve_canonical_kid_name on
write. Compare against the user's registered_kids count to surface
fragmentation candidates.

The 5 unguarded tables (writes do NOT route through the resolver):
    pending_events
    action_items
    extracted_entities
    child_history
    class_life_history

For contrast we also report kid_profiles, which IS resolver-protected
post-Phase-2A. Any fragmentation there is legacy (pre-040c508) data.

Variants are case-insensitive trimmed strings. Sentinel attributions
('family', 'both', 'unknown', empty) are excluded from variant counts.

Three queries, packaged together so the operator runs one command:

  Query 1  Per-user totals. For each user with at least one registered
           kid: registered_kids count, pending discovered_kids count,
           and the distinct-variant count in each of the 5 unguarded
           tables + kid_profiles. The "fragmentation_delta" column is
           variants minus registered_kids; positive means more name
           strings than registered kids, which is a candidate (some
           may be legitimate unregistered kids surfaced by Discovery).
  Query 2  Top 10 worst per-table offenders. For each of the 5 tables
           separately, the 10 users with the largest gap between
           distinct variants and registered_kids.
  Query 3  Top 10 worst aggregate offenders. Users ranked by SUM of
           positive deltas across all 5 tables, with the actual
           variant strings dumped per table so Alix can eyeball which
           are fragmentation (same kid, different spelling) vs
           legitimate unregistered kids (Discovery candidate).

Read-only contract: opens the SQLite file in URI mode with
mode=ro&immutable=1; any accidental write attempt fails. No INSERT,
UPDATE, DELETE, or migration calls.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/diagnose_kid_identity_fragmentation.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.

Output:
  - Stdout
  - File: scratch/2026-05-12-kid-identity-fragmentation.txt (same content)
"""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

# Tables whose writes currently bypass _resolve_canonical_kid_name.
UNGUARDED_TABLES = [
    'pending_events',
    'action_items',
    'extracted_entities',
    'child_history',
    'class_life_history',
]

# For contrast — already resolver-protected post-Phase-2A. Any fragmentation
# here is legacy data and shouldn't grow.
GUARDED_TABLES = ['kid_profiles']

ALL_TABLES = UNGUARDED_TABLES + GUARDED_TABLES

# Generic attributions that aren't kid identities. Excluded from variant
# counts because they're correct outputs of the routing layers, not
# fragmentation.
SENTINELS = ('family', 'both', 'unknown', '')

TOP_N = 10


if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, 'scratch')
OUT_PATH = os.path.join(OUT_DIR, '2026-05-12-kid-identity-fragmentation.txt')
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
print("Kid-identity fragmentation diagnostic (Ship 1 sizing)")
print(f"Generated: {datetime.utcnow().isoformat()}Z")
print(f"DB: {DB_PATH}")
print(f"Report file: {OUT_PATH}")
print("=" * 78)
print()


# ---------------------------------------------------------------------------
# Defensive: confirm each expected table exists in this DB. Skip cleanly
# if a table is missing — script must not error out mid-run.
# ---------------------------------------------------------------------------
cur.execute(
    "SELECT name FROM sqlite_master WHERE type='table' "
    "AND name NOT LIKE 'sqlite_%' ORDER BY name"
)
existing = {r['name'] for r in cur.fetchall()}
missing = [t for t in ALL_TABLES if t not in existing]
if missing:
    print(f"NOTE: skipping tables not present in this DB: {missing}")
    print()
present_tables = [t for t in ALL_TABLES if t in existing]
present_unguarded = [t for t in UNGUARDED_TABLES if t in existing]


def _variants_for(table: str, user_id: str) -> list[str]:
    """Distinct case-insensitive child_name variants for one user/table,
    excluding sentinel attributions. Original casing preserved (first
    occurrence wins per LOWER(TRIM(...)) bucket)."""
    cur.execute(
        f"""SELECT child_name
              FROM {table}
             WHERE user_id = ?
               AND child_name IS NOT NULL
               AND TRIM(child_name) != ''
               AND LOWER(TRIM(child_name)) NOT IN ('family','both','unknown')
            """,
        (user_id,),
    )
    seen: dict[str, str] = {}
    for r in cur.fetchall():
        raw = r['child_name']
        key = raw.strip().lower()
        if key and key not in seen:
            seen[key] = raw.strip()
    return list(seen.values())


# ---------------------------------------------------------------------------
# QUERY 1 — per-user totals
# ---------------------------------------------------------------------------
print("=" * 78)
print("QUERY 1 — per-user totals")
print("Columns: registered = children rows, pending = discovered_kids pending,")
print("         then distinct variant count per table. Tables in order:")
print("         " + ' / '.join(present_tables))
print("         delta = SUM(variants in unguarded tables) - registered")
print("=" * 78)
print()

cur.execute("SELECT id, email FROM users ORDER BY email")
all_users = cur.fetchall()

# Build the per-user payload once. Reused by Query 2 + Query 3.
# Shape: { user_id: {
#     'email': str,
#     'registered': int,
#     'pending': int,
#     'variants': { table_name: [str, ...] },
# } }
per_user: dict[str, dict] = {}

for u in all_users:
    uid = u['id']
    email = u['email']

    cur.execute("SELECT COUNT(*) AS c FROM children WHERE user_id = ?", (uid,))
    registered = cur.fetchone()['c']

    if 'discovered_kids' in existing:
        cur.execute(
            "SELECT COUNT(*) AS c FROM discovered_kids "
            "WHERE user_id = ? AND status = 'pending'",
            (uid,),
        )
        pending = cur.fetchone()['c']
    else:
        pending = 0

    # Skip users with no kids registered AND no pending discovery — they
    # have nothing kid-related yet and would dominate the bottom of the
    # report with all-zero rows.
    if registered == 0 and pending == 0:
        continue

    variants_by_table = {t: _variants_for(t, uid) for t in present_tables}
    per_user[uid] = {
        'email': email,
        'registered': registered,
        'pending': pending,
        'variants': variants_by_table,
    }

# Header row.
header_cols = ['email', 'registered', 'pending'] + present_tables + ['delta']
widths = {
    'email': 38,
    'registered': 10,
    'pending': 7,
    'delta': 6,
}
for t in present_tables:
    widths[t] = max(len(t), 6)


def _fmt(label: str, val: object) -> str:
    return str(val).rjust(widths[label])


print(
    f"  {'email'.ljust(widths['email'])}  "
    f"{_fmt('registered', 'reg')}  {_fmt('pending', 'pend')}  "
    + '  '.join(_fmt(t, t) for t in present_tables)
    + f"  {_fmt('delta', 'Δ')}"
)
print(
    "  " + ('-' * widths['email']) + "  "
    + ('-' * widths['registered']) + "  "
    + ('-' * widths['pending']) + "  "
    + '  '.join('-' * widths[t] for t in present_tables)
    + "  " + ('-' * widths['delta'])
)

# Order: largest aggregate delta first.
def _aggregate_delta(payload: dict) -> int:
    reg = payload['registered']
    return sum(
        max(len(payload['variants'][t]) - reg, 0)
        for t in present_unguarded
    )


ordered = sorted(
    per_user.items(),
    key=lambda kv: (_aggregate_delta(kv[1]), kv[1]['email']),
    reverse=True,
)

for uid, payload in ordered:
    reg = payload['registered']
    row_delta = _aggregate_delta(payload)
    counts = [len(payload['variants'][t]) for t in present_tables]
    flag = '  *' if row_delta > 0 else ''
    print(
        f"  {payload['email'][:widths['email']].ljust(widths['email'])}  "
        f"{_fmt('registered', reg)}  {_fmt('pending', payload['pending'])}  "
        + '  '.join(_fmt(t, c) for t, c in zip(present_tables, counts))
        + f"  {_fmt('delta', row_delta)}{flag}"
    )

print()
flagged = sum(1 for _, p in per_user.items() if _aggregate_delta(p) > 0)
print(f"  Users with positive delta in any unguarded table: {flagged} / {len(per_user)}")
print()

# ---------------------------------------------------------------------------
# QUERY 2 — top N worst per-table offenders
# ---------------------------------------------------------------------------
print("=" * 78)
print(f"QUERY 2 — top {TOP_N} worst per-table offenders")
print("For each unguarded table independently: users with the largest")
print("(variants - registered_kids) gap. Per-table view isolates which")
print("table is the loudest contributor to a user's fragmentation.")
print("=" * 78)

for t in present_unguarded:
    print()
    print(f"  --- {t} ---")
    scored = [
        (uid, p, len(p['variants'][t]) - p['registered'])
        for uid, p in per_user.items()
        if p['registered'] > 0
    ]
    scored = [s for s in scored if s[2] > 0]
    scored.sort(key=lambda x: (x[2], x[1]['email']), reverse=True)
    if not scored:
        print("    (no users with positive delta)")
        continue
    for uid, p, delta in scored[:TOP_N]:
        variants = p['variants'][t]
        # Truncate the variant list so a 30-variant outlier doesn't blow
        # up the page width. Full list comes out in Query 3 for the top
        # aggregate offenders.
        shown = variants[:6]
        suffix = '' if len(variants) <= 6 else f' (+{len(variants)-6} more)'
        print(
            f"    delta={delta:>3}  reg={p['registered']:>2}  "
            f"{p['email']:<36}  "
            f"variants={shown}{suffix}"
        )

print()

# ---------------------------------------------------------------------------
# QUERY 3 — top N worst aggregate offenders, full variant dump
# ---------------------------------------------------------------------------
print("=" * 78)
print(f"QUERY 3 — top {TOP_N} worst aggregate offenders, full variant dump")
print("For each top offender, list the registered kids and every variant")
print("appearing in each unguarded table, so each variant can be classified")
print("by eye: same-kid fragmentation vs legitimate unregistered kid.")
print("=" * 78)

top_aggregate = [
    (uid, p, _aggregate_delta(p))
    for uid, p in per_user.items()
    if _aggregate_delta(p) > 0
]
top_aggregate.sort(key=lambda x: (x[2], x[1]['email']), reverse=True)

if not top_aggregate:
    print()
    print("  (no users with positive aggregate delta — clean state)")
else:
    for uid, p, delta in top_aggregate[:TOP_N]:
        print()
        print(f"  ----- {p['email']}  (user_id={uid}, aggregate_delta={delta}) -----")

        cur.execute(
            "SELECT name, keywords FROM children WHERE user_id = ? ORDER BY name",
            (uid,),
        )
        kids = cur.fetchall()
        print(f"    registered children ({len(kids)}):")
        for k in kids:
            kws = k['keywords'] or ''
            kw_note = f"  keywords={kws}" if kws else ''
            print(f"      - {k['name']!r}{kw_note}")

        if p['pending']:
            cur.execute(
                "SELECT name FROM discovered_kids "
                "WHERE user_id = ? AND status = 'pending' ORDER BY name",
                (uid,),
            )
            pending_names = [r['name'] for r in cur.fetchall()]
            print(f"    pending discovered_kids ({p['pending']}):")
            for n in pending_names:
                print(f"      - {n!r}")

        for t in present_unguarded:
            variants = p['variants'][t]
            if not variants:
                continue
            tag = '' if len(variants) <= p['registered'] else '  [delta>0]'
            print(f"    {t} variants ({len(variants)}){tag}:")
            # Sort alphabetically — easier to eyeball "Benjamin" and
            # "Benji" sitting next to each other.
            for v in sorted(variants, key=str.lower):
                # Count rows for this exact lowercase bucket so the
                # operator can see whether a variant is one-off noise
                # or a steady-state fragmentation source.
                cur.execute(
                    f"SELECT COUNT(*) AS c FROM {t} "
                    f"WHERE user_id = ? AND LOWER(TRIM(child_name)) = ?",
                    (uid, v.strip().lower()),
                )
                cnt = cur.fetchone()['c']
                print(f"      {cnt:>5}  {v!r}")

print()
print("=" * 78)
print("END")
print("=" * 78)

report_file.close()
sys.stdout = sys.__stdout__
