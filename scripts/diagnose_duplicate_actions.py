"""Read-only diagnostic for duplicate action items in a user's digest.

Shows every action item with deadline == today (UTC) for a given email,
grouped by source_email_id, with source_subject and child_name. Useful
for figuring out whether duplicates are coming from:
  - One email producing multiple items (item_type variance), or
  - Multiple emails about the same real-world task (cross-email dup)

The latter is what Part B of the duplicate-actions fix would target.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/diagnose_duplicate_actions.py user@example.com

Defaults to DATABASE_PATH=data/dailynest.db for local smoke testing.

Strictly read-only — opens the SQLite file in immutable URI mode so
even an accidental write would fail.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime, timedelta


def open_db_readonly(path: str) -> sqlite3.Connection:
    uri = f"file:{path}?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: diagnose_duplicate_actions.py <user_email> [yyyy-mm-dd]", file=sys.stderr)
        return 2
    user_email = sys.argv[1].strip().lower()
    target_date = sys.argv[2].strip() if len(sys.argv) >= 3 else datetime.now().strftime('%Y-%m-%d')

    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found at {db_path}", file=sys.stderr)
        return 2

    conn = open_db_readonly(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("SELECT id, email FROM users WHERE LOWER(email) = ?", (user_email,))
    user = cur.fetchone()
    if not user:
        print(f"No user found with email {user_email}", file=sys.stderr)
        return 1
    user_id = user['id']
    print(f"User: {user_email}  ({user_id})")
    print(f"Target deadline date: {target_date}\n")

    cur.execute(
        """
        SELECT item_id, task, child_name, source_email_id, source_subject,
               item_type, deadline, done, dismissed_at, created_at
        FROM action_items
        WHERE user_id = ?
          AND substr(deadline, 1, 10) = ?
        ORDER BY created_at
        """,
        (user_id, target_date),
    )
    rows = [dict(r) for r in cur.fetchall()]

    if not rows:
        print(f"No action items for {user_email} with deadline {target_date}.")
        return 0

    print(f"Found {len(rows)} action item(s) for that date:\n")

    by_email = {}
    for r in rows:
        by_email.setdefault(r['source_email_id'] or '<no source>', []).append(r)

    print(f"--- Grouped by source_email_id ({len(by_email)} distinct source email IDs) ---\n")
    for sid, items in by_email.items():
        print(f"source_email_id: {sid}")
        for it in items:
            subj = (it.get('source_subject') or '')[:60]
            task = (it.get('task') or '')[:70]
            kid = it.get('child_name') or '<none>'
            done = ' [DONE]' if it.get('done') else ''
            dism = ' [DISMISSED]' if it.get('dismissed_at') else ''
            itype = it.get('item_type') or 'action'
            print(f"  - [{itype}] kid={kid!r:20} task={task!r}{done}{dism}")
            print(f"      subject={subj!r}")
            print(f"      created_at={it.get('created_at')}")
        print()

    print("--- Grouped by source_subject ---\n")
    by_subj = {}
    for r in rows:
        s = (r.get('source_subject') or '<no subject>').strip()
        by_subj.setdefault(s, []).append(r)
    for subj, items in by_subj.items():
        if len(items) <= 1:
            continue
        print(f"subject: {subj!r}   ({len(items)} items)")
        for it in items:
            task = (it.get('task') or '')[:70]
            kid = it.get('child_name') or '<none>'
            print(f"  - kid={kid!r:20} task={task!r}")
        print()

    return 0


if __name__ == '__main__':
    sys.exit(main())
