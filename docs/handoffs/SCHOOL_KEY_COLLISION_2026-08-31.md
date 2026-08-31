# A shared school calendar reaches one family and silently misses the other

**Found 2026-08-31, after the first-letter work in PR #274.** This is a
separate finding with a separate fix, and it is a **prerequisite** for the
school-calendar wiring that PR #274's handoff asks for. Wire the calendar
without fixing this and it will look like it works.

---

## The finding, in one table

A mother and her mother are both DailyNest customers with the **same two
children at the same two schools**. Here is what their rosters say, and
what those strings resolve to as calendar keys:

| Account | Child | School as typed | `school_calendar.school_key()` |
|---|---|---|---|
| `kwalsh686@gmail.com` (Kristen, the mother) | Eloise, grade 1 | `Walnut Acres Elementary School` | `walnut-acres-elementary-school` |
| `patryfa@gmail.com` (Patricia, the grandmother) | Ellie, grade 1 | `Walnut Acres` | `walnut-acres` |
| Kristen | Ruby, Pre-K | `Little Acres` | `little-acres` |
| Patricia | Ruby, Pre-K | `Little Acres` | `little-acres` |

**Same school. Two different keys.**

`school_calendar.py` says of that function, correctly:

> `"""Canonical key for a school name or domain. Shared across families."""`

Sharing is the whole point — attach Walnut Acres' published dates once and
every family with a child there benefits. But a calendar stored under
`walnut-acres` never reaches Kristen, and one stored under
`walnut-acres-elementary-school` never reaches Patricia.

**Why this is dangerous rather than merely wrong:** whoever wires it up
will attach the calendar, check one account, see the dates appear, and
mark it done. The other family's letter is silently unchanged. Mother and
daughter would receive different school calendars for the same child.

## It gets worse: `Little Acres` is not the school's name

Both rosters say `Little Acres`. The provider is **Walnut Acres
Children's Center** (`walnutacreschildrenscenter.org`), which is where the
published 2026–27 dates actually live, and which is the same campus as the
elementary school.

So the childcare calendar has to be discoverable from a name the parent
invented. No amount of key normalisation between the two *rosters* helps
here, because neither roster contains the provider's real name.

## Why the existing hook does not cover it

`school_calendar.school_key()` already routes through
`school_aliases.normalize_school_name()`. That function is a **48-entry
hand-maintained lookup table** — ECFS, Brearley and friends — and it
returns the input unchanged on a miss:

```python
return _SCHOOL_ALIASES.get(key, cleaned)
```

Measured on the four strings above: **all four pass through unchanged.**
The mechanism is right; it simply has never heard of these schools, and it
never will for the long tail.

**There are 111 distinct school strings on `children` across the fleet
today.** A hand-maintained alias list is not going to converge on that,
and every new signup adds another spelling.

---

## What to build

The goal is not "add Walnut Acres to the alias table." That fixes one
family and leaves the class intact.

1. **Make key resolution tolerant of how parents actually type.** At
   minimum, matching should survive a missing or extra institutional
   suffix — `Elementary School`, `Elementary`, `School`, `Academy`,
   `Children's Center`, `Preschool`, `Day School`, `Middle School`,
   `High School` — and possessive/punctuation differences
   (`Children's` vs `Childrens`). `Walnut Acres` and `Walnut Acres
   Elementary School` must land on the same key.
2. **Do not over-merge.** This is the risk in the other direction, and it
   is the more expensive mistake: `Walnut Acres Elementary` and
   `Walnut Acres Children's Center` are genuinely **different
   institutions on one campus with different calendars** — one closed on
   Oct 12 while the other was open Oct 5–9. Collapsing them would produce
   confidently wrong childcare answers. Suffix-stripping alone would do
   exactly that, so the rule needs to treat `Children's Center` /
   `Preschool` as *distinguishing*, not noise.
3. **Resolve a real provider from a parent's nickname.** `Little Acres` →
   Walnut Acres Children's Center needs a lookup that is not the parent's
   own string: the sibling's school, the household's geography, or a
   one-time confirmation. Whatever the mechanism, it must be **evidenced
   and correctable**, not inferred silently — the north star's rule about
   asserting things we cannot prove applies here.
4. **Report coverage per key, not per account.**
   `/admin/school-calendar/coverage` exists and reads
   `db.school_calendar_coverage()` over distinct `children.school`. Make
   it obvious when two keys are the same school, so this collision is
   visible instead of discovered.

### The acceptance test

Attach the Walnut Acres calendar **once**. Then confirm the same closure
dates appear for **both** `kwalsh686@gmail.com` and `patryfa@gmail.com`.
Today that is impossible without storing the calendar twice under two
keys, which is the bug.

### Reproduce it in one command

```python
import school_calendar as sc
for s in ['Walnut Acres', 'Walnut Acres Elementary School',
          'Little Acres', "Walnut Acres Children's Center"]:
    print(s, '->', sc.school_key(s))
```

---

## A second, product-level question this exposed

**Patricia now receives two DailyNest emails every morning.**

She has been a `Grandparent` recipient on Kristen's account since
**2026-08-09** — three weeks before she signed up herself. Both accounts
send at 07:00 America/Los_Angeles. On 2026-08-31 she received:

- **14:01** — her own first letter, "Tomorrow: Ellie Soccer Practice + 17 more"
- **14:12** — Kristen's household digest, "Coming up: Walnut Acres School
  Picture Day Thu + 7 more"

Eleven minutes apart, overlapping content — Picture Day is in both.
Neither is a bug; nobody decided this should happen.

This needs a product decision, not a patch:

- Does signing up remove you from the account you were a recipient of?
- Do we detect the overlap and say something?
- Do we leave it, and accept that a grandparent gets two?

Worth noting the two accounts are **separate households**
(`7082b8e55cbd48ad83ee02f480f8e0e6` and
`35348df6822e4ef29a79f45b8b7a704a`), not a paired one, so no state is
shared between them: events, to-dos and dismissals are per-account. A
household merge is one possible answer but has its own consequences.

## And a footnote for whoever touches identity

The same two children appear on both rosters under **different names**:
Kristen's `Eloise` is Patricia's `Ellie`; both call the younger one
`Ruby`. Harmless for calendars. Not harmless for any future
household-merge or cross-account dedup, which would have to cope with
what grandma calls her grandchildren.

---

## Provenance

Everything above was measured on production on 2026-08-31, not inferred.
The rosters, household ids, recipient row (created 2026-08-09), both
`digest_history` rows, and the four `school_key()` outputs are all direct
reads. Patricia's own history has exactly one row; the second email in her
inbox belongs to Kristen's account, which is why an account-scoped query
could never have found it.
