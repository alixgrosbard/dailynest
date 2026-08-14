# Perfecting the brief — day 1 work order (2026-08-14)

**Goal for today:** the 2.0 briefing for Alix, jpkafenbaum and lcfreeman
reads like her own Aug 14 digest (the bar in `DIGEST_THAT_WORKS` §4.7)
instead of an inventory. Measured, not asserted.

**Source of the defect list:** the two real shadow emails delivered
2026-08-14 (12:05 and 13:07 UTC) read against her own same-morning
digest. Counts: her digest 6 to-dos + 15 upcoming; jpkafenbaum shadow
**32**; lcfreeman shadow **108** ("DailyNest found 108 things for you
today").

---

## 0. First, the thing a prompt cannot fix

The model did NOT write 108 rows. Both shadows open with a tight,
correct summary naming three or four things. The inflation happened
after the brief returned.

Proof in the lcfreeman shadow: ten rows all stamped the same date
(Sept 30) that are instruction bullets from one Berkeley camp email —
*"Ensure each Add-On activity is only selected once during
registration"*, *"Note that swimming and archery are NOT available for
consecutive one-week sessions"*, *"Select Elective Activity Options
when registering"*. No model reading raw mail mints those as dated
events. They are the OLD pipeline's mono-culture defect sitting in her
stored tables, re-injected by the conservation net after the model had
already excluded them. Same signature: the list is date-sorted, then
restarts and is sorted again — appended blocks, not a merged list.

**This is delta 5 arriving through the back door** (`DIGEST_THAT_WORKS`
§4, "the junk tables are not memory"). Fix the plumbing first or every
prompt edit is invisible under the pile.

### P1 — conservation net: candidate-first, scoped, merged

1. **Feed before, not after.** Open to-dos and future stored items ride
   in the Remember block as candidates the model judges (rule 11 already
   says this). The post-brief net stops being the main path.
2. **Scope the post-brief net to real homework only:** an open to-do
   with a deadline inside the horizon (today → +14 days) that the model
   dropped. Not every open row. Not future events the model already
   saw and declined — those it judged, and judgment is the product.
3. **Merge in date order** into the existing lists. Never append a
   second sorted run.
4. **Log every conserved row** (`[oneshot-conserve] re-added …`) so the
   net's own volume is visible. If it re-adds more than a handful, the
   Remember block is the problem, not the model.
5. Cardinal-sin guard is unchanged: a real open to-do may never vanish
   silently. Scoping the net does not weaken that — it moves the work
   to the input side where the model can reject junk.

### P2 — the count line tells the truth

"DailyNest found 108 things for you today" is a trust-killer even when
the rows are right. Count rendered rows, and do not celebrate volume.

---

## 1. Prompt deltas still missing

Rules 1–12 exist as of `f4f2937`. These are the gaps the two shadows
proved. Each one names the real row that failed. Keep the block under
~60 lines: fold, do not just append.

**A. Age and enrollment fit** *(new rule — highest value)*

> Every kid's grade or age is on the roster. If an item states an age
> or grade range and NO registered kid falls inside it, leave it out
> entirely — do not attribute it to a kid, to Family, or to Unknown.

Failures this kills: Isabelle plays U8 soccer (she is 7) and was
offered **Camp CEO (ages 13–18)**, **Campers in Leadership Training
(13–14)**, **Adventures Teen Leadership (13–16)**, **Counselors-in-
Training (15)**, **Junior Counselors (16–17)**. Charlie is in TK and
got *"Sign up your teen for the Get Fit for Teens program"* and a tour
of an **18-month–2-year** preschool program.

**B. A kid pill needs evidence in the item** *(strengthen rule 3)*

> A congregation-, school- or household-wide event (a service, a
> fundraiser, a whole-family gathering) is 'Family', never one child.
> A task the PARENT performs (volunteer shift, background check,
> mandated-reporter training) is 'Family' unless it names one child.
> Never assign a child because the email's topic is associated with
> them.

Failures: in the jpkafenbaum shadow **every** synagogue item — Erev
Rosh Hashanah, Rosh Hashanah Day 2, Reverse Tashlich, a naming
ceremony — was pinned on Julian. Topic-clustering, not evidence. In
lcfreeman's, mandated-reporter training and a library volunteer shift
wore Charlie's name.

**C. Adult content, with the examples that leaked** *(strengthen rule 4)*

> Adult social and congregational programming is not kid content even
> when it comes from your kids' school, camp or synagogue: comedy
> shows and concerts, auction and gala parties, cocktail events,
> adult-only study or meditation services, parent support groups, and
> political or civic volunteering.

Failures: **Gabriel Iglesias** (a comedian, Oct 11), *"Auction Party:
Tiki Paradise"*, *"Mensches & Machers"*, *"S'lichot Meditation and
Service"*, *"Postcard Writing Party (2 of 2)"* — all rendered on
four-year-old Charlie.

**D. Stale and out-of-season** *(strengthen rule 8)*

> Drop anything whose date or deadline has already passed, and any
> registration whose season is over (a summer-camp signup read in
> August, a spring season already played). Never carry a passed
> deadline forward under a new date.

Failures: *"Get Fit for Teens (Aug 4 & Aug 6)"* surfaced on Aug 14;
*"Register for 2026 UC Berkeley Youth Recreation Summer Camps"* with
summer over.

**E. Instructions are not events** *(new rule)*

> How-to steps inside a registration or FAQ email are not events or
> to-dos. One program email yields at most one event and one action —
> "Register for X by DATE" — never one row per instruction, and never
> several rows sharing one invented date.

Failure: the ten same-dated Berkeley rows in §0.

**F. One truth per fact** *(strengthen rule 6)*

> Deduplicate across today's mail AND the candidate facts together —
> they are one universe. If two sources disagree on a fact (a balance,
> a date, a roster), the most recent email wins and the older row is
> dropped, not shown beside it.

Failures: the same account appears as **−$371.00 owed** and **+$313.00
credit** in one email; Tripp Lake Camp three times; the blue-folder
survey twice; Camp K withdrawal twice; Dribbl basketball twice.

**G. It is a briefing, not an inventory** *(strengthen rule 1)*

> Include: everything dated today and tomorrow; everything in the next
> 7 days; anything with a deadline in the next 14 days; and future
> items that are new information or need action now. A registration
> that opens in six weeks with nothing to do today does not belong.
> If more than ~20 rows qualify, keep the most time-critical and let
> the rest wait for the morning they matter.

**H. Summary and list must agree** *(new rule)*

> The opening summary describes what is actually in the lists below.

Failure: both shadows summarized 3–4 things over lists of 32 and 108.

---

## 2. The bench — build this FIRST, before any edit

Without a frozen before/after, a prompt edit is a vibe.

1. Freeze today's three real windows as fixtures (Alix, jpkafenbaum,
   lcfreeman) — the emails, the Remember block, and the exact rendered
   output that shipped this morning. Store under
   `tests/fixtures/oneshot_2026_08_14/`.
