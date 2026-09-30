# The Letter Standard

**Draft for Alix's sign-off, 2026-09-27.** One page. It says what a correct
DailyNest briefing is. Every rule has an id, and `letter_standard.py`
checks that rule against the finished letter, the same way for every
family: before it sends, and again every night on the letters Gmail
actually received (Resend HTML). If a rule cannot be checked, it does not
belong on this page.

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
