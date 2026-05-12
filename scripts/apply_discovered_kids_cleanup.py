"""Apply the discovered_kids cleanup sweep.

Mutating companion to scripts/dryrun_discovered_kids_cleanup.py
(commit 48d5da9). Re-runs the same first-token algorithm against the
live DB, asserts the result matches the dryrun's expected counts (21
rows across 10 users), then opens a transaction, flips status from
'pending' to 'added' on those rows, and stops for manual confirmation
before COMMIT or ROLLBACK.

Why 'added' not 'dismissed': preserves the data trail. These are real
kids who happen to already be registered in children — not suggestions
the user actively rejected. 'added' reflects "we matched this back to
an existing child."

Idempotent: status='added' rows are already filtered out of future
discovery (database.py:1696 / database.py:1782-1786). Re-running the
script does nothing.

Hard-stop conditions (abort BEFORE any write):
  - Computed flip count != --expected-count (default 21)
  - Distinct user count != --expected-users (default 10)
Either suggests data drift between dryrun and apply. Operator must
re-run dryrun, decide whether the new state is correct, and either
override the expected counts on the CLI or stop and investigate.

Usage on Render shell:

    cd /opt/render/project/src
    python3 scripts/apply_discovered_kids_cleanup.py

Optional flags:
  --expected-count N    Override the hard-stop on flip count (default 21)
  --expected-users  N   Override the hard-stop on distinct users (default 10)
  --yes                 Skip the interactive COMMIT/ROLLBACK prompt and
                        commit if all checks pass. For CI / scripted runs.
                        Do NOT use during the first production apply.

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

EXPECTED_FLIP_COUNT = 21
EXPECTED_DISTINCT_USERS = 10


def first_token(name: str) -> str:
    """First whitespace-delimited word, lowercased and trimmed.
    Matches scripts/dryrun_discovered_kids_cleanup.py exactly."""
    if not name:
        return ''
    parts = name.strip().split()
    return parts[0].lower() if parts else ''


def compute_flips(conn: sqlite3.Connection) -> list:
    """Return list of dicts describing each pending discovered_kids row
    that the cleanup sweep would flip. Same algorithm as the dryrun:
    first-token match against any children row in the same household.

    Each dict: {id, user_id, email, suggested, first_token,
                mention_count, matched_children: [(name, first_token), ...]}
    """
    cur = conn.cursor()
    cur.execute(
        """SELECT user_id, name FROM children
           WHERE name IS NOT NULL AND TRIM(name) != ''"""
    )
    children_by_user = defaultdict(list)
    for row in cur.fetchall():
        name = (row['name'] or '').strip()
        if not name:
            continue
        children_by_user[row['user_id']].append((name, first_token(name)))

    cur.execute(
        """SELECT d.id, d.user_id, d.name, d.mention_count, u.email
           FROM discovered_kids d
           JOIN users u ON u.id = d.user_id
           WHERE d.status = 'pending'
             AND d.name IS NOT NULL AND TRIM(d.name) != ''
           ORDER BY u.email, d.mention_count DESC"""
    )
    flips = []
    for r in cur.fetchall():
        sug_name = (r['name'] or '').strip()
        sug_token = first_token(sug_name)
        matches = [(child_name, child_token)
                   for (child_name, child_token) in children_by_user.get(r['user_id'], [])
                   if child_token and child_token == sug_token]
        if matches:
            flips.append({
                'id': r['id'],
                'user_id': r['user_id'],
                'email': r['email'],
                'suggested': sug_name,
                'first_token': sug_token,
                'mention_count': r['mention_count'],
                'matched_children': matches,
            })
    return flips


def print_preflight(flips: list) -> None:
    print("=" * 78)
    print("PRE-FLIGHT")
    print("=" * 78)
    print(f"  Computed flips:            {len(flips)}")
    print(f"  Distinct users affected:   {len({f['email'] for f in flips})}")
    print()
    by_email = defaultdict(list)
    for f in flips:
        by_email[f['email']].append(f)
    for email in sorted(by_email.keys()):
        rows = by_email[email]
        print(f"  {email}  ({len(rows)} row{'s' if len(rows) != 1 else ''})")
        for f in rows:
            matched = ', '.join(name for name, _ in f['matched_children'])
            print(f"    [{f['first_token']:<14}]  "
                  f"{f['suggested']!r:<28}  mc={f['mention_count']:<3}  "
                  f"-> matches child: {matched}")
        print()


def hard_stop_check(flips: list, expected_count: int, expected_users: int) -> None:
    """Abort BEFORE opening the transaction if computed counts don't
    match what the dryrun produced. Exit code 1 on mismatch; the operator
    re-runs the dryrun, reconciles, and either overrides the counts via
    CLI flags or stops to investigate."""
    actual_count = len(flips)
    actual_users = len({f['email'] for f in flips})
    if actual_count != expected_count or actual_users != expected_users:
        print("=" * 78)
        print("STOP — counts deviate from dryrun expectation")
        print("=" * 78)
        print(f"  Flips:  expected={expected_count}  actual={actual_count}")
        print(f"  Users:  expected={expected_users}  actual={actual_users}")
        print()
        print("Aborting BEFORE any write. Re-run scripts/dryrun_discovered_kids_cleanup.py")
        print("first. If the new counts are correct, re-invoke this script with:")
        print(f"  --expected-count {actual_count} --expected-users {actual_users}")
        sys.exit(1)


def apply_and_verify(conn: sqlite3.Connection, flips: list) -> dict:
    """Run the UPDATE inside an explicit transaction. Returns a dict
    of verification numbers the operator inspects before deciding
    COMMIT vs ROLLBACK. Caller controls commit/rollback — this function
    intentionally does neither."""
    target_ids = [f['id'] for f in flips]
    cur = conn.cursor()
    cur.execute('BEGIN IMMEDIATE')
    placeholders = ','.join('?' for _ in target_ids)

    cur.execute(
        f"UPDATE discovered_kids SET status = 'added' "
        f"WHERE id IN ({placeholders}) AND status = 'pending'",
        target_ids,
    )
    rowcount = cur.rowcount

    cur.execute(
        f"SELECT id, status, user_id FROM discovered_kids "
        f"WHERE id IN ({placeholders})",
        target_ids,
    )
    rows = cur.fetchall()
    statuses = {row['status'] for row in rows}
    distinct_users_after = len({row['user_id'] for row in rows})

    cur.execute(
        f"SELECT COUNT(*) AS c FROM discovered_kids "
        f"WHERE id NOT IN ({placeholders}) AND status = 'added'",
        target_ids,
    )
    rows_outside_added = cur.fetchone()['c']

    return {
        'updated_rowcount': rowcount,
        'rows_returned_by_verification': len(rows),
        'distinct_status_set': statuses,
        'distinct_users_after': distinct_users_after,
        'unrelated_added_rows': rows_outside_added,
    }


def print_verification(verification: dict, flips: list) -> bool:
    """Returns True if every check passed."""
    print("=" * 78)
    print("VERIFICATION (transaction OPEN, not yet committed)")
    print("=" * 78)
    expected_count = len(flips)
    expected_users = len({f['email'] for f in flips})

    checks = [
        ('UPDATE rowcount matches expected',
         verification['updated_rowcount'] == expected_count,
         f"{verification['updated_rowcount']} (expected {expected_count})"),
        ('Verification SELECT returned all target rows',
         verification['rows_returned_by_verification'] == expected_count,
         f"{verification['rows_returned_by_verification']} of {expected_count}"),
        ("All flipped rows now status='added'",
         verification['distinct_status_set'] == {'added'},
         f"status set: {verification['distinct_status_set']}"),
        ('Distinct user count matches preflight',
         verification['distinct_users_after'] == expected_users,
         f"{verification['distinct_users_after']} (expected {expected_users})"),
    ]
    all_pass = True
    for label, ok, detail in checks:
        marker = 'PASS' if ok else 'FAIL'
        print(f"  [{marker}]  {label}: {detail}")
        if not ok:
            all_pass = False

    print()
    print(f"  Note: pre-existing 'added' rows outside our target set: "
          f"{verification['unrelated_added_rows']} (informational; expected to match "
          f"prior add_child auto-dismiss writes — non-zero is normal)")
    print()
    return all_pass


def main():
    if not os.path.exists(DB_PATH):
        raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--expected-count', type=int, default=EXPECTED_FLIP_COUNT,
                        help=f'Hard-stop if computed flip count differs (default {EXPECTED_FLIP_COUNT})')
    parser.add_argument('--expected-users', type=int, default=EXPECTED_DISTINCT_USERS,
                        help=f'Hard-stop if distinct user count differs (default {EXPECTED_DISTINCT_USERS})')
    parser.add_argument('--yes', action='store_true',
                        help='Skip interactive prompt; commit on all checks pass. CI ONLY.')
    args = parser.parse_args()

    print(f"Apply discovered_kids cleanup sweep")
    print(f"Generated: {datetime.utcnow().isoformat()}Z")
    print(f"DB: {DB_PATH}")
    print(f"Expected: {args.expected_count} flips across {args.expected_users} users")
    print()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    flips = compute_flips(conn)
    print_preflight(flips)
    hard_stop_check(flips, args.expected_count, args.expected_users)

    verification = apply_and_verify(conn, flips)
    all_pass = print_verification(verification, flips)

    if not all_pass:
        print("=" * 78)
        print("VERIFICATION FAILED — automatically ROLLING BACK")
        print("=" * 78)
        conn.rollback()
        conn.close()
        sys.exit(2)

    if args.yes:
        conn.commit()
        conn.close()
        print("=" * 78)
        print("COMMITTED (--yes flag was set; all verifications passed)")
        print("=" * 78)
        return

    print("=" * 78)
    print("All verifications passed. Transaction is OPEN, awaiting decision.")
    print("=" * 78)
    print()
    print("Type COMMIT to apply, ROLLBACK (or anything else) to undo:")
    try:
        ans = input('> ').strip().upper()
    except EOFError:
        ans = ''

    if ans == 'COMMIT':
        conn.commit()
        print()
        print("COMMITTED.")
    else:
        conn.rollback()
        print()
        print(f"ROLLED BACK (you typed: {ans!r}).")
    conn.close()


if __name__ == '__main__':
    main()
