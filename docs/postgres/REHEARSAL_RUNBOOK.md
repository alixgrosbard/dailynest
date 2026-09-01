# Postgres rehearsal — one-command runbook

For Alix or the hub, running attempt 6 (or any later attempt) on Render, inside
the quiet window (02:00–08:00 UTC, skip 07:15–07:50 — the SQLite backup).
Confirm `curl https://dailynest.io/deploy-safety` says safe before touching
anything that restarts the box; this script itself does not restart anything
or touch SQLite except to read it.

## What changed since the Aug 3 attempts (read this first)

The `claude_calls` failure from attempts 1–3 is **already fixed** — root
cause confirmed, not "unconfirmed" as `CHECKPOINT_2.md` said until today. It
was the savepoint-per-row duplicate storm on a resumed run (see
`CHECKPOINT_2.md`'s new entry below). Today's session added five more fixes
on top, all proven against a real local Postgres running the actual Alembic
schema at head (0041) and a real SQLite database built through
`database.py`'s own `_init_db()` — not just read, actually run:

1. **Target guard.** `--execute` now refuses to run unless `--expect-db-name`
   matches Postgres's own `current_database()`. This is new and required —
   see step 2 below.
2. **Snapshot.** Reads a point-in-time copy of SQLite (via SQLite's own
   online backup API) before touching anything, so a multi-hour run can't
   see an inconsistent state if the live app is still writing.
3. **Streaming.** No longer loads a whole table into memory before
   inserting.
4. **Sequence fix.** A resumed table (one that's already fully migrated)
   now gets its identity sequence bumped too — this was silently skipped
   before, which wouldn't have broken the rehearsal but would have broken
   the first real insert after cutover.
5. **Stricter "clean" verdict.** An unexpected insert error or a column
   present in SQLite but missing in Postgres now fails the run
   (`exit_code = 1`) even when the row-count math still lines up. Previously
   these could hide inside a "Clean." message.

There's also a brand new second script, `postgres_backfill_verify.py`,
that runs after a clean `--execute` and checks the thing row counts can't:
exact primary-key parity (every SQLite row not in Postgres accounted for by
the run's own skip log), row-by-row content hashes, and identity sequence
sanity. It found one more real thing today (see step 4 below) and got fixed
on the spot.

## Step 1 — dry run first, always

```bash
cd /opt/render/project/src
python3 scripts/postgres_backfill.py \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>"
```

No `--expect-db-name` needed for dry-run (zero writes either way), but it
prints a warning if you skip it — read the warning, confirm the database
name it names is really `dailynest_dev_pg`. Read the printed table/row
totals. If anything looks off before spending the real window on it, stop
here.

## Step 2 — the real run

```bash
python3 scripts/postgres_backfill.py --execute \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>" \
    --expect-db-name dailynest_dev_pg
```

`--expect-db-name` is mandatory now — the script exits 1 immediately if you
omit it or if it doesn't match. This is the one thing standing between a
mistyped `DATABASE_URL` and writing to the wrong Postgres database; don't
skip it, don't paste a value you haven't looked at.

If the connection drops mid-run (attempt 1's failure mode, still possible on
a bad network moment even with keepalives now in place): re-run the exact
same command. Already-migrated tables are detected and skipped automatically
— including their sequence bump, as of today's fix.

Read the final line. It's one of:

- **"Clean."** with green math on row counts, no unexpected errors, no
  dropped columns → go to step 3.
- **Anything with a ⚠️** → stop. Read which of the three conditions tripped
  (verification mismatch / unexpected insert errors / dropped columns) and
  what tables. Don't proceed to step 3 on a run that isn't clean.

## Step 3 — the independent parity check

```bash
python3 scripts/postgres_backfill_verify.py \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>" \
    --expect-db-name dailynest_dev_pg \
    --backfill-report /tmp/dailynest_backfill_reports/postgres_backfill_report_<TIMESTAMP FROM STEP 2>.json
```

This is a second, independent look — it doesn't trust step 2's own
bookkeeping, it re-derives everything from what's actually sitting in both
databases. "CLEAN" here plus "Clean." from step 2 together are the bar for
calling the rehearsal done — neither one alone is enough.

Known, accepted gap: it prints a list of tables it couldn't verify ("no
comparable PK"). As of today's real run against the real schema, that's
exactly one table, `school_calendar_announcements`, which genuinely has no
declared primary key in SQLite either — nothing to fix, just a table this
method can't key-compare. If that list grows to include anything else,
that's worth a look before calling the run clean.

## Step 4 — write the report

Copy the summary lines from both scripts (table counts, row totals, the
CLEAN/NOT CLEAN verdicts) into `CHECKPOINT_2.md`. **Never commit the raw
JSON report files to git** — they contain real user_ids once run against
production SQLite. If the full report is worth keeping, store it somewhere
access-controlled, not in this repo.

## If it's NOT clean

Every failure mode now prints which of four things happened (row-count
mismatch, unexpected insert error, dropped column, or a `postgres_backfill_verify.py`
finding) and which table. That's a diagnosis, not a mystery — read it, fix
the specific thing, re-run from step 1. Don't guess at a cause the way
attempt 3 had to.
