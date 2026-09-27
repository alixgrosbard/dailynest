# Dual-write enable plan (Phase 3) — 2026-09-01

**Not a one-flip flag today. The charter's October date is still hers to
move — this doc is about the gap between "flag exists" and "flag would do
anything," which is a different question.**

## The headline finding

`DUAL_WRITE_ENABLED` is registered and read (`dual_write.dual_write_enabled()`,
`web_server.py`'s flag registry), and `DualWriteDatabase` is a real,
tested class. But **nothing in the running application ever constructs
one.** Every place that needs a database talks to `database.py`'s
`Database` class directly:

```
grep -rn "= Database()" --include=*.py . | grep -v tests/ | wc -l
467
```

467 call sites, across 33 files (`web_server.py`, `main.py`, `auth.py`,
`billing.py`, `scheduler.py`-adjacent code, every cron entry point, every
one-off script), with **no shared factory function anywhere** — no
`get_db()`, no `_db_instance`, nothing. Each call site does `db =
Database()` on its own.

**Flipping `DUAL_WRITE_ENABLED=1` in Render right now would do exactly
nothing.** The flag would report "on" in `/admin/flags` (it IS read, so it
passes the flag-honesty test the codebase already enforces), but not one
write in production would ever reach `DualWriteDatabase.__getattr__`,
because not one caller holds a `DualWriteDatabase` instance. This is a
different, more basic problem than "some methods aren't safe to mirror yet"
— it's that the mirroring mechanism, as designed (a wrapper class callers
opt into), has no path into the actual app.

## Two ways to close that gap — a real design decision, not done this session

**Option A — thread a factory through all 467 call sites.** Replace every
`Database()` with something like `get_db()` that returns a
`DualWriteDatabase`-wrapped instance when the flag is on. Mechanical in
principle, but 467 call sites across 33 files is a large, invasive diff
with real regression risk on the single most load-bearing class in the
codebase — every digest send, every OAuth callback, every admin action
touches it. Testing this thoroughly before it ships is its own project.

**Option B — push dual-write inside `Database` itself.** Instead of a
wrapper callers opt into, give `Database.__init__` an internal secondary
connection (constructed lazily, same as `DualWriteDatabase` does today) and
have the ~15-28 already-covered write methods call a shared internal mirror
helper before returning — one choke point, zero call-site changes, the
467 `Database()` calls stay exactly as they are. This is a bigger change to
`database.py` itself (every mirrored method's body needs the same few lines
added, or a decorator that does it), but it's a change in ONE file instead
of 33, and it's the shape that doesn't require finding and safely touching
467 call sites.

**This session's recommendation: Option B**, but this is a real architecture
decision for whoever builds it, not something to rubber-stamp from a
docstring. Neither option was built this session — flagging the gap and the
two shapes it could take is the deliverable here, not a implementation.

## What WAS verified and fixed this session

1. **`dual_write.py`'s `WRITE_METHODS` re-audited against today's schema**
   (Alembic head 0041). Found and fixed:
   - `mark_reauth_required` REMOVED — mints its own `reconnect_episode_id`
     via `uuid.uuid4()` independently of any primary key, which the
     original id-generation scan didn't catch because it only looked for
     new-row-creation patterns. Same failure shape as the documented 28
     (two backends generate two different values for the same conceptual
     thing), narrower blast radius.
   - 26 methods ADDED that shipped in the five weeks since the original
     2026-07-30 scan and were simply never re-added (routine drift, not a
     design gap): `auto_bind_sender_from_signals`, `clear_oneshot_blocked`,
     `clear_oneshot_live`, `clear_school_calendar_announcements`,
     `complete_aggregator_run`, `insert_render_manifest`,
     `insert_school_calendar_changes`, `log_engagement_event`,
     `log_filtered_item`, `log_scan_dispositions_batch`,
     `mark_oneshot_grade_promoted`, `mark_school_calendar_changes_reported`,
     `plan_grade_advance_for_child`, `record_coverage_ack`,
     `record_oneshot_grade`, `rekey_school_calendar`,
     `repair_orphaned_household`, `replace_school_calendar_events`,
     `revoke_pattern`, `set_oneshot_blocked`, `set_oneshot_live`,
     `touch_school_calendar`, `unhide_judge_replay_actions`,
     `update_pattern_counters`, `update_pattern_evidence`,
     `upsert_school_calendar`.
   - **33 write-capable methods still have NO `database_pg.py`
     counterpart at all** — real translation work, not mechanical. Full
     list in `dual_write.py`'s module docstring and reproducible any time
     via `scripts/dual_write_audit.py`. Until these are translated,
     whatever they touch (trial-card experiment state, connect tokens,
     lifecycle send tracking, school calendars, weekly-number snapshots,
     payment dunning) sees zero divergence detection even after dual-write
     is otherwise live.

