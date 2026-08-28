# A first day of school was deleted from the letter, on the first day of school

**Found 2026-08-28 in production logs. Fix built and tested behind
`STALE_SHADOW_GUARD` (default OFF) on `claude/first-day-deletion-fix-38a35e`.
Not yet merged, not yet deployed — the flag being registered does nothing
in prod until both happen and someone sets it to `1`.**

Other families' first days land over the next two weeks, so this is
in-season.

---

## What happened

Becky Katz Davis's briefing on 2026-08-28 — her children's actual first
day at Riverside — did not contain the first day of school. It led with
a bridge construction project.

The row was extracted correctly and was in the letter. It was deleted at
render time:

```
[v2 stale-today] dropping 'Riverside School: First Day of School' (date=2026-08-28)
  shadowed by past row 'Riverside School: Welcome Back event (Kona Ice Truck)' (date=2026-08-26)
```

Subject line she received: `Today: North Street Bridge Construction Project + `

## This is NOT the bug we shipped a fix for today

`FIRST_DAY_CONSERVE` protects a first-day row from **vanishing
overnight** — present Tuesday, gone Wednesday. That is the 27% amnesia
class, and the fix re-adds the row from the store.

This deletes the row **while today's letter is being written**, after it
was already there. Different mechanism, different code, same casualty,
and it fires on the one date the product exists for. `FIRST_DAY_CONSERVE`
being ON would not have saved it.

## The cause, reproduced

`digest_sender._v2_today_event_is_stale` decides whether a recent PAST
event should shadow one of today's. It is deliberately looser than the
normal dedup: a generic/blank kid is a wildcard, and the bar is 40% word
overlap.

Run on the two real titles:

```
today words : ['day', 'first', 'riverside', 'school']
past words  : ['back', 'event', 'ice', 'kona', 'riverside', 'school', 'truck', 'welcome']
shared      : ['riverside', 'school']  = 2
threshold   : max(2, int(4 * 0.4)) = 2
SHADOWED    : True
```

**The school's own name is the entire match.** Nothing about the two
events is alike. `first`/`day` versus `welcome`/`back`/`kona`/`ice`/
`truck` share nothing at all. But the institution prefix contributes two
tokens, today's title is short, so the floor of 2 is met exactly.

Any short row from a school whose name is two words is exposed. "First
Day of School", "Picture Day", "Field Day" — all four-token titles where
two of the tokens are the school.

There IS a distinctive-token guard below this (added 2026-06-07 after
Gabe/Celina vanished), but it is scoped to generic BIRTHDAY vocabulary
and does not reach this case.

## Proposed fix — two parts, smallest first

### 1. A shared institution prefix is not evidence of sameness

Strip an identical `Institution: ` lead from BOTH titles before
comparing, and only when both carry the same one. Then Riverside cancels
against Riverside and the two rows share nothing:

```
after stripping the shared school prefix:
  shared    : []  -> shadowed: False
```

This is the general fix and it closes the whole class, not one row.

`letter_ledger.strip_shared_prefix` already does exactly this and was
written for the same reason — a shared "Institution: " lead is extremely
common and carries no per-row identity. Reuse it rather than writing a
second one; the measurement-parity rule in this repo says import by name.

### 2. A registered kid's own first/last day of school is never shadowed

A floor, independent of the arithmetic. `oneshot_digest.
_is_first_last_day_of_school` is the existing predicate (school only,
never camp — that boundary is already pinned by test) and
`_FIRST_LAST_DAY_SCHOOL_RE` the regex. If part 1 regresses, or some other
title happens to clear 40%, the highest-stakes date in the product still
survives.

Do both. Part 1 is the fix; part 2 is the seatbelt.

## The principle worth carrying

This is the third instance of one mistake in two days, and naming it is
probably worth more than the patch:

**a comparison built to be generous, then reused to decide what to
delete.**

- The ledger matcher was loose on purpose (unknown kid matches any name,
  undated matches dated) because a missed match only shows a duplicate.
  Reused as a suppression rule it deleted a named child's form.
  Fixed by `letter_ledger.settled_blocks` requiring exact identity.
- `_v2_today_event_is_stale` is loose on purpose (generic kid wildcard,
  40% overlap) to catch genuine restatements. Used to delete a row, it
  deletes a first day of school.

Generous is right for "are these the same thing?" It is wrong for
"should this disappear?" **Deleting requires stricter evidence than
matching.** Any new use of a fuzzy comparator to remove a row should be
read against that.

