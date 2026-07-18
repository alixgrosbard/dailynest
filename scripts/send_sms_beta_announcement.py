"""
One-shot 'Join the SMS Beta' announcement to every active customer.

DOES NOT SEND without --execute. Founder go required (Alix, 2026-07-18:
"don't send until I say so").

Usage:
    python scripts/send_sms_beta_announcement.py --dry-run
    python scripts/send_sms_beta_announcement.py --execute --limit 2   # canary
    python scripts/send_sms_beta_announcement.py --execute

Eligibility:
  - is_active = 1
  - onboarding_complete = 1 (never market to half-signed-up accounts;
    the rescue funnel owns those)
  - sms_beta_announce_sent_at IS NULL (dedupe mark; re-runs never
    double-send)

Pre-send checklist (verify before --execute):
  1. SMS_ENABLED=1 and SMS_MOMENTS_ENABLED=1 in Render (beta is live).
  2. TODO_SURFACE=1 in Render (email claims the to-do list fleet-wide).
  3. Dashboard shows the 'Text reminders (Beta)' + 'Vacation pause' pills
     (deployed with the same change that added this script).
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from email_service import (build_sms_beta_announcement_html,
                           send_email, SMS_BETA_SUBJECT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true',
                        help='List eligible users without sending')
    parser.add_argument('--execute', action='store_true',
                        help='Actually send emails')
    parser.add_argument('--limit', type=int, default=None,
                        help='Cap the number of sends (canary runs)')
    args = parser.parse_args()
    if not args.dry_run and not args.execute:
        print("specify --dry-run or --execute")
        sys.exit(1)

    db = Database()
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT id, email, display_name
              FROM users
             WHERE is_active = 1
               AND onboarding_complete = 1
               AND sms_beta_announce_sent_at IS NULL
             ORDER BY created_at
        """).fetchall()
    users = [dict(r) for r in rows]
    if args.limit:
        users = users[:args.limit]

    print(f"{len(users)} eligible user(s)")
    for u in users:
        print(f"  {u['email']}")
    if args.dry_run:
        print("dry run: nothing sent")
        return

    sent = failed = 0
    for u in users:
        try:
            html = build_sms_beta_announcement_html(u)
            send_email(to=u['email'], subject=SMS_BETA_SUBJECT,
                       html_body=html)
            with db._connection() as conn:
                conn.execute(
                    "UPDATE users SET sms_beta_announce_sent_at = "
                    "CURRENT_TIMESTAMP WHERE id = ?", (u['id'],))
            sent += 1
            print(f"sent: {u['email']}")
            time.sleep(0.3)   # stay under Resend's ~5 req/s cap
        except Exception as e:                        # noqa: BLE001
            failed += 1
            print(f"FAILED: {u['email']}: {e}")

    print(f"done: {sent} sent, {failed} failed")


if __name__ == '__main__':
    main()
