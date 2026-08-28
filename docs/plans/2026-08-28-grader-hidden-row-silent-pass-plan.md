# Plan: a row the checker hid must not count as "the letter has this"

**Date:** 2026-08-28
**Status:** Planned, not built. Written for a build session to execute mechanically.
**Branch:** `claude/user-migration-1-to-2-pause-bnqzyk` (already merged up to
latest `main`; it carries plan docs only, nothing merged). Do not open a new
branch — this session is bound to that one.
**Companion to:** PR #188 (`CUTOVER_REPAIR_VISIBLE_COVERAGE`), already merged and
deployed. **This plan is chained to that flag — read "Sequencing" before building.**

---

## The gap, in one paragraph

`score_cutover` asks "does the 2.0 letter have this stored kid item?" by calling
`oneshot_digest.compare(...)` and feeding it **every** 2.0 row, including rows the
pre-send checker HID. `compare()` matches greedily one-to-one on titles, so a
hidden 2.0 row consumes the stored item and the item never reaches
`only_in_pipeline`. No miss is recorded, the family grades **pass**, and they are
promoted — while the parent never sees that line.

The visible-only coverage the grader already has (`_visible_titles` /
`_visible_kids`, `score_cutover` ~lines 337–348) runs *after* `compare()`, so it
only ever protects a **leftover** (1.0 stored the line twice). When 1.0 stored it
once, `compare()` has already swallowed the miss and the visible check never runs.

PR #188 fixed the noisy half of this class (an un-fixable `fail`). This is the
quiet half: a silent `pass`.

## What was measured on 2026-08-27/28 (do not re-derive)

Verified by running the real functions offline on this repo:

| Case (1.0 stored / 2.0 wrote) | Grader verdict | Parent sees it? |
|---|---|---|
| 1 copy / 1 copy **hidden** | `pass` | **No — lost** |
| 2 copies / 1 copy hidden | `fail` (miss) | leftover path — PR #188's case |
| 1 copy / 0 copies | `fail` (miss) | repair already copies it back |

And the downstream net, `oneshot_digest.conserve_open_items`, which *does* already
measure visible-only (`_visible_titles(..., flags=flags)`):

- **To-dos are SAFE.** `CONSERVE_ACTION_HORIZON_DAYS = 14`, so a hidden dated
  to-do is re-added (`[oneshot-conserve] re-added action …`). Confirmed for
  "Sign Jack field trip form" and "Pay Jack camp deposit".
- **EVENTS ARE LOST.** `CONSERVE_EVENT_HORIZON_DAYS = 0` — stored events are
  deliberately not re-injected (they are Remember candidates the model already
  judged). The `enrolled or phase_in` exception raises the horizon to 60 for an
  enrolled kid program / phase-in schedule, so *some* events are rescued.
  Confirmed lost: "Soccer practice Jack", "Picture Day".

**So the live blast radius is: a plain (non-enrolled) EVENT the model wrote and
the checker hid, where 1.0 stored exactly one copy.** That row leaves the letter
and the grader calls the family a pass. To-dos are already covered by conserve —
do not re-plumb them.

Not the same thing as "the model chose to omit it": there, the model judged and
conserve's `event_horizon_days=0` is a deliberate answer. Here the model *wrote*
the row and the checker removed it, and nothing downstream notices.

## Sequencing — this is a safety property, not a preference

With the fix ON but `CUTOVER_REPAIR_VISIBLE_COVERAGE` **OFF**, today's silent
passes become **un-fixable fails**: `compare()` now reports the miss, but
`repair_cutover_misses` still counts the hidden row as coverage and refuses the
copy-back. Measured on this repo: `repair … -> REFUSED`. That is strictly worse
than today — families park instead of moving.

Therefore:

1. `CUTOVER_REPAIR_VISIBLE_COVERAGE=1` must be ON in Render **first**, and
   confirmed on `/admin/flags`.
2. The new flag below is **registered as CHAINED to it** in `/admin/flags`, and
   the code reads both — it no-ops unless the repair flag is also on. Do not ship
   it as an independent switch.

