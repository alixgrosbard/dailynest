# Cutover plan: one quiet-night switch (decided 2026-10-01)

**Decision (founder, 2026-10-01):** the web service moves from SQLite to
Postgres in **one short planned pause** on a quiet night (around 3am ET,
inside the 02:00-08:00 UTC window), not through weeks of writing to both
databases side by side. This replaces Checkpoint 3 (dual-write) in
`CHARTER.md`. `dual_write.py` stays merged and dark; it is not on the path.

Why: about seventy families, a nightly quiet window, and a copy that
already runs end to end. A ten-minute pause at 3am costs nobody a letter.
Dual-write needed a factory threaded through 443 call sites, id
pass-through on ~28 methods, durable divergence logging and a new cron,
for weeks, to buy zero seconds of downtime on a switch that happens once.

## What has to be true before the night

1. **The practice copy is clean** (Checkpoint 2). Attempt 6 stopped on one
   table; the fix is merged and live. One more run of the runbook.
2. **Every database call works on Postgres.** The backend methods are
   translated (`TRANSLATION_INVENTORY_2026-09-09.md`, 3 boot-only methods
   left on purpose). What is NOT done: ~50 other files open the database
   connection themselves and write SQL by hand (385 places in
   `web_server.py` alone, mostly admin pages). Those break on Postgres:
   - `conn.execute(...)` does not exist on a psycopg2 connection;
   - `?` placeholders are `%s` there;
   - `sqlite3.Row` key access, `row_factory`, `PRAGMA`, `rowid`,
     `sqlite_master`, `INSERT OR IGNORE/REPLACE`, `datetime('now', ...)`,
     `date(...)`, `strftime(...)`, `json_extract(...)` are SQLite-only.
   Plan: a compatibility connection on the Postgres backend for the
   mechanical part (`execute`, placeholders, row access), plus a guard test
   that names every SQLite-only construct outside the backends, ported
   file by file until the guard's list is empty.
3. **A backend switch.** `DATABASE_BACKEND=postgres` makes `Database()`
   hand back the Postgres backend, so the 443 call sites need no change.
   Unset or `sqlite` = today, byte for byte. Read at construction time.
4. **The whole app runs on Postgres in tests.** A test run with the switch
   set to Postgres against a local Postgres, starting from the core flows
   (signup, a letter build and send, the admin pages).
5. **A pause switch.** `MAINTENANCE_MODE=1`: the scheduler and every
   background job stop starting new work, pages show a short "back in a
   few minutes" notice, and `/health` says so. Nothing is written while
   the final copy runs.
6. **A written runbook and a rollback.** Rollback is: unset the backend
   switch and restart. SQLite is never written to by the copy, so it is
   exactly as it was the moment the pause began.

## The night itself (runbook to be written as step 6)

1. Check `/deploy-safety`: no letter in flight, inside the quiet window.
2. Turn the pause on.
3. Run the copy (resume mode fills only what changed since the practice
   run) and the independent verify. Both must say clean.
4. Set the backend switch to Postgres, restart once.
5. Smoke check: `/health`, the admin page, one dry-run letter build.
6. Turn the pause off. Watch the next send wave.
7. If anything is wrong before step 6: unset the switch, restart, pause
   off. Back on SQLite with nothing lost.

## After

The disk comes off the web service in `render.yaml` only after Postgres
has run a couple of clean weeks, with the off-site backup pointed at
Postgres. That is the step that ends deploy downtime
(`DISK_FILES_INVENTORY.md` step 6).
