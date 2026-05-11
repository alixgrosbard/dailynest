"""Dry-run for the Tier 2.5 activity-platform allowlist in
smart_scanner._keyword_pre_filter.

Scans the last N days of processed_emails for senders whose extracted
domain contains any ACTIVITY_PLATFORM_DOMAINS entry as a substring.
Reports:

  1. Total volume that would have been auto-included by Tier 2.5
  2. Per-user breakdown (user_id, email, count)
  3. Per-domain breakdown across the user base
  4. Per-domain false-positive signal: how many matched emails contain
     billing/payment keywords in the subject (invoice, receipt, payment,
     billing, subscription, charged, statement, renewal). High volume
     in this bucket would argue for a v2 subject-line exclusion list.
  5. Sample subjects per domain so the matches can be eyeballed.

Read-only against the SQLite file. Open in immutable URI mode so even
an accidental write would fail.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/dryrun_tier_2_5_activity_platform.py

If DATABASE_PATH is unset, falls back to data/dailynest.db in the repo.

Optional --days N to widen or narrow the window (default 90).
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections import Counter, defaultdict

# Reuse the production domain extractor so the dry-run cannot drift
# from the runtime parsing logic. sender_utils has no heavy deps
# (just `re`).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sender_utils import extract_domain


# Hardcoded inline so this script can run on Render against the
# production DB BEFORE the runtime change lands. Once the matching
# constant is added to sender_utils.py and the runtime ships, this
# list and sender_utils.ACTIVITY_PLATFORM_DOMAINS must be kept in
# sync by hand. If you add, remove, or rename a platform here, do
# the same in sender_utils.py in the same commit.
ACTIVITY_PLATFORM_DOMAINS = [
    "signupgenius.com",
    "classdojo.com",
    "remind.com",
    "teamsnap.com",
    "sportsengine.com",
    "gomotionapp.com",
    "jackrabbitclass.com",
    "jackrabbittech.com",
    "hisawyer.com",
    "seesaw.me",
    "brightwheel.com",
    "procaresoftware.com",
    "operoo.com",
    "membershiptoolkit.com",
]


BILLING_SUBJECT_KEYWORDS = [
    "invoice", "receipt", "payment", "billing",
    "subscription", "charged", "statement", "renewal",
]


def open_db_readonly(db_path: str) -> sqlite3.Connection:
    """Open SQLite in immutable URI mode so even an accidental write fails."""
    uri = f"file:{db_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def matched_platform_for(sender: str) -> str | None:
    """Return the first ACTIVITY_PLATFORM_DOMAINS entry that is a
    substring of the extracted sender domain, mirroring the
    production Tier 2.5 logic. Returns None if no match."""
    domain = extract_domain(sender or "")
    if not domain:
        return None
    return next((p for p in ACTIVITY_PLATFORM_DOMAINS if p in domain), None)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=90,
                    help="Window of processed_emails to scan (default 90).")
    args = ap.parse_args()

    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found: {db_path}", file=sys.stderr)
        return 1

    conn = open_db_readonly(db_path)
    cur = conn.cursor()

    cur.execute(
        f"""
        SELECT pe.user_id, pe.sender, pe.subject, u.email
          FROM processed_emails pe
          LEFT JOIN users u ON u.id = pe.user_id
         WHERE pe.processed_at >= datetime('now', '-{int(args.days)} days')
        """
    )
    rows = cur.fetchall()
    conn.close()

    total_matches = 0
    per_user: Counter = Counter()
    per_domain: Counter = Counter()
    billing_per_domain: defaultdict = defaultdict(int)
    examples_per_domain: defaultdict = defaultdict(list)

    for r in rows:
        platform = matched_platform_for(r["sender"])
        if not platform:
            continue
        total_matches += 1
        per_user[(r["user_id"], r["email"] or "")] += 1
        per_domain[platform] += 1
        subj_l = (r["subject"] or "").lower()
        if any(kw in subj_l for kw in BILLING_SUBJECT_KEYWORDS):
            billing_per_domain[platform] += 1
        if len(examples_per_domain[platform]) < 3:
            examples_per_domain[platform].append(r["subject"] or "")

    print(f"== Tier 2.5 dry-run ({args.days}-day window) ==")
    print(f"Total emails that would be auto-included: {total_matches}")
    print(f"Distinct users affected: {len(per_user)}")
    print()

    print("-- Per-user breakdown (top 25) --")
    for (uid, uemail), count in per_user.most_common(25):
        label = uemail or uid
        print(f"  {count:>5}  {label}")
    print()

    print("-- Per-domain breakdown --")
    for platform, count in per_domain.most_common():
        billing = billing_per_domain.get(platform, 0)
        pct = (100.0 * billing / count) if count else 0.0
        print(f"  {count:>5}  {platform:<25}  billing-subject: {billing} ({pct:.1f}%)")
    print()

    print("-- Sample subjects per domain (first 3 each) --")
    for platform in per_domain:
        print(f"  {platform}:")
        for s in examples_per_domain[platform]:
            print(f"    - {s[:120]}")
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
