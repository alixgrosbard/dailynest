# Checkpoint 2 — Condition 1 answer (pre-execute), then rehearsal results

Per Checkpoint 1's verdict: PASS with three conditions. This file opens with Condition 1,
resolved before the rehearsal execute runs, per the hub's explicit instruction ("Answer with
evidence in the Checkpoint 2 report; if (c), fix before execute"). The full Checkpoint 2
report (row-count parity, skip log, both databases enumerated by the same queries) gets
appended below once the actual `--execute` rehearsal happens.

## Condition 1: the 19 orphaned `digest_parents.user_account_id` references

**Question:** the hub's independent scan found 19 orphaned `user_account_id` references in
`digest_parents` that the script's skip log doesn't show as a distinct reason (its
digest_parents skips are 24, all reason `user_id`). Three options: (a) the script validates
user_account_id and those 19 overlap the 24 user_id skips, (b) Postgres carries no FK on
user_account_id so they insert harmlessly, (c) the real run fails on those 19 mid-table.

**Answer: (a).** The script validates `user_account_id`, and every one of those 19 rows is
already inside the 24 `user_id` skips. Evidence below rules out (b) and (c) directly, then
proves (a) rather than assuming it.

**Ruling out (b) — the FK is real and enforced.** Queried `information_schema` against dev
Postgres directly:

```sql
SELECT conname, confrelid::regclass FROM pg_constraint
WHERE conrelid = 'digest_parents'::regclass AND contype = 'f';
```

Returns two distinct constraints: `digest_parents_user_id_fkey` and
`digest_parents_user_account_id_fkey`, both referencing `users.id`. Both are picked up by
`_pg_foreign_keys()` in `scripts/postgres_backfill.py` (verified — it returns both as separate
rows, not deduped or dropped). (b) is false.

**Ruling out (c) — a bad `user_account_id` gets skipped, not attempted.** Built a synthetic
SQLite test DB with one real user and one `digest_parents` row that has a VALID `user_id` but
an INVALID `user_account_id` (the exact shape Condition 1 asks about — a row that would NOT
be caught if the script only checked `user_id`). Ran the dry run against it:

```
rows: source=3 would_insert=2 skipped=1
```

Report detail for `digest_parents`:
```
skip_reasons: {'user_account_id -> users.id does not resolve': 1}
skip_log[0]: {'fk_column': 'user_account_id', 'fk_value': '<bad-uuid>', 'reason': 'user_account_id -> users.id does not resolve'}
```

The row was correctly skipped and correctly attributed to `user_account_id`, not silently
inserted and not attempted-then-failed. (c) is false — nothing in this shape reaches the
insert statement.

**Confirming (a) with evidence, not inference.** The remaining question: in real production,
do the 19 `user_account_id`-bad rows overlap the 24 `user_id`-bad rows, or are some of them
additional rows the script's reported skip count would have missed?

Read the per-row check in `run_backfill()` (`scripts/postgres_backfill.py:304-315`): for each
row, it loops over every FK column on the table and only sets `bad_fk` (and `break`s) on a
column whose value fails to resolve. A column that resolves fine is simply skipped over — the
loop keeps going to the next FK column. This means order of FK columns only matters for rows
where **both** columns are bad (determines which single reason gets recorded); for a row where
only one column is bad, that column's reason is always the one recorded, regardless of check
order. The synthetic test above is a direct instance of this: `user_id` resolved fine, the loop
moved on, found `user_account_id` bad, and reported that.

Given that mechanism, if production had even one `digest_parents` row with a valid `user_id`
but a bad `user_account_id`, the real dry run's `skip_reasons` for `digest_parents` would show
at least one `user_account_id -> users.id does not resolve` entry. It doesn't — the real dry
run (pasted earlier this checkpoint sequence) reported all 24 digest_parents skips under the
single reason `user_id -> users.id does not resolve`, zero under `user_account_id`.

Therefore: zero production rows have valid `user_id` + bad `user_account_id`. Every row with a
bad `user_account_id` also has a bad `user_id` (or both are bad and `user_id` is the reason
reported). The 19 `user_account_id` orphans are a full subset of the 24 `user_id` orphans —
not 19 additional, uncounted rows. Total digest_parents skip count of 24 already covers all of
them. No script change needed.

