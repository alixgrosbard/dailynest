#!/usr/bin/env python3
"""backfill_phase1_scans.py

Sequential 30-day initial-scan backfill for the 30 active onboarded
users who did NOT already have a post-Phase-1 scan. Each scan runs the
scanner with the new classification logic deployed in commit bd40750
(May 9 2026): broadened keywords, school-token tier, AI prompt context,
90-day skip-binding TTL, reordered tiers.

Why this script exists: when Phase 1 deployed, every user's existing
processed_emails reflected old classification. Their next scheduled
daily scan would gradually catch up over a 24-hour window. This script
catches everyone up immediately by running a 30-day deep scan per user.

Why bypass the HTTP layer: gunicorn enforces a 240s per-request
timeout. Some users (Emily Silnicki seen tonight) have inboxes too
large to scan inside that window. Async HTTP mode hands the work to a
background thread, but if that worker is recycled mid-scan the row
stays stuck in 'running' forever. Running the scan directly in this
Python process from a Render shell sidesteps both problems: no HTTP
timeout, no worker recycling, the digest_jobs row gets a final status.

Order:
  1. nehaleelaruch (pinned — original Lyla case from May 8 audit).
  2. Audit-cohort users (those in the 7 AM cohort who had inbox-search
     data from the May 8 audit), sorted by May 8 rejected count desc.
  3. Non-audit users, sorted by current pending_events desc.

Skipped:
  - emily.silnicki, jsedlis, heather.n.soffer, bfzaretsky — verified
    post-Phase-1 ~1h ago, fresh data already exists.
  - sarahbober, samanthasrappaport, faqihinaseem — onboarding not
    complete; would error.

Cost: ~$5-9 in Anthropic Sonnet credits at current pricing for the
batch. Roughly 60-180 batched classifier calls across all users.

Usage:
  cd /opt/render/project/src && python scripts/backfill_phase1_scans.py
  cd /opt/render/project/src && python scripts/backfill_phase1_scans.py --dry-run
  cd /opt/render/project/src && python scripts/backfill_phase1_scans.py --start-from juliegessin@gmail.com

The script is sequential by design: one user at a time prevents SQLite
write contention from concurrent scans, and isolates failure debugging.
Total runtime estimate: 60-120 minutes for 30 users at 2-4 min each.
"""

import argparse
import os
import sys
import time
import traceback
from datetime import datetime

# Make sibling imports work regardless of cwd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from main import run_initial_scan_for_user
from database import Database


HOURS_BACK = 720  # 30 days


