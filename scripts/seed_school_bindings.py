#!/usr/bin/env python3
"""seed_school_bindings.py

One-shot seed of `learned_senders` school: bindings for six users in the
2026-05-09 7 AM cohort whose institutional school emails were silently
falling to the AI classifier and getting rejected.

Why this exists: smart_scanner auto-learns 'skip' on AI rejections but only
auto-learns 'school:' bindings via claude_parser when the parser successfully
attributes an extracted item to a registered kid's registered school name.
For users with no kid school registered (or a school string mismatch), the
positive binding never forms and the skip counter accumulates instead.
This seeds the positive bindings manually.

Confidence target = 2. Tier 2 of the scanner already auto-includes at
confidence >= 1; the second increment is defensive headroom against any
subsequent 'skip' write that would otherwise reset the binding.

Usage (production, Render shell):
    cd /opt/render/project/src && python scripts/seed_school_bindings.py
    cd /opt/render/project/src && python scripts/seed_school_bindings.py --dry-run

Idempotent: safe to re-run. Won't push confidence above the target if the
binding is already at or above 2.
"""

import argparse
import os
import sys
from typing import List, Tuple

# Make sure we can import sibling modules when run from any cwd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database


TARGET_CONFIDENCE = 2

# Approved bindings (17 total, May 8 2026 audit).
# Format: (user_email, domain, classification, reasoning_for_log)
BINDINGS: List[Tuple[str, str, str, str]] = [
    # ashleykrusso (Newhall District CA, ParentSquare comms)
    ("ashleykrusso@gmail.com", "parentsquare.com", "school:Newhall District",
     "ParentSquare is district's comms platform; 7 rejected newsletters"),

    # danielehoffman97 (GCSD9 + ClassDojo)
    ("danielehoffman97@gmail.com", "gcsd9.net", "school:GCSD9",
     "Glen Cove School District 9; Title I + grading notifications, 17 rejected"),
    ("danielehoffman97@gmail.com", "classdojo.com", "school:GCSD9",
     "Mrs. Genovese-Moss messaging in Winter's class; 17 rejected"),

    # ashleywdeitch (Rodeph Sholom + Perry School; #6 crsnyc and #7 signupgenius dropped per review)
    ("ashleywdeitch@gmail.com", "rssnyc.org", "school:Rodeph Sholom",
     "Cody's registered school; AI was bouncing accept/reject"),
    ("ashleywdeitch@gmail.com", "perryschool.com", "school:Perry School",
     "Inconsistent classification; Mother's Day Pop-up Playdate"),

    # bfzaretsky (CGPS via direct domain + 3 Veracross routing hosts)
    ("bfzaretsky@gmail.com", "cgps.org", "school:Columbia Grammar & Preparatory",
     "Direct school domain; tuition + street fair volunteer"),
    ("bfzaretsky@gmail.com", "mail1.veracross.com", "school:Columbia Grammar & Preparatory",
     "CGPS Veracross route; Grammar School Newsletter + Payment Pending"),
    ("bfzaretsky@gmail.com", "mail2.veracross.com", "school:Columbia Grammar & Preparatory",
     "CGPS Veracross route; already classified once, lock in"),
    ("bfzaretsky@gmail.com", "mail3.veracross.com", "school:Columbia Grammar & Preparatory",
     "CGPS Veracross route; already classified once, lock in"),

    # jsedlis (ISB via direct domain + 2 Veracross routing hosts)
    ("jsedlis@gmail.com", "isbrooklyn.org", "school:International School of Brooklyn",
     "Direct school domain; ISB-Community list + reminders"),
    ("jsedlis@gmail.com", "mail3.veracross.com", "school:International School of Brooklyn",
     "ISB Veracross route; already classified twice, no binding accumulated"),
    ("jsedlis@gmail.com", "mail4.veracross.com", "school:International School of Brooklyn",
     "ISB Veracross route; ISB Dragon Times newsletter rejected"),

    # emily.silnicki (Brownstone + PS 9 Manhattan)
    ("emily.silnicki@gmail.com", "brownstoneschool.org", "school:Brownstone School",
     "Oak Room Newsletter + Director messages; 11 rejected, 4 classified"),
    ("emily.silnicki@gmail.com", "ps9.org", "school:PS 9 Manhattan",
     "Direct PS 9 domain; 'Re: Simon pick up today'"),
    ("emily.silnicki@gmail.com", "schools.nyc.gov", "school:PS 9 Manhattan",
     "NYC DOE comms; 19 rejected teacher-treat threads"),
    ("emily.silnicki@gmail.com", "operoo.com", "school:PS 9 Manhattan",
     "Permission slip platform; '[PS 9 Manhattan] eForm' subjects"),
    ("emily.silnicki@gmail.com", "membershiptoolkit.com", "school:PS 9 Manhattan",
     "PS 9 PTA platform; Book Fair + class notes"),

    # emily.silnicki — Margot-coverage adds (May 8 2026 follow-on review).
    # 50 'Margot' mentions in last 90 days, all rejected by smart_scanner.
    # These two domains carry her institutional Margot-specific updates.
    ("emily.silnicki@gmail.com", "swimjim.com", "school:SwimJim",
     "3 'Skills Progress for Margot' progress reports rejected"),
    ("emily.silnicki@gmail.com", "ses.iclasspro.com", "school:SwimJim",
     "7 Margot mentions; IClassPro is in AUTO_INCLUDE keywords but a Tier 2 "
     "skip binding is likely overriding — explicit school: binding wins"),
]


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true",
                   help="Show what would change without writing.")
    return p.parse_args()


