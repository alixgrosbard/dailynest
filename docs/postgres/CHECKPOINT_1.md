# Postgres Migration — Checkpoint 1

**Gate:** before backfill runs. Per `docs/postgres/CHARTER.md`.
**Submitted:** 2026-07-30.
**Submitted by:** Postgres migration session.

## What I claim is true

I built a script (`scripts/postgres_backfill.py`, already merged and deployed —
live commit `36d9eac` includes it) that copies every row from the real
SQLite database into Postgres, one table at a time, in an order that always
puts a table before anything that depends on it. If a row points at a user
(or other parent record) that no longer exists — an orphan — the script
skips just that one row, writes down exactly why, and keeps going. It never
stops the whole run and never drops a row without a record of it. I tested
this against a small fake database I built myself, including a row I
deliberately made into an orphan and a table that auto-numbers its rows, and
it did exactly what it's supposed to: skipped the orphan, kept the
auto-numbering correct for rows added after, and its own built-in
double-check (comparing what Postgres actually ended up with, not just what
the script thinks it did) came back clean. **It has not touched any real
data yet.** This checkpoint is asking for clearance to run it once, in
dry-run mode — which performs zero writes to Postgres, it only reads — against
the real SQLite file on Render, pointed at the existing `dailynest_dev_pg`
database (confirmed empty, so no contamination risk).

## The exact command for the dry run

Run on Render's Shell tab (this only works there — the SQLite file lives on
that machine's disk):

```
cd /opt/render/project/src
DATABASE_URL=<dailynest_dev_pg connection string> python3 scripts/postgres_backfill.py
```

No `--execute` flag — this writes nothing to Postgres, only reads from
SQLite and reports what it would do. Output goes to the terminal and to a
JSON file at `/tmp/dailynest_backfill_reports/` on that Render instance.