## Definition of done

- A flag, default OFF, read at call time, registered in `/admin/flags`,
  OFF byte-identical, with a stated sunset. House rule.
- A test built from **these two real titles**, asserting the first-day
  row survives.
- A test that a genuine restatement is still shadowed — this rule exists
  for a reason and must keep working. Do not weaken it into a no-op.
- The Gabe/Celina birthday case still passes (`Russell's 7th Birthday`
  must not shadow `Celina's 4th Birthday`).
- Check the same fixture set for other short school-prefixed titles
  ("Picture Day", "Field Day") and pin at least one.

## What this is not

- Not the ledger. That is separate and still the real cure for rows
  disappearing between mornings.
- Not `FIRST_DAY_CONSERVE`, which is already merged and live in code.
  Whether its env switch is ON in Render is unverified — check
  `/admin/flags`. It is worth having either way and does not fix this.

---

*Found by Claude, 2026-08-28, in production logs while checking whether a
customer's briefing had been killed by a restart. Reproduced against the
real titles. No code written.*

---

# Implementation directive (2026-08-28, verified against the real code)

Everything below was reproduced and dry-run in this session against the
actual `_v2_today_event_is_stale`, `letter_ledger.strip_shared_prefix`,
and `oneshot_digest._is_first_last_day_of_school` on `main` (85396429).
Follow it exactly; the edge cases are already checked.

## Verified facts (do not re-derive)

- The bug reproduces: `_v2_today_event_is_stale` on the two real titles
  returns True (shadowed → deleted).
- `strip_shared_prefix` on the two real titles yields
  `'First Day of School'` / `'Welcome Back event (Kona Ice Truck)'`,
  and the comparator on the stripped pair returns False. Part 1 works.
- "Riverside School: Picture Day" and "Riverside School: Field Day" are
  ALSO eaten by the same past anchor today — the class is real, part 1
  closes it.
- A genuine restatement survives the strip: today
  "Riverside School: Welcome Back event (Kona Ice Truck)" vs past
  "Riverside School: Welcome Back Event - Kona Ice Truck" still returns
  True after stripping. The rule is not weakened.
