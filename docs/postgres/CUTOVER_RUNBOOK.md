# Cutover night runbook (draft, 2026-10-01)

The one quiet-night switch from `CUTOVER_PLAN.md`. Written before the night so
nobody improvises at 3am. **Not approved to run.** It needs the open items at
the bottom closed first, and Alix picks the night.

## Before the night

- [ ] A practice copy into the target finished **Clean** and the independent
      verify said **CLEAN** (`REHEARSAL_RUNBOOK.md`). Write down how long the
      copy took: that number is the length of the pause (see "Open items").
- [ ] Whole test suite on Postgres is green apart from tests that are
      SQLite-only by design (`PG_SUITE_REPORT.md`).
- [ ] The code that carries this switch is deployed (the backend switch, the
      pause switch, migrations up to head). Check `/health` shows a commit
      that contains it.
- [ ] The target database is migrated to the code's head with **zero users**
      (Step 0 of `REHEARSAL_RUNBOOK.md`, same paste, same guards).
- [ ] The target only accepts connections from Render's private network
      (today its allow list is "everywhere"). Use the **Internal** database
      URL for the web service.
- [ ] Off-site backup: it follows the switch on its own. Once the backend
      is Postgres, the 07:30 UTC backup exports Postgres (`pg_export.py`)
      under the same object name. Take one manual SQLite backup just before
      step 2 as the rollback copy, and run the restore drill the morning
      after.

## The night (inside 02:00-08:00 UTC, about 10pm-4am ET; avoid 07:15-07:50 UTC)

All times below in UTC; ET = UTC minus 4 until Nov 1.

1. `curl https://dailynest.io/deploy-safety` must say safe, with zero
   briefings in flight.
2. **Pause, no restart:** `POST /admin/maintenance?key=…&on=1`. Check
   `/health` shows `"maintenance": true` and the homepage shows the tune-up
   page. Wait for `/deploy-safety` to show zero in flight again.
3. **Copy.** In the web service Shell (it has the SQLite file):
   reset the target (Step 0 paste), then `postgres_backfill.py --execute
   … --expect-db-name <target name>` against a fresh snapshot. It must end
   **Clean.**
4. **Verify.** `postgres_backfill_verify.py … --backfill-report <that run's
   report>` must say **CLEAN**. Anything else: stop, go to Rollback.
5. **Flip.** In Render, set on the web service (one save = one restart):
   `DATABASE_BACKEND=postgres` and `DATABASE_URL=<internal URL of the
   target>`. The box comes back still paused, because the pause row was
   copied into Postgres in step 3. The scheduler waits up to 90 seconds
   for the copied scheduler lease to go stale before it starts; `/admin/health`
   shows the holder.
6. **Smoke check while paused** (admin pages stay readable with the key):
   `/health` ok and says maintenance; `/admin?key=…` loads with the right
   family count; `/admin/flags` loads; one letter preview for the founder's
   account renders (no send).
7. **Unpause:** `POST /admin/maintenance?key=…&on=0`. Load the homepage,
   log in as the founder, open the dashboard.
8. Watch the next send wave's logs and the founder's own next letter
   (graded off delivered Resend HTML, as always).

## Rollback (any time before step 7, or after it if something is wrong)

1. Pause (`on=1`; if the box is on Postgres this writes the row there).
2. In Render, remove `DATABASE_BACKEND` (or set it to `sqlite`). One restart.
3. The box comes back on SQLite. SQLite's own pause row is still on from
   step 2 of the night, so unpause with `on=0`.
4. Anything written to Postgres after step 7 is not in SQLite. If rolling
   back after customers used the site, list those writes from Postgres
   (rows newer than the step-7 time) before deciding.

SQLite is only ever read by the copy, so until step 7 it is exactly as it
was when the pause began.

## Open items before this can run

1. **How long the copy takes.** The pause is as long as a full copy, because
   the copy tool's resume mode only adds missing rows and would miss rows
   that changed since an earlier copy. If the practice copy takes much more
   than 15 minutes, either accept a longer pause or build a delta copy keyed
   on each table's updated-at time. Measure first.
2. **Which database is production.** Render has one Postgres today,
   `dailynest-dev-pg` (Postgres 18, `pro_4gb`, Ohio, open to everywhere).
   Either it becomes production (rename it, lock it to the private network,
   confirm its backup schedule) or a new one is created. Alix's call.
3. **Render's backups for that database.** Confirm the plan keeps daily
   backups / point-in-time recovery before it holds the only live copy.