**Net effect on the rehearsal:** none. The 2,447 figure from the original dry run already
accounts for every one of these 19 rows (they were already being skipped, just filed under the
`user_id` reason since that's also broken on the same rows). Nothing to fix before execute.

---

## Rehearsal execute — three attempts, three real bugs found, root cause of the third unconfirmed

Alix ran `--execute` against `dailynest_dev_pg` three times on 2026-08-03, each in an
Alix-triggered window. Each attempt surfaced a genuine bug in the backfill script, fixed and
pushed to `main` between attempts. None of these are data-integrity problems — SQLite (the
source) is opened read-only and was never at risk; each finding is about the script's own
robustness against a multi-hour, ~490k-row run.

**Attempt 1 — dropped connection double-faults the whole run.** Died with `psycopg2.
OperationalError: SSL SYSCALL error: EOF detected` mid-table, then crashed a SECOND time
inside its own exception handler trying `ROLLBACK TO SAVEPOINT` on the now-dead connection
(`psycopg2.InterfaceError: cursor already closed`) — an unhandled top-level traceback either
way, no partial report written. Fix (`2880ea7`, cherry-picked to main as `2d1dc11`): split
per-row errors into `CONNECTION_FATAL_ERRORS` (OperationalError/InterfaceError — the socket
itself is gone, stop the run cleanly and write a partial report) versus ordinary per-row
errors (unaffected, still go through the existing SAVEPOINT-rollback-and-continue path).
Added resumability: since each table commits as one transaction, a retry now detects a
table that's already fully migrated (dest count >= source count) and skips it instead of
re-attempting inserts that would all fail as duplicates. Also fixed a latent, unrelated bug
surfaced while building the local test case: `_topological_order` was given every FK in the
full Postgres schema rather than just edges between tables this run actually backfills, so a
Postgres-only table's FK to a common table raised a `KeyError`. All three confirmed locally
against real Postgres before pushing (see commit body for exact test evidence).

**Attempt 2 — one giant transaction per table exhausts the lock table.** Got past the
connection-drop bug cleanly (no double-fault), then failed on `claude_calls` (155,215 rows):
`out of shared memory... increase max_locks_per_transaction`. `batch_size` was already a
`run_backfill()` parameter (default 500) but never wired in — one SAVEPOINT per row inside a
single uncommitted transaction across a table that size outgrows Postgres's lock table long
before any row-count limit. Fix (`07c1db6`, cherry-picked as `3e3f310`... pushed to main):
commit every `batch_size` rows, not just once at table end. Tested locally: a table
pre-seeded with a partial prior commit (simulating a batch that landed before an
interruption) re-runs cleanly through the existing duplicate-key handling, no new crash
surface.

**Attempt 3 — same table, same error, but NOT the same cause.** Failed on `claude_calls`
again, this time with `0/155,392 inserted` — meaning it died on essentially the very first
row, before even one batch of 500 could accumulate. This rules out the batch-commit fix as
the explanation for attempt 3's failure specifically (that fix addresses accumulation WITHIN
a transaction, and there was no accumulation yet). `claude_calls` has no foreign keys and
only 3 lightweight indexes (`pg_constraint`/`pg_indexes` checked directly) — a single insert
there needing a meaningful share of a 6,592-slot lock pool (`max_locks_per_transaction=64` x
`max_connections=103`) is implausible on its own. Points at something concurrent on the
server at that exact moment, not `claude_calls` itself. Tried to reproduce locally via a real
`pg_terminate_backend` kill mid-run against a 400k-row table; local Postgres is fast enough
that the race window was missed both times. **Root cause not confirmed as of this writing.**

Rather than keep guessing, added `_diagnose_connection_loss()` (`f1d907c`, pushed as
`bef533f`): on any `CONNECTION_FATAL_ERRORS`, opens a fresh connection (the dead one can't be
queried) and snapshots `pg_stat_activity` (all sessions, ages, in-flight queries), total
`pg_locks` count, and the top locked relations, into the report. Verified directly against
real Postgres that the function returns sensible data without erroring. If attempt 4 fails
the same way, the report will show who else was connected and what they were doing —
converting an unconfirmed hypothesis into either a confirmed cause or a ruled-out one.

