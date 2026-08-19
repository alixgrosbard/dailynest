# Draft PR: clean up old guessed kid names

**Status:** draft spec. Not built. Not run on prod.
**Charter:** `docs/HOLISTIC_DIGEST_QUALITY_PLAN_2026-08-13.md` §5 / §11.7
**Why this exists:** the kid door is live for *new* mail. Names already
stuck on old rows do not restamp themselves.

## In plain English

New emails now only get a kid name when we are sure. Old rows can still
show yesterday’s guess. This PR is the cleanup: look at stored rows,
apply the same “unique clue or blank” rule, show Alix a list first,
then write the changes only when she says go.

A parent who already tapped a name and fixed it herself must keep her
fix. Every write this cleanup makes must say “a machine did this,” so
we can tell our sweep from her tap. That is the 0027 lesson.

## Do not reuse

`/admin/clue-cleanup` is Meg/Becky drawers only. It also writes
`child_name` with **no machine stamp**. Do not grow that route. Do not
run its execute as the fleet cleanup.

## What to build

### 1. Stamp column (0027 pattern)

New nullable column on `pending_events` and `action_items`:

```
kid_write_source   'user' | 'machine' | NULL
```

- Alembic **0032**, `Revises:` whatever `alembic heads` says on current
  `main` (confirm; do not assume 0031 if a later revision landed).
- SQLite `try/except ALTER` in `database.py:_init_db()`.
- NULL = written before the column existed. For **this** cleanup, NULL
  is eligible (those are the guessed pills). This is the opposite of
  0027’s unhide column, which reads NULL as user on purpose.
- Parent edit paths must start stamping `user`:
  - the correct-attribution route (`web_server.py` ~5721)
  - Coming Up edit (`coming_up_edit`)
  - any other parent `child_name` UPDATE you find by grep
- The execute pass stamps `machine` on every row it changes.
- Dedup hits still must not overwrite a stamp they did not set.

### 2. Admin route

`GET /admin/door-kid-restamp`

- Fail-closed on missing/wrong `ADMIN_KEY`.
- Dry-run by default. `&execute=1` writes.
- `&user=<email>` one household. `&user=all` paginated (`&limit=` +
  `&resume_after=`). Never a single unbounded fleet UPDATE.
- Walks non-dismissed `pending_events` + `action_items`.
- For each row, run the **same** door as parse time:
  `clue_attribution.apply_to_item` with roster + teacher-memory quotes
  for that row’s full sender address (`list_sender_kid_quotes`).
- Skip when `kid_write_source = 'user'`.
- Skip when the door would not change the stored name.
- Keep a parser-asserted genuine Family (door already does this).
- Execute writes `child_name`, `door_kid_source`, and
  `kid_write_source = 'machine'` in one UPDATE scoped to that row id.
- Response is a diff: kind, id, title, before kid, after kid, door
  source, skipped-because-user count. This JSON **is** the revert
  record. No auto-undo.

### 3. Tests

- Dry-run changes nothing.
- Execute stamps `machine` and changes only the named row.
- A `kid_write_source='user'` row is never touched.
- Picnic / Sawyer goldens on stored-row shape (title + description +
  subject + current guessed kid).
- Genuine Family stays.
- OFF/missing quotes fail open (no crash).
- `database_pg` gets the same column (Alembic), not a second Python
  restamp implementation.

## Ops after merge (do not do from the code PR)

1. Deploy. Confirm `/health` SHA.
2. Dry-run consented accounts first, then `&user=all` pages.
3. Alix reads the diff.
4. Execute only after she says go.
5. Production Log row in plain English. Needs verification = yes.

## Out of scope

- The visible-twin fold (own PR: blanked re-arrival).
- Date-bucket.
- Flipping any new flag. This is an admin sweep, not a render flag.
- Growing `/admin/clue-cleanup`.
- Sender-kid auto-binding aggregator.

## Sunset

The route can stay as a founder tool. The `kid_write_source` column
never retires — without it we cannot evaluate our own cleanup.
