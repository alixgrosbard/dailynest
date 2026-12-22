# Files on the disk that are not the database

**Written 2026-09-30.** Moving the SQLite database to Postgres does not, by
itself, free the web service from its Render disk. About twenty features
also keep their own small files next to `dailynest.db` on `/var/data`. While
any of them still needs the disk, Render must stop the old box before
starting the new one, and every deploy still takes the site down. A second
web instance, or the letter worker in `WORKER_SPLIT_DESIGN.md`, cannot see
those files at all, because a Render disk mounts to exactly one instance.

So the charter's goal (zero-downtime deploys, more than one instance) needs
**two** moves, not one: the database to Postgres, and every file below off
the disk. Neither plan document listed the second move before this file.

This is a first pass made by searching the code for writes beside
`DATABASE_PATH`, `/var/data`, and the temp directory. It is not proven
complete. Step 1 of "What to do" below is the guard that makes it complete.

**Progress (2026-09-30):** step 1 is done (`tests/test_disk_files_are_listed.py`
fails when a module starts using the disk and is not listed here). Step 2 is
started: the `app_state` table exists in both backends (Alembic 0057), and
the run-now tokens and once-a-day claims have moved onto it. **Second batch
(2026-09-30):** the board sweep marker, the waitlist launch sent list, the
source link cleanup cursor, and the school calendar search memory and last
report have moved too, and the table gained `prune` and JSON helpers.
**Third batch (2026-09-30):** the letter outage pager and the board tidy
moved. The pager's file lock became a lease kept in the same table
(`acquire_lease` / `release_lease`), so the rule that two failing letters
cannot both start a paid agent or both email the founder holds across more
than one box. **Fourth batch (2026-09-30):** the parked letter rows (one
row per hold, `parked_rows:<hold>`, pruned after 30 days), the blog overlay,
the hand-placed school ZIPs and the weather point cache moved too. That is
every item of steps 2 and 3. **Fifth batch (2026-10-01):** the letter
ledger's memory, its parent action queue and its build lock moved to
`app_state` (the locks became leases); the reports Alix reads moved to the R2
bucket the backup uses (`report_store.py`, every key under `reports/`, so
backup retention can never touch them); the four-policy gate's nightly claims
moved to `app_state`; and the ledger journal (its own SQLite file) now works
in a temp folder and is snapshotted to R2 after each run, so a deploy
restores it instead of losing it (founder 2026-10-01: reports to cloud
storage, the journal may restart once). **Reports reach R2 only once the
four R2 env vars are set in Render** (the same ones the backup needs);
until then they fall back to today's disk folders. Rows below say "moved"
where that is true.

## What is on the disk today

### Real state: losing it changes what a customer or Alix sees