def resolve_user_id(db: Database, email: str):
    """Return user_id for an email, or None if no user."""
    user = db.get_user_by_email(email) if hasattr(db, "get_user_by_email") else None
    if user:
        return user.get("id")
    # Fallback raw query
    import sqlite3 as _sq
    with db._connection() as conn:
        conn.row_factory = _sq.Row
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE LOWER(email) = ? LIMIT 1",
                    (email.lower(),))
        row = cur.fetchone()
        return row["id"] if row else None


def current_binding(db: Database, user_id: str, domain: str):
    """Return (classification, confidence) for an existing binding, or None."""
    row = db.get_learned_sender(user_id, domain)
    if not row:
        return None
    return (row.get("classification") or "", int(row.get("confidence") or 0))


def main():
    args = parse_args()
    print(f"DATABASE_PATH = {os.environ.get('DATABASE_PATH', '(default ./data/dailynest.db)')}")
    print(f"Mode          = {'DRY-RUN (no writes)' if args.dry_run else 'WRITE'}")
    print(f"Target conf   = {TARGET_CONFIDENCE}")
    print()

    db = Database()

    # Stage 1: resolve every user_id up front. If any email is unknown,
    # bail before writing anything.
    resolved = {}
    bad_emails = []
    for email, _, _, _ in BINDINGS:
        if email in resolved:
            continue
        uid = resolve_user_id(db, email)
        if not uid:
            bad_emails.append(email)
        else:
            resolved[email] = uid

    if bad_emails:
        print("ERROR: could not resolve user_id for these emails:")
        for e in bad_emails:
            print(f"  - {e}")
        sys.exit(1)

    print("Resolved users:")
    for email, uid in resolved.items():
        print(f"  {email:<35}  {uid}")
    print()

    # Stage 2: per-binding plan -> action.
    plan_rows = []  # (status, email, domain, classification, before, after_target)
    for email, domain, classification, reason in BINDINGS:
        uid = resolved[email]
        before = current_binding(db, uid, domain)
        if before is None:
            # No row -> need 2 upsert calls (insert at conf=1, increment to 2)
            calls_needed = 2
            status = "NEW"
        else:
            cur_cls, cur_conf = before
            if cur_cls == classification:
                if cur_conf >= TARGET_CONFIDENCE:
                    calls_needed = 0
                    status = "OK"
                else:
                    calls_needed = TARGET_CONFIDENCE - cur_conf
                    status = "BUMP"
            else:
                # Classification differs: upsert once REPLACES classification
                # and resets confidence to 1, then one more increments to 2.
                calls_needed = 2
                status = "REPLACE"
        plan_rows.append((status, email, domain, classification, before,
                          calls_needed, reason))

    print(f"{'STATUS':<8}  {'USER':<32}  {'DOMAIN':<32}  {'CLASSIFICATION':<45}  BEFORE -> CALLS")
    print("-" * 145)
    for status, email, domain, cls, before, calls, _reason in plan_rows:
        before_str = f"{before[0]}@{before[1]}" if before else "(no row)"
        print(f"{status:<8}  {email:<32}  {domain:<32}  {cls:<45}  {before_str} -> {calls}")
    print()

    if args.dry_run:
        print("DRY-RUN: no writes performed. Re-run without --dry-run to apply.")
        return

    # Stage 3: execute.
    print("Writing bindings...")
    written = 0
    for status, email, domain, cls, before, calls, reason in plan_rows:
        uid = resolved[email]
        if calls == 0:
            print(f"  SKIP    {email} {domain}  (already at conf >= {TARGET_CONFIDENCE})")
            continue
        for i in range(calls):
            try:
                db.upsert_learned_sender(uid, domain, cls)
            except Exception as e:
                print(f"  FAIL    {email} {domain}  (call {i+1}/{calls}): {e}")
                sys.exit(2)
        written += 1
        # Confirm landing state
        after = current_binding(db, uid, domain)
        after_str = f"{after[0]} @ conf {after[1]}" if after else "(no row)"
        print(f"  WROTE   {email} {domain}  -> {after_str}    [{reason}]")

    print()
    print(f"Done. Wrote {written} binding(s). Skipped {len(plan_rows) - written}.")
    print()

    # Stage 4: per-user verification listing for the seeded domains only.
    print("Final state for seeded (user, domain) pairs:")
    print(f"  {'USER':<32}  {'DOMAIN':<32}  {'CLASSIFICATION':<45}  CONF")
    print("  " + "-" * 130)
    for email, domain, cls, _reason in BINDINGS:
        uid = resolved[email]
        b = current_binding(db, uid, domain)
        if b is None:
            print(f"  {email:<32}  {domain:<32}  {'(missing!)':<45}  --")
        else:
            print(f"  {email:<32}  {domain:<32}  {b[0]:<45}  {b[1]}")


if __name__ == "__main__":
    main()
