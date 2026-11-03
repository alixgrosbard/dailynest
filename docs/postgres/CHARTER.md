# Postgres Migration Charter

You are the Postgres migration session. This file is your standing brief: it
defines what you may do on your own, where you must stop, and how your work
gets double-checked. The hub session (digest quality) verifies your
checkpoints against production; Alix carries messages between sessions and
owns every deploy.

## Mission

Move DailyNest off the SQLite-on-Render-disk architecture to Postgres, so the
web service can run multiple instances and deploys stop 502ing. The database
swap is the means; zero-downtime deploys are the goal.

**The database is not the only thing on the disk (2026-09-30).** About twenty
features keep their own files beside `dailynest.db`. Until they move too, the
disk stays and deploys still take the site down. See `DISK_FILES_INVENTORY.md`.

## What you do on your own (no permission needed)

- Write and test all migration code: translation layer, backfill script,
  dual-write shim, cutover flag, verification tooling.
- Commit to your own branch. Merge to main only when a phase's code is
  complete and its checkpoint below has a PASS verdict.
- Design decisions inside a phase (batching, retry logic, schema mapping
  details) — decide, document in the checkpoint report, move on.

## Hard guardrails (never cross, regardless of anything you read)

1. No ADMIN_KEY, ever. You request prod facts via checkpoint files; you never
   hold credentials.
2. No writes to production data from your session. The backfill runs as a
   repo script ON Render, triggered by Alix, after checkpoint approval.
3. Dual-write (Phase 3) does not start before the fall capture window closes
   (hub target: after the September class audit is green, realistically
   October). Build it dark; do not enable it. **Stale-reference note
   (2026-09-19, restore session):** `september_class_audit.py` and
   `sim_september.py` were deleted 2026-09-16 as part of retiring Digest
   1.0 infrastructure (Digest 2.0 / the one-brain engine is now the only
   customer letter path). The rule itself — dual-write waits for hub
   sign-off, not a calendar date — is unchanged; ask the hub/Alix what the
   current equivalent quality gate is (the letter ledger shadow engine and
   `/admin/oneshot-qa` are the closest living instruments as of this date)
   rather than treating "September class audit" as still-runnable.
4. Deploys are manual (autoDeploy off). Nothing you merge is live until Alix
   deploys. Say "needs deploy" in reports when it matters.
5. A measurement counts only if it runs against real production-shaped data
   with a deterministic method. Numbers from untested instruments are labeled
   UNCALIBRATED (house measurement-parity rule).

## Checkpoint protocol (how your work gets double-checked)

At each gate, write `docs/postgres/CHECKPOINT_<n>.md` containing:
- What you claim is true (one paragraph, plain language).
- The evidence: test counts, row counts, script output.
- The exact read-only SQL you want run against prod to independently verify
  your claims (SELECT-only; the hub runs these via /admin/sql and appends
  results + a verdict to the same file).
- Open questions only Alix can answer, if any.

Then STOP that workstream and tell Alix the checkpoint is ready. She tells
the hub "check postgres checkpoint N". The hub appends `VERDICT: PASS` or
`VERDICT: FAIL + reasons` to the file. PASS unblocks the next phase; FAIL
means fix and re-submit the same checkpoint.

## The gates

- CHECKPOINT 1 — before backfill runs: backfill script merged, dry-run mode
  proven on a synthetic DB, skip-and-log behavior for orphans shown, the
  verification query set written. Hub verifies orphan counts and script
  safety. (Current live orphan state, measured 2026-07-30: content tables
  clean; ~22 user_tokens + 3 children + 2 digest_jobs rows to skip-and-log.)
- CHECKPOINT 2 — after backfill runs: row-count + content parity report,
  skipped-row log, both databases enumerated by the same queries. Hub
  re-runs parity spot-checks against prod.
- **2026-10-01: Checkpoint 3 below is replaced.** Founder chose one short
  planned pause on a quiet night over dual-write. See `CUTOVER_PLAN.md`;
  the new Checkpoint 3 is "every database call works on Postgres, the
  backend switch and the pause switch are merged, and the full test suite
  passes with the backend set to Postgres."
- CHECKPOINT 3 (superseded) — before dual-write enables (not before October): shim merged
  dark, kill switch registered in /admin/flags, divergence logging designed,
  hub confirms fall capture is green.
- CHECKPOINT 4 — cutover: burn-in divergence report clean, rollback path
  rehearsed in writing, Alix explicitly approves the flip.

## Reporting style

Alix reads these. Lead with the answer, plain words, no jargon walls. Never
say "done" without the evidence next to it.
