"""
Dry-run the household migration against a copy of the prod SQLite database.

Usage:
    1. Download /var/data/dailynest.db from Render into /tmp/dailynest-prod.db
    2. python scripts/dryrun_household_migration.py /tmp/dailynest-prod.db

The script:
  - Copies the snapshot to /tmp/dailynest-migration-test.db (never touches the source)
  - Runs Database._init_db() against the copy (triggers migrations + backfill)
  - Asserts every user has a household_id
  - Asserts every state-table row has a household_id where user_id is set
  - Prints summary counts
"""

import shutil
import sqlite3
import sys
import os

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database


def main():
    if len(sys.argv) != 2:
        print("usage: python scripts/dryrun_household_migration.py <path-to-snapshot.db>")
        sys.exit(1)

    src = sys.argv[1]
    if not os.path.exists(src):
        print(f"snapshot not found: {src}")
        sys.exit(1)

    dst = "/tmp/dailynest-migration-test.db"
    shutil.copy(src, dst)
    print(f"Copied snapshot to {dst}")

    db = Database(db_path=dst)
    print("Migration + backfill ran successfully.")

    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        n_users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()['c']
        n_users_missing = conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE household_id IS NULL"
        ).fetchone()['c']
        n_households = conn.execute("SELECT COUNT(*) AS c FROM households").fetchone()['c']

        print(f"Users: {n_users}  (missing household_id: {n_users_missing})")
        print(f"Households: {n_households}")

        assert n_users_missing == 0, "Migration left some users without a household_id"
        assert n_households == n_users, "Expected one household per user after backfill"

        # Spot-check state tables
        for table in ['children', 'pending_events', 'action_items', 'digest_recipients']:
            total = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()['c']
            missing = conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE household_id IS NULL AND user_id IS NOT NULL"
            ).fetchone()['c']
            print(f"  {table}: total={total}, missing_household_id (with user_id)={missing}")
            assert missing == 0, f"{table} has rows with user_id but no household_id"

    print("\nDry-run OK — migration is safe.")


if __name__ == "__main__":
    main()
