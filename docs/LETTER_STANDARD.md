# The Letter Standard

**For Alix's signature. Drafted 2026-09-27, revised 2026-10-03** after the
October 2 delivered letters were reviewed (four rules added below, and a
section on who grades the grader). One page. It says what a correct
DailyNest briefing is. Every rule in the sections below has an id, and
`letter_standard.py` checks that rule against the finished letter, the
same way for every family: before it sends, and again every night on the
letters Gmail actually received (Resend HTML). If a rule cannot be
checked, it does not belong in those sections; a rule we want but cannot
yet check sits under **Proposed, not yet checked** and does not count in
the score until its checker lands.

A **hard** rule is one a parent would notice and object to. A letter that
breaks one does not go out as it is. A **soft** rule makes the letter worse
without making it wrong; it costs points on the daily score.

## What belongs

- **kid_life_only** (hard). Every row is about the kids' lives: school,
  childcare, activities, sports, camp, appointments, parties, forms, kid
  payments, schedule changes, things to bring. Never the parent's own
  errands, travel, shopping, deliveries, work, hiring, or a brand pitch.
  When a row could plausibly be a kid thing, it stays. Losing a real kid
  item is worse than any other mistake on this page.

## One row per fact

- **one_fact_one_row** (hard). No fact appears twice, however it is worded
  and whichever emails said it.
- **canceled_replaces_live** (hard). A canceled event appears once,
  marked canceled. The live original never sits beside it.
- **canceled_has_its_day** (hard). A cancellation names the day it cancels,
  and that day hasn't passed. A cancellation of something that already
  happened, or with no day at all, is noise.
- **todo_under_its_event** (soft). A to-do about an event (RSVP, form,
  what to bring) sits under that event, not as a separate row. Retired while
  the bottom to-do layout is on (founder 2026-09-29): prep becomes a gray
  line inside the event and every real ask goes to To do at the bottom.

## Dates

- **nothing_past** (hard). No event dated before the letter's day, unless
  it is a multi-day event still running, or it is shown only as the
  context of a to-do that is still due. No to-do more than 3 days overdue.
- **right_day_heading** (hard). A row sits under the heading of its own day.
  The one exception is an event shown early under "Prepare for" because
  its to-do is due today.
