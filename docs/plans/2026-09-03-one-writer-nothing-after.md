# One writer. Nothing after it.

**Status: plan only. Nothing in this PR changes code.**
Founder, 2026-09-02, after the third review-email round in one day:

> "we're back in a never ending loop. why can't this be as simple as if I
> connected my gmail to claude and asked you: find the important kid stuff.
> I bet you'd produce something accurate and beautiful. that's what I want
> for customers."

She is right, and the reason it is not that simple today is not the model.
It is what we do to the model's answer after it comes back.

## What actually happens to a letter today

One Digest 2.0 letter is written once by the model and then touched by
roughly thirty separate passes before a parent sees it. Counted on
2026-09-02 from `run_oneshot_digest` and the renderer:

**After the writer, before the store (in `oneshot_digest.run_oneshot_digest`):**
one-brain finalizer fold, school guard, curated guard, attribution fixes,
school-item lookback (a second and third gather plus brief), source-link
resolution from the window and from the store, conserve-open-items copy-back,
missing-date fill, the pre-send check (three call sites) plus its actions,
round-up findings, the deterministic detector pile, then persist.

**At render (in `digest_sender._v2_bucket_items` and around it):**
row hygiene (stale to-do, duplicate fold, fragment title, title cut),
evening-letter aging, `_v2_dedup_events`, `_v2_today_event_is_stale`,
today-safety re-injection, hide authority, the completeness floor, the
byte-budget trim ladder.

**After render:** coherence review, subject review, autofix, the safety gate,
quiet-start replacement, LUP footer, the QC editor, judge shadow, first-digest
review and the provenance floor.

Every one of those was built to fix one real letter. Every one of them is a
second opinion that can disagree with the writer, and most of them cannot see
what the writer saw. That is the loop: a pass hides a real row, we add a guard
so it cannot, the guard folds a twin it should not, we add a review email, the
review email flags four different schools' first days as duplicates, we fix
the review email. Each fix is correct. The pile is the bug.

## What "connect Gmail to Claude and ask" would do

One reader with the whole inbox window, the family's roster, and yesterday's
letter. One answer. Rendered as written. It would still make mistakes. It
would make them in one place, and the fix would be a sentence in the prompt
or a better model, not a thirty-first pass.

That is the design already written down twice: `docs/DIGEST_THAT_WORKS_2026-08-14.md`
("one Claude briefing over the inbox, not another flag") and the one-brain
spec (`docs/superpowers/specs/2026-08-29-one-brain-two-layer-design.md`,
"the writer is the sole editorial authority; later code may correct only
provable facts and exact duplicates"). We shipped the writer. We never
deleted the crowd standing behind it.

## Recommended next steps, in order

### 1. Measure it before touching it (this week, no product change)

Run the plain read side by side with the shipped letter for the founder and
two friendlies, for five mornings:

- Same Gmail window the live build used, same roster, same yesterday letter.
- One call: the current one-brain writer prompt, nothing after it, rendered
  by the existing renderer with every post-writer pass switched off.
- Diff against the delivered Resend HTML (the graded surface, never the log).

Three numbers per morning: real kid rows the plain read has that the shipped
letter lost; junk the plain read kept that the pile removed; wrong kid or
wrong date either way. `digest_policy_gate.py` already does most of this
(it renders four policies from one frozen writer call). Add a fifth policy,
"writer only", and read the report. No new flag, no new email.

If the plain read loses more real rows than it saves, this plan is wrong and
we stop here. Founder rule stands: never filter plausible kid content.

### 2. Delete, do not gate (the following week, one PR)

Assuming step 1 comes back the way the founder expects, remove these from
the 2.0 path outright. Not behind a flag. A flag is how the pile grew.

**Content judgment after the writer** (all of it):
the pre-send check and its actions, the QC editor, coherence review, subject
review, the judge shadow, round-up findings, the detector pile, autofix's
title rewrites, row hygiene's fragment and title-cut rules, the completeness
floor, today-safety re-injection, `_v2_today_event_is_stale`.

**Second and third gathers inside one build**: the school-item lookback on
daily letters (the first letter's May-1 read stays; it is the one time a
wide read is the product).

**The review surfaces that ask her to decide**: the parked-letter review
email and the rows editor. She said she is not the reviewer. Keep the
signed discard link only, as an emergency door nobody is expected to use.

### 3. Keep exactly these, because they are transport, not judgment

- The writer, with memory: yesterday's rows in, today's rows out.
- Exact-duplicate fold on the writer's own output (same words, same day,
  same kid). The writer emitting one fact twice across chunks is a
  plumbing defect, not an editorial one.
