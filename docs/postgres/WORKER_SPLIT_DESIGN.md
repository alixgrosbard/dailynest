# Worker-split design — 2026-09-01

**Design only, per the migration charter — no Render service created this
session.** This doc is what someone would build FROM, once Postgres cutover
lands and Alix says go on splitting the scheduler off the web service.

## Why this is the actual capacity unlock

Adding gunicorn workers on the current service does not help: `_start_scheduler`
(`web_server.py:848`) takes a local `/tmp` `flock` so exactly one worker runs
the scheduler and every digest thread it spawns. That lock is also
single-box-only by construction — it lives on one container's filesystem. A
second Render web service instance would take its OWN separate `/tmp` lock
and run its OWN scheduler, double-sending every digest. The lock isn't a bug
to patch, it's solving the right problem for the wrong (single-box) world;
splitting the scheduler onto its own service means solving the SAME problem
(exactly one scheduler) across boxes, which needs a shared source of truth —
Postgres, once it's live.

## Part 1 — the scheduler-owned side-job inventory

Everything below runs today inside `_start_scheduler()` (`web_server.py:848`–1677),
gated by the same `/tmp` flock. On a worker split, ALL of it moves to the
new Background Worker service; the web service's `_start_scheduler()` call
is deleted (or reduced to nothing — see Part 4), and the web service goes
back to serving HTTP only.

**4 fire-once boot threads** (run once at process start, not on an interval):

| Job | What it does |
|---|---|
| code-test-sends | Founder/test-bed validation sends, exactly-once via `code_test_sends.py`'s durable DB claim |
| school-calendar-seed | Merges published school-year calendars (Avenues, ECFS, …) onto disk at boot |
| retro-cleanup | One-shot 2026-08-12 outage cleanup, gated by `RETRO_CLEANUP_ON_BOOT` |
| account-diagnostics (boot lane) | Founder failure-trail emails for stalled accounts, exactly-once via a `diag:`-prefixed durable claim |

**23 recurring interval jobs**, by cadence:

| Cadence | Jobs |
|---|---|
| Every 1 min | Send-hold review releaser |
| Every 5 min | Blog board publish-now; Right-moment SMS tick |
| Every 10 min | Boot-lane diagnostic/probe queue resilience |
| Every 15 min | Drip email processor; Digest 2.0 grade-then-promote wave *(cadence needs re-confirming against source — grepped alongside the 15-min group)* |
| Every 1 hour | Abandoned-billing follow-up; Incomplete-onboarding follow-up; Re-auth rescue; Trial-ending notice; Trial-experiment expired sweep; CRM money-protection processor; CRM onboarding lifecycle processor; Summer camp blast processor |
| Daily-ish (via `next_run_time` offsets / other triggers) | Stale digest job sweep; Demo funnel briefing dispatch; Nightly pending_events backfill from child_history; Nightly discovery_telemetry TTL purge (>90d); Morning QA merged report; Digest 2.0 daily scoreboard; Dress rehearsal (1h before each send); Coverage sweep; Off-site encrypted DB backup to R2 |

**Plus the actual digest-sending engine itself** — `MultiUserScheduler`
(`scheduler.py`), which schedules and fires each user's own digest job at
their own `digest_time` in their own timezone. This is the job that
matters most: every digest-writing thread the CLAUDE.md file already flags
as sharing one process spawns from here.

**Re-verify this exact list against `web_server.py:848`–1677 before building
anything** — this was read today (2026-09-01) and cadences for two jobs
(the 15-min group) weren't cleanly separable by a quick grep; a real build
should read the function line by line, not trust this table blind.

## Part 2 — cross-service scheduler leader election

Replace the `/tmp` flock with a Postgres-backed lease, reusing the EXACT
idiom `code_test_sends.py` / `database.py:claim_code_test_send_ttl` already
uses in this codebase for "exactly one caller wins, and a dead claimant
becomes retryable after a TTL" — same shape of problem, already solved once,
don't reinvent it:

```sql
CREATE TABLE scheduler_leader (
    lease_name   TEXT PRIMARY KEY,   -- 'main' -- room for more than one lease later
    holder_id    TEXT NOT NULL,      -- hostname:pid or a Render instance id
    acquired_at  TIMESTAMPTZ NOT NULL,
    heartbeat_at TIMESTAMPTZ NOT NULL
);
```

Two operations, both atomic single-statement claims (no read-then-write
race window):

