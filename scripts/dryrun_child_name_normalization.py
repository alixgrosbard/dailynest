"""Dry-run report for the parser's last-name normalization step.

For each user in the database, finds pending_events rows where child_name
starts with a registered kid first name (case-insensitive, word-boundary
aware) but is NOT identical to that registered first name. These are the
rows the new _normalize_child_to_registered_kid step in claude_parser.py
would collapse to the registered form on future writes.

The script is read-only. Open in immutable URI mode so even an accidental
write would fail. It does NOT modify pending_events; per the migration
plan, existing rows are left to age out via the 30-day cleanup in main.py.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/dryrun_child_name_normalization.py

If DATABASE_PATH is unset, falls back to data/dailynest.db in the repo
(useful for local smoke testing).
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from collections import defaultdict


def open_db_readonly(path: str) -> sqlite3.Connection:
    uri = f"file:{path}?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def main() -> int:
    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found at {db_path}", file=sys.stderr)
        return 2

    conn = open_db_readonly(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute("SELECT id, email FROM users ORDER BY email")
    users = cur.fetchall()

    total_rows_would_normalize = 0
    total_rows_ambiguous = 0
    affected_users = 0

    for u in users:
        user_id = u["id"]
        user_email = u["email"]

        cur.execute(
            "SELECT name FROM children WHERE user_id = ? AND name IS NOT NULL AND TRIM(name) != ''",
            (user_id,),
        )
        registered = [r["name"].strip() for r in cur.fetchall() if r["name"]]
        if not registered:
            continue

        registered_map = {n.lower(): n for n in registered}
        patterns = {
            low: re.compile(r"^" + re.escape(low) + r"\b", re.IGNORECASE)
            for low in registered_map
        }

        cur.execute(
            """
            SELECT child_name, COUNT(*) AS n
            FROM pending_events
            WHERE user_id = ?
              AND child_name IS NOT NULL
              AND TRIM(child_name) != ''
            GROUP BY child_name
            """,
            (user_id,),
        )

        by_target = defaultdict(int)
        ambiguous = []

        for row in cur.fetchall():
            cn = (row["child_name"] or "").strip()
            cn_lower = cn.lower()
            if not cn or cn_lower in {"family", "both", "unknown"}:
                continue
            # Skip exact matches: those are already in the canonical form.
            if cn_lower in registered_map:
                continue
            matches = [low for low, pat in patterns.items() if pat.match(cn)]
            if len(matches) == 1:
                target = registered_map[matches[0]]
                by_target[(cn, target)] += row["n"]
            elif len(matches) > 1:
                ambiguous.append((cn, [registered_map[m] for m in matches], row["n"]))

        if not by_target and not ambiguous:
            continue

        affected_users += 1
        print(f"\n== {user_email} (user_id={user_id}) ==")
        print(f"   registered kids: {registered}")

        if by_target:
            for (cn, target), n in sorted(by_target.items(), key=lambda x: (-x[1], x[0][0])):
                total_rows_would_normalize += n
                print(f"   would normalize: {cn!r:35s} -> {target!r:15s}  rows={n}")

        if ambiguous:
            for cn, targets, n in ambiguous:
                total_rows_ambiguous += n
                print(f"   AMBIGUOUS (leave as-is): {cn!r}  matches={targets}  rows={n}")

    print("\n" + "=" * 60)
    print(f"Summary: {affected_users} user(s) with normalizable child_name rows")
    print(f"Rows that would be normalized: {total_rows_would_normalize}")
    print(f"Rows that would be left ambiguous: {total_rows_ambiguous}")
    print(f"Note: this script does NOT modify pending_events. The normalization")
    print(f"runs only on future parser writes; existing rows age out via the")
    print(f"30-day cleanup in main.py.")

    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