| Feature | Module | File(s) | What breaks if it is lost or not shared |
|---|---|---|---|
| Fix a parked letter's rows | `parked_letter_edit.py` | **Moved to `app_state` (2026-09-30):** one row per hold (`parked_rows:<hold>`), and a refold's audit backup as `parked_rows_backup:<hold>:<time>`; both pruned after 30 days. An old `parked_rows/<hold>.json` is read once. A refold changes the stored rows only after the held letter's conditional update commits. | Fix rows / Hide row buttons stop working on letters parked before the move. On a split, the worker parks and the web serves the edit page: they must share it. |
| Blog posts published without a deploy | `blog_live.py` | **Moved to `app_state` (2026-09-30):** `state:blog_overlay`. The old `blog_overlay.json` is read once. A save that cannot read the current list raises instead of overwriting it. | Posts published by drag-to-live vanish from the site until the next deploy commits them. |
| Weather: school placed by hand | `school_location.py` | **Moved to `app_state` (2026-09-30):** `state:school_zip_overlay`. The old file is read once. A writer reads fresh (never the in-process memo) and saves nothing when it cannot read, so one new school can never wipe the others. | Families placed by an admin lose their weather line. |
| Nightly school calendar web search | `school_calendar_search.py` | **Moved to `app_state` (2026-09-30):** the search memory, the last-run report, the day claim and the run-now token. The old files are read once to carry them across. The memory is one JSON value, about 0.5 KB per school searched. | Schools get re-searched every night instead of on cooldown; the nightly report loses its memory. Now they live in the database. |
| Letter outage pager | `letter_outage_pager.py` | **Moved to `app_state` (2026-09-30):** the day's state is one JSON row, and the lock that guards its read-and-write is a database lease (expires on its own after 60 seconds if its holder dies). The old `letter_outage_pager.json` is read once to carry an existing day across; its `.lock` file is gone. | Daily cap on helper agents and per-household dedup reset: extra founder emails, extra paid agents. Now in the database. |
| Board sweep | `board_sweep.py` | **Moved to `app_state` (2026-09-30):** the last-swept marker. The old `board_sweep_state.json` is read once. | Re-sweeps a deploy it already swept (harmless but noisy). |
| Board tidy | `board_tidy.py` | **Moved to `app_state` (2026-09-30):** the nightly state (`state:board_tidy`). The old `board_tidy_state.json` is read once. The guard still cannot see this module, because it finds the old file's folder through `board_sweep.state_path()`; the moved state is pinned by `tests/test_board_tidy.py` instead. | The nightly tidy forgets what it already emailed the founder, so the same "needs you" list is sent again. Now in the database. |
| Waitlist launch email | `web_server.py` (two waitlist launch routes), `waitlist_launch_state.py` | **Moved to `app_state` (2026-09-30):** one row per address, claimed before the send and given back if the send fails. The old `waitlist_launch_sent.json` is read once. | Forgets who already got the launch email: **could email them twice.** Now in the database. |
| Run-now tokens and once-a-day claims | `digest_recovery.py`, `coverage_sweep.py`, `dress_rehearsal.py`, `source_link_cleanup.py`, `drip_scheduler.py` (backlog expire), `school_calendar_search.py` | **Moved to `app_state` (2026-09-30).** Each module reads its old dot-file in the shadow folder once, to carry a value across, and never writes it again. The rehearsal claims are one row per send, and rows older than 14 days are pruned once a day. | A token Alix already spent fires again after a restart; a daily job runs twice. Now they live in the database. |
| Source link cleanup | `source_link_cleanup.py` | **Moved to `app_state` (2026-09-30):** the cursor (`cursor:source_link_cleanup`) as well as its token and day claim. The old dot-files are read once. | A stopped run starts over from the top instead of resuming. Now in the database. |
| Letter ledger (shadow and live, founder-only) | `letter_ledger_engine.py`, `letter_ledger_live.py`, `letter_ledger_shadow.py` | **Moved (2026-10-01):** each family's ledger, its previous copy, quarantined copies and the live parent action queue are `app_state` rows (`ledger:…`, `ledger_prev:…`, `ledger_actions:…`); the build and queue locks are leases. Run reports go to R2 (`reports/letter_ledger_runs/`). The journal SQLite works in the temp folder and is uploaded to R2 after each run and downloaded when missing. Old files are read once. | The founder's ledger shadow loses its memory and reopens from scratch. The journal is a second SQLite database the backfill does not copy. |

### Reports Alix reads: fine to lose, but she would notice

| Feature | Module | File(s) |
|---|---|---|
| Digest 2.0 shadow copies | `oneshot_digest.py`, `simple_letter.py`, `verified_reader.py` | **Moved to R2 (2026-10-01)**, `reports/oneshot_shadows/`. The simple letter test (2026-10-23) saves its `.simple.json` run artifacts, which hold its source ledger, in the same place. The verified reader shadow (2026-10-28) saves its `.verified.json` run report and scrubbed store snapshot there too; its item store itself is an encrypted `app_state` row. The disk folder is only the fallback while the R2 env vars are unset, and is still read for older copies. |
| Four-policy nightly gate | `digest_policy_gate.py` | **Moved to R2 (2026-10-01)**, `reports/digest_policy_gate/`; its nightly claims moved to `app_state`. |
| Prompt cache and picture-reading benches | `prompt_cache_bench.py`, `image_effort_bench.py` | **Moved to R2 (2026-10-01)** with the shadow copies they are saved beside. |
| Grader input captures (pilot families) | `grader_capture.py` | **On the disk on purpose (2026-10-15):** `grader_captures/<user_id>/*.json`, the emails a pilot letter was built from, for the offline grader. Customer email text, so kept off R2. 21 days, capped at 150 MB. Losing it only means those letters can't be graded; nothing a customer sees. Delete with the module when the grader's answer set is frozen. |

### Caches: safe to lose, they rebuild