```sql
-- Try to become leader (first boot, or after the current leader's heartbeat
-- goes stale). Mirrors claim_code_test_send_ttl's delete-stale-then-insert
-- shape, adapted for a single-row lease instead of a claim-per-key table.
DELETE FROM scheduler_leader
  WHERE lease_name = 'main' AND heartbeat_at < now() - interval '90 seconds';
INSERT INTO scheduler_leader (lease_name, holder_id, acquired_at, heartbeat_at)
  VALUES ('main', %(holder_id)s, now(), now())
  ON CONFLICT (lease_name) DO NOTHING;
-- rowcount == 1 means THIS process is now leader.
```

```sql
-- Renew (called every N seconds by whoever holds the lease -- the
-- heartbeat IS the proof of life the flock's PID-in-file never actually
-- gave anyone; nothing today reads that PID to check it's still running).
UPDATE scheduler_leader SET heartbeat_at = now()
  WHERE lease_name = 'main' AND holder_id = %(holder_id)s;
-- rowcount == 0 means this process LOST the lease (another process reclaimed
-- after a heartbeat gap) -- it must stop scheduling immediately, not just
-- log and continue.
```

**The failure mode this design has to get right, that the flock accidentally
got right for free:** a worker that loses its lease (a long GC pause, a
network partition to Postgres, whatever) must actually STOP dispatching new
digest jobs the moment its renew call reports `rowcount == 0` — not on the
next heartbeat tick, immediately in the calling code. A leader that keeps
scheduling after losing the lease is worse than the current single-box
world, because now there are potentially TWO processes both willing to
schedule the same user's digest.

Renewal interval and staleness threshold are a real tuning decision, not a
default to copy blind: 90s staleness / 30s renewal above is a starting
number modeled loosely on typical lease-based designs, not measured against
this app's actual restart/GC behavior. Measure before shipping.

## Part 3 — connection() inventory: every non-backend file with raw SQL

`grep -rln "_connection()" --include=*.py . | grep -v tests/` (excluding
`database.py`/`database_pg.py` themselves) returns **40 files** as of
2026-09-01 — re-run this before acting on the table below, it drifts (was
44 at the start of this session with a slightly different grep filter,
42 by one count in the task brief; the exact number is never the point,
the list is). Site counts also fresh as of today:

| File | Sites | Domain |
|---|---:|---|
| `web_server.py` | 226 | Almost entirely `/admin/*` diagnostic routes (sampled: raw one-off SELECTs for founder debugging, e.g. `SELECT id, email FROM users WHERE ...`) — NOT core pipeline logic, but every one still breaks on Postgres without translation |
| `sms_inbound.py` | 8 | Inbound SMS/texting channel |
| `digest_sender.py` | 6 | Digest HTML build + send — core pipeline |
| `school_items_gap.py` | 6 | School-items coverage detection |
| `lup_aggregator.py` | 5 | Learned User Patterns nightly aggregation |
| `retro_cleanup.py` | 5 | One-off outage remediation tool |
| `first_letter_freeze.py` | 3 | New-family first-letter park/freeze |
| `briefing_generator.py` | 3 | Chief of Staff hourly briefing |
| `backup_service.py`, `billing.py`, `digest_safety_gate.py`, `main.py`, `resend_grader.py`, `rollout_announcement.py`, `scheduler.py` | 2 each | Core infra / billing / QA grading / the scheduler itself |
| `account_diagnostics.py`, `blog_publisher.py`, `cron_lup_aggregator.py`, `deletion_flow.py`, `digest_qa.py`, `digest_recovery.py`, `drip_scheduler.py`, `event_reconcile.py`, `forward_in.py`, `letter_repair.py`, `marketing_learner.py`, `missed_digest_watchdog.py`, `oneshot_digest.py`, `recall_review.py`, `school_calendar.py`, `send_window.py`, `todo_hygiene.py`, `weekly_number.py` | 1 each | Mostly single-purpose cron/admin helpers |
| 7 files under `scripts/` | 1 each | One-off migration/seed/backfill scripts — lowest priority, these don't run in steady state |

**Every one of these 40 files needs a Postgres-compatible path before
cutover, regardless of whether it ends up running in the web service or the
new worker service.** The worker split does not reduce this list — it's
orthogonal. A file's raw `?`-placeholder SQL breaks against Postgres the
moment SQLite stops being the live backend, whichever process runs it.