- **evening_is_about_tomorrow** (hard). An evening letter (sent at 3pm or
  later, family's clock) never lists something from earlier today as still
  to come.
- **detail_adds_something** (soft). The line under a row adds something. It
  never just repeats the title, the date, or the time.

## Kid names

- **kid_pill_is_registered** (hard). A kid tag names a registered kid, or
  says Family. Nothing else.
- **kid_pill_matches_words** (hard). A row whose words name one kid never
  carries a different kid's tag.
- Unsure means no tag. Family only when the row says the whole household
  or the whole school. (The rule that decides this is shared by every
  letter; the grader checks the two hard cases above.)

## Length

- **fits_in_gmail** (hard). Small enough that Gmail shows all of it
  (74 KB of HTML, Gmail's cut line).
- Today, tomorrow, and the next 7 days are full rows. Further out is one
  line each, unless it still needs the parent.

## The opening

- **subject_in_body** (hard). Whatever the subject line names is in the
  letter.
- **preheader_in_body** (hard). Same for the inbox preview line.
- **never_says_clear** (hard). Never says or hints the day is clear or
  quiet.
- **highlights_are_real** (hard). The "Before you head out" box lists at
  most 3 rows, each one also in the letter. Every family gets the same box
  by the same rule.

## Craft

- **clean_titles** (hard). Every title is a whole, readable phrase: no
  code, no cut-off sentence, no fragment.
- **todo_is_a_task** (soft). A to-do is one thing to do with a finish line.
  "Stop sending fidgets", "include both teachers when emailing", "if not
  already" are rules or hedges, not tasks. So is an everyday rule with no
  date: a dress code, gear for every session, "no dogs on the field",
  "have your ID ready".
- **short_todo_list** (soft). The To do list shows the five most urgent.
  A sixth only when it is due today or tomorrow.
- **has_source** (soft). Every row links to where it came from.
- **not_empty** (hard). A letter has at least one row. An empty letter is
  never mailed.

## Proposed, not yet checked (added 2026-10-03, from the October 2 letters)

Four rules the first draft did not have. Each one names a defect read off
a letter Gmail actually received that day. **None of these counts in the
score yet.** The first three move up into the sections above the day
their checker lands in `letter_standard.py`; each says how it will be
checked. The fourth is checked by people, not code, and stays here.

- **dated_ask_is_todo** (hard). A to-do that is due before its event, or
  that asks for something to be handed in ("send in", "turn in", "upload",
  "drop off", "hand in" count as much as "RSVP" or "pay"), never renders as
  a gray prep line under the event. It is a To do, with its buttons, and
  it is never cut from the To do list while it is due. A "bring X" due on
  the day of the event is prep and stays gray. Check: before render, at
  the point a nested to-do is sorted into prep or ask, using its deadline
  and its words; and in the HTML once the gray line carries its deadline.
  (Oct 2: an advance-submission deadline shown as small gray text with no
  button, because a verb list decided.)
- **latest_time_only** (hard). A row shows one time. When a newer email
  moves or skips a session, the row shows the new time, or says skipped,
  never the old time beside words saying it changed. Check: a row whose
  own detail names a second clock time beside "moved", "rather than",
  "instead of", "now at", "skipped", "not this week". Two rows with one
  title at two clocks are two sessions unless one row's own detail says
  the other time replaced it (that half already runs at render). (Oct 2:
  an activity time printed beside text saying that session was skipped.)
- **prep_once** (hard). A prep note appears once: as the gray line under
  its event, or as a To do, never both, and never also repeated in the
  event's own description. Check: the same sentence, punctuation and
  filler aside, for the same event and kid, in the event's description
  and in a gray line or a bottom to-do. Two kids with the same bring-list
  under two events are two notes. (Oct 2: one packing instruction in the
  event detail and in two bottom to-dos.)
- **right_event** (soft, people only). A to-do sits under the event its
  email ties it to, never under one that merely shares a word, a room or
  a class code. Code cannot prove this on its own; the weekly sample read
  below checks it, and a wrong parent found there counts against the
  week. (Oct 2: obligations tucked under events that may not be theirs.)

## How it's scored

Each letter starts at 100. A broken hard rule costs 20, a soft one 4 (at
most 3 counted per rule). The fleet number each morning is **the share of
last night's letters that broke no hard rule**, with the average score
beside it and the five worst letters named. One email, not a pile.

## Where the fleet stands (first measurement)

306 delivered letters, Sept 20-27, graded off the Resend HTML Gmail got
(127 smaller letters that week could not be pulled into this first read;
the nightly grader reads every one):

- **62%** met every hard rule. Average score 71.
- Broken most: an evening letter listing something from earlier that day
  (63 letters), the same fact twice (37), too big for Gmail (17), something
  past (16), a cancellation with no day or beside its live original (10).
- The same letters through the new send-time check: **95%**, average 85.
  What's left is mostly size (10 letters), which the check can't fix; that
  needs the letter to be shorter at the source.

## Who grades the grader

The code that grades a letter against this page is the same code that
fixes it before it sends, so it can pass its own mistakes: a repeat it
cannot see is a repeat it will not count. Two things keep the number
honest:

- **A weekly sample read.** Ten delivered letters a week (Resend HTML),
  read against this page by a person, or by an AI from a different vendor
  than the writer, with no sight of the code's verdict. Its share meeting
  every hard rule is printed beside the code's share every week. When the
  two disagree by more than ten points, the sample is right and the
  checker has a bug.
- **One change at a time.** The letter-writing model and the rules on this
  page are never changed in the same week, so the number can say which
  one moved it.

## Same rules for everyone

A rule on this page applies to every family. A setting that changes what
one family's letter says and not another's is either promoted to every
family or deleted. The only per-family inputs are the family's own facts:
kids, schools, activities, timezone, send time.

## Decisions Alix needs to make

1. **A hard fail at send time.** Recommended: fix what the rule knows how
   to fix (fold the repeat, drop the stale row, blank the wrong tag, reset
   the subject), re-grade, and send. If it still fails, send anyway and
   name it in the morning number. Never withhold a letter. The other
   choice is to hold it for a person, which means a late or missing letter.
2. **The undated to-do pile.** Recommended: at most 8 undated to-dos,
   newest first; older ones wait on the dashboard.
3. **Earlier today's events in a morning letter** are fine; yesterday's are
   not. (Already how the rules above read.)
4. **Sign this page.** After it is signed, no new rule, filter, fold or
   switch is added to the letter code unless the rule it serves is on
   this page first, by id. A fix that cannot name its rule is a patch.
