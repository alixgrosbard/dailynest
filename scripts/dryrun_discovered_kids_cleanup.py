"""Dry-run for the discovered_kids cleanup sweep.

Walks every pending discovered_kids row, computes the suggestion's first
token (lowercased first whitespace-delimited word), and looks for a
children row in the same household whose name shares that first token.
Match → would_dismiss (status flip 'pending' -> 'added' when applied).
No match → keep.

Why first-token only (no substring fallback): within one household, two
real kids sharing a first name token is vanishingly rare. The risky
false-merge cases (Jay/Jayden, Maddie/Madison, Charlie/Charlotte) all
have distinct first tokens and never trigger. First-token captures every
known affected row in tonight's Query C output (Vivienne Davis -> Vivienne,
Bodie Pennington -> Bodie, the Sawyer/Sawyer Fleck bidirectionals, etc).

Read-only against the SQLite file. Opens with mode=ro&immutable=1 so any
accidental write attempt fails.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/dryrun_discovered_kids_cleanup.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.

Output:
  - Stdout: per-row decision lines + summary counts.
  - File: scratch/2026-05-12-cleanup-dryrun.txt (identical content).
"""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

# Resolve repo root (parent of scripts/) so the output file lands in
# scratch/ regardless of cwd.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(REPO_ROOT, 'scratch')
OUT_PATH = os.path.join(OUT_DIR, '2026-05-12-cleanup-dryrun.txt')
os.makedirs(OUT_DIR, exist_ok=True)


def first_token(name: str) -> str:
    """First whitespace-delimited word, lowercased and trimmed.
    Empty string for empty/whitespace input."""
    if not name:
        return ''
    parts = name.strip().split()
    return parts[0].lower() if parts else ''


# Tee writer: every print() lands in stdout AND in the report file.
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
print("Dry-run: discovered_kids cleanup sweep")
print(f"Generated: {datetime.utcnow().isoformat()}Z")
print(f"DB: {DB_PATH}")
print(f"Report file: {OUT_PATH}")
print("=" * 78)
print()
print("Algorithm (per pending discovered_kids row for user U):")
print("  1. Compute suggestion_first_token = first whitespace word, lowercased.")
print("  2. For each child in U.children, compute child_first_token.")
print("  3. If any child shares the first_token  ->  would_dismiss")
print("     (status flip 'pending' -> 'added' when applied).")
print("  4. Else  ->  keep.")
print()

# Build per-user index of children first-tokens once. Cheaper than a
# JOIN per row, and keeps the decision logic in plain Python where the
# match_type breakdown is easy to read.
cur.execute(
    """SELECT user_id, name FROM children
       WHERE name IS NOT NULL AND TRIM(name) != ''"""
)
children_by_user = defaultdict(list)  # user_id -> [(name, first_token), ...]
for row in cur.fetchall():
    name = (row['name'] or '').strip()
    if not name:
        continue
    children_by_user[row['user_id']].append((name, first_token(name)))

# Pull every pending suggestion + email for context.
cur.execute(
    """SELECT d.id, d.user_id, d.name, d.mention_count,
              d.first_seen, d.last_seen, u.email
       FROM discovered_kids d
       JOIN users u ON u.id = d.user_id
       WHERE d.status = 'pending'
         AND d.name IS NOT NULL AND TRIM(d.name) != ''
       ORDER BY u.email, d.mention_count DESC"""
)
pending_rows = cur.fetchall()

would_dismiss = []  # list of decision dicts
keep = []           # list of decision dicts

for r in pending_rows:
    sug_name = (r['name'] or '').strip()
    sug_token = first_token(sug_name)
    user_children = children_by_user.get(r['user_id'], [])
    matches = [(child_name, child_token)
               for (child_name, child_token) in user_children
               if child_token and child_token == sug_token]
    decision = {
        'id': r['id'],
        'email': r['email'],
        'suggested': sug_name,
        'first_token': sug_token,
        'mention_count': r['mention_count'],
        'first_seen': r['first_seen'],
        'last_seen': r['last_seen'],
        'matched_children': matches,
    }
    if matches:
        would_dismiss.append(decision)
    else:
        keep.append(decision)

# Per-user breakdown for the would_dismiss bucket.
print("=" * 78)
print(f"WOULD_DISMISS  ({len(would_dismiss)} rows)")
print("=" * 78)
if not would_dismiss:
    print("(none)")
else:
    by_email = defaultdict(list)
    for d in would_dismiss:
        by_email[d['email']].append(d)
    for email in sorted(by_email.keys()):
        rows = by_email[email]
        print()
        print(f"  {email}  ({len(rows)} row{'s' if len(rows) != 1 else ''})")
        for d in rows:
            matched_str = ', '.join(name for name, _ in d['matched_children'])
            print(f"    [{d['first_token']:<14}]  "
                  f"{d['suggested']!r:<28}  mc={d['mention_count']:<3}  "
                  f"first_seen={d['first_seen']}  "
                  f"-> matches child: {matched_str}")

print()
print("=" * 78)
print(f"KEEP  ({len(keep)} rows)")
print("=" * 78)
if not keep:
    print("(none)")
else:
    by_email = defaultdict(list)
    for d in keep:
        by_email[d['email']].append(d)
    for email in sorted(by_email.keys()):
        rows = by_email[email]
        print()
        print(f"  {email}  ({len(rows)} row{'s' if len(rows) != 1 else ''})")
        for d in rows:
            print(f"    [{d['first_token']:<14}]  "
                  f"{d['suggested']!r:<28}  mc={d['mention_count']:<3}  "
                  f"first_seen={d['first_seen']}")

print()
print("=" * 78)
print("SUMMARY")
print("=" * 78)
print(f"  Pending discovered_kids rows total:  {len(pending_rows)}")
print(f"  Would dismiss (first-token match):   {len(would_dismiss)}")
print(f"  Keep (no match):                     {len(keep)}")
print(f"  Distinct users with would_dismiss:   "
      f"{len({d['email'] for d in would_dismiss})}")
print()
print("Expected against tonight's Query C: ~31 would_dismiss")
print("(Query C found 33; Samantha Rappaport's 2 rows already cleaned "
      "manually before this run.)")
print()
print("Sharp deviation from expected -> stop and reconcile before shipping "
      "the apply version.")
print("=" * 78)

report_file.close()
sys.stdout = sys.__stdout__