- Source-link proof and the content gate. A link is a fact or it is
  nothing; this never removes a row.
- Parking, overnight hold, the per-slot duplicate-send guard, the
  first-letter freeze. They decide when bytes mail, never what is in them.
- The Hidden footer with one tap back, for the parent's own dismissals.
- Row hygiene's stale to-do rule (a to-do three days past is not a
  judgment call).

### 4. Put the fixes where they belong

When a letter is wrong after step 2, there are three allowed responses,
and only three:

1. A sentence in the writer prompt, benched on the founder's real window
   (`scripts/oneshot_prompt_bench.py` exists for this).
2. Better evidence to the writer: a roster field, a calendar feed, a
   longer window.
3. A better model.

Not allowed: a new pass after the writer, a new flag, a new review email.
Write this into `CLAUDE.md` in place of the flag-sunset paragraph, because
the sunset rule was the last attempt to stop the pile and thirty flags
later it did not.

### 5. Retire the flags that only exist to gate a pass being deleted

Once step 2 merges, these flags and their branches go with it (each already
carries a sunset condition that this plan satisfies by construction):
`CHECK_RUBRIC_ENABLED`, `CHECK_ROW_EVIDENCE`, `CHECK_QUOTE_VERIFY`,
`CHECK_UNCERTAIN_CLASS`, `CHECK_VENDOR`, `ONESHOT_CLAUDE_CHECK`,
`ONESHOT_KID_WEEK_EDITOR`, `AI_REVIEW_REPLACES_HOLD`, `SCHOOL_EVENTS_NEVER_HIDDEN`,
`FIRST_DAY_CONSERVE`, `ROUNDUP_NEVER_EVIDENCE`, `MISSING_DATES_W0`,
`PARKED_LETTER_REVIEW_ENABLED`, `PARKED_LETTER_EDIT_ENABLED`,
`ROW_TITLE_ECHO_SUPPRESS`, `JUDGE_HAIKU_SHADOW_ENABLED`,
`FIRST_LETTERS_DEEP_COUNT`. Count them in `/admin/flags` at the time, not
here; the list will have drifted.

## What tonight taught, for the record

Graded off delivered Resend HTML and Render logs, 2026-09-02 evening ET:

- **Meg Roth, 8:01pm**: "Today: assessment today" in an evening letter. The
  letter was pre-built at 1:30pm, the evening rule read the build clock,
  not the mailing hour. Fixed in PR #319 (merged, not deployed). A
  writer that knows the letter mails at 7pm would not need the rule.
- **Frances**: two rows that are the same fact in different words (the
  fold cannot see them; a writer with memory would not write them twice),
  and two summer chess to-dos whose only date is inside the title. A pass
  reading the date field will never age them out. A reader would.
- **Sarah, Nora, Karyn**: every review-email flag was a false positive.
  Four first days at four schools are four rows.
- **Kristin Pinnell (new signup, 2:32pm, slot 7:30pm)**: her initial inbox
  read was orphaned twice, once by a 90-minute timeout and once by my own
  4:37pm deploy. The letter that finally finished at 9:29pm came from the
  1.0 path under an Anthropic timeout, a brownout floor hid fourteen real
  rows (ASVAB, band concert, college fair), and the overnight hold parked
  it for 6:01am. Her first letter was late, thin, and then held. Three
  separate mechanisms each did their job and the family got nothing on
  the night they were promised something. PR #319 makes a first letter
  never held; nothing in this plan fixes a deploy into a running inbox
  read except not doing it.
- **The 5:30pm review email**: 14 letters parked, 11 "flagged", zero that
  needed a decision. The receipt rewrite in PR #317 makes it honest. Step 2
  above makes it unnecessary.

## Open items this plan does not cover

- Digest builds still run on the one web worker, so a deploy kills whatever
  is in flight (letters and inbox reads). Never restart while
  `/deploy-safety` shows anything running. The durable fix is a heartbeat
  column and a worker off the web box (convergence plan B7). Roadmap.
- A brief cache per family per day so a killed build's retry reuses the
  writer's answer instead of spending it again. Roadmap.
- `FREEZE_DISCARD_HOLDS=347` is set in Render for Kristin's parked letter
  and must be removed at the next restart, folded into the #319 deploy.
