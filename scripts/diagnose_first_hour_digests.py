"""Diagnose first-hour digest behavior for new signups.

Read-only against /var/data/dailynest.db. Safe to run on prod; opens
the SQLite file in immutable URI mode so even an accidental write
attempt would fail.

Answers Alix's verification ask:
  1. For new users in the last 30 days, how many digests did each
     receive within 60 minutes of signup?
  2. For users with exactly 1 digest in that window, sample 5 and
     report whether the digest was welcome-at-OAuth (digest_jobs.
     trigger_source = 'direct') or post-onboarding ('onboarding'
     for grandfathered, 'billing_success' for paid).

Usage on Render shell:
  cd /opt/render/project/src    # or wherever the repo lives
  python3 scripts/diagnose_first_hour_digests.py

If the env var DATABASE_PATH is set, uses it. Otherwise defaults to
/var/data/dailynest.db (the production path).
"""

import os
import sqlite3

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

# Open read-only via URI form (immutable=1 prevents any write attempt)
uri = f"file:{DB_PATH}?mode=ro&immutable=1"
conn = sqlite3.connect(uri, uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

# === Question 1: distribution of first-hour digest counts ===

print("=" * 70)
print("Distribution of digests per user in first 60 min of signup")
print("(new users in last 30 days)")
print("=" * 70)

cur.execute("""
    WITH eligible AS (
        SELECT u.id AS user_id, u.created_at AS signup_at
        FROM users u
        WHERE u.created_at >= datetime('now', '-30 days')
          AND u.created_at IS NOT NULL
    ),
    counted AS (
        SELECT e.user_id,
               e.signup_at,
               COALESCE(SUM(
                   CASE WHEN dh.sent_at <= datetime(e.signup_at, '+60 minutes')
                        THEN 1 ELSE 0 END
               ), 0) AS first_hour_count
        FROM eligible e
        LEFT JOIN digest_history dh ON dh.user_id = e.user_id
        GROUP BY e.user_id
    )
    SELECT
        CASE
            WHEN first_hour_count = 0 THEN '0 digests'
            WHEN first_hour_count = 1 THEN '1 digest'
            WHEN first_hour_count = 2 THEN '2 digests'
            ELSE '3+ digests'
        END AS bucket,
        COUNT(*) AS user_count
    FROM counted
    GROUP BY bucket
    ORDER BY bucket
""")
for row in cur.fetchall():
    print(f"  {row['bucket']}: {row['user_count']} users")

# Total count for context
cur.execute("""
    SELECT COUNT(*) AS n FROM users
    WHERE created_at >= datetime('now', '-30 days')
      AND created_at IS NOT NULL
""")
total = cur.fetchone()['n']
print(f"\n  Total new signups in last 30 days: {total}")

# === Question 2: for the "1 digest" bucket, sample 5 ===

print()
print("=" * 70)
print("Sample of 5 users who received exactly 1 digest in the first hour")
print("=" * 70)

cur.execute("""
    WITH eligible AS (
        SELECT u.id AS user_id,
               u.email,
               u.created_at AS signup_at,
               u.onboarding_complete,
               u.grandfathered
        FROM users u
        WHERE u.created_at >= datetime('now', '-30 days')
          AND u.created_at IS NOT NULL
    ),
    first_hour AS (
        SELECT e.user_id,
               e.email,
               e.signup_at,
               e.onboarding_complete,
               e.grandfathered,
               dh.id AS dh_id,
               dh.sent_at,
               dh.email_count,
               dh.items_extracted,
               dh.digest_state
        FROM eligible e
        JOIN digest_history dh ON dh.user_id = e.user_id
        WHERE dh.sent_at <= datetime(e.signup_at, '+60 minutes')
    ),
    single_users AS (
        SELECT user_id FROM first_hour
        GROUP BY user_id HAVING COUNT(*) = 1
    )
    SELECT fh.*
    FROM first_hour fh
    JOIN single_users su USING (user_id)
    ORDER BY RANDOM()
    LIMIT 5
""")
samples = [dict(r) for r in cur.fetchall()]

if not samples:
    print("  (no users with exactly 1 digest found — bucket may be empty)")
else:
    for i, s in enumerate(samples, 1):
        print(f"\n  Sample #{i}")
        print(f"    user_id (first 8): {s['user_id'][:8]}...")
        print(f"    email: {s['email']}")
        print(f"    signup_at: {s['signup_at']}")
        print(f"    digest sent_at: {s['sent_at']}")
        # Compute minutes from signup to digest
        cur.execute(
            "SELECT (julianday(?) - julianday(?)) * 1440 AS mins",
            (s['sent_at'], s['signup_at']),
        )
        mins = cur.fetchone()['mins'] or 0
        print(f"    minutes after signup: {mins:.1f}")
        print(f"    grandfathered: {bool(s['grandfathered'])}")
        print(f"    onboarding_complete (now): {bool(s['onboarding_complete'])}")
        print(f"    digest_state: {s['digest_state']}")
        print(f"    email_count (scan window matches): {s['email_count']}")
        print(f"    items_extracted: {s['items_extracted']}")

        # Look up the trigger_source from digest_jobs by closest timestamp.
        # Match on user_id + digest_jobs.created_at within 5 min of dh.sent_at.
        cur.execute("""
            SELECT trigger_source, status, created_at, completed_at
            FROM digest_jobs
            WHERE user_id = ?
              AND ABS((julianday(created_at) - julianday(?)) * 1440) < 10
            ORDER BY ABS((julianday(created_at) - julianday(?)) * 1440)
            LIMIT 1
        """, (s['user_id'], s['sent_at'], s['sent_at']))
        job = cur.fetchone()
        if job:
            ts = job['trigger_source']
            label = {
                'direct': 'WELCOME-AT-OAUTH (run_digest_for_user with no job_id)',
                'onboarding': 'POST-SCHEDULE (grandfathered, /onboard/schedule thread)',
                'billing_success': 'POST-SCHEDULE (paid, /billing/success thread)',
                'scheduled': 'SCHEDULED (cron) — would be unusual in first hour',
                'manual': 'MANUAL (admin re-run)',
            }.get(ts, ts)
            print(f"    trigger_source: {ts}")
            print(f"    => DIGEST TYPE: {label}")
            print(f"    job status: {job['status']}, created: {job['created_at']}")
        else:
            print(f"    trigger_source: <no matching digest_jobs row found>")
            print(f"    => DIGEST TYPE: unknown — pre-digest_jobs era OR job tracking gap")

# === Bonus: aggregate breakdown by trigger_source for ALL first-hour digests ===

print()
print("=" * 70)
print("Aggregate: trigger_source for ALL first-hour digests in last 30 days")
print("=" * 70)

cur.execute("""
    WITH eligible AS (
        SELECT u.id AS user_id, u.created_at AS signup_at
        FROM users u
        WHERE u.created_at >= datetime('now', '-30 days')
          AND u.created_at IS NOT NULL
    ),
    first_hour_dh AS (
        SELECT e.user_id, dh.sent_at
        FROM eligible e
        JOIN digest_history dh ON dh.user_id = e.user_id
        WHERE dh.sent_at <= datetime(e.signup_at, '+60 minutes')
    ),
    matched AS (
        SELECT fh.user_id,
               fh.sent_at,
               (
                 SELECT trigger_source FROM digest_jobs dj
                 WHERE dj.user_id = fh.user_id
                   AND ABS((julianday(dj.created_at) - julianday(fh.sent_at)) * 1440) < 10
                 ORDER BY ABS((julianday(dj.created_at) - julianday(fh.sent_at)) * 1440)
                 LIMIT 1
               ) AS trigger_source
        FROM first_hour_dh fh
    )
    SELECT COALESCE(trigger_source, '<unmatched>') AS trigger_source,
           COUNT(*) AS n
    FROM matched
    GROUP BY trigger_source
    ORDER BY n DESC
""")
for row in cur.fetchall():
    print(f"  {row['trigger_source']}: {row['n']} digests")

conn.close()
print()
print("Done.")
