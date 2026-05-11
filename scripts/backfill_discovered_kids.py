#!/usr/bin/env python3
"""backfill_discovered_kids.py

One-shot backfill that creates pending discovered_kids rows for every
kid-shaped name sitting in pending_events but missing from the
discovered_kids table.

Context: Discovery Path 3 (historical pending_events) previously only
ran when at least one kid email arrived in the last 24h (main.py:144
short-circuit) AND lived inside a single try/except that swallowed
errors from Paths 1 and 2 silently (main.py:208 / 352). As a result,
some users have names in pending_events that never got promoted to
discovered_kids. The clearest example is Zach Rousou's son Andreas:
10 PDF-uploaded events tagged "Andreas", zero discovered_kids rows in
any status. With the runtime fixes shipped alongside this script,
Path 3 will catch new cases going forward; this script catches the
historical ones.

What it does, per user:
  1. Collect distinct child_name values from pending_events, excluding
     the stoplist (Family / Both / Unknown variants and empty/null).
  2. Skip any name that case-insensitively shares a whole word with a
     registered kid's name (matches list_pending_discovered_kids logic).
  3. Skip any name that already has a discovered_kids row in any status
     (pending / dismissed / added). We do NOT reopen dismissed rows.
  4. Skip names with mention_count < 3 in pending_events. A name with
     1-2 events is below the evidence floor for backfill — let normal
     runtime discovery handle those when they accrue more mentions.
  5. For each remaining name, create a pending discovered_kids row with
     mention_count set to the actual pending_events count.

Read-only by default. Pass --execute to write rows.

Usage on Render shell:
  cd /opt/render/project/src
  python3 scripts/backfill_discovered_kids.py             # dry-run
  python3 scripts/backfill_discovered_kids.py --execute   # write

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.
"""

import argparse
import os
import sqlite3
import sys
import uuid
from collections import defaultdict

# Make sure we can import sibling modules when run from any cwd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


STOPLIST = {'family', 'both', 'unknown', ''}
MIN_MENTIONS = 3


def open_db(path: str, read_only: bool):
    """Open the SQLite file. read_only uses URI mode so writes fail loudly."""
    if read_only:
        uri = f"file:{path}?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def collect_user_plan(conn, user_id: str):
    """Return list of (name, mention_count) tuples that should be backfilled
    for this user. Empty list if nothing to do.

    Filters:
    - stoplist
    - word-intersection match against any registered kid name
    - any existing discovered_kids row (any status)
    - mention_count below MIN_MENTIONS
    """
    cur = conn.cursor()

    # Registered kid name word-sets, case-lowered.
    cur.execute("SELECT name FROM children WHERE user_id = ?", (user_id,))
    registered_word_sets = []
    for row in cur.fetchall():
        n = (row['name'] or '').strip().lower()
        if n:
            registered_word_sets.append(set(n.split()))

    # All names that already exist in discovered_kids, any status.
    cur.execute(
        "SELECT LOWER(TRIM(name)) AS n FROM discovered_kids WHERE user_id = ?",
        (user_id,),
    )
    existing_discovered = {row['n'] for row in cur.fetchall() if row['n']}

    # Distinct names + counts from pending_events, with stoplist applied.
    cur.execute(
        """SELECT TRIM(child_name) AS name,
                  COUNT(*)         AS cnt
           FROM pending_events
           WHERE user_id = ?
             AND child_name IS NOT NULL
             AND TRIM(child_name) != ''
             AND LOWER(TRIM(child_name)) NOT IN ('family','both','unknown')
           GROUP BY TRIM(child_name)""",
        (user_id,),
    )

    plan = []
    for row in cur.fetchall():
        name = (row['name'] or '').strip()
        cnt = int(row['cnt'] or 0)
        if not name:
            continue
        name_lower = name.lower()
        if name_lower in STOPLIST:
            continue
        if cnt < MIN_MENTIONS:
            continue
        if name_lower in existing_discovered:
            continue
        # Word-intersection with any registered name.
        name_words = set(name_lower.split())
        if any(reg_words & name_words for reg_words in registered_word_sets):
            continue
        plan.append((name, cnt))

    # Sort by descending count for readable output
    plan.sort(key=lambda x: (-x[1], x[0].lower()))
    return plan


def insert_pending_row(conn, user_id: str, name: str, mention_count: int):
    """Write a single pending discovered_kids row. Sets mention_count to
    the real pending_events count. Uses INSERT, not UPSERT — the caller
    already verified no row exists for (user_id, name).
    """
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO discovered_kids
              (id, user_id, name, inferred_school, mention_count, sample_subjects)
           VALUES (?, ?, ?, NULL, ?, NULL)""",
        (str(uuid.uuid4()), user_id, name, int(mention_count)),
    )


def main():
    parser = argparse.ArgumentParser(
        description="Backfill discovered_kids rows from pending_events.")
    parser.add_argument('--execute', action='store_true',
                         help='Actually write rows. Default is dry-run.')
    args = parser.parse_args()

    db_path = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')
    if not os.path.exists(db_path):
        raise SystemExit(
            f"DB not found at {db_path}. Set DATABASE_PATH to override.")

    mode = 'EXECUTE' if args.execute else 'DRY-RUN'
    print(f"backfill_discovered_kids.py — {mode}")
    print(f"DB: {db_path}")
    print(f"Floor: mention_count >= {MIN_MENTIONS}")
    print('-' * 64)

    conn = open_db(db_path, read_only=not args.execute)
    cur = conn.cursor()

    # Active users only — anything where we'd actually surface discovery.
    cur.execute("SELECT id, email FROM users ORDER BY email")
    users = [(row['id'], row['email'] or '') for row in cur.fetchall()]
    print(f"Scanning {len(users)} user(s)\n")

    per_user_plan = []
    grand_total = 0
    for user_id, email in users:
        plan = collect_user_plan(conn, user_id)
        if not plan:
            continue
        per_user_plan.append((user_id, email, plan))
        grand_total += len(plan)

    if not per_user_plan:
        print("Nothing to backfill. All historical pending_events names are "
              "already represented in discovered_kids.")
        conn.close()
        return

    for user_id, email, plan in per_user_plan:
        print(f"{email}  ({user_id[:8]}…)  +{len(plan)} row(s)")
        for name, cnt in plan:
            print(f"    {name:<32}  mentions={cnt}")

    print('-' * 64)
    print(f"Users affected: {len(per_user_plan)}")
    print(f"Rows to create: {grand_total}")

    if not args.execute:
        print("\nDry-run only. Re-run with --execute to write rows.")
        conn.close()
        return

    # Write phase. One transaction per user keeps any single bad row
    # from rolling back everyone else.
    written = 0
    failed = []
    for user_id, email, plan in per_user_plan:
        try:
            for name, cnt in plan:
                insert_pending_row(conn, user_id, name, cnt)
                written += 1
            conn.commit()
        except Exception as e:
            conn.rollback()
            failed.append((email, str(e)))
            print(f"  ! {email}: rollback ({e})")

    print(f"\nWrote {written} row(s).")
    if failed:
        print(f"Failed users: {len(failed)}")
        for email, err in failed:
            print(f"  {email}: {err}")
    conn.close()


if __name__ == '__main__':
    main()
