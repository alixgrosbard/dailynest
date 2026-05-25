"""
One-shot announcement email to every active primary customer who hasn't been
notified yet about the household-pairing feature.

Usage:
    python scripts/send_household_announcement.py --dry-run
    python scripts/send_household_announcement.py --execute --limit 5
    python scripts/send_household_announcement.py --execute

Eligibility:
  - is_active = 1
  - household_id IS NOT NULL
  - role = 'primary'
  - household has exactly 1 active member (no partner yet)
  - partner_announcement_dismissed_at IS NULL  (acts as both the in-app dismiss
    flag AND the "already emailed" mark, so re-runs don't double-send)

The script marks each sent user with partner_announcement_dismissed_at so
re-running the script doesn't double-send.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from email_service import send_household_announcement


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true',
                        help='List eligible users without sending')
    parser.add_argument('--execute', action='store_true',
                        help='Actually send emails (mutually exclusive with --dry-run)')
    parser.add_argument('--limit', type=int, default=None,
                        help='Cap the number of sends (useful for canary runs)')
    args = parser.parse_args()
    if not args.dry_run and not args.execute:
        print("specify --dry-run or --execute")
        sys.exit(1)

    db = Database()
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT u.id, u.email, u.display_name, u.household_id
              FROM users u
              JOIN households h ON h.id = u.household_id
             WHERE u.is_active = 1
               AND u.household_id IS NOT NULL
               AND (u.role = 'primary' OR u.role IS NULL)
               AND u.partner_announcement_dismissed_at IS NULL
               AND (SELECT COUNT(*) FROM users
                     WHERE household_id = u.household_id
                       AND (is_active IS NULL OR is_active = 1)) = 1
             ORDER BY u.created_at ASC
        """).fetchall()

    if args.limit:
        rows = rows[:args.limit]
    mode = '[DRY-RUN]' if args.dry_run else '[EXECUTE]'
    print(f"{mode} {len(rows)} users to notify.")

    sent = 0
    for r in rows:
        user = dict(r)
        hh = db.fetch_household(user['household_id'])
        tier = (hh.get('billing_tier') if hh else 'unknown')
        print(f"  -> {user['email']} ({tier})")
        if args.execute:
            try:
                send_household_announcement(user, hh)
                from datetime import datetime
                db.update_user(
                    user['id'],
                    partner_announcement_dismissed_at=datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
                )
                sent += 1
            except Exception as e:
                print(f"     ERROR: {e}")
            time.sleep(0.3)  # gentle rate limit (Resend is permissive)

    print(f"\nDone. Sent: {sent}/{len(rows)}")


if __name__ == '__main__':
    main()
