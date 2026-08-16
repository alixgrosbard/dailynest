# Draft PR: unlabeled item must not keep a guessed name alive

**Status:** BUILT + tested 2026-08-16 (this PR). Flag stays OFF until Alix
flips. One implementation note: instead of widening every fold's SELECT, the
shared orchestrator (`database._maybe_unconfirm_blank_survivor`) re-SELECTs
the survivor row itself (`SELECT *`), so a not-yet-migrated
`kid_write_source` column can't break a fold — the missing key reads as
"not a user write", exactly as specified below.
**Charter:** `docs/HOLISTIC_DIGEST_QUALITY_PLAN_2026-08-13.md` §5 / §11.5
**Flag name:** `DEDUP_REVIVE_BLANK_VISIBLE`
**Why this is the riskiest change:** it is the only one that **takes a
name off a row a parent can already see**.

## In plain English

The briefing already has “Field trip” with Lucie on it. That Lucie was
a guess.

A new email about the same trip arrives. We now know we should not put
a name on it.

Today the system says “we already have that trip,” throws the new
unlabeled one away, and **keeps Lucie**. The honest version gets eaten.
She still sees the wrong name.

This PR still folds the two into one row (no duplicate trip). It
**takes Lucie off** that surviving row, because the new email did not
support her.

If she herself put Lucie there, we leave Lucie. If a unique clue put
Lucie there (her name in the title, her grade only, that teacher’s
old greeting), we leave Lucie.

## Different from the dismissed-twin floor

`DEDUP_SCOPE_ASYMMETRY_GUARD` (already ON) is a different switch. It
stops an unlabeled to-do from vanishing into a **dismissed** named
twin (silent loss). Do not reuse that flag. Do not change its
predicate.

This flag is only for a **visible** named twin.

## What to build

### Flag

`DEDUP_REVIVE_BLANK_VISIBLE`, default OFF, read at call time.
OFF = byte-identical (today’s fold, name stays).
Sunset: after two clean weeks ON with no rise in “a name I knew
disappeared” reports, delete the flag and make the fold unconditional.

### Shared predicate (both backends)

One function in `database.py`, imported by name in `database_pg.py`
(same identity rule as `_dedup_scope_asymmetry_blocks`).

Unconfirm the survivor when **all** of these hold:

1. Flag is ON.
2. Incoming door says blank (`door_kid_source=blank`, or incoming
   kid scope is empty **and** the caller passed a door-blank).
3. Existing row is visible (`dismissed_at IS NULL`). Hidden is not
   this job (`_maybe_resurrect_hidden_row` already owns that).
4. Existing row names a specific kid (`_kid_scope_set` is non-empty).
5. Existing row is not a parent write (`kid_write_source != 'user'`).
   If the restamp column is not on `main` yet, treat missing column
   as “not a user write” and do not block the PR on 0032. Prefer
   stacking after the restamp PR so the user-stamp exists.
6. Existing `door_kid_source` is **not** a real clue
   (`clue_title_names`, `clue_title_contradiction`, `clue_grade`,
   `clue_class`, `clue_typed_program`, `clue_sender_memory`).
   NULL / empty / promoter leftovers are guesses.

Then: still return the existing id (fold). UPDATE the survivor:
`child_name=''`, `door_kid_source='blank'`, and if the column
exists `kid_write_source='machine'`. Log
`[dedup] blank-unconfirm existing_id=… before_kid=…`.

Fail-open: any exception → today’s fold, name stays.

### Call sites

Every fold that can absorb a blank into a named visible row:

- `add_action_item` stages 2b / 2c / 2 (exact, amount, fuzzy)
- `add_pending_event` same-date similar-title fold (and the
  rescan-drift fold if it can keep a guessed name)

SELECT must include `child_name`, `dismissed_at`, `door_kid_source`,
and `kid_write_source` when present.

### Metric (for the next weekly number)

Count of unconfirms per day (log line is enough for v1). Charter
wants an own panel later; do not build a new grader.

### Tests (`tests/test_dedup_revive_blank_visible.py`)

- Flag OFF: blank incoming + visible named twin → fold, name stays.
- Flag ON: same → fold, survivor name cleared, `door_kid_source=blank`.
- Flag ON + existing dismissed → this flag does nothing; asymmetry
  guard still owns that case.
- Flag ON + existing `kid_write_source=user` → name stays.
- Flag ON + existing `door_kid_source=clue_title_names` → name stays.
- Both-generic still folds (reminder spam).
- Kid-named into a different kid-named twin still blocked by the
  existing disjoint-scope guard.
- `database_pg` imports the same predicate object.

## Flip (ops, not this PR)

Do not flip from the code PR. Charter order: door already on; own
metric in the next weekly number; then Alix flips
`DEDUP_REVIVE_BLANK_VISIBLE=1`. Record `/health` before and after.
One env save = one restart.

## Out of scope

- Fleet restamp of old rows (own PR).
- Date-bucket.
- Creating a second visible row instead of folding (charter says
  extend the fold, not skip it).
- Changing `DEDUP_SCOPE_ASYMMETRY_GUARD`.