**Timing constraint (Alix's, noted here so it travels with the checkpoint):**
run this outside 6:30–8:30 AM and PM ET — those are digest-send windows, and
a full-table read on the same machine serving live traffic during a send
risks slowing it down.

## Evidence

**Local test (synthetic data, not real customers):** built a throwaway
SQLite DB with the real `Database` class — two paired users (one carrying
the same "leftover empty household from before pairing" pattern real
invited partners have), one child, one deliberately orphaned `user_tokens`
row (references a `user_id` that doesn't exist), and two `claude_calls` rows
(to exercise the auto-numbering path).

- Dry-run output: `tables: 68 (postgres-only, nothing to backfill:
  ['texting_beta_requests'])` · `rows: source=8 would_insert=7 skipped=1`.
- Execute output (against my local test Postgres, not anything real):
  `rows: source=8 inserted=7 skipped=1` · `verification: every table's
  actual Postgres count matches source_count - skipped_count. Clean.`
- Confirmed directly (not eyeballed): `users` lands before `households`,
  `children`, and `user_tokens`; `digest_parents` lands before
  `item_assignments`; `radar_items`/`observations` land before `obs_links`.
- Confirmed directly: the orphaned row was skipped and logged
  (`user_tokens`, `fk_column: user_id`, the fake user_id, reason
  `"user_id -> users.id does not resolve"`) — not inserted.
- Confirmed directly: the two `claude_calls` rows kept their original ids
  (1, 2) after backfill, and the next auto-generated id correctly came back
  as 3 — the sequence fix-up step works.
- Confirmed directly: opening the SQLite source in read-only mode
  genuinely blocks a write attempt at the driver level
  (`sqlite3.OperationalError: attempt to write a readonly database`), not
  just "the code happens not to call save."
- Full existing test suite (Phase 1 translation work, unrelated to this
  script but the foundation it sits on): 6,682 passing, 0 failing, as of
  the last full local run.

## Verification queries — read-only, for the hub to run against prod via `/admin/sql`

These check two things: (1) that the orphan counts I'm relying on to say
"don't block, just skip-and-log" are still accurate today, and (2) a
baseline row count per table, so Checkpoint 2 (after backfill) has
something exact to diff against instead of re-deriving it from memory.

**1. Full orphan scan, all known foreign-key relationships in one query**
(adapted from the existing saved query at
`docs/handoffs/postgres_migration_orphan_scan_query.sql`; two relationships
in it — `held_digests.user_id`, `digest_parents.recipient_id` — had their
Postgres-side constraint deliberately dropped in migrations `0005`/`0006`,
so orphans there won't block backfill, but the count is still worth seeing):

```sql
SELECT 'user_tokens.user_id->users.id' AS relation, COUNT(*) AS orphans FROM user_tokens c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'children.user_id->users.id', COUNT(*) FROM children c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'digest_jobs.user_id->users.id', COUNT(*) FROM digest_jobs c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'watched_senders.user_id->users.id', COUNT(*) FROM watched_senders c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'blocked_senders.user_id->users.id', COUNT(*) FROM blocked_senders c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'blocked_domains.user_id->users.id', COUNT(*) FROM blocked_domains c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'processed_emails.user_id->users.id', COUNT(*) FROM processed_emails c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'pending_events.user_id->users.id', COUNT(*) FROM pending_events c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'action_items.user_id->users.id', COUNT(*) FROM action_items c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'digest_history.user_id->users.id', COUNT(*) FROM digest_history c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'digest_recipients.user_id->users.id', COUNT(*) FROM digest_recipients c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'content_categories.user_id->users.id', COUNT(*) FROM content_categories c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'scan_jobs.user_id->users.id', COUNT(*) FROM scan_jobs c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'learned_senders.user_id->users.id', COUNT(*) FROM learned_senders c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'discovered_kids.user_id->users.id', COUNT(*) FROM discovered_kids c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'discovery_telemetry.user_id->users.id', COUNT(*) FROM discovery_telemetry c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'user_drips.user_id->users.id', COUNT(*) FROM user_drips c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'referrals.referrer_user_id->users.id', COUNT(*) FROM referrals c WHERE c.referrer_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.referrer_user_id)
UNION ALL SELECT 'referrals.referred_user_id->users.id', COUNT(*) FROM referrals c WHERE c.referred_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.referred_user_id)
UNION ALL SELECT 'child_history.user_id->users.id', COUNT(*) FROM child_history c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'extracted_entities.user_id->users.id', COUNT(*) FROM extracted_entities c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'kid_profiles.user_id->users.id', COUNT(*) FROM kid_profiles c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'class_life_history.user_id->users.id', COUNT(*) FROM class_life_history c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'digest_parents.user_id->users.id', COUNT(*) FROM digest_parents c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'digest_parents.user_account_id->users.id', COUNT(*) FROM digest_parents c WHERE c.user_account_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_account_id)
UNION ALL SELECT 'digest_parents.recipient_id->digest_recipients.id (FK dropped in Postgres, informational only)', COUNT(*) FROM digest_parents c WHERE c.recipient_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM digest_recipients p WHERE p.id = c.recipient_id)
UNION ALL SELECT 'item_assignments.user_id->users.id', COUNT(*) FROM item_assignments c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'item_assignments.parent_id->digest_parents.parent_id', COUNT(*) FROM item_assignments c WHERE c.parent_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM digest_parents p WHERE p.parent_id = c.parent_id)
UNION ALL SELECT 'item_assignments.assigned_by->digest_parents.parent_id', COUNT(*) FROM item_assignments c WHERE c.assigned_by IS NOT NULL AND NOT EXISTS (SELECT 1 FROM digest_parents p WHERE p.parent_id = c.assigned_by)
UNION ALL SELECT 'households.primary_user_id->users.id', COUNT(*) FROM households c WHERE c.primary_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.primary_user_id)
UNION ALL SELECT 'household_invites.household_id->households.id', COUNT(*) FROM household_invites c WHERE c.household_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM households p WHERE p.id = c.household_id)
UNION ALL SELECT 'household_invites.inviter_user_id->users.id', COUNT(*) FROM household_invites c WHERE c.inviter_user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.inviter_user_id)
UNION ALL SELECT 'pdf_retry_queue.user_id->users.id', COUNT(*) FROM pdf_retry_queue c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'radar_items.user_id->users.id', COUNT(*) FROM radar_items c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'observations.user_id->users.id', COUNT(*) FROM observations c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'obs_links.obs_id->observations.obs_id', COUNT(*) FROM obs_links c WHERE c.obs_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM observations p WHERE p.obs_id = c.obs_id)
UNION ALL SELECT 'obs_links.item_id->radar_items.item_id', COUNT(*) FROM obs_links c WHERE c.item_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM radar_items p WHERE p.item_id = c.item_id)
UNION ALL SELECT 'capture_log.user_id->users.id', COUNT(*) FROM capture_log c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'detected_camps.user_id->users.id', COUNT(*) FROM detected_camps c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'radar_run_snapshots.user_id->users.id', COUNT(*) FROM radar_run_snapshots c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'held_digests.user_id->users.id (FK dropped in Postgres, informational only)', COUNT(*) FROM held_digests c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
UNION ALL SELECT 'sms_moments.user_id->users.id', COUNT(*) FROM sms_moments c WHERE c.user_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM users p WHERE p.id = c.user_id)
ORDER BY orphans DESC;
```

Expected result, based on the 2026-07-30 status you gave me: `user_tokens` ≈ 22,
`children` ≈ 3, `digest_jobs` ≈ 2, everything else 0. If anything else comes
back nonzero, that's new information — the backfill script will still
handle it safely (skip + log), it just means the skip log from the real run
will be longer than expected and worth a look before Checkpoint 2.

**2. Baseline row counts, for Checkpoint 2 to diff against:**

```sql
SELECT 'users' AS tbl, COUNT(*) FROM users
UNION ALL SELECT 'households', COUNT(*) FROM households
UNION ALL SELECT 'children', COUNT(*) FROM children
UNION ALL SELECT 'pending_events', COUNT(*) FROM pending_events
UNION ALL SELECT 'action_items', COUNT(*) FROM action_items
UNION ALL SELECT 'digest_history', COUNT(*) FROM digest_history
UNION ALL SELECT 'processed_emails', COUNT(*) FROM processed_emails
UNION ALL SELECT 'digest_jobs', COUNT(*) FROM digest_jobs
UNION ALL SELECT 'user_tokens', COUNT(*) FROM user_tokens;
```

## Open questions for Alix

None — the two decisions this checkpoint needed (orphan handling, and where
backfill's real run targets) were already settled in our last exchange:
skip-and-log, no blocking; target `dailynest_dev_pg` as the rehearsal
instance, not a not-yet-provisioned production-tier Postgres.

## Dry-run result against real production data (2026-08-02)

Alix ran the dry run on Render's Shell (web service), pointed at the real
`/var/data/dailynest.db` and the real `dailynest_dev_pg` instance. Raw
terminal output:

```
[postgres_backfill] mode=DRY RUN sqlite=/var/data/dailynest.db
[postgres_backfill] tables: 69 (sqlite-only, not backfilled: ['connect_tokens', 'judge_restore_log', 'judge_shadow_results', 'judge_verdict_cache', 'sms_debug_capture']; postgres-only, nothing to backfill: [])
[postgres_backfill] rows: source=492351 would_insert=489904 skipped=2447
[postgres_backfill] report written to /tmp/dailynest_backfill_reports/postgres_backfill_report_20260802T131234.json
```

**My read — two real findings, not yet a clean PASS:**

1. **Five tables exist in production SQLite with no Postgres migration yet:**
   `connect_tokens`, `judge_restore_log`, `judge_shadow_results`,
   `judge_verdict_cache`, `sms_debug_capture`. Not backfilled — the script
   correctly reports them rather than silently skipping or crashing. This
   lines up with something I already flagged as a residual Phase 1 gap in
   the Phase 3 write-up (`add_judge_shadow_result`, `put_judge_cached_verdict`,
   and a few other very-recently-added `database.py` methods have no
   `database_pg.py` translation yet — these are almost certainly the tables
   backing those methods). Action: these need Alembic migrations (same
   pattern as migration `0008` for `texting_beta_requests`) before they can
   ever be backfilled — a small, contained follow-up, not a blocker for
   backfilling the other 69 tables.
2. **2,447 skipped rows — far more than the ~27 the July 30 orphan re-scan
   led us to expect.** Source is internally consistent (492,351 = 489,904 +
   2,447), so this isn't an arithmetic bug in the script's own counters, but
   I don't yet know WHICH tables account for the gap or whether the
   reasons make sense — could be real orphans the July 30 scan's specific
   query set didn't cover (my script checks every FK relationship in the
   schema, not just the ones from that scan), or could be a bug in how I'm
   comparing values. Not calling this clean until I've seen the per-table
   breakdown. Asked Alix for the following one-liner's output (reads the
   JSON report already written, no re-run needed):

   ```
   python3 -c "
   import json
   r = json.load(open('/tmp/dailynest_backfill_reports/postgres_backfill_report_20260802T131234.json'))
   for t, info in sorted(r['per_table'].items(), key=lambda x: -x[1]['skipped_count']):
       if info['skipped_count']:
           print(t, info['skipped_count'], info['skip_reasons'])
   "
   ```

**Per-table skip breakdown, received 2026-08-02:**

```
capture_log 1943 {'user_id -> users.id does not resolve': 1943}
child_history 164 {'user_id -> users.id does not resolve': 164}
user_drips 133 {'user_id -> users.id does not resolve': 133}
learned_senders 109 {'user_id -> users.id does not resolve': 109}
user_tokens 25 {'user_id -> users.id does not resolve': 25}
digest_parents 24 {'user_id -> users.id does not resolve': 24}
radar_run_snapshots 18 {'user_id -> users.id does not resolve': 18}
blocked_senders 10 {'user_id -> users.id does not resolve': 10}
extracted_entities 9 {'user_id -> users.id does not resolve': 9}
households 6 {'primary_user_id -> users.id does not resolve': 6}
children 3 {'user_id -> users.id does not resolve': 3}
digest_jobs 2 {'user_id -> users.id does not resolve': 2}
item_assignments 1 {'user_id -> users.id does not resolve': 1}
```

**Comparison against the July 18 full scan (the last full 16-relationship baseline —
the July 30 update only re-checked user_tokens/children/digest_jobs, not the full set):**

```
table                    jul18     now   delta
blocked_senders             10      10      +0
capture_log                599    1943   +1344
child_history              164     164      +0
children                     3       3      +0
digest_jobs                  2       2      +0
digest_parents              33      24      -9   (recipient_id FK dropped in migration 0006 --
                                                   only user_id counted now, apples-to-oranges)
extracted_entities           8       9      +1
households                   3       6      +3
item_assignments             1       1      +0
learned_senders               8     109   +101
radar_run_snapshots          18      18      +0
user_drips                  118     133     +15
user_tokens                  22      25      +3
```

Everything except `capture_log` and `learned_senders` is flat or grew by single digits —
consistent with ordinary trial churn hitting the already-known cascade gap over ~2 weeks.
`capture_log` (+1,344) and `learned_senders` (+101) are the outliers.

**Follow-up query, to distinguish "the cascade gap is catching more distinct accounts over
time" from "a small number of already-deleted accounts keep generating new rows":**

```sql
SELECT COUNT(DISTINCT user_id) AS distinct_orphan_users FROM capture_log WHERE user_id NOT IN (SELECT id FROM users)
UNION ALL
SELECT COUNT(DISTINCT user_id) FROM learned_senders WHERE user_id NOT IN (SELECT id FROM users);
```

**Result:** `{"count":2,"rows":[{"distinct_orphan_users":6},{"distinct_orphan_users":6}],"truncated":false}`
— **6 distinct users** behind all 1,943 `capture_log` orphans, **6 distinct users** behind all
109 `learned_senders` orphans (possibly overlapping sets).

**My read:** this rules out "the cascade gap is actively spreading to more accounts every
week" — it's a small, bounded number of already-deleted users. What it instead suggests: some
background process that writes to `capture_log`/`learned_senders` (most likely an inbox scan
or sender-classification job) kept running for these ~6 accounts for an extended period AFTER
their `users` row was deleted, rather than this being one-time deletion-cascade debris. That's
a live-processing question, not a backfill-safety question — out of scope for this migration
to chase further, but real enough to flag clearly rather than fold silently into "expected
skips." Recommend this feed into the Stripe/orphan reconciliation effort already underway
rather than opening a separate thread.

**For Checkpoint 1's actual question (is the backfill mechanism safe to run for real):**
yes, on the evidence gathered here. The skip-and-log behavior worked correctly and safely
against real production data regardless of root cause — all 2,447 orphaned rows across 13
tables were skipped and logged individually (no crash, no silent drop), the five
Postgres-migration-missing tables were correctly reported rather than mishandled, and the
source/insert/skip arithmetic is internally consistent (492,351 = 489,904 + 2,447) both before
and after this deeper investigation. The `capture_log`/`learned_senders` finding above is real
and worth acting on, but on a separate, non-blocking track from this checkpoint.

**This checkpoint is now complete from this session's side and ready for hub review** — per
the charter, the PASS/FAIL call itself belongs to the hub, not self-assigned here.

---

<!-- Hub appends VERDICT: PASS / FAIL + reasons below this line. -->

## VERDICT: PASS — with three conditions carried to Checkpoint 2

**Hub review, 2026-08-03. All verification run independently against prod via
/admin/sql; nothing accepted from the report without reproduction.**

**Confirmed:**
- The full 42-relationship orphan scan reproduces the script's skip breakdown
  EXACTLY on every FK-enforced relation: capture_log 1943, child_history 164,
  user_drips 133, learned_senders 109, user_tokens 25, digest_parents(user_id)
  24, radar_run_snapshots 18, blocked_senders 10, extracted_entities 9,
  households 6, children 3, digest_jobs 2, item_assignments 1. Sum = 2,447 =
  the dry run's skipped count. Arithmetic and mechanism independently verified.
- Distinct-orphan-users re-check reproduces 6 / 6 for capture_log /
  learned_senders. The bounded-not-spreading read is right, and the likely
  cause is now KNOWN, not hypothesized: the delete-user path left orphaned
  household/child rows while background jobs kept running for deleted
  accounts — found and fixed 2026-08-02 (delete_user now cascades correctly;
  see Production Log). The 2,447 are historical debris from that closed bug.
  Skip-and-log is the correct treatment; fold cleanup into the existing
  orphan-reconciliation track.
- Baseline row counts recorded for Checkpoint 2's diff (2026-08-03, ~02:5x
  UTC — note the DB moves daily; re-baseline the same hour the real run
  happens): users 59, households 65, children 101, pending_events 4,702,
  action_items 4,756, digest_history 1,374, processed_emails 7,063,
  digest_jobs 1,469, user_tokens 79.

**CONDITION 1 — resolve before the EXECUTE run (the one real find of this
review):** my scan shows **19 orphaned `digest_parents.user_account_id`
references** that the script's skip log does NOT account for (its
digest_parents skips are user_id-reason only). The dry run's 2,447 covers
enforced-FK relations EXCEPT this one. Determine which is true: (a) the
script validates user_account_id and those 19 rows happen to overlap the 24
user_id skips, (b) Postgres carries no FK on user_account_id so they insert
harmlessly, or (c) the real run will fail on those 19 inserts mid-table.
Answer with evidence in the Checkpoint 2 report; if (c), fix before execute.

**CONDITION 2 —** the five sqlite-only tables (connect_tokens,
judge_restore_log, judge_shadow_results, judge_verdict_cache,
sms_debug_capture) need migrations before Checkpoint 3 (dual-write), not
before this rehearsal. One correction to "almost certainly ephemeral":
`judge_restore_log` is the audit-and-re-hide record for 377 founder-authorized
restores from the 2026-08-02 incident (batch restore_20260803T011245). It
must migrate with content intact, not be recreated empty.

**CONDITION 3 —** timing. The rehearsal execute (dev PG target) reads the
full SQLite on the box serving live traffic: outside digest windows
(6:30-8:30 AM/PM ET per the checkpoint) AND inside a founder-approved quiet
window (deploy-freeze discipline; ad traffic evenings). Alix triggers it, so
she picks the moment — this condition just travels with the command.

**Cleared:** the dry run against prod is retroactively fine (it already ran,
read-only, no incident), and the EXECUTE against `dailynest_dev_pg` is
approved once Condition 1 is answered. Nothing here blocks Phase 2 code work
meanwhile.