- A no-colon first-day title is NOT saved by part 1: today
  "First Day of School - Riverside" vs past "Riverside School Welcome
  Back" still returns True. Part 2 (the floor) is what saves it.
  `_is_first_last_day_of_school` matches both first-day shapes and does
  NOT match "Picture Day" (that one is part 1's job only).
- All 10 existing pinned cases in `tests/test_stale_today_distinctive.py`
  (Gabe/Celina, Doctor Appointment, Future Stars, Saltaire, Adler evals)
  hold unchanged under the flag-ON behavior. Verified case by case.

## The flag

`STALE_SHADOW_GUARD` — default OFF, read at call time, one env var
covering both parts (they ship, roll back, and sunset together).

Gate: a module-level function in `digest_sender.py`, next to and in the
exact idiom of `_row_title_echo_suppress_enabled`:

```python
def _stale_shadow_guard_enabled() -> bool:
    v = (os.environ.get('STALE_SHADOW_GUARD') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')
```

Docstring must state: default OFF; read at call time; OFF byte-identical;
SUNSET: pure correctness fix — retire (make both parts unconditional,
delete the flag) once ON two clean weeks through back-to-school with no
genuine-restatement duplicate reported from a school-prefixed title.

Register in `web_server.py` `_KNOWN_FLAGS` as
`('STALE_SHADOW_GUARD', 'bool', None)` with a short comment, near the
`FIRST_DAY_CONSERVE` entry (~line 44194). The flag-honesty test
(`tests/test_flag_registry_is_honest.py`) passes automatically once the
env name appears in `digest_sender.py`.

## The code change — one function, `digest_sender._v2_today_event_is_stale`

At the top of the function (after the kid-compatibility block is fine,
but before any title/word-set computation; top of function is simplest),
introduce local title variables and gate on the flag:

```python
today_title = today_ev.get('title') or ''
past_title = past_anchor.get('title') or ''
if _stale_shadow_guard_enabled():
    # Part 2 — the floor. A first/last day of school is never shadowed,
    # whatever the arithmetic says. Deleting requires stricter evidence
    # than matching, and this is the highest-stakes date in the product.
    from oneshot_digest import _is_first_last_day_of_school
    if _is_first_last_day_of_school(today_title):
        return False
    # Part 1 — a shared institution prefix is not evidence of sameness.
    from letter_ledger import strip_shared_prefix
    today_title, past_title = strip_shared_prefix(today_title, past_title)
```

Then replace the two title reads in the word-set computation
(`today_ev.get('title')` at ~20198 and `past_anchor.get('title')` at
~20200) with `today_title` / `past_title`. Everything downstream
(distinctive-token guard, series-opener guard, long-qualifier guard)
computes from those word sets, so the strip flows through the whole
function with no further edits.

Do NOT touch the two `_v2_effective_kid` calls — kid recovery must keep
seeing the ORIGINAL titles.

With the flag OFF, `today_title`/`past_title` equal the originals and no
new code path runs: byte-identical by construction.

Notes:
- Import both helpers function-locally (existing convention in
  `digest_sender.py`; also avoids any import-order question).
  `letter_ledger` is pure (imports only `re`/`unicodedata`), and
  importing `_is_first_last_day_of_school` BY NAME is the
  measurement-parity rule.
- The floor is deliberately title-only, no roster/kid check. Unlike
  `FIRST_DAY_CONSERVE` (which re-ADDS a row and therefore must be
  named-kid), this only REFUSES A DELETE — the over-protection cost is a
  possible duplicate, the under-protection cost is Becky's morning.
- No extra try/except: the caller already wraps the whole stale-today
  pass in a non-fatal try/except, and an exception there skips shadowing
  entirely (the row survives — fails safe).
- Do not touch `_v2_hero_overlaps_shadowed_title`, `_v2_dedup_events`,
  or the caller at ~16875. One function changes.

## Tests — new file `tests/test_stale_shadow_guard.py`

Use `DigestSender.__new__(DigestSender)` like
`tests/test_stale_today_distinctive.py`, and pytest `monkeypatch.setenv`
/ `delenv` for the flag. Pin all of:

1. **OFF pins the bug** (proves OFF is byte-identical old behavior AND
   that the flag gates the fix): flag unset → the Riverside pair returns
   True.
2. **The real titles survive** (flag ON): today
   `Riverside School: First Day of School` vs past
   `Riverside School: Welcome Back event (Kona Ice Truck)` → False.
3. **Picture Day pinned** (flag ON, done-criterion): today
   `Riverside School: Picture Day` vs the same past → False. (Optionally
   Field Day too.)
4. **Genuine restatement still shadowed** (flag ON, done-criterion —
   the rule must not become a no-op): today
   `Riverside School: Welcome Back event (Kona Ice Truck)` vs past
   `Riverside School: Welcome Back Event - Kona Ice Truck` → True.
   Also the no-prefix same-title case (`Doctor Appointment` vs
   `Doctor Appointment`) → True.
5. **The floor works where the strip cannot** (flag ON): today
   `First Day of School - Riverside` vs past
   `Riverside School Welcome Back` → False.
6. **Every existing pinned case holds under ON**: parametrize the full
   10-case table from `tests/test_stale_today_distinctive.py` (same
   titles, same kids, same expectations) with the flag ON. That file
   itself stays untouched — it runs with the flag unset and pins the OFF
   path, including Gabe/Celina.

Run before pushing:

```
python -m pytest tests/test_stale_shadow_guard.py \
  tests/test_stale_today_distinctive.py tests/test_first_day_conserve.py \
  tests/test_flag_registry_is_honest.py tests/test_kid_name_stopwords.py
```

## Also in the same change

- CLAUDE.md: add the flag entry in the env-var flags section ("Flag
  shipped 2026-08-28"), in the house format: what it does, the Becky
  anchor, OFF byte-identical, read at call time, rollback = unset,
  the sunset above, and the test file. Mention the deleting-requires-
  stricter-evidence-than-matching principle from this doc.
- Update this doc's status line ("Not fixed. Live now.") once the fix is
  merged.

## Ship discipline (do not skip)

- Branch: `claude/first-day-deletion-fix-38a35e`. Commit and push there.
  Do NOT deploy, do NOT flip the env var — a Render env save restarts
  the box and deploys branch tip (confirmed 2026-08-28, the hard way).
  Never inside 11:00–12:00 or 23:00–00:00 UTC; check
  https://dailynest.io/deploy-safety before anything that restarts.
- Cursor Tasks card exists for this work (created 2026-08-28 at plan
  time) — flip it as the work moves. Production Log row the day it
  merges: plain words ("A first day of school was being deleted from the
  morning letter by an old event from the same school; fixed"), no flag
  names, with a Recurrence check if a DB-observable one exists (this one
  is render-time, so likely none — that is fine).