## Step 1 — flag reader in `oneshot_cutover.py`

Next to `repair_visible_coverage_enabled` (added by PR #188, ~line 102):

```python
def grader_hidden_not_covered_enabled():
    """A row the pre-send checker hid does not satisfy a stored kid item
    at the compare() step, so the miss is seen instead of swallowed and
    repair copies the row back. CHAINED to the repair fix: without
    visible-only repair coverage this turns a silent pass into an
    un-fixable fail. Default OFF = byte-identical. Sunset: retire with
    CUTOVER_REPAIR_VISIBLE_COVERAGE — when that becomes unconditional,
    make this unconditional in the same change and delete both flags."""
    return (_truthy(os.environ.get('GRADER_HIDDEN_NOT_COVERED'))
            and repair_visible_coverage_enabled())
```

## Step 2 — filter hidden rows out of `compare()`'s input, in `score_cutover` only

In `score_cutover`, at the `compared = oneshot_digest.compare(...)` call
(~line 315 pre-#188; re-grep, do not trust the number):

```python
    _os_events = oneshot_events + oneshot_coming
    _os_actions = oneshot_actions
    if grader_hidden_not_covered_enabled():
        _os_events = [r for r in _os_events
                      if not oneshot_digest._row_is_hidden(r, 'event', flags)]
        _os_actions = [r for r in _os_actions
                       if not oneshot_digest._row_is_hidden(r, 'action', flags)]
    compared = oneshot_digest.compare(
        {'events': _os_events, 'action_items': _os_actions},
        {'events': pipe_events, 'action_items': pipe_actions},
    )
```

**Do NOT edit `oneshot_digest.compare` itself** — it is a shared general-purpose
comparator with other callers. The filter belongs at this one call site.

**Do NOT reuse the filtered lists anywhere else in `score_cutover`.** `extras`,
`_oneshot_item_for_title`, `oneshot_empty` and the visible-coverage block must
keep reading the original `oneshot_events` / `oneshot_coming` / `oneshot_actions`.
`_row_is_hidden` already exempts store-floor rows (`_is_store_floor`), so a
conserved / `_from_store` row is never filtered here.

## Step 3 — register the flag in `/admin/flags`

In `web_server.py`, immediately after PR #188's entry
(`('CUTOVER_REPAIR_VISIBLE_COVERAGE', 'bool', None)`), matching neighbor comment
style, and **chained**:

```python
    #   GRADER_HIDDEN_NOT_COVERED — a 2.0 row the pre-send checker HID no
    #     longer satisfies a stored kid item at the compare() step. Without
    #     it, compare() matches the hidden row one-to-one, the stored item
    #     never reaches only_in_pipeline, no miss is recorded, and the
    #     family grades PASS while the parent never sees that line — the
    #     quiet twin of the 2026-08-27 fail wave. Measured blast radius:
    #     a plain non-enrolled EVENT (to-dos are already re-added by
    #     conserve_open_items, whose action horizon is 14 days; the event
    #     horizon is 0 by design). CHAINED to CUTOVER_REPAIR_VISIBLE_COVERAGE
    #     because alone it converts a silent pass into an un-fixable fail.
    #     Default OFF = byte-identical. SUNSET: retire together with the
    #     repair flag — make both unconditional in one change.
    ('GRADER_HIDDEN_NOT_COVERED', 'bool', 'CUTOVER_REPAIR_VISIBLE_COVERAGE'),
```

Add the matching assertion to `tests/test_oneshot_cutover.py`'s
`test_flags_registered_in_known_flags`, and add `GRADER_HIDDEN_NOT_COVERED` to
the `monkeypatch.delenv` lists in `tests/test_oneshot_cutover.py` and
`tests/test_oneshot_fleet.py` (same places PR #188 touched).

## Step 4 — tests: `tests/test_grader_hidden_not_covered.py`

Offline, injected results, no network. Reuse PR #188's fixture style
(`tests/test_cutover_repair_coverage.py`), but the pipeline has **one** copy, not
twins — that is the whole point.

1. **OFF is byte-identical.** 1.0 has one named-kid event; 2.0 has the same title
   stamped `_check_hidden=True` with a resolved hide flag. Both flags unset →
   `score_cutover` verdict `pass`, `missed == []`. (Pins today's behavior.)
2. **Repair flag alone changes nothing here.** Only
   `CUTOVER_REPAIR_VISIBLE_COVERAGE=1` → still `pass`, `missed == []`.
   (Proves the new flag is what moves this case.)
3. **New flag alone is inert.** Only `GRADER_HIDDEN_NOT_COVERED=1` → still
   `pass` (the chain refuses). Assert
   `grader_hidden_not_covered_enabled() is False`.
4. **Both ON: the miss is seen and repaired.** Both flags → `grade_user`
   (injected `oneshot_result` + `pipeline_parsed`, `persist_grade=False`)
   returns verdict `pass` **with** `grade['repaired'] == [TITLE]` and the
   "copied … back in" reason. Assert the copied row carries `_from_store` and is
   visible (`_row_is_hidden(...) is False`).
   *This is the test that proves the family moves AND the parent sees the row.*
5. **A visible 2.0 row still covers.** Same fixture, no hide → both ON → no
   miss, no repair, no duplicate row.
6. **Store-floor rows are never filtered.** A `_conserved: True` row plus a
   title-matching hide flag → both ON → it still counts as coverage (guards the
   `_is_store_floor` exemption).
7. **PR #188's leftover-twin case still behaves.** Run the twin fixture with
   both flags on → still one miss, still repaired, exactly one copy in the
   output (no double-add from the two paths interacting).

Run before pushing:

```
python3 -m pytest tests/test_grader_hidden_not_covered.py \
  tests/test_cutover_repair_coverage.py tests/test_oneshot_cutover.py \
  tests/test_oneshot_fleet.py -q
```

Expect the known pre-existing failure
`test_prompt_includes_remember_as_data_not_rule_swamp` (writer-prompt line
ceiling, `110 < 110`) — unrelated, do not "fix" it here. Everything else green.

## Step 5 — CLAUDE.md entry

Add under a "Flags shipped 2026-08-28" heading in house format: default OFF,
read at call time, chained, OFF byte-identical, rollback = unset, sunset =
retires with `CUTOVER_REPAIR_VISIBLE_COVERAGE`.

## Scope fences

- Do NOT edit `oneshot_digest.compare` — shared comparator, other callers.
- Do NOT change `conserve_open_items` or `CONSERVE_EVENT_HORIZON_DAYS`. The
  event horizon of 0 is a deliberate answer to a different question (rows the
  model judged out). Raising it re-opens the Remember-candidate flood.
- Do NOT weaken `_is_store_floor` / `_row_is_hidden`.
- Do NOT touch `should_halt_wave` / `_row_is_engine_broken`.
- Do NOT change the checker's hide behavior. The checker hiding a row is
  allowed; the grader silently blessing it is the bug.
- Do NOT flip either flag in code.

## Rollout

1. ~~Confirm `CUTOVER_REPAIR_VISIBLE_COVERAGE=1` is ON.~~ **DONE 2026-08-28** —
   founder confirmed it is set to `1` in Render, and the deploy chronology
   agrees: the live build (`dep-da8bsrcs728c73b9qp7g`, commit `f0a8a78`) started
   22:47 UTC, after the flag was set, so the running process carries it. The
   chaining requirement below is satisfied in prod.
2. Ship this in a batched deploy outside the send waves (never 11:00–12:00 or
   23:00–00:00 UTC; `curl https://dailynest.io/deploy-safety` first). Note an
   env-var save deploys the current `main` tip, so know what is on `main`.
3. Set `GRADER_HIDDEN_NOT_COVERED=1`.
4. Watch `/admin/oneshot-cutover` for grades reading "I copied N saved kid
   item(s) back in, then it kept them." An increase is the fix working — those
   are families that would previously have moved with an invisible item.
5. Rollback = unset either flag.
