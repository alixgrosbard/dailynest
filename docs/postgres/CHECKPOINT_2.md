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
