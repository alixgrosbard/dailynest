# Plan: let the mover FIX a "missing kid item" fail instead of parking the family

**Date:** 2026-08-27
**Status:** Planned, not built. Written for a build session to execute mechanically.
**Branch:** continue on `claude/user-migration-1-to-2-pause-bnqzyk`.
**Founder ask (2026-08-27):** "if a user's digest has an error, instead of pausing
their transition, can we fix the issue so we can transition them?"

---

## The diagnosis (read this before touching code)

The overnight mover (`oneshot_cutover.py`) already has exactly the self-repair the
founder is asking for: when the graded 2.0 letter is missing a real kid item that
1.0 had, `grade_user` (~line 1150) calls `repair_cutover_misses` (~line 951) to
copy the missed item back in from 1.0's parse, re-grades, and a repaired PASS
promotes the family. The same repair runs on the live send path via
`copy_back_store_misses` (~line 1098).

So when a wave fails 5/5 on "a real kid item was missing," the repair ran and
could not save them. There is a concrete, code-visible reason it can't in one
whole class of cases:

**The grader and the repairer disagree about what counts as "the letter already
has this item."**

- The **grader** (`score_cutover`, coverage block at ~lines 328–348) was
  deliberately fixed to count only rows the parent will actually SEE:
  it builds coverage from `oneshot_digest._visible_titles(...)` /
  `_visible_kids(...)` with the check flags, so a row the pre-send checker HID
  does not cover a stored kid item. The comment there names the incident
  ("that is how Josh's Friday to-do vanished once").
- The **repairer** (`repair_cutover_misses`, lines ~966–973) still builds its
  coverage lists (`existing_e`, `existing_e_kids`, `existing_a`,
  `existing_a_kids`) from ALL rows — checker-hidden ones included.

So in the case "2.0 wrote the line, but its own checker hid it":

1. Grader: the parent won't see it → **miss** → verdict `fail`. (Correct.)
2. Repairer: "a row with that title already exists → already covered → skip."
   (Wrong — that row is hidden.)
3. Re-grade: still missing → still `fail`. Family parks for 2 days.

This fail is **un-self-healable by construction**, and it is systemic: one
checker behavior change hits every family the same night. Note the checker
vendor switched to ChatGPT/`gpt-5.6-sol` on 2026-08-26 (`CHECK_VENDOR`), the
day before the 5/5 fail wave — a checker that starts hiding a class of rows
produces exactly this signature. (Not proven from this box — no admin access —
see "Step 0" below.)

## The fix in one sentence

Make the repairer measure coverage the same way the grader does — visible rows
only — so the missed item actually gets copied back in, the re-grade passes, and
the family moves. Behind a new flag, default OFF, read at call time, OFF
byte-identical.

Bonus: the same repair runs on the LIVE send path (`copy_back_store_misses`),
so this also puts the real kid item back into the letter that actually sends —
it isn't just a grading fix.

---

## Step 0 (founder or anyone with the admin key — optional but recommended)

Open `/admin/oneshot-cutover?key=...` and look at the 5 failed grades. For each,
the grade row stores `reasons`, `missed` titles, and `check_classes`. If the
missed items correspond to rows the 2.0 letter DID write but the check hid
(`check_classes` showing hides, or the letter text containing the title), this
plan fixes the observed incident. If the misses look different (the letter never
wrote the item at all), this plan is still correct and worth shipping, but the
incident needs a second look at the writer prompt instead — say so rather than
claiming this closes it.

## Step 1 — flag reader in `oneshot_cutover.py`

Next to the other flag readers (`oneshot_fleet_enabled` etc., ~lines 79–100):

```python
def repair_visible_coverage_enabled():
    """Repair counts only rows the parent will SEE as coverage, matching
    the grader (score_cutover's visible-only coverage). Default OFF =
    the old all-rows coverage, byte-identical. Sunset: pure correctness
    fix — once ON two clean weeks, make visible-only unconditional and
    delete this flag with the all-rows branch."""
    return _truthy(os.environ.get('CUTOVER_REPAIR_VISIBLE_COVERAGE'))
```

`_truthy` already exists in this file.

## Step 2 — `repair_cutover_misses` gains `flags` and visible-only coverage

Signature (line ~951): add `flags=None`:

```python
def repair_cutover_misses(oneshot_result, pipeline_parsed, missed,
                          children=None, as_of=None, flags=None):
```

At the top, after `parsed = oneshot_result or {}`, mirror `score_cutover`'s own
fallback (its lines ~260–261):

```python
    if flags is None:
        flags = list(parsed.get('_check_flags') or [])
```

Then replace the four coverage-list builds (current lines ~966–973) with a
branch. ON = visible-only, OFF = the exact current comprehensions:

```python
    if repair_visible_coverage_enabled():
        existing_e = oneshot_digest._visible_titles(
            events + coming, 'event', flags)
        existing_e_kids = oneshot_digest._visible_kids(
            events + coming, 'event', flags)
        existing_a = oneshot_digest._visible_titles(
            actions, 'action', flags)
        existing_a_kids = oneshot_digest._visible_kids(
            actions, 'action', flags)
    else:
        existing_e = [
            oneshot_digest._item_title(row, 'event')
            for row in events + coming]
        existing_e_kids = [
            _item_child(row) for row in events + coming]
        existing_a = [
            oneshot_digest._item_title(row, 'action') for row in actions]
        existing_a_kids = [_item_child(row) for row in actions]
```

Nothing else in the function changes. The `existing_*.append(shown)` lines that
run as items are copied work identically on both list shapes.