**Status (superseded below, 2026-09-01):** the "root cause not confirmed" line above is now
stale. It was fixed in the codebase on Aug 10/11 (commit history: the `ON CONFLICT DO
NOTHING` generalization referenced in `scripts/postgres_backfill.py`'s inline comments), but
this checkpoint file was never updated to say so — a documentation gap, not a code gap. This
session found and closed that gap. See below.

---

## 2026-09-01 — root cause confirmed (retroactively), plus a fresh hardening pass

**Attempt 3's actual root cause, confirmed by reading the fix already in the codebase:** every
insert was wrapped in its own SAVEPOINT. On a run that's mostly re-covering already-migrated
ground (a resumed attempt against a table that's ~99% there), nearly every row hits the
table's own unique/PK constraint and raises a duplicate-key error, which rolls back that row's
savepoint — and a rolled-back subtransaction still holds its lock until the enclosing
transaction commits. Hundreds of thousands of held-then-rolled-back locks in one uncommitted
transaction is what actually exhausted Postgres's lock table, not memory, not a type mismatch,
and not something else running on the server concurrently. This explains attempt 3's specific
symptom (0/155,392 inserted, i.e. it died almost immediately): on a near-fully-migrated table,
nearly every row is a duplicate from the first one. The fix, already in the code before this
session started: a bare `ON CONFLICT DO NOTHING` on every insert (no conflict target needed,
so it works uniformly across identity-int, text, UUID, and composite keys) turns a duplicate
into a plain no-op instead of an exception — no rollback, no held lock. First confirmed on
`affordance_clicks` and `claude_calls`; an earlier, identity-column-only version of the fix
(`ffd5986`) left `capture_log` uncovered (its PK, `log_id`, isn't an identity column) and hit
the identical storm there next, which is why the bare/uniform form is what's in the code now.

**This session's job was to validate that fix and harden the script further — not to
re-diagnose something already solved.** Six real problems found and fixed today, every one
proven against a REAL local Postgres (Postgres 16, not mocked) running the actual project
schema — `python3 -m alembic upgrade head` applied cleanly to a fresh database at the current
head (0041), and a real SQLite database was built through `database.py`'s own `_init_db()`
(88 tables) and seeded through the real `create_user`/`add_child`/`record_claude_call` API,
then actually backfilled end-to-end and actually verified:

1. **No target-database guard.** Nothing stopped a mistyped or stale `DATABASE_URL` from
   pointing `--execute` at the wrong Postgres database — this script structurally can't hold a
   list of "known prod hosts" (the migration charter says this session never holds prod
   credentials), so the only trustworthy check is the live connection's own
   `current_database()` matched against what the operator names out loud. Fixed: `--execute`
   now refuses to run without `--expect-db-name`, checked before any table is touched.
2. **Whole tables loaded into memory.** `cur.fetchall()` materialized every row of a table
   before inserting any of them. Fixed: iterates the SQLite cursor directly (`for row in cur`),
   which pulls incrementally at the C level — no behavior change, no memory spike on a large
   table (email bodies, `claude_calls`).
3. **No TCP keepalives.** A multi-hour run with long gaps between big tables could sit behind
   a NAT/load-balancer that silently drops an idle connection with no FIN either side sees —
   plausibly part of why attempt 1 hit a dropped socket. Fixed: `keepalives_idle=30` so a dead
   socket surfaces within tens of seconds via the existing `CONNECTION_FATAL_ERRORS` path,
   instead of hanging until the next write times out.
4. **No point-in-time snapshot.** Each table's `SELECT` ran at whatever moment the run reached
   it — on a multi-hour run against the LIVE production disk (which is still being written by
   the app the whole time), table A read at minute 5 and table B read at minute 90 aren't
   guaranteed to reflect the same instant. Fixed: `--execute` now takes a snapshot via
   SQLite's own online backup API before reading anything (skippable with `--no-snapshot` for
   a fast local rehearsal against an already-static file).
5. **Identity sequence never bumped on a resumed table.** The `continue` that skips an
   already-fully-migrated table happens BEFORE the sequence-bump code ever runs. Invisible
   during the rehearsal itself (nothing reads from Postgres yet), but the first real
   DEFAULT-id insert after cutover would collide with a backfilled row on any table a resumed
   attempt skipped past. Fixed and proven with a real test: ran a real backfill, manually
   broke the sequence back to a bad state, ran a second attempt that hit the resumed/skip
   branch, confirmed the sequence came back correct.
6. **Two failure classes were invisible to the "Clean." verdict.** An unexpected per-row
   insert error (a real bug the FK precheck didn't anticipate) reduced both `expected` and
   `actual` in the row-count math by the same amount, so it could pass verification cleanly
   while still representing real data loss. Same for a column present in SQLite but missing
   in Postgres — the row still lands, just without that column's data, and nothing surfaced
   it. Fixed: both now force `exit_code = 1` and an explicit "NOT CLEAN" message, checked
   independently of the row-count math.

**New second script: `scripts/postgres_backfill_verify.py`.** Runs after a clean `--execute`
and checks what row counts structurally can't: exact primary-key set parity (every SQLite PK
not present in Postgres must be accounted for by that run's own skip log, not just "the counts
happened to work out"), a canonical content hash per matched row (catches value-level
corruption a presence/absence check would miss), and identity-sequence sanity
(`nextval() > MAX(id)`, independent of script #1's own bookkeeping). Full docstring in the
file for exactly what the content-hash check does and doesn't prove.

**Running it against the real schema found one more real thing on the spot:** four tables —
`processed_emails` (the entire scan-dedup mechanism), `detected_camps`, `camp_backfill_queue`,
`pdf_retry_queue` — declare a composite PRIMARY KEY in SQLite but only a UNIQUE constraint on
the same columns in Postgres (the Alembic migrations never added an explicit composite PK).
Functionally equivalent for uniqueness and for the backfill's own `ON CONFLICT DO NOTHING`
(confirmed: the real backfill run against these tables worked fine), but the verify script's
first version only looked for `PRIMARY KEY` and silently couldn't check any of these four —
including the most operationally important one in the whole schema. Fixed the same session:
falls back to a UNIQUE constraint whose column SET matches the SQLite side. After the fix,
running against the real 87-table schema: only ONE table remains unverifiable —
`school_calendar_announcements`, which genuinely has no declared primary key in SQLite either
(confirmed via `PRAGMA table_info`) — nothing to fix there, just a table this method can't
key-compare.

**End-to-end proof, today, against the real schema (not a toy):**

```
[postgres_backfill] mode=EXECUTE sqlite=/tmp/rehearsal.db
[postgres_backfill] target confirmed: current_database() = 'dailynest_dev_pg_rehearsal'
[postgres_backfill] tables: 87 (sqlite-only, not backfilled: []; postgres-only, nothing to backfill: ['texting_beta_requests'])
[postgres_backfill] rows: source=7 inserted=6 skipped=0
[postgres_backfill] verification: every table's actual Postgres count matches source_count -
skipped_count, no unexpected insert errors, no dropped columns. Clean on this script's own
checks -- still run scripts/postgres_backfill_verify.py [...]

[postgres_backfill_verify] tables checked: 86 (no comparable PK, skipped: 1)
[postgres_backfill_verify]   NOTE -- these tables were NOT verified (no matching PK found,
can't key-compare rows): ['school_calendar_announcements']
[postgres_backfill_verify] CLEAN: exact PK parity (reconciled against the skip log), matched
content hashes, sane identity sequences.
```

The "1 fewer inserted than would-insert" (7 would-insert in dry-run vs. 6 inserted in
execute) is the resumability logic working correctly, not a bug: one row (`trial_experiment_meta`,
a config-style seed row) was already present via the Alembic migration itself, correctly
detected as `already_migrated` and skipped rather than double-inserted.

Also surfaced, worth a human's eyes but not a defect: `tables_in_postgres_only:
['texting_beta_requests']` — a table exists in the Postgres schema with no SQLite source. Not
something this backfill needs to touch (nothing to migrate INTO an empty source), just worth
knowing before cutover.

**17 new automated tests, all passing against a real local Postgres** (not mocked):
`tests/test_postgres_backfill_hardening.py` (10 tests — the target guard, the resume/sequence
fix, unexpected-error and dropped-column detection, the snapshot mechanism) and
`tests/test_postgres_backfill_verify.py` (7 tests — clean-run verification, each of the three
failure classes it catches, and the composite-key-via-unique-constraint fallback).

**What this session did NOT do, per the migration charter:** did not run this against
production SQLite or the real `dailynest_dev_pg` instance — this session holds no prod
credentials and the charter is explicit that the backfill runs as a repo script ON Render,
triggered by Alix, after checkpoint approval. Everything above is proven against a local
Postgres and a locally-built SQLite database with the real schema and real (synthetic) data
shapes. The next real step is Alix or the hub running `docs/postgres/REHEARSAL_RUNBOOK.md`'s
steps against the real `dailynest_dev_pg` instance, in the quiet window.

**Status: ready for the next real rehearsal attempt.** Nothing here changes SQLite's status as
the live, authoritative database.


## 2026-09-09 translation session (migration step 3)

**Claim:** every public method on the SQLite `Database` class now has a
same-named Postgres twin, except the five boot-only bootstrap routines that
have no Postgres meaning. Nothing in `database.py` changed, so the SQLite
path is byte-identical; dual-write stays off; no production credential,
deploy, env var or Render service was touched.

**Numbers.** Start of session: 94 names on `Database` with no twin on
`PostgresDatabase` (87 public + 7 private helpers; the brief's "~87" was the
public diff). End of session: 8, all SQLite-only internals (`_get_connection`,
`_init_db` and its two guard constants, `backfill_households`,
`backfill_household_schedules`, `normalize_school_names`, and one constant the
twin already reads off the SQLite class). Full ranking, exclusions, the
raw-SQL file map (34 / 43 / 39 / 69 depending on the filter, all four stated)
and the `Database(` construction count (539 sites in 52 files outside tests
and scripts) are in `docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md`.

**What was translated (87 public + 2 private, three commits):** batch A, the
letter-send / watchdog / recovery / family-ledger / judge-cache / census
reads and claims (28); batch B, billing webhooks, CRM lifecycle sends and
dunning, trial-ending eligibility, connect tokens, the card-before-trial
experiment, partner rewards, onboarding funnel (39); batch C, texting
corrections, weekly-number snapshots, grade-ask stamps, the two founder
account audits, orphaned-reference cleanup and the three one-time
remediation sweeps (20). Shared constants and pure-Python helpers are read
off the SQLite class by name (measurement-parity rule), never copied.

**Needs a migration:** nothing. Every table and column these methods touch
exists at Alembic head 0043 (checked on a fresh `alembic upgrade head`
database: 89 tables, 949 columns).

**A real Postgres ran.** Postgres 16.13 in the sandbox, `alembic upgrade head`
applied cleanly to 0043. New file `tests/test_database_dual_translation.py`:
47 test functions, each run against SQLite AND that Postgres, 94/94 passing.
The tests caught one real translation bug before commit (a `%`-formatted
`IN` list that ate the `user_id` placeholder in `get_census_bodies`).

**Regression, same Postgres.** Every test file that imports `database_pg`
or `dual_write`, plus `test_database_dual`, `test_schema_drift`,
`test_gate_selectors_dual_variant`: **1713 passed, 9 failed**. The 9 are the
identical set that fails on `main` before this session's first commit
(baseline run: 1078 passed, 9 failed on the four dual/drift files) — the
`add_action_item` stage-1 dedup case, `has_running_digest_job_false_when_idle`,
two `delete_user` household-invite cases, and the five orphaned-household
find/repair cases, all `[postgres]`. Pre-existing, not touched here, listed
so the next session does not mistake them for new.

**What remains after this step:**
- `dual_write.WRITE_METHODS` on `main` was deliberately not edited (the PR
  branch carries the re-audited list; editing here would only conflict).
  Running the PR branch's audit script against this tree: nothing in
  WRITE_METHODS is missing from either backend; only the two bootstrap
  routines lack a twin (down from 33). **Two names it calls "safe to add"
  are not:** `mint_connect_token` (generates the token itself) and
  `save_weekly_number_snapshot` (returns a database-generated id the caller
  passes back) — the same id-generation class as the documented 28, in a
  shape the audit regex does not see. Recorded in the inventory for the
  Checkpoint 3 review.
- One caller does not tolerate the Postgres twin's datetime yet:
  `lifecycle.py:734` slices `trial_ends_at[:10]`. One-line fix when that
  path is wired; not changed here because it is a caller and the SQLite
  bytes must not move.
- The 39 non-backend files with raw SQL (7 of them on the letter-send path)
  still need the file-by-file "fail closed on Postgres by design" pass the
  worker-split design describes. That is the next step, not this one.
- The wiring gap the dual-write enable plan named (no shared `Database`
  factory, 539 construction sites) is unchanged.

---

## 2026-09-09, raw-SQL file pass (migration step 3b)

**Claim:** all seven of the letter-send-path "Core" raw-SQL files named in
the translation inventory (`digest_sender.py`, `first_letter_freeze.py`,
`scheduler.py`, `main.py`, `oneshot_digest.py`, `digest_recovery.py`,
`missed_digest_watchdog.py`) now contain zero direct `sqlite3`/`_connection()`
calls. Every raw SELECT they used to run inline is now a real method on
both `Database` and `PostgresDatabase`, following the file's existing
placeholder/row-shape/relative-date conventions. Nothing in `database.py`'s
existing methods changed shape (only additions); the SQLite path for every
one of these files is unchanged when Postgres is not configured, because
every new method's SQLite half is byte-identical to the inline SQL it
replaced. Neither of the two flagged id-generation hazards was added to
`dual_write.WRITE_METHODS` — that stays out of scope, per the charter, for
this session.

**The two flagged hazards, fixed at the root, not patched around:**
`mint_connect_token` and `save_weekly_number_snapshot` each gained an
optional override parameter (`raw_token=` and `id=` respectively) on both
backends, defaulting to today's auto-generate behavior so no existing
caller or SQLite byte moves. This is the real fix `dual_write.py`'s module
docstring already asks for on the documented 28 id-generators — an
optional override so a future dual-write shim can capture the primary's
generated value and hand it to the secondary, instead of letting each
backend mint its own. **A genuine Postgres-only gap was caught by actually
running this against real Postgres, not by reading the DDL:**
`weekly_number_snapshots.id` is `GENERATED ALWAYS AS IDENTITY`, and
Postgres refuses an explicit `id` value there unless the INSERT says
`OVERRIDING SYSTEM VALUE` — SQLite's `AUTOINCREMENT` has no such
restriction. First implementation attempt looked correct and failed only
when actually executed; fixed and re-verified. **The audit script's own
blind spot is unchanged** (it lives on the other PR branch, untouched
here): its `ID_GEN_PATTERNS` regex only scans `database.py` for
`uuid.uuid4()` / `RETURNING id`, so it still cannot see
`secrets.token_urlsafe(...)` or `cursor.lastrowid` as id-generation shapes
and will keep calling both of these "safe to add" until that regex is
widened. Recorded so whoever next runs that audit doesn't trust its
verdict on these two names.

`lifecycle.py:734`'s `trial_ends_at[:10]` slice is now
`str(trial_ends_at or 'once')[:10]` — a no-op on SQLite's text value,
correct on the Postgres twin's datetime, output identical either way.

**17 new dual-backend methods**, each verified against a real local
Postgres (16.13, migrated to Alembic head 0043) beyond the pytest suite —
direct smoke tests exercising both the empty/negative path and a
positive path with real inserted rows, specifically because a mocked test
cannot catch a dialect gap like the identity-column one above:
`count_digest_jobs_since` (gained an `exclude_status` param),
`has_digest_history`, `has_digest_history_for_any`, `count_digest_history`,
`has_running_initial_scan_job`, `has_successful_initial_scan`,
`get_latest_sending_digest_job`, `household_earliest_active_member_created_at`,
`first_letters_candidate_user_ids`, `active_onboarded_user_ids`,
`get_pipeline_stored_since`, `is_item_hidden_and_not_recovered`,
`get_pending_activation_footer_patterns`, `get_today_safety_net_events`,
`get_today_safety_net_actions`, `get_pending_events_sender_cohort_raw`,
`get_past_event_anchors`.

**The highest-risk block touched:** `digest_sender.py`'s TODAY SAFETY NET
(the May 8 2026 incident guard CLAUDE.md calls "the single most important
guarantee of this product"). Only the two raw reads moved into
`get_today_safety_net_events` / `get_today_safety_net_actions`; every line
of the surrounding re-injection, intentional-drop-honoring, and dedup
logic in `digest_sender.py` is untouched. Verified with a real inserted
event and action against Postgres (insert → visible → hidden → excluded →
unhidden → visible again), plus the full existing render-path test suite.

**Regression, same Postgres:** `test_database_dual.py` + `test_dual_write.py`
+ `test_schema_drift.py` + `test_gate_selectors_dual_variant.py` +
`test_database_dual_translation.py` = **1172 passed, 9 failed**, run
twice (once mid-session, once after a final comment-wording cleanup) —
identical set both times, and identical to the count/names the 2026-09-09
translation session already recorded above (`add_action_item` stage-1
dedup, `has_running_digest_job_false_when_idle`, two `delete_user`
household-invite cases, five orphaned-household find/repair cases, all
`[postgres]`). Confirmed one of them (`test_first_digest_on_schedule.py::
TestWatchdogFirstDigestPending::test_flag_off_same_shape_keeps_todays_taxonomy`)
fails identically with this session's changes stashed out, i.e. on the
pre-session tree — not something this pass introduced. A broader sweep of
49 test files touching the 7 core files and their downstream renderers
(digest send, hide-authority, today-safety-net, stale-today, freeze/park,
recovery, watchdog, connect tokens, weekly number, households,
entitlement) also ran clean modulo that same one pre-existing failure.

**What remains:**
- ~27-32 non-core raw-SQL files (filter-dependent), `web_server.py`'s
  ~220 admin-diagnostic sites still the overwhelming majority. None sit on
  the letter-send path; the worker-split design's own call that these can
  reasonably 500 post-cutover without customer impact was not
  re-litigated. Quality-over-count: this session stopped at the 7 core
  files rather than starting a partial pass on the admin surface.
- The dual-write audit's blind spot on `secrets.token_urlsafe` /
  `cursor.lastrowid` shapes (above) — a note for the Checkpoint 3 review,
  not fixed here since the script lives on the other branch.
- The 539-site `Database(` construction wiring gap is unchanged; out of
  scope for a raw-SQL translation pass.

Full detail (file-by-file before/after, every method's docstring
rationale) is in `docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md`'s own
same-dated addendum.

---

## 2026-09-11, raw-SQL admin-file pass (migration step 3c)

**Claim:** re-measuring fresh (branch tip `5cf35567`, three PRs and
several days after the 2026-09-09 sessions) found that three of the seven
"Core" letter-send files that session had brought to zero raw-SQL
sites -- `first_letter_freeze.py`, `oneshot_digest.py`, and a fourth file
never on that session's radar at all, `briefing_changes.py` -- had grown
NEW raw SQL in the interim, from a schedule-change / writer-correction
feature (`briefing_state.py` + `briefing_changes.py`) that shipped with
zero Postgres support: not a translation gap, an outright missing method
that would have raised `AttributeError` on Postgres. Treated as
Core-tier priority per the task brief's own instruction for a new file
found on the send path, not filed as routine admin-tier backlog.

All six files with raw SQL found and fixed this session (see the
dated inventory addendum for the full file-by-file account):
`first_letter_freeze.py`, `oneshot_digest.py`, `briefing_changes.py`,
`billing.py`, `digest_safety_gate.py`, `backup_service.py`. Every raw
SELECT/UPDATE they used to run against a raw SQLite handle is now a real
method on both `database.Database` and `database_pg.PostgresDatabase`.
The one new module, `briefing_state_pg.py`, is the Postgres-flavored twin
of `briefing_state.py`'s SQL-touching functions (pure predicates shared
by name, not copied, per the measurement-parity rule); `claim_briefing_change_ids`
uses a different, race-safe locking strategy on Postgres (`INSERT ... ON
CONFLICT DO NOTHING RETURNING` instead of SQLite's `BEGIN IMMEDIATE`) but
the identical contract.

**File counts** (git-grep against the exact starting commit, not
reconstructed from memory):

| Filter | Before (5cf35567) | After |
|---|---:|---:|
| `_connection()`, excl. backends/tests/scripts | 30 | 27 |
| Same, incl. `scripts/` | 39 | 36 |
| `_connection()` OR `import sqlite3`, excl. scripts | 35 | 32 |
| Same union, incl. `scripts/` | 65 | 62 |

**Needs a migration:** nothing. Every table touched (`briefing_item_state`,
`briefing_schedule_changes`, `briefing_change_claims`, `digest_history`,
`email_events`, `held_digests`, `pending_events`, `action_items`,
`digest_jobs`, `households`, `users`, `digest_quality_events`) already
exists at Alembic head 0046.

**A real Postgres ran.** Postgres 16.13, `alembic upgrade head` to 0046
(a fresh database this session -- three migrations ahead of the
2026-09-09 sessions' head of 0043, itself evidence of how much moved on
`main` in between). Every new/changed method was smoke-tested directly
against BOTH backends beyond the pytest suite, positive and negative
paths (a full script, not just assertions): `legacy_active_user_ids_without_household`,
`has_running_freeze_build_job`, `update_pending_event_end_time_if_source`,
`get_schedule_change_event_ids`, `get_unconfirmed_schedule_changes`,
`get_last_delivered_digest_snapshot`, `claim_briefing_change_ids` (own
reclaim, contested-by-another-owner, mixed contested+new),
`freeze_held_digest_change_notices` (status-guard refusal), `register_briefing_item_source`
+ `get_briefing_remember_state` + `apply_briefing_state_updates` including
the harder `schedule_only=True` field-quote-verification branch (a proven
time-move written to `pending_events` and recorded in
`briefing_schedule_changes`) + `annotate_sms_candidates`,
`set_household_billing_tier`, `deactivate_household_and_members`,
`set_item_child_name` (both `event` and `action` kinds, plus a
mismatched-user refusal), `get_latest_quality_event_by_kind` +
`get_recent_quality_events_by_kind` (through the real `backup_service`
callers, not just the raw DB methods). All passed identically on both
backends.

**Regression, real Postgres, a FRESH database** (the first full run
picked up leftover rows from this session's own manual smoke testing --
one `find_orphaned_user_refs` test failed on data this session's own
smoke script had left behind, not on anything the code changes did; a
clean re-run on a freshly migrated database did not reproduce it, and
that is the number reported here, not the contaminated one):
`test_database_dual.py` + `test_dual_write.py` + `test_schema_drift.py`
+ `test_gate_selectors_dual_variant.py` + `test_database_dual_translation.py`
= **1174 passed, 9 failed**. The 9 are the identical set every prior
session's checkpoint has named (`add_action_item` stage-1 dedup,
`has_running_digest_job_false_when_idle`, two `delete_user`
household-invite cases, five orphaned-household find/repair cases, all
`[postgres]`) -- reconfirmed by name, not just by count. Zero new
failures from this session's changes.

`tests/test_briefing_changes.py` needed one fixture update: its own
minimal `_Db` test double (used by 4 tests around
`load_last_delivered_snapshot`) gained the one real method that function
now calls instead of raw SQL, mirroring the query that moved into
`database.py`; all 29 tests in that file pass.

Broader sweep across every area touched, all passing: `test_briefing_state.py`
+ `test_briefing_reinstatement.py` + `test_confirmed_schedule_changes.py`
(35 passed, including the existing SQLite-side claim-race test against
`claim_briefing_change_ids`), `test_first_letter_freeze.py` +
`test_digest_safety_gate.py` + `test_household_billing.py` (227 passed, 2
xfailed -- pre-existing), `test_backup_service.py` (37 passed),
`test_oneshot_digest.py` plus 5 more oneshot test files (304 passed), and
a 27-file sweep of every test importing `billing` (614 passed, 3 failed
-- all 3 are static-source-text assertions about `web_server.py`
onboarding routes and `templates/onboard/plan.html`, confirmed
pre-existing via `git diff --stat` showing zero changes to either file
this session).

**What remains:** 24 non-core files still open a raw SQLite handle
(`_connection()`-only, excl. scripts), `web_server.py`'s ~220
admin-diagnostic sites overwhelmingly dominating -- matching the
worker-split design's standing call that these can reasonably 500 on
Postgres post-cutover without customer impact. The one lesson worth
repeating for whoever picks this branch up next: **re-run the file scan
fresh, every time** -- this session's entire finding was that three files
believed done had silently regrown raw SQL in two days of ordinary
feature work, and the same can happen again before this branch is next
touched.

Full detail (every new method's rationale, the `briefing_state_pg.py`
design reasoning, the `claim_briefing_change_ids` locking-strategy
writeup) is in `docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md`'s
2026-09-11 addendum.

Commits: `a16886fa` (schedule-change engine + the three send-path files),
`33aaaccc` (billing, first-digest review, backup status). Branch
`claude/postgres-admin-files`, pushed to origin, no PR opened per the
task instructions.

## 2026-09-20, pre-rehearsal readiness pass (Claude Code, Opus 5)

**Claim:** the migration tooling is proven at the current Alembic head
(0054) end to end, all seven letter-send-path files are still free of raw
SQL, and the real rehearsal is **blocked on the state of the target
database**, not on the code. `dailynest_dev_pg` must be reset and upgraded
before step 1 of the runbook; `REHEARSAL_RUNBOOK.md` now opens with that as
Step 0.

**Nothing in this pass touched production, held a production credential, or
wrote to `dailynest_dev_pg`.** The one thing done against the Render dev
instance was a single read-only `SELECT` through the Render MCP tool, to
answer "what state is the rehearsal target actually in."

### Evidence

Environment: Postgres 16.13 local, schema built by the repo's own Alembic
chain; SQLite built by `database.py:_init_db()`, not hand-rolled.

1. **Alembic chain, clean to head.** Fresh database, `alembic upgrade head`
   → `0054`, 54 migrations, no errors. Separately: a database stamped at
   `0028` with real rows in `users` and `children` upgrades `0028 -> 0054`
   cleanly and preserves those rows (2/2 before, 2/2 after).
2. **Migration tooling tests at head: 130 passed, 0 failed.**
   - `test_postgres_backfill_hardening.py`, `test_postgres_backfill_verify.py`,
     `test_dual_write_parity_check.py` — 26 passed.
   - `test_database_dual_translation.py`, `test_dual_write.py` against a real
     Postgres migrated to 0054 — 104 passed.
3. **Full local rehearsal, all three runbook steps, CLEAN.** Synthetic
   SQLite (5 users, 6 children incl. one deliberate FK orphan, 22 rows
   across 97 tables) against a head-0054 Postgres:
   - Step 1 dry run: 96 tables, `source=22 would_insert=21 skipped=1`.
     Notably `sqlite-only, not backfilled: []` — at head, every SQLite table
     has a Postgres twin. Four Postgres-only tables named, nothing to copy.
   - Step 2 execute: `source=22 inserted=20 skipped=1`, the skip being the
     planted orphan, reported as `user_id -> users.id does not resolve`.
     Verdict `Clean.`
   - Step 3 independent verify: **CLEAN** — exact PK parity, matched content
     hashes, sane identity sequences. 95 tables checked, 1 skipped
     (`school_calendar_announcements`, the one documented no-PK table — the
     list has not grown).
   - Target guard re-proven: `--expect-db-name dailynest_prod` against a
     database actually named `dn_rehearsal` refuses to run and exits 1.
4. **Raw-SQL regrowth check on the seven letter-send-path files:** zero
   `sqlite3.connect` / `_connection()` / `.cursor()` calls in
   `digest_sender.py`, `first_letter_freeze.py`, `scheduler.py`, `main.py`,
   `oneshot_digest.py`, `digest_recovery.py`, `missed_digest_watchdog.py`.
   No regrowth since the 2026-09-11 pass, and the #486 restore did not
   reintroduce any. 30 non-backend files still carry raw SQL, almost all
   `web_server.py` admin-diagnostic routes — unchanged scope from 09-11.

### The blocker, measured not assumed

Read-only query against `dailynest_dev_pg` on 2026-09-20:

```
alembic_head = 0028      (repo head is 0054 -- 26 migrations behind)
table_count  = 79        (a database at head has 96 the backfill wants)
users        = 76
digest_history = 1,383
claude_calls = 169,328
```

The row counts are leftovers from rehearsal attempts 1-5 (instance last
updated 2026-08-10). They matter because `postgres_backfill.py` treats a
table as already-migrated when `dest_count >= source_count`.

Reproduced locally to be sure rather than reasoning about it: a head-0054
Postgres seeded with 9 leftover `users` rows, backfilled from a SQLite
holding 5 real users, inserted **zero** users and then failed `children`,
`households` and `digest_parents` on foreign keys. Final line was
`⚠️ UNEXPECTED INSERT ERRORS in 3 table(s)` — so the script fails loudly
rather than reporting a false clean, which is the script behaving correctly.
It still costs the whole quiet window.

### One type-compatibility note

SQLite stores text in a column declared `INTEGER` without complaint;
Postgres rejects it. Local rehearsal hit this on `children.grade` with
synthetic data (`'1st'`). `Database.add_child` types `grade` as `int`, so
production is probably clean — but that is an inference, not a measurement,
and it is cheap to check. Added to the runbook as Step 0b:

```sql
SELECT count(*) FROM children
 WHERE grade IS NOT NULL AND typeof(grade) NOT IN ('integer', 'null');
```

### What this unblocks

Nothing about the code is in the way of the rehearsal. What is needed is a
quiet window (02:00-08:00 UTC, skip 07:15-07:50) and someone with Render
access to run Step 0, then Steps 1-3 as written. No agent holds those
credentials, per the charter.

### 2026-09-20, follow-up: the guard, not just the note

The readiness pass above ended with "someone must remember to reset the
target first," which is the kind of instruction that gets skipped at 3am.
`postgres_backfill.py` now refuses to start on either condition instead.

**Guard 1 — target schema behind the repo's head.** `_check_target_schema_version`
compares the destination's `alembic_version` against the head derived from
`migrations/versions/` (the one revision nothing names as its
`down_revision`, worked out by reading the files — this script runs
standalone on Render and cannot assume alembic is importable). `--execute`
refuses; a dry run warns and continues, since surfacing this is the dry
run's job. Fails open: an unreadable chain or an unstamped target is
reported, never blocked.

**Guard 2 — destination rows that did not come from this source.**
`_check_target_has_no_foreign_rows` compares primary keys, sampled at
`FOREIGN_ROW_SAMPLE` (5,000) per table. `--execute` refuses; dry run warns.
`--resume` is the escape hatch.

The second guard's first implementation asked "is the target empty," and
running it against a real head-0054 database immediately proved that wrong:
migration 0040 seeds a row into `trial_experiment_meta`, and SQLite's own
`_init_db` seeds the same key, so a freshly migrated target is never empty
and an emptiness test would have refused every honest run. Asking whether
the rows are FOREIGN answers the question that actually matters and needs
no hand-maintained list of seeded tables. It also means **a genuine resume
is never blocked** — rows a previous run of this source put there share its
keys — so the resumability the 2026-09-01 hardening pass built is intact.
`--resume` is only for resuming against a newer source snapshot.

Both guards run before any write, and both record what they saw in the JSON
report (`target_schema`, `target_foreign_rows`) so the checkpoint can carry
it.

**Evidence** (real local Postgres 16, schema built by the repo's own Alembic
chain, source SQLite built by `database.py:_init_db()`):

| case | expected | result |
|---|---|---|
| fresh target at head, `--execute` | proceeds | proceeds, `inserted=20 skipped=1`, Clean |
| stale target at head (9 foreign users), `--execute` | refuses | refuses, exit 1, names `users=9`, zero writes |
| target at 0028, `--execute` | refuses | refuses, exit 1, names 0028 vs 0054 |
| target at 0028, dry run | warns, continues | warns, still prints its preview |
| second run of same source, no `--resume` | proceeds | proceeds — keys match, correctly not foreign |
| second run with `--resume` | proceeds | proceeds |

Tests: `tests/test_postgres_backfill_preflight.py`, 12 cases, all against a
real Postgres. Full migration-tooling suite after the change: **38 passed**
(26 pre-existing + 12 new), ruff clean.

## 2026-09-22, the reset paste must not freeze yesterday's version

The Sept 20 write-up above is still true for that day: head was `0054`.
The next morning the zip-code column shipped as migration `0055`, and the
chain test on `main` was left expecting `0054`, so it failed the moment
both files were in the same tree. The one-paste reset in the runbook would
have rebuilt the practice database to `0055` and then told Alix to look for
`0054`.

The paste now reads the version from the migration files on the machine it
runs on — the same question the backfill's schema guard asks — and it reads
that **before** it empties anything. A rebuild that does not land on that
version, or that still has users, stops instead of printing a success line.
The chain test's newest revision is `0055`, hanging off `0054`. The Sept 20
evidence above is left as that day's measurement.

Rechecked the same day: the seven letter-send files named in the Sept 20
evidence still have no raw SQLite calls.

## 2026-09-26, attempt 6 on Render: one table stopped it
The practice database was reset to `0055` with zero users, the dry run was
clean, and the real copy ran end to end (after a Shell drop and a deploy at
11:31pm ET restarted it once; resume worked both times). It finished NOT
CLEAN on exactly one table, `family_ledger`: rows written before 2026-08-11
hold a raw email Date header (`... -0400 (EDT)`) in `evidence_date`, which
SQLite keeps as text and Postgres rejects. The Aug 11 fix only changed new
writes. The backfill now converts that one shape to UTC before inserting,
and the checker reads the source the same way. Re-running the same command
fills only the missing rows; nothing needs resetting.
The same run also flagged `digest_history.subject_lead_type` and
`subject_lead_consequence` as missing in Postgres. Those came from a subject
experiment reverted on 2026-06-13 after its ALTER TABLE had already run in
production; no code reads them. The backfill now leaves exactly those two
behind and lists them as retired. Any other missing column still fails.