2. **`scripts/dual_write_audit.py` built** — the mechanical re-derivation
   `dual_write.py`'s own docstring asked for ("should be re-derived and
   reviewed before Checkpoint 3") is now a runnable script instead of a
   one-time manual read. Pinned as a standing test
   (`tests/test_dual_write.py::test_dual_write_audit_is_clean`) so this
   specific kind of drift (a WRITE_METHODS entry going stale) gets caught
   automatically going forward, not found by hand again in another five
   weeks.

3. **`scripts/dual_write_parity_check.py` built** — the daily grading job
   Task 2 asked for. Two tiers: row-count comparison on every shared table
   (cheap, every run), and content-hash comparison on a recent time window
   for tables with a known "when this changed" column (deliberately
   narrower than a full-table hash — see the script's own docstring for
   which tables are covered and which aren't). Proven against a real local
   Postgres to actually catch both a row-count drift and a content
   mismatch, and to NOT false-positive on a row outside its window.
   **Found and fixed a real bug along the way:** the first version's
   content-hash comparison flagged every row with a timestamp column as
   "corrupted," because SQLite stores `datetime.now().isoformat()` as text
   (`2026-09-01T16:53:45`) while Postgres returns a real `datetime` object
   whose `str()` is space-separated with no offset
   (`2026-09-01 16:53:45`) — same value, different Python representation.
   Fixed by normalizing timestamp-shaped values before hashing (shared
   with `postgres_backfill_verify.py`'s content check too). Without this
   fix, the daily check would have cried wolf on nearly every table with a
   timestamp column, every single day — worth knowing if anyone considers
   reverting it.

4. **Divergence logging is still NOT durable — not fixed this session,
   named here so it isn't lost.** `DualWriteDatabase.divergences` lives
   only in that process's memory (`dual_write.py`'s own docstring says so).
   This app restarts on every deploy, several times a week. A week of
   shadow running could leave zero durable evidence of what diverged
   unless every divergence also gets written somewhere that survives a
   restart — a table, or at minimum parsed out of Render's log
   aggregation reliably. `scripts/dual_write_parity_check.py` (item 3
   above) is a durable, independent second opinion that doesn't depend on
   this log at all, which covers the SAME question a different way — but
   the in-memory log itself is still a real gap if anyone wants to know
   exactly which write triggered a specific divergence, not just that one
   happened.

## What "one flip" actually requires, in order

1. Pick and build Option A or B above (the actual wiring). Not done.
2. Translate the 33 methods currently missing from `database_pg.py`, or
   consciously accept their tables get zero shadow coverage for now and
   say so out loud. Not done.
3. Make divergence logging durable (a table, written from the same choke
   point Option A/B introduces). Not done.
4. Wire `scripts/dual_write_parity_check.py` into a daily cron — a NEW
   Render cron service, same shape as `dailynest-regression-checks`. Not
   created; provisioning a Render service is Alix's call, same as the
   worker-split discussion in Task 3.
5. Run the wiring in shadow (`DUAL_WRITE_ENABLED=1` on a real,
   architecturally-connected implementation) against real traffic for the
   burn-in period Checkpoint 3/4 already call for, watching both the
   parity check and (once durable) the divergence log.
6. Only then is "flip `DUAL_WRITE_ENABLED`" actually a one-line action —
   today it's a no-op dressed as one.

**Charter status unchanged: dual-write does not get enabled before October,
and never without Checkpoint 3's explicit hub sign-off.** Nothing above
changes that date — if anything, it explains why the date was the right
call: there's real architecture work between here and a meaningful shadow
run, not just a flag flip.