# Ordered list. Each entry: (email, user_id, ranking_note).
# Order frozen at script-generation time on May 9 2026.
USERS = [
    # Pinned first per session instruction (original Lyla / ECFS case).
    ("nehaleelaruch@gmail.com", "474ede49", "pinned: Lyla / ECFS case"),

    # Audit-cohort users, sorted by May 8 audit rejected count desc.
    ("ashleykrusso@gmail.com", "5226ed07-2a1e-4859-aeb4-9c5322b7d773", "audit rejected=100"),
    ("ashleywdeitch@gmail.com", "0ddd62f8-e8f6-4031-a4b6-b99ea87f2f88", "audit rejected=98"),
    ("emilyschiller27@gmail.com", "94a0ffab", "audit rejected=98"),
    ("tia.reed1989@gmail.com", "46a8c18e", "audit rejected=98"),
    ("jenna.p.wood@gmail.com", "d994067e", "audit rejected=95"),
    ("danielehoffman97@gmail.com", "b20c9ae7-8b58-413a-80c8-935452c3107d", "audit rejected=94"),
    ("juliegessin@gmail.com", "626d9056-1ec0-4723-8466-7157fb6b2d5d", "audit rejected=91"),
    ("blairfrosenberg@gmail.com", "a348a8ac", "audit rejected=88"),
    ("alixgrosbard@gmail.com", "f6c53b4b", "audit rejected=82"),
    ("meg.murphy07@gmail.com", "46bbf7f3-6531-43fa-8d62-8250ffbb9e32", "audit rejected=80"),
    ("mark.anfang@gmail.com", "b00bb9b6", "audit rejected=78"),
    ("blairfdver@gmail.com", "8391c00c", "audit rejected=76"),
    ("jfasbender@gmail.com", "ff9cb106", "audit rejected=56"),
    ("zrousou@gmail.com", "41c6f0d2", "audit rejected=33"),

    # Non-audit users, sorted by current pending_events desc.
    ("anne.s.bruder@gmail.com", "e02536cd", "pending_events=49"),
    ("lcfreeman@gmail.com", "2f98fcab", "pending_events=40"),
    ("jpkafenbaum@gmail.com", "b3285585", "pending_events=38"),
    ("allisonrothbart@gmail.com", "d8ac2da0", "pending_events=29"),
    ("joshgold@gmail.com", "56891234", "pending_events=27"),
    ("laurajill.altman@gmail.com", "67f70dfd", "pending_events=26"),
    ("rachel.senio@gmail.com", "d78b042a", "pending_events=20"),
    ("joshmohrer@gmail.com", "4510d545", "pending_events=19"),
    ("beckykatzdavis@gmail.com", "b4f5c4fa", "pending_events=17"),
    ("danielle.alexandra.aaron@gmail.com", "bbb36a7a", "pending_events=10"),
    ("mollybmaass@gmail.com", "8891b313", "pending_events=5"),
    ("skreismann@gmail.com", "03708f88", "pending_events=3"),
    ("grace.b.ormond@gmail.com", "ccc49dbd", "pending_events=2"),
    ("dlever@gmail.com", "1bd5caae", "pending_events=1"),
    ("carraway.heather@gmail.com", "eac41ea2", "pending_events=0"),
]


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="Print the ordered plan and exit without scanning.")
    p.add_argument("--start-from", default="",
                   help="Email to start from (skip earlier entries). "
                        "Useful for resuming after an interruption.")
    p.add_argument("--no-cleanup", action="store_true",
                   help="Skip the post-batch watchdog sweep at the end.")
    return p.parse_args()


def resolve_user_id(db: Database, email: str, hint: str) -> str:
    """Resolve email to a full user_id. The hint is an 8-char prefix
    saved at script-generation time; we resolve to the full ID at run
    time so the script works even if rows have moved (paranoid).
    """
    user = db.get_user_by_email(email)
    if user:
        return user.get("id") or hint
    # Last-resort raw lookup
    import sqlite3 as _sq
    with db._connection() as conn:
        conn.row_factory = _sq.Row
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE LOWER(email) = ? LIMIT 1",
                    (email.lower(),))
        row = cur.fetchone()
        return row["id"] if row else hint