2. Encode the defects above as counted classes: `age_mismatch`,
   `adult_content`, `stale`, `instruction_row`, `duplicate_fact`,
   `unplaceable_title`, `kid_pill_no_evidence`, `row_count`.
3. Baseline them from this morning's output (row counts are already
   known: 21 / 32 / 108).
4. After each change, re-run the same three fixtures and diff the
   counts. **Ship only what moves a count down without moving
   `missing_real_item` up.**
5. The one number that outranks all others: **a real kid item that
   disappears**. Any edit that raises it is reverted, however much junk
   it removed.

Offline fixtures make this free to iterate; spend the live calls only
on the end-of-day re-run.

---

## 3. Order of work today

| # | Task | Why this order |
|---|---|---|
| 1 | Bench fixtures + defect counters (§2) | Nothing else is measurable without it |
| 2 | P1 conservation scoping + merge (§0) | The 108 problem; prompt edits are invisible under it |
| 3 | Prompt deltas A–H (§1) | Now visible and attributable |
| 4 | Re-run the three fixtures, diff counts | The day's result |
| 5 | One live shadow run per friendly, founder reads | Confirms the fixture result on fresh mail |

**Done for the day looks like:** lcfreeman's briefing is tens of rows,
not 108; zero teen programs on a 7-year-old; zero comedians on a
4-year-old; no ten-rows-one-date FAQ blocks; every title names its
school, camp or program; and no real item from this morning's run has
gone missing. Her own inbox stays on the old engine until it matches
her Aug 14 bar.

**Not today:** cutover, fleet, the signup deep scan, and anything that
adds a Python filter to solve a judgment problem. If a fix wants a new
rule module, it belongs in the prompt or the Remember block instead.
