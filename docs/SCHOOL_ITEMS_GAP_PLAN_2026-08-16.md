# Plan: find families whose briefings are missing school items

**Date:** 2026-08-16.
**Ask:** who do we need to act on so their daily briefing has school items
(first day, phase-in, days off) in it?
**This PR:** the plan + a read-only finder. No customer email. No reparse.
No calendar ingest. Not a scanner tier.

---

## Plain English

Two different jobs got mixed up. They are not the same:

1. **The inbox scan (already live).** School emails should already mint
   first day, phase-in, and days off into the briefing. If a family has
   a kid in school and **none** of that shows up, that is a capture bug.
   That is the list this plan finds.
2. **The school-calendar spine (new, founder-only).** A second copy of
   the school's *published* year, so we notice when a day off moves. It
   is extra. An empty slot on that coverage ledger does **not** mean the
   family's briefing is empty.

Do not act on the 86 uncovered schools. Act on families whose **briefing**
is missing school items that mail should have produced.

---

## What "a school item" means here

Something the parent would use to plan childcare or show up on the right
day, that came from **mail** (or already rendered in a sent briefing):

- First day / last day / phase-in / staggered start
- No school / school closed / PD day / half day / early dismissal
- Conference day / meet the teacher / curriculum night / picture day

**Not** a soccer practice, a camp session, or a birthday party.
**Not** "this school is missing from `school_calendars`."

A row counts if it is a visible event or to-do in the school-year window,
**or** if the latest sent digest HTML already names one of those things
(so a 2.0 briefing is not missed just because we looked at the wrong table).

---

## Who is in the population

Active users (`users.is_active = 1`) with at least one child whose
`children.school` is not blank.

Everyone else is out. No school on file → we cannot tell "missing
school items" from "this family is camp-only."

---

## The buckets (this is the act-on list)

The finder stamps **one** bucket per family. First match wins.

| Bucket | Meaning | What we do next (not this PR) |
|---|---|---|
| `skip_junk_school` | Every school name on file is garbage (`elementary`, a kid's first name, `gmail`, a trailing comma leftover). | Clean the name. Do not treat as a capture hole. |
| `skip_new` | No digest has ever sent. | Wait. Onboarding is still in flight. |
| `skip_no_mail` | We have never stored a scanned email for them. | Cannot capture what was never scanned. Check Gmail connect / scan jobs. |
| `act_hid` | Schoolish rows exist, but we **hid** them and none are visible. | Urgent. We may have buried a first day. Look at `hidden_reason`, then unhide or fix the rule. |
| `ok` | Visible schoolish row, **or** the latest digest HTML already has one. | Leave them. Optional: note whether it came from mail vs HTML. |
| `watch` | They have fall items (sports, parties) but none look schoolish. | Keyword miss **or** the school does not email this stuff. Read 2–3 real briefings before treating as a hole. |
| `act` | School on file, digests have sent, mail has been scanned, **zero** schoolish visible rows, latest digest HTML also lacks them. | **This is the act-on list.** |

`school_calendars` coverage is printed as a side note. It never picks the
bucket.

---

## How we will look (the finder in this PR)

Read-only admin report:

```
GET /admin/school-items-gap?key=...
    &email=one@example.com     # optional, one family
    &bucket=act                # optional, filter
```

Code: `school_items_gap.py`. JSON only. No writes. No customer email.

Window: this school year (Aug 1 → as-of + 90 days). Undated to-dos from
the last 30 days still count, so a phase-in with a bad date is not
invisible.

A title/task is schoolish when it hits the high-precision lexicon **or**
it contains a significant token of the child's school name (`Fieldston`,
`Dalton`, not `School` / `The`).

---

## What we will **not** do from this list

Not in this PR, and not automatic after it:

- Do not email the parent "what's your school's calendar URL?"
- Do not `forget-emails` / reparse the fleet
- Do not run the calendar coverage sweep `&execute=1`
- Do not widen `SCHOOL_CALENDAR_SPINE` off the founder
- Do not add a scanner tier or a new hide rule

Next session, after Alix reads the live `act` + `act_hid` lists:

1. Spot-check 5 `act` families by hand (real briefing, not the keyword).
2. If the hole is real, pick **one** repair per family: reparse that
   sender, fix a hide, or (later) a calendar ingest for *that* school.
3. `watch` stays a reading pile until two of them are confirmed misses.

---

## Why the earlier 7 / 11 counts were not the list

A one-off SQL pass on 2026-08-16 used a short keyword list against
titles. 11 families with a school on file did not match it; 7 had no
August+ events at all. That mixed junk names, brand-new accounts, and
real holes. This finder splits those apart so we do not "fill in school
items" for a family whose school field says `Donald`.

---

## Sunset

The report is a diagnostic. It stays as long as we are filling fall
school items by hand. Delete the route + module once the `act` bucket
is empty two weeks running, or fold it into `/admin/digest-audit` if
that page grows a "school items" slice. Not a flag. Not a pipeline
stage.
