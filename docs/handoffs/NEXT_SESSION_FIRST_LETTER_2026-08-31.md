# Next session: make Patricia's first letter repeatable, and stop dropping curated events

Paste the section below into a fresh session. It is written to be read cold.

---

## What you are picking up

On 2026-08-31 a new customer got a genuinely comprehensive first briefing,
and it took a human-in-the-loop morning to do it. Your job is to make that
outcome **repeatable for every new customer** and to close the one hole
that morning exposed: **hand-verified events can be dropped.**

Read `docs/DIGEST_NORTHSTAR.md` first (272 lines, PR #274). It is the
principles doc written out of that morning and it names the incident
behind each rule. Everything below assumes you have read it.

## The customer, as the worked example

Patricia Ryfa, `patryfa@gmail.com`, user_id
`4023ddb0-403e-48e5-80ca-50a06c42d0fb`. Signed up 8:58pm ET 2026-08-30 as
"Mimi", the **grandmother** on her daughter Kristen Walsh's household
(`kwalsh686@gmail.com`). Grandkids on her roster: **Ellie** (1st grade,
"Walnut Acres" = Walnut Acres Elementary) and **Ruby** (Pre-K, "Little
Acres" = Walnut Acres Children's Center), Walnut Creek CA. Slot 07:00
America/Los_Angeles.

Her first letter was **parked, hand-reviewed and released unchanged** at
14:01:32 UTC (7:01am PT). Delivered, 18 rows, 43,863 bytes, verified from
the Resend HTML. Held row was `held_digests` id **268**.

### Why she is the right test case

She is the hard case that reveals everything:

- **She has zero school email.** School mail goes to her daughter. A
  Gmail-only pipeline gives her rec flyers and a dentist.
- **Her real signal is the family's shared Google Calendar**, which states
  facts outright: `Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on
  Tuesday`, `Mimi pick up girls + take E to soccer practice @ Every 2
  weeks from 4:30pm to 4:45pm on Tuesday`, plus an invitation from her
  daughter for `Ellie's dentist appointment @ Wed Sep 9 2:50pm`.
  **All four captured calendar notifications produced zero events and zero
  to-dos through the normal pipeline.**
- **Her schools publish their calendars on the web** and we were not
  reading them.
- **Her city parks-and-rec newsletter mixes kid and senior classes in one
  email**, so `Welcome to Medicare` and `Computer Basics (ages 50+)`
  landed in her store alongside real kid activities.

## What got done that morning (so you do not redo it)

### Shipped and live

| Change | Effect |
|---|---|
| `UNKNOWN_LABEL_BLANK_ENABLED` = on | An unsure kid renders **no name**, never "Family". Was built, tested, never switched on |
| `CHECK_RUBRIC_ENABLED` = on | A wrong-kid finding **blanks the name instead of deleting the row** |
| PR #263 (merged) | Two render blocks built their own `or 'Family'` and bypassed the decision point entirely |
| PR #264 (merged) | Three first-letter bugs: a signup inbox scan was counted as "a letter already sent today"; a freeze build was killed at 25 min though it does the deep 4-month look-back; senior/retirement content kept out of a grandparent's briefing |
| `FREEZE_LEAD_HOURS` = 10 (was 3) | First letters build with hours of review time. **Decide whether to keep this.** |

### Open PRs

- **#267** — `/admin/freeze/build?key=...&user=EMAIL&execute=1`. The door
  to build one family's letter on demand and park it for review. Bypasses
  the sweep's scheduling guards (lead window, two-per-day cap) but not the
  customer-protecting ones (first-letters window, already-has-a-letter,
  intentionally quiet). **This is the tool the repeatable process needs.**
- **#274** — the north star doc.

### Hand work done on her account

- 7 junk rows recoverably hidden (Medicare, Social Security 101, Computer
  Basics 50+, zoo docent session, senior scam seminar, Backcountry sale,
  FDA petition).
- 12 curated events persisted to `pending_events` (see below).
- Her letter hand-corrected: dentist appointment restored, docent row
  removed, Music Together re-tagged Ruby (class is ages 0–5), Jr. Warriors
  un-tagged, Fall Break corrected from Oct 5–9 to Oct 5–12.

---

## YOUR TASK 1 — the quick fix: curated events must not be droppable

**This is the priority.** Ledger (the memory project) is the real answer
and is still being tested. Do not wait for it.

### The bug, stated plainly

Twelve hand-verified rows were edited into the **parked HTML**. That made
her Monday letter excellent and would have made her Tuesday letter forget
every one of them, because none existed in `pending_events`. It is the
same overnight-amnesia class already measured at **~27% of rows lost
across six families**, except self-inflicted and on the best-verified data
in the account.

They were persisted afterwards by hand, so Patricia is fine. **The class
is not fixed.**

### What "the best-verified data" means

A row a person picked, wrote and checked is the most reliable data in the
system. It has a named human source. It deserves **more** permanence than
a model's extraction, not less. Today it has none — nothing marks it as
different from a guess, so every downstream pass is free to drop it.

### What to build

Give a curated fact a durable mark, and make every removal path respect
it. Concretely, at minimum:

1. **A provenance value that means "a human verified this."** There is
   already `kid_write_source`, `door_kid_source`, `attribution_evidence`
   and `date_authority` on `pending_events` / `action_items` — look at
   whether one of these should carry it, or whether curated rows need
   their own column. Do not invent a parallel system if an existing field
   fits.
2. **A floor**: a human-verified row is never dropped by the pre-send
   checker, the judge, conserve, the stale-today pass, or dedup-fold
   without a survivor. Grep for the removal paths; there are more than you
   expect. `_hides_only`, `apply_check_actions`, `_v2_today_event_is_stale`
   and `conserve_open_items` are starting points, not the whole list.
3. **Tests that pin it.** The shape to copy is
   `tests/test_school_events_never_hidden.py`, which pins a class of row
   against every choke point rather than one function.
4. **Fix `/admin/add-event`'s default.** Passing an empty `child` silently
   persisted `child_name='Family'` on five closure rows — the exact label
   the north star forbids, on rows that belong to no single child. Empty
   should mean **blank**, not Family. This is a small change with a real
   bug behind it.

### Verify against the real account

Her 12 curated rows carry `source_subject = 'Hand-curated for first
briefing 2026-08-31'`, so they are easy to find:

```sql
SELECT title, start_time, child_name FROM pending_events
WHERE user_id = '4023ddb0-403e-48e5-80ca-50a06c42d0fb'
  AND source_subject LIKE 'Hand-curated%' ORDER BY start_time;
```

Expected: 12 rows, zero `Family`, five with blank `child_name` (the
closures), the rest Ellie / Ruby / `Ellie,Ruby`.

**The acceptance test is her Tuesday letter.** Every one of those 12 that
falls in the horizon should still be there, with the same kid tags. If
Ruby Soccer, the Sep 8 pickup, Picture Day or the Labor Day closure has
vanished, the fix is not done.

---

## YOUR TASK 2 — make the comprehensive pass happen for every new customer

Today it happened because a session did it by hand for hours. That does
not scale and it will not survive a busy week.

The north star ends with a **first-letter checklist**. Turn it into
something that runs. The steps, and what each needs:

1. **Enumerate the household's sources.** Their mail, the family's shared
   calendar, every school and childcare provider on the roster. Note which
   this member actually receives — a grandparent may receive none of the
   school mail.
2. **Read the shared calendar properly.** This is the highest-value item
   and the biggest miss. Google Calendar invitations state the child, the
   time and **the recurrence rule** in the subject line. Capture the rule,
   not one occurrence — that is how you get "next pickup is Sep 8, not
   tomorrow" right. There is already a P0 Roadmap row for this.
3. **Fetch every school's published calendar.** Try the page, the
   short/print view, the PDF, the ICS. **Do not stop at a login link** —
   that mistake cost Ellie's entire school calendar until the founder sent
   a screenshot proving the dates were on the page. `school_calendar.py`
   and `/admin/school-calendar/set-dates` already exist; `SCHOOL_CALENDAR_SPINE`
   is founder-only, so widening it is part of this.
4. **Reconcile providers against each other.** School said Fall Break is
   Oct 5–12; childcare said Oct 5–9 open, Oct 12 closed. Both true,
   different questions. The useful answer is the intersection.
5. **Say what changes her day.** Every closure row must state whether
   childcare is open. "No school" is trivia; "no school and no childcare"
   is a decision.
6. **Cite the source in the row.** Hers all say "From Walnut Acres'
   published 2026–27 key dates."
7. **Build early, read it, park it, send those exact bytes** (PR #267 is
   the door), then **grade the Resend HTML** — never a preview, never the
   plain-text twin. Standing rule:
   `.cursor/rules/grade-shipped-letters.mdc`.

Decide honestly which steps can be automated now and which need a human
for the first letter only. It is fine for the answer to be "a person
reviews letter one." It is not fine for the answer to be "we skip it."

---

## Known-open items with Roadmap rows already written

- **P0** — the pre-send checker deleted a real dentist appointment (cut her
  letter 20 rows → 6). Worst failure mode in the product.
- **P0** — we extract nothing from the family's shared Google Calendar.
- **P1** — wire the school calendar for Walnut Acres.
- **P1** — a new customer's first letter can never be built ahead of time
  (two of three bugs fixed in #264; the third — three spent attempts in a
  day cannot be reset — is open).
- **P1** — deploys during the morning send window kill letters mid-write.
  `/deploy-safety` answers "is it safe" and nothing enforces it.
- **P1** — no way to discard a parked letter without restarting the site,
  and parked letters exist exactly when a restart is forbidden.
- **P1** — Alix Anfang's pre-built letter is failing, undiagnosed.
- **P2** — we fetch web pages from Costco/Petco/DSW ads for no reason.

## House rules that bit this session

- **Never deploy or restart inside a send window.** `curl
  https://dailynest.io/deploy-safety` first. The 11:00–12:00 UTC wave had
  14 letters in flight. A restart killed her inbox read twice and three
  previews.
- **Saving a Render env var restarts the box** and picks up the **branch
  tip**, not the running commit. That was an open question in `CLAUDE.md`;
  it is now answered.
- Grade the **Resend HTML**. Never the plain-text twin.
- Boards are not optional: Cursor Tasks while in flight, Production Log
  when it merges or goes live, Roadmap for anything named and not done.