**The reference pattern for "fails closed on PG by design," already live in
this codebase:** `digest_recovery.py:attempts_today` (the exact example
named in the task brief). Its own docstring says it outright — "SQLite
placeholders, which is the live backend; on the dark Postgres twin this
raises and the except below fails CLOSED (the cap, so no recovery), which
is the right way round." That's the right shape for any of these 40 files
where a translation isn't worth the effort before cutover: catch the
exception, fail toward the SAFE outcome for that specific function (here,
"assume max attempts already spent" — no recovery send rather than an
uncapped one), and say so in a comment the way this one already does.
**Do this deliberately, file by file — don't blanket-wrap all 40 in a
generic try/except and call it done.** Each function's safe failure
direction is different (a scheduler claim should probably fail toward "don't
double-schedule," a read-only diagnostic route can probably just 500).

**Translation priority, if this becomes real work before cutover:** the 6
core-pipeline files (`digest_sender.py`, `scheduler.py`, `main.py`,
`briefing_generator.py`, `digest_safety_gate.py`, `oneshot_digest.py`) and
anything that runs inside the moved-to-worker side jobs from Part 1 matter
far more than `web_server.py`'s 226 admin-diagnostic sites, most of which
are founder-only debugging tools that can reasonably 500 on Postgres for a
while post-cutover without customer impact. Confirm that "most are
admin-only" claim by actually reading a representative sample before
treating it as settled — this session sampled one site, not 226.

## Part 4 — the split itself

**New Render Background Worker service** (`type: worker` in `render.yaml`,
not `web`): runs the scheduler leader-election loop from Part 2, and once it
holds the lease, everything from Part 1's inventory. Talks to Postgres only
— no SQLite, no persistent disk (the whole point).
That means every file in `DISK_FILES_INVENTORY.md` must have moved off the
disk first: the worker cannot read files on the web service's disk (parked
letter rows, run-now tokens, the pager state), and neither can a second web
instance.

**Web service changes:** `_start_scheduler()` call at boot is removed
entirely (not gated by a flag — the web service should not even attempt
the flock dance once a real worker service exists). It goes back to serving
HTTP: routes, admin diagnostics, billing webhooks, the Google OAuth
callback. **This means the web service can finally run more than one
instance** without the double-send risk the flock was protecting against
today — that's the actual capacity unlock CLAUDE.md's outage narrative is
asking for, not more CPUs on the current box.

**Connection pool sizing across services:** both services talk to the same
Postgres. Render's Postgres plans cap total connections (the earlier
`_diagnose_connection_loss` finding from Task 1 read `max_connections`
directly off a real instance — check the actual number on whatever plan is
chosen, don't assume a default). Split the budget: the web service (now
possibly multiple instances) needs a per-instance pool sized for HTTP
request concurrency; the worker service needs a pool sized for however many
digest threads can run concurrently (bounded on purpose — CLAUDE.md's own
"queue-age alerts, concurrency limits" language in the task brief is the
right instinct: an unbounded thread-per-digest worker would just move the
overload from "one gunicorn worker" to "one Postgres connection pool,"
same failure shape, different bottleneck). Not sized this session — needs
a real number once instance counts are decided.

**Env var ownership:** every env var `database.py`/`database_pg.py` and the
digest pipeline read (`ANTHROPIC_API_KEY`, `RESEND_API_KEY`,
`GOOGLE_CLIENT_ID`/`SECRET`, `ENCRYPTION_KEY`, `DATABASE_URL`, all the
`_ENABLED` flags the digest pipeline itself reads) need to exist on BOTH
services once the worker owns the pipeline and the web service still needs
some of the same flags for its own routes (e.g. `/admin/flags` itself).
`ADMIN_KEY` should NOT exist on the worker service — nothing there serves
HTTP, so there's no admin surface to gate. Audit the full flag list in
CLAUDE.md's "Env vars" section against which service actually needs each
one; don't just copy every var to both services by default.

**Graceful shutdown:** Render's default `maxShutdownDelaySeconds` is
low — the earlier Codex exchange in this session's history confirmed the
platform default is around 30 seconds, and `render.yaml`'s gunicorn
`--graceful-timeout 600` on the web service does NOT extend that platform
kill (a separate setting gunicorn controls, not Render). A digest-writing
worker service needs to design for being killed with very little notice on
ANY deploy or restart — which is exactly why `DIGEST_RECOVERY_ENABLED` /
`DIGEST_RETRY_LADDER` (already shipped, per CLAUDE.md) and the
`FIRST_LETTER_FREEZE` pre-build system exist. The worker split doesn't
remove the need for those; if anything it makes them MORE load-bearing,
since now a killed job might restart on a DIFFERENT container than the one
that started it (today, a restart is the whole box; post-split, only the
worker restarts, and whichever instance reclaims the scheduler lease picks
up where the DB-recorded job state says to).

## What this session did NOT do

No Render service created. No code changed to actually implement the
leader-election table, the worker entry point, or any SQL translation in
the 40-file list. This is the design to build from once Postgres is the
live database and Alix says go — per the charter, that decision and any
service creation is hers.
