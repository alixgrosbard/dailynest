# The Letter Standard

**Signed by Alix, 2026-10-05.** From this day, no new rule, filter, fold
or switch enters the letter code unless the rule it serves is on this page
first, by id (decision 4 below). A fix that cannot name its rule is a
patch.

**Drafted 2026-09-27, revised 2026-10-03** after the
October 2 delivered letters were reviewed, **and again 2026-10-05** on
Alix's edits (time, not day; fidgets; changes lead; the subject is the
most important item) plus a read back through every letter fix since
August for anything this page had left out. It says what a correct
DailyNest briefing is. Every rule in the sections below has an id, and
`letter_standard.py` checks that rule against the finished letter, the
same way for every family: before it sends, and again every night on the
letters Gmail actually received (Resend HTML). A rule marked **(nightly
fact-check)** is checked by the overnight read of each letter against its
own emails instead, because it needs the emails. If a rule cannot be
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
- **nothing_vanishes** (hard). An upcoming event in yesterday's letter is
  in today's, in the same words, unless its day has passed, the parent
  tapped Done or Hide, or a check hid it. (Aug 26-27 baseline: 27% of rows
  gone overnight with nothing tapped; memory has been on for every family
  since Oct 4.) Check: yesterday's delivered rows against today's.
- **hidden_not_deleted** (hard). Nothing leaves a letter silently. A row a
  check removed sits in the Hidden footer with one tap to bring it back;
  the only rows with no footer entry are exact repeats, which fold into the
  copy that stayed. A parent's own Hide is the one thing that hides for
  good.

## One row per fact

- **one_fact_one_row** (hard). No fact appears twice, however it is worded
  and whichever emails said it.
- **canceled_replaces_live** (hard). A canceled event appears once,
  marked canceled. The live original never sits beside it. A cancellation
  email never removes a published school day off, and a postponed day
  stays beside its original.
- **canceled_has_its_day** (hard). A cancellation names the day it cancels,
  and that day hasn't passed. A cancellation of something that already
  happened, or with no day at all, is noise.
- **todo_under_its_event** (soft). A to-do about an event (RSVP, form,
  what to bring) sits under that event, not as a separate row. Retired while
  the bottom to-do layout is on (founder 2026-09-29): prep becomes a gray
  line inside the event and every real ask goes to To do at the bottom.

## Dates and times

The clock that matters is the hour the letter lands in the family's
inbox, not the calendar day (Alix 2026-10-05: "a noon or evening digest
can't have items from earlier in the day").

- **nothing_past** (hard). No event dated before the letter's day, unless
  it is a multi-day event still running (a break under way shows under
  Today, never under an "Earlier"), or it is shown only as the context of
  a to-do that is still due. No to-do more than 3 days overdue.
- **already_happened** (hard). Nothing with a clock time earlier than the
  hour the letter lands, whatever the hour: a noon letter has no 9am
  drop-off, a 4pm letter no 1pm pickup. One reference clock, shared by the
  send-time check and the nightly grader: the letter's own slot when it
  lands within two hours of it (so a 7am letter that lands at 7:40 keeps
  its 7:00 row), otherwise the hour it lands; against that clock a row
  gets fifteen minutes' grace. A to-do due today always stays (a form is
  still due at 7pm).
- **evening_is_about_tomorrow** (hard). An evening letter (landing at 3pm
  or later, family's clock) is about tonight and tomorrow: an all-day row
  for today has already happened, "Today" reads "Tonight", and the subject
  and preview lead with tomorrow.
- **right_day_heading** (hard). A row sits under the heading of its own day.
  The one exception is an event shown early under "Prepare for" because
  its to-do is due today.
- **date_is_in_the_email** (hard, nightly fact-check). Every date in a
  letter is written in the email the row came from (Alix 2026-09-30:
  "DailyNest must never get a date wrong"). A to-do's deadline is never
  its event's day unless the email says so. When the email gives no date,
  the row says "date to confirm" rather than guess.
- **detail_adds_something** (soft). The line under a row adds something. It
  never just repeats the title, the date, or the time.

## Kid names

- **kid_pill_is_registered** (hard). A kid tag names a registered kid, or
  says Family. Nothing else.
- **kid_pill_matches_words** (hard). A row whose words name one kid never
  carries a different kid's tag.
- Unsure means no tag. Family only when the row says the whole household
  or the whole school; a whole-school day at a school two registered kids
  attend is never one kid's. (The rule that decides this is shared by
  every letter; the grader checks the two hard cases above.)