def main():
    args = parse_args()
    db = Database()

    # Plan stage: resolve every email to a user_id up front.
    plan = []
    for email, hint, note in USERS:
        uid = resolve_user_id(db, email, hint)
        plan.append((email, uid, note))

    # Apply --start-from filter
    if args.start_from:
        target = args.start_from.strip().lower()
        idx = next((i for i, (e, _, _) in enumerate(plan)
                    if e.lower() == target), None)
        if idx is None:
            print(f"ERROR: --start-from {args.start_from!r} not in user list")
            sys.exit(1)
        skipped = plan[:idx]
        plan = plan[idx:]
        print(f"Resuming from index {idx} ({args.start_from}). "
              f"Skipping {len(skipped)} earlier entries.")

    # Print plan
    print(f"DATABASE_PATH = {os.environ.get('DATABASE_PATH', '(default ./data/dailynest.db)')}")
    print(f"Mode          = {'DRY-RUN (no scans)' if args.dry_run else 'EXECUTE'}")
    print(f"Window        = {HOURS_BACK} hours ({HOURS_BACK // 24} days)")
    print(f"Total users   = {len(plan)}")
    print()
    print(f"{'#':<3}  {'email':<35}  {'user_id (short)':<16}  reason")
    for i, (email, uid, note) in enumerate(plan, 1):
        uid_short = (uid or '')[:8]
        print(f"{i:<3}  {email:<33}  {uid_short:<16}  {note}")
    print()

    if args.dry_run:
        print("DRY-RUN: no scans performed. Re-run without --dry-run to execute.")
        return

    # Execute
    print(f"Starting backfill at {datetime.utcnow().isoformat()}Z")
    print()

    success_count = 0
    failed_count = 0
    failures = []
    total_emails_scanned = 0
    total_kid_emails = 0
    total_events_added = 0
    total_actions_added = 0
    batch_start = time.time()

    for i, (email, uid, note) in enumerate(plan, 1):
        ts = datetime.utcnow().strftime("%H:%M:%S")
        print(f"[{ts}] [{i}/{len(plan)}] Scanning {email}  ({note})")
        user_start = time.time()
        try:
            result = run_initial_scan_for_user(uid, hours_back=HOURS_BACK)
            elapsed = time.time() - user_start
            # run_initial_scan_for_user returns a dict with counts
            es = result.get("emails_scanned", 0) if isinstance(result, dict) else 0
            kr = result.get("kid_related", 0) if isinstance(result, dict) else 0
            ev = result.get("events_added", 0) if isinstance(result, dict) else 0
            ac = result.get("actions_added", 0) if isinstance(result, dict) else 0
            total_emails_scanned += es
            total_kid_emails += kr
            total_events_added += ev
            total_actions_added += ac
            success_count += 1
            print(f"    DONE in {elapsed:.0f}s  scanned={es} kid_related={kr} events_added={ev} actions_added={ac}")
        except Exception as e:
            elapsed = time.time() - user_start
            failed_count += 1
            failures.append((email, str(e)[:200]))
            print(f"    FAILED in {elapsed:.0f}s  {type(e).__name__}: {str(e)[:150]}")
            traceback.print_exc(limit=3, file=sys.stdout)
        print()

    batch_elapsed = time.time() - batch_start

    # Summary
    print("=" * 70)
    print(f"BACKFILL COMPLETE  in {batch_elapsed/60:.1f} min")
    print("=" * 70)
    print(f"  Users scanned:        {success_count}/{len(plan)}")
    print(f"  Failures:             {failed_count}")
    print(f"  Total emails scanned: {total_emails_scanned}")
    print(f"  Kid-related caught:   {total_kid_emails}")
    print(f"  Events extracted:     {total_events_added}")
    print(f"  Actions extracted:    {total_actions_added}")
    if failures:
        print()
        print("Failures detail:")
        for email, err in failures:
            print(f"  - {email}: {err}")

    # Cleanup orphaned 'running' digest_jobs (Emily's row from sync attempt
    # earlier, plus any new orphans from this batch if they happened).
    if not args.no_cleanup:
        print()
        print("Running watchdog sweep to clean orphaned 'running' digest_jobs...")
        try:
            retries_to_spawn = db.expire_stale_digest_jobs()
            # We deliberately ignore the retry list (this is admin cleanup,
            # not the scheduler flow). The scheduler's watchdog will pick
            # up any genuine retries on its own next interval.
            if retries_to_spawn:
                print(f"  marked {len(retries_to_spawn)} stale jobs failed (retry queue ignored — scheduler handles those):")
                for r in retries_to_spawn:
                    print(f"    - user_id={r.get('user_id','?')[:8]}  trigger={r.get('trigger_source','?')}")
            else:
                print("  no stale jobs to clean")
        except Exception as e:
            print(f"  cleanup failed (non-fatal): {e}")

    print()
    print("Done.")


if __name__ == "__main__":
    main()
