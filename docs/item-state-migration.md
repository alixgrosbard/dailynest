# Lasting item records: the reversible migration plan (slice 3)

Status: shadow only. Nothing here runs at boot, from a send, or from a
route that writes. Written 2026-10-20 for the letter accuracy plan
("The plan to fix the letters", rows "Task state and carry" and
"Duplicate finalizer").

## What is added

Five new tables, TEXT columns only so the same DDL runs on SQLite and
Postgres (`item_state_migration.SCHEMA`):

| Table | One row per |
|---|---|
| `family_items` | lasting item: kind, title, ask type, kid or group, condition, status (open, cancelled, done, no_action), the event a task belongs to |
| `family_item_facts` | fact with its role (event day, end day, start time, place, deadline), the message that stated it and its sent time |
| `family_item_history` | every change, refusal and parent action, in order |
| `family_item_sources` | stable key: the stored row id (`legacy`), the Gmail message id, a thread id, an ICS UID plus occurrence day |
| `family_item_parent_actions` | Done, Hide, Undo or a correction, tagged `backfill` (copied from old rows) or `record` (taken on the new path) |

`pending_events` and `action_items` are never altered or written by the
migration. Old fields stay until a later deletion step (rule 3).

## Steps, each a gate for the next

1. **Add the tables.** `apply_schema(conn)`; an Alembic revision is cut
   only when this plan is approved, numbered after whatever the parallel
   source-capture work lands, so the two never collide.
2. **Dry run per family.** `plan_backfill(db, user_id)` reads the family's
   stored rows and lists the records, facts, sources and parent actions it
   would write, how many records gather several stored rows, and every
   unresolved mention. It writes nothing.
3. **Backfill the pilot families.** `backfill(db, user_id, conn, execute=True)`
   inside the caller's transaction. Idempotent: it replaces only the rows it
   derived and never a `record` parent action.
4. **Shadow.** `/admin/item-state/shadow?user=EMAIL&days=N` rebuilds the
   records night by night against delivered letters and reports what stayed
   open, what vanished while open and what came back wrongly. The slice's
   stop condition is read here: yesterday's version returning, or a
   confirmation closing the wrong kid's task, stops it.
5. **Readers move one at a time**, carry-forward by id first, each behind
   its own switch, only after steps 1 to 4 are clean for the pilot.

## Rollback

* `rollback_family(conn, user_id, household_id=None)`: copies every
  `record` parent action back onto the old rows first, in the order the
  parent made them (time, then the per-family sequence), to every stored
  row the record was built from:
  - Done to `done`/`done_at` (on an event: `dismissed_at`);
  - Hide to `dismissed_at`;
  - Undo clears them, unless the row was tapped again later;
  - corrections to `child_name`, `start_time` (day or clock), `end_time`
    or `deadline`.

  Each row's actions are replayed in order onto its current state and
  written once; an Undo takes back the last of them (a corrected date goes
  back). Every tap stores the old row's state at that moment; if the row
  changed since (an old-path Undo, a new Hide, a Fix It) the old path's
  answer stands and nothing is written. A missing row, a later change or
  an uncopyable correction is never marked copied. A read failure on the
  record-to-row mappings stops the rollback before anything is removed. A place correction has no old column, so it stays in the parent
  actions table. Only this family's rows are written, plus a household
  partner's rows when the household is given. Each action is marked
  copied, so a second rollback never replays it. Then the family's
  derived records are removed. Parent actions are kept.
* `rollback_all(conn)`: the same copy for every family, then the five
  tables are renamed `*_rolled_back_<stamp>`, never dropped.

## What the stored rows cannot give the backfill

`created_at` stands in for each message's sent time (it keeps the order,
not the exact clock); stored events have no place column; no thread id or
ICS UID is stored. The source-capture slice provides those; until then
identity falls back to the words rule in `item_state.py`.