Why this is safe on the letter side: the copied row is stamped `_conserved: True`
(action) / `_from_store: True` (event), and `oneshot_digest._row_is_hidden`
treats store-floor rows as never-hideable (`_is_store_floor` check, ~line 6278),
so a leftover title-matched hide flag cannot re-kill the row the repair just
added. Do not weaken that floor.

## Step 3 — pass `flags` at both call sites

- `grade_user` (~line 1153): add
  `flags=(oneshot_result or {}).get('_check_flags')` to the
  `repair_cutover_misses(...)` call.
- `copy_back_store_misses` (~line 1121): add `flags=flags` (the function
  already has a `flags` parameter).

The `flags=None` fallback makes these technically redundant; pass them anyway so
the data flow is explicit.

## Step 4 — register the flag in `/admin/flags`

In `web_server.py`, the one-parent registry (the long list of
`('NAME', 'bool', chained_parent)` tuples, ~line 43764 area — search for
`('CHECK_RUBRIC_ENABLED', 'bool', None)` and add nearby, keeping the comment
style of its neighbors):

```python
    #   CUTOVER_REPAIR_VISIBLE_COVERAGE — the cutover repairer measures
    #     "the letter already has this item" from VISIBLE rows only,
    #     matching the grader's own coverage (score_cutover). Without it,
    #     a row the pre-send checker hid still "covers" a stored kid item,
    #     so the repair refuses the copy-back, the re-grade still reads
    #     missing, and the family fails a fail no one can fix — the
    #     2026-08-27 5-of-5 wave signature. Default OFF = the old
    #     all-rows coverage, byte-identical. SUNSET: pure correctness
    #     fix — once ON two clean weeks with repaired-then-passed grades
    #     appearing and no repeat same-title miss-fails, make visible-only
    #     unconditional and delete the flag with the all-rows branch.
    ('CUTOVER_REPAIR_VISIBLE_COVERAGE', 'bool', None),
```

## Step 5 — tests: `tests/test_cutover_repair_coverage.py`

Model the fixtures on `tests/test_oneshot_cutover.py` (offline, injected
results, no network). Cases, in order:

1. **Grader baseline (guards the Josh fix):** pipeline has one named-kid event
   (`{'title': 'Soccer practice Jack', 'date': <as_of + 3 days>, 'child':
   'Jack'}`), children `[{'name': 'Jack'}]`. The 2.0 result contains a
   same-title row stamped `'_check_hidden': True`, with
   `_check_flags=[{'cls': 'marketing', 'action': 'hide', 'idx': 0,
   '_resolved': True}]` (shape per `apply_check_actions` /
   `_row_marked_hidden`). `score_cutover` → verdict `fail`, `missed` contains
   the title.
2. **OFF is byte-identical:** with the env var unset, `repair_cutover_misses`
   on that fixture returns `added == []` (the hidden row still "covers"), and
   `grade_user` (injected `oneshot_result` + `pipeline_parsed`,
   `persist_grade=False`) stays `fail`.
3. **ON repairs and passes:** with `CUTOVER_REPAIR_VISIBLE_COVERAGE=1`
   (monkeypatch env), `repair_cutover_misses` copies the item
   (`added == ['Soccer practice Jack']`), and `grade_user` returns verdict
   `pass` with `grade['repaired']` set and the "copied ... back in" reason
   present.
4. **The repaired row cannot be re-hidden:** the copied event carries
   `_from_store: True`; assert `oneshot_digest._row_is_hidden(copied_row,
   'event', flags_with_matching_title_hide)` is `False`.
5. **A genuinely-covered item still doesn't duplicate:** same fixture but the
   2.0 row NOT hidden (no flag, no stamp) → grader finds no miss; and if a miss
   is forced in, ON-mode repair still skips it (visible coverage covers it) —
   no double row.

Run before pushing:

```
python -m pytest tests/test_cutover_repair_coverage.py tests/test_oneshot_cutover.py tests/test_oneshot_fleet.py -q
```

All three files must be green. Do not skip `test_oneshot_cutover.py` — it pins
the OFF-path behavior this change must not move.

## Step 6 — CLAUDE.md flag entry

Add under a "Flags shipped 2026-08-27" heading, matching the house format
(default OFF, read at call time, OFF byte-identical, rollback = unset, SUNSET
as in Step 4's registry comment).

## Scope fences — things this change must NOT do

- Do NOT touch `score_cutover`'s miss computation or its visible-only coverage.
- Do NOT auto-move any other fail class. A crashed letter (`error`), an empty
  briefing, a `systemic` check verdict, and the `wrong_kid` / junk-pile HOLDs
  all still park the family for a human. Moving a family whose letter crashed
  is how a family gets a broken first 2.0 morning.
- Do NOT change `should_halt_wave` / `_row_is_engine_broken` — the halt rule
  stays as is.
- Do NOT weaken `_is_store_floor` / `_row_is_hidden` in `oneshot_digest.py`.
- Do NOT flip the flag in code. Default stays OFF.

## Rollout (founder, after the batched deploy)

1. Ship in the next batched deploy (never inside the 11:00–12:00 or 23:00–00:00
   UTC send waves; check `https://dailynest.io/deploy-safety` first).
2. Set `CUTOVER_REPAIR_VISIBLE_COVERAGE=1` in Render (web service) — fold into
   the same deploy's restart if possible.
3. If the mover is still halted, clear it:
   `/admin/oneshot-cutover?key=...&unhalt=1&execute=1`.
4. Watch the next morning's cutover email / `/admin/oneshot-cutover` for grades
   reading "I copied N saved kid item(s) back in, then it kept them." Failed
   families retry automatically after their 2-day skip, or immediately via
   `&retry_fails=1&execute=1`.