| Feature | Module | File(s) |
|---|---|---|
| Weather forecast points per ZIP | `weather_line.py` | **Moved to `app_state` (2026-09-30):** `cache:weather_zip_points`. The old file is read once. Still a cache: a database error reads as empty and a failed write is logged. |

### Already covered elsewhere

- **The database itself.** The Postgres migration.
- **The off-site backup** (`backup_service.py`) snapshots the SQLite file.
  **Done 2026-10-01:** on Postgres it exports the database into a SQLite
  file with the app's own schema (`pg_export.py`, one read-only snapshot
  transaction) and sends that through the same encryption, upload and
  restore drill. The object name is unchanged.
- **Modules that only open the database itself by path**, such as
  `attachment_transcripts.py` (a user-email lookup). They go with the
  database cutover and need nothing of their own.
- **The letter facts check** (`letter_facts_eval.py`), a development harness
  that runs on every pull request and never on the web service. It sets the
  database location for each case's build to a temporary folder so the
  pipeline's side files (shadow artifacts, parked rows, checkpoints) land
  there and nothing is written beside the real database. Nothing to move.
- **The verified reader's fixed exam** (`verified_reader_exam.py`), a
  development harness that runs on every pull request and never on the web
  service. Each run uses its own temporary database folder for the reader's
  `app_state` rows. Nothing to move.
- **The writer benchmark's customer-path runner** (`writer_path_bench.py`), a
  development harness started by hand and never run by the web service. Each
  run points the database location at its own temporary folder, builds one
  letter there and throws the folder away, so nothing is written beside the
  real database. Nothing to move.
- **The scheduler lock** (`/tmp/dailynest_scheduler.lock` in `web_server.py`).
  **Done 2026-10-01:** the file lock still picks the worker on one box; a
  database lease (`scheduler_lease.py`, key `lease:scheduler`, 90s TTL,
  renewed every 20s, given back on shutdown) picks the box, so a no-downtime
  deploy never runs two schedulers. Kill switch `SCHEDULER_LEASE=0`.

### Not on the disk, but also breaks with a second web instance

Some state lives only in the running process's memory, which is fine for one
box and wrong for two. Examples: the texted-link token map and rate-limit
buckets for the in-app browser handoff (`inapp_browser.py`), and in-process
caches. These need the same inventory before the web service runs a second
instance. They do not block the zero-downtime deploy on one instance.

## What to do, in order

1. **Guard first. Done 2026-09-30** (`tests/test_disk_files_are_listed.py`).
   A test that fails when code writes a file beside
   `DATABASE_PATH`, under `/var/data`, or in the temp directory, unless that
   path is on an allowlist naming this document. Same idea as
   `tests/test_flag_registry_is_honest.py`. Without it, this list is out of
   date within a week: the codebase added most of these files in September.
2. **One small Postgres table for the tiny stuff. Table done and three
   batches moved 2026-09-30** (`app_state`, `app_state.py`, Alembic 0057;
   run-now tokens, day claims, the sweep marker, the waitlist sent list, the
   source link cleanup cursor and the school calendar search memory and
   report done; the pager state and its lock, and the board tidy state,
   moved in a third batch; the school ZIP overlay moved in a fourth).
   Markers, tokens, day
   claims, the pager state, the sweep marker, the waitlist sent list, the
   school ZIP overlay and the search memory are all "a key and a little JSON".
   One `app_state` table (key, text value, updated at) covers every one of
   them. Add it to both backends and the Alembic chain like any other table.
3. **Parked rows and the blog overlay. Done 2026-09-30**, both as
   `app_state` rows (parked rows one per hold id, the blog overlay one list),
   along with the weather point cache.
4. **Reports. Done 2026-10-01**: R2, the bucket the backup already uses
   (founder's choice), under `reports/`. They reach R2 once the R2 env vars
   are set; until then they fall back to the disk.
5. **The letter ledger journal. Done 2026-10-01**: founder accepted a
   restart; it is snapshotted to R2 after each run, so in practice it only
   restarts if R2 is unset or a snapshot is missing.
6. **Then** drop the disk from the web service in `render.yaml`. That is the
   step that actually ends deploy downtime.

Steps 1 to 4 can happen before the database cutover and are safe on SQLite
(the new table lives in SQLite first, then gets copied like every other
table). Doing them first means cutover day is only the database.
