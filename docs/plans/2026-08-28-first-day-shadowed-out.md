# A first day of school was deleted from the letter, on the first day of school

**Found 2026-08-28 in production logs. Not fixed. Live now.**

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