## Length

- **fits_in_gmail** (hard). Small enough that Gmail shows all of it
  (74 KB of HTML, Gmail's cut line).
- Today, tomorrow, and the next 7 days are full rows. Further out is one
  line each, unless it still needs the parent.

## The opening

- **change_leads** (hard). A school or activity cancellation, closure, day
  off, or schedule change in the next 7 days is the first thing in the
  letter and the subject line, above everything else (Jen Himmel,
  2026-10-01: "I missed the update on Ari not having after school"). A
  long break leads in the week before it and on its first day, never every
  day it runs. In an evening letter an all-day change for today has
  already happened and tomorrow's leads.
- **subject_is_the_top_item** (hard). The subject names the most important
  row in the letter, in this order: a schedule change (above), then
  something due or happening today (tomorrow, in an evening letter), then
  the lead event. Never a row the second reader could not place, never
  another day's row when today has one. Check: the grader picks the lead
  by this order from the rows it can see and compares. (The change half
  runs today; the rest lands with its checker and until then is the
  renderer's rule, not scored.)
- **subject_in_body** (hard). Whatever the subject line names is in the
  letter.
- **preheader_in_body** (hard). Same for the inbox preview line.
- **never_says_clear** (hard). Never says or hints the day is clear or
  quiet.
- **highlights_are_real** (hard). The "Before you head out" box lists at
  most 3 rows, each one also in the letter. Every family gets the same box
  by the same rule.
- **weather_is_the_letters_day** (soft). The weather line is about the day
  the letter covers (tomorrow, in an evening letter) and the town the
  family typed or we named to them, with a way to change it. No town we
  can stand behind means no line, never a guess.
- **sunday_shows_the_week** (soft). The Sunday letter opens with Monday to
  Sunday, built from the same rows the letter already carries.

## Craft

- **clean_titles** (hard). Every title is a whole, readable phrase: no
  code, no cut-off sentence, no fragment, and never a title that argues
  with itself ("Confirm camp is in session today and tip camp staff").
- **todo_is_a_task** (soft in the score; the decision is the AI's). A
  to-do is one specific thing THIS family must do, with a finish line:
  RSVP, pay, sign, return, register, reply, bring X on a day. A general
  ask to all families ("please label water bottles"), a soft reminder, a
  courtesy, an everyday rule (a dress code, gear for every session, "have
  your ID ready") or a don't ("stop sending fidgets", "no phones in
  class") is information, not homework: it stays as context under its
  event or leaves To do with one tap back, never with a Did-it button.
  Alix 2026-10-05: "If it's a general ask or soft reminder, it's not a to
  do task"; and this is a judgment about the shape of the ask, not a list
  of banned words. So the writer is told the principle, the second reader
  may move such a row out of To do after reading the email, and the
  grader's word patterns are only a soft backstop. A real ask wearing a
  negative ("don't forget to pay the fee") is still a task.
- **short_todo_list** (soft). The To do list shows the five most urgent.
  A sixth only when it is due today or tomorrow.
- **has_source** (soft). Every row links to where it came from.
- **source_is_the_right_email** (hard). A "See email" button opens the
  email the row actually came from, one that carries the row's own words.
  Never a stranger's email, never a different family's. No link beats a
  wrong link (Lauren, 2026-08-31: 8 of 31 rows opened one unrelated
  email). Check: at send, the linked email must contain the row's
  distinctive words; nightly, the link audit.
- **not_empty** (hard). A letter has at least one row. An empty letter is
  never mailed; an empty result is a search failure, and the letter looks
  further back before it gives up.

## Delivery

Not rules about the words, but a parent notices them first. Checked by
the watchdog and the morning scoreboard, not the letter grader.

- **on_time** (hard). The letter lands within 15 minutes of the promised
  time. Late is late, whatever the cause. A family's first two letters are
  never late and never skipped.
- **never_overnight** (hard). An automatic letter never lands between 10pm
  and 6am on the family's clock; one that finishes late waits for 6am.
- **one_letter_per_slot** (hard). One letter per send time, to every
  recipient on the account, each with their own footer and their own stop
  link. Never two copies, however many retries it took.
- **what_was_parked_is_what_mails** (hard). A letter built ahead of its
  slot mails as the exact bytes a person could have read, and is written
  for the day it mails, not the day it was built.

## Proposed, not yet checked (added 2026-10-03, extended 2026-10-05)

Rules this page wants that no code scores yet. Each one names a defect
read off a letter Gmail actually received. **None of these counts in the
score yet.** A rule moves up into the sections above the day its checker
lands in `letter_standard.py`; each says how it will be checked. The ones
marked people-only are checked by the weekly sample read and stay here.
Missed asks, asks hidden in a gray line, old times after a change and prep
said twice moved to **Scored, report-only** below on 2026-10-20.

- **first_letter_finds_the_school** (hard, first letters only). A new
  family's first letter reaches back to the spring, and when they listed a
  school it has at least one row from that school. Check: the first
  letter's rows against the registered schools; a miss triggers the
  look-back before send (already built), and is counted the next morning.
- **right_event** (soft, people only). A to-do sits under the event its
  email ties it to, never under one that merely shares a word, a room or
  a class code. Code cannot prove this on its own; the weekly sample read
  below checks it, and a wrong parent found there counts against the
  week. (Oct 2: obligations tucked under events that may not be theirs.)

## Scored, report-only (added 2026-10-20)

Four rules that used to sit under "Proposed" now have deterministic
checkers in `letter_standard_report.py`. They run every night on the
delivered Resend HTML beside the score (`letter_standard_nightly.py`) and
appear in the morning business report and the morning note. **They are
report-only: they do not change any letter, hide or fold any row, or count
in the score or in "met every hard rule".** Each one reports, per night,
how many letters it checked, how many it could NOT check and why, and what
it found with the exact row and the exact words. A letter it could not
check is never a clean letter, and an empty letter is not checked for any
of the four. Counts are the true number of findings; each record keeps at
most ten examples per rule. Each rule moves into the scored sections
above only after its findings have been read against real letters and the
false-positive rate is known.

- **nothing_missed** (hard, report-only). A kid ask with a dated deadline
  written in an email the build read reaches the letter: a deadline in
  paragraph six as much as one in the subject line (Alix 2026-10-03:
  "that's the POINT of this product"). Checker `check_nothing_missed`:
  takes the build's own record of the emails the writer read (the grader
  capture, `grader_capture.py`), keeps emails that name a registered kid
  or school, finds sentences with an ask verb (RSVP, sign, pay, submit,
  register, return, turn in, send in, upload, complete, reply, sign up,
  order) and a deadline cue (by, due, deadline, before) followed by a date
  that has not passed, and looks for that ask's distinctive words in any
  visible row. An ask the build kept but the letter did not print (the
  five-item To do list, or another layout rule) and an ask the parent
  already tapped Done or Hide on are counted apart, never as missed. A
  finding stores the email's id and the sentence's position in the text
  the writer read, never the email's words, so the quality table holds no
  copy of the mail; the words can be looked up in the capture while it
  exists (21 days). **Cannot see:** any letter without a capture (only the
  capture families have one; every other letter reads "not checked: no
  record of the emails"), an email the writer saw shortened or left out,
  an attachment that was never transcribed (or a capture that does not say
  whether it was: the capture records that from 2026-10-20), asks with no
  written date ("by Friday"), asks with fewer than two distinctive words,
  rows in the Hidden footer (they do not count as reached), and every kid
  fact that is not an ask. The weekly sample read and the blind judge still
  cover the rest of this rule. **False-positive risk:** a real ask the
  letter carries in other words (counted missed); a newsletter ask meant
  for other families (an adult volunteer drive that names the school); a
  deadline in a sentence about something already done; an ask for another
  grade at the family's school ("5th graders: register for ..." sent to a
  3rd-grade family) is counted missed, because the check reads no grades.
- **dated_ask_is_todo** (hard, report-only). A to-do that asks for
  something to be handed in ("send in", "turn in", "upload", "drop off",
  "hand in" as much as "RSVP" or "pay"), or that is due before its event,
  never renders as a gray prep line under the event. It is a To do, with
  its buttons. A "bring X" due on the day of the event is prep and stays
  gray. Checker `check_dated_ask_is_todo`: reads each event row's gray line
  off the HTML and flags a note that carries a real-ask word (the
  renderer's own list, `todo_cap._REAL_ASK_RE`, plus the hand-in phrases)
  or a dated deadline earlier than its event. (Oct 2: an advance-submission
  deadline shown as small gray text with no button.) **Cannot see:** a to-do
  cut from the To do list while it was due (the letter does not show what
  it dropped), a deadline written as a weekday, and any letter whose row
  markup it cannot read (counted not checked; the answer-key letters are
  saved without markup, so all of them are not checked for this rule).
  **False-positive risk:** an ask word used as prep ("bring the signed
  book", "wear the order of service shirt"); a date in the gray line that
  is not a deadline.
- **latest_time_only** (hard, report-only). A row shows one time. When a
  newer email moves or skips a session, the row shows the new time, or
  says skipped, never the old time beside words saying it changed.
  Checker `check_latest_time_only`: a row with a printed clock whose own
  detail says "moved to / changed to / now at / new time" a different
  clock, says "rather than / instead of / moved from / no longer at" the
  printed clock, or says the session is skipped ("no class this week",
  "not this week", "not meeting") while the title does not. The detail is
  read clause by clause, and a clause counts only when it is about this
  row's own day: a weekday or date in it must be the row's, "next week" /
  "this week" / "today" / "tomorrow" must contain the row's day, and "on
  <a named occasion>" we cannot place is not this row ("Wednesday lessons
  moved to 5 PM; Monday stays the same" does not flag the Monday row). A bare "10:30"
  in the detail is compared on the 12-hour dial. Two rows with one title
  at two clocks are two sessions; that half already runs at render.
  (Oct 2: an activity time printed beside text saying that session was
  skipped.) **Cannot see:** a change the row's detail does not mention
  (that needs the newer email; not checked yet), and times written in
  words ("noon", "the morning slot"), and an occasion named without a
  date. **False-positive risk:** "not this week" said of something other
  than the session; the word "sat" read as Saturday.
- **prep_once** (hard, report-only). A prep note appears once: as the
  gray line under its event, or as a To do, never both, and never also
  repeated in the event's own description. Checker `check_prep_once`: the
  same sentence, punctuation, filler and kid names aside (every word of the
  shorter note, at least three, inside the longer, and the shorter at least
  60% of the longer), between an event's own detail and its gray line, and
  between a bottom prep to-do (bring, wear, pack, dress, send, label,
  arrive, charge, remember, never a real ask) and an event on or after its
  day with a compatible kid tag. Two kids with the same bring-list under
  two events are two notes. (Oct 2: one packing instruction in the event
  detail and in two bottom to-dos.) **Cannot see:** the same note in
  different words, and any letter whose gray lines it cannot read off the
  markup (counted not checked, with the same test and reason as
  asks-in-gray-lines, so the two rules always agree; the answer-key letters
  are saved without markup). **False-positive risk:** two different events on one day
  sharing one bring-list for the same kid.

Measured once on the 131 answer-key letters (Sept 28 to Oct 1, rows only,
no markup and no emails): missed asks 0 checked, 131 not checked (no
record of the emails); asks in gray lines 0 checked, 131 not checked (no
markup); old times 131 checked, 1 found in 1 letter (a party row printed
at 10:30 AM whose detail says the start is 3:30 rather than 10:30); prep
said twice 0 checked, 131 not checked (no markup). That is a measurement on saved letters,
not a fleet rate. Rerun with `python letter_standard_report.py`.

## How it's scored

Each letter starts at 100. A broken hard rule costs 20, a soft one 4 (at
most 3 counted per rule). Delivery rules and nightly fact-check rules are
reported beside the score, not inside it. The fleet number each morning is **the share of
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
3. **Decided 2026-10-05.** Nothing from earlier than the hour the letter
   lands, whatever the hour; yesterday's never. (Was "earlier today is fine
   in a morning letter"; Alix: the letter is judged by time, not day.)
4. **Sign this page.** Signed 2026-10-05. From then on, no new rule,
   filter, fold or switch is added to the letter code unless the rule it
   serves is on this page first, by id. A fix that cannot name its rule is
   a patch.
