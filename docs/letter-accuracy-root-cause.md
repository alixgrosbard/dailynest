# Why letters still get facts wrong

Root-cause analysis and the design that replaces the patch loop. Written for GitHub issue #653. Docs only. No code change, no deploy.

This doc uses counts, mistake types, and short made-up examples. It does not name a family, quote a real inbox, or copy an address.

> **Revised after Astra's review, Oct 19, 2026.** Astra (Codex) reviewed this design and the plan built on it; every finding was accepted, and Astra signed off on the revised direction on the Notion page "For Astra: unravel the letter pipeline" (under "The plan to fix the letters"). The sections below are the analysis and the mechanism, unchanged. **The order of work, the stop conditions and the rules that now bind the build are in the section "Revised order of work (Oct 19)" at the end, which supersedes the "Milestones" table under "Target and eval".** The same rules are in `AGENTS.md` and `CLAUDE.md` (PR 683).

## The answer

We do not read an email and copy the facts. A model writes a new sentence. Later steps rewrite, merge, carry, or fill that sentence. Almost none of them keep the exact words and the exact spot in that family's own email.

Two different graders then disagree. Across the letter days below, the rule check climbed from 36 of 57 letters to every letter. On those same days the fact-check stayed at 34 to 46 families with a mistake a parent would notice. The fixes we ship are measured against the rule check, and against a frozen fold test that does not look at dates, places, or to-dos. The number in the morning note is the other grader. It runs after the letter has already been sent. So a fix can "pass" and the morning number does not move.

A cross-account leak is a separate hole with the same shape: a fact is allowed into the letter without proof it belongs to this account. See #648.

## What was read

Delivered founder reports for letter days Oct 3 through Oct 16, plus the nightly digest checks in that same two weeks. Not a local preview.

| Letter day | Report | Families with a mistake | Letters that met every hard rule |
| --- | --- | --- | --- |
| Sat Oct 3 | daily report, Oct 4 | 36 of 57 | not in that report |
| Sun Oct 4 | daily report, Oct 5 | 34 of 57 | 36 of 57 |
| Mon Oct 5 | daily report, Oct 6 | 41 of 57 | 48 of 57 |
| Tue Oct 6 | daily report, Oct 7 | 46 of 57 | 50 of 57 |
| Wed Oct 7 | daily report, Oct 8 | 37 of 56 | 52 of 56 |
| Thu Oct 8 | daily report, Oct 9 | 41 of 55 | 52 of 55 |
| Fri Oct 9 | daily report, Oct 10 | 41 of 56 | 54 of 56 |
| Sat Oct 10 | daily report, Oct 11 | 40 of 56 | 57 of 57 |
| Sun Oct 11 | daily report, Oct 12 | 37 of 56 | 56 of 56 |
| Mon Oct 12 | daily report, Oct 13 | 43 of 56 | 53 of 56 |
| Tue Oct 13 | none found | — | — |
| Wed Oct 14 | morning note, Oct 15 | 42 of 56 | 51 of 56 |
| Thu Oct 15 | morning note, Oct 16 | 35 of 56 | 51 of 56 |
| Fri Oct 16 | morning note, Oct 17, HTML | 40 of 56 | not stated in that short note |

No daily report and no morning note were found for Tue Oct 13. That day is a gap, not a zero. The Oct 16 note was read as the HTML that was sent. The Oct 14 and Oct 15 notes were read as the delivered text of the same send. The older rows were read as the delivered daily-report text. Those reports say some letters were not fact-checked at all ("checked letters may still have unchecked parts"), so 34 to 46 is a floor, not a ceiling.

Fact counts on those days (families, not rows). A blank cell means that type was not in the top of that note. It is not a zero.

| Letter day | Wrong date | Wrong time | Wrong place | Wrong to-do | Made-up ask | Date missing | Repeat, a shipped fix that came back |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Oct 3 | 15 | 5 | 8 | 13 | 7 | — | 22 families on one repeat fix, 16 on another |
| Oct 4 | 10 | 4 | 6 | 10 | — | 9 | 38 on the main repeat fix |
| Oct 5 | 14 | 7 | 8 | 16 | 5 | 11 | 32 |
| Oct 6 | 15 | 6 | 8 | 14 | 11 | 15 | 25 families on one repeat fix, 31 on another |
| Oct 7 | 11 | 8 | 10 | 14 | 6 | 5 | 32 |
| Oct 8 | 7 | 9 | 7 | 10 | 7 | 7 | 36 |
| Oct 9 | 15 | 13 | 8 | 12 | 5 | 11 | 33 and 37 |
| Oct 10 | 15 | 14 | 6 | 12 | 8 | 8 | 31 |
| Oct 11 | 10 | 9 | 6 | 14 | 8 | 8 | 31 |
| Oct 12 | 13 | 10 | 10 | 15 | 8 | 5 | several repeat fixes, 5 to 7 families each in the lines that were printed |
| Oct 14 | 11 | 12 | — | 12 | 12 | 6 | 14 |
| Oct 15 | 11 | 8 | 9 | 13 | — | — | 18 |
| Oct 16 | 10 | 7 | 7 | 14 | 9 | — | 16 |

Wrong dates stayed between 7 and 15. Wrong to-dos stayed between 10 and 16. Wrong times ran from 4 up to 14, then 7 on Oct 16. Wrong places stayed between 6 and 10. Nothing in this window broke the pattern.

The repair queue, on every report that printed it, was all new and none proven: 481 new on Oct 3, then 525, 561, 605, 632, 655, 692, 725, 753, and 788 new on Oct 12. Each of those said 0 being fixed and 0 fixed and proven. Fixes are not closed against the next morning's letters.

Emails shortened before the writer, on the days the report printed a count. None of these days left an email out of the window.

| Letter day | Emails handed to the writer | Shortened | Letters that had a shortened email |
| --- | --- | --- | --- |
| Oct 5 | 2,123 across 22 letters | 197 | 6 |
| Oct 6 | 5,221 | 242 | 8 |
| Oct 7 | 5,497 across 55 letters | 248 | 8 |
| Oct 8 | 5,398 across 55 letters | 223 | 7 |
| Oct 9 | — | 294 | 10 |
| Oct 10 | 5,501 across 56 letters | 176 | 6 |
| Oct 11 | 5,749 across 56 letters | 474 | 16 |
| Oct 12 | — | 125 | 5 |

The date check stayed watch-only. It moved 0 dates on every day that printed the line. Dates it would have erased: none on Oct 4; 9 on Oct 5; 10 to 12 on each of Oct 6, Oct 9, and Oct 12; 15 on Oct 7; 11 on Oct 8; 3 on Oct 10; 6 on Oct 11. Those "would have erased" counts are the Sept 30 class, and on the days the check acted they were mostly wrong, so the count is a measure of the check's appetite, not a list of bad dates. The Oct 17 note says a second date check is waiting on the next release.

Nightly digest checks in the same stretch. Each one graded 8 letters. The email's own text says the flags are possible problems, not confirmed errors. This is not the 56-family number, and it does not fail a pull request.

| Night | Samples flagged |
| --- | --- |
| Oct 1 | 7 of 8 |
| Oct 2 | 8 of 8 |
| Oct 4 | 8 of 8 |
| Oct 5 | 7 of 8 |
| Oct 6 | 8 of 8 |
| Oct 7 | 7 of 8 |
| Oct 9 | 7 of 8 |
| Oct 11 | 8 of 8 |
| Oct 12 | 7 of 8 |
| Oct 13 | 7 of 8 |
| Oct 14 | 7 of 8 |

No digest-check email was found for Oct 3, Oct 8, Oct 10, Oct 15, or Oct 16. Those nights are gaps, not clean nights.

## Where a fact is born and rewritten

The live letter is Digest 2.0, one brain, in `oneshot_digest.run_oneshot_digest`. Order on that path:

1. **Gather this account's mail.** `oneshot_digest` fetches the window. Some bodies are shortened before the model sees them (the counts above: 125 to 474 emails on the days that printed a count). Input: this account's Gmail. Output: email dicts, some truncated. Deterministic. Keeps a message id. Does not keep a character span. Can drop a time or a deadline that sat in the cut-off tail (wrong time, missing date, missed to-do). The design below indexes spans into the stored full body, so a cut tail cannot become a fact and cannot be skipped in silence.

2. **The writer.** `oneshot_digest.build_oneshot_prompt` plus one model call. Input: the shortened emails, the kid list, stored memory. Output: events and to-dos as new sentences, plus a `source_quote` of 5 to 12 words. AI. The quote is a short proof snippet. The date, time, place, price, and condition are separate fields the model writes. Rule 5 tells it to write a short header and a bullet that does not restate the date or time. Rule 12 says "put a place in location" and does not say the place must be copied from the body. Rule 12a says if two times disagree, use the newer email, and if the model cannot tell, write the words "time to confirm". This step introduces every fact mistake type, including a missed item when the model skips a span (#649).

3. **Published and stored school days.** `school_calendar.merge_published_school_days` and `merge_stored_school_days`, called from `recover_published_school_days`. This also runs when the inbox is empty (`run_oneshot` builds a letter from the calendar alone). Input: a school name on the kid. Output: extra rows whose source is "published school calendar", not this account's email. Deterministic lookup, shared store. `school_key` (about line 1140) strips "elementary" and a trailing "school" and its docstring says the key is shared across families. `find_calendar` (about line 1203) loads `get_school_calendar_by_key` with no account id. `school_calendars.school_key` is `UNIQUE` with no `user_id` (`database.py` and migration `0032`, whose header says one row per school, shared across families). A folded name is enough. This is the cross-account leak (#648): a new account was shown closure days that were not in its own mail, because a different school folded to the same key. It also creates false repeats when that foreign closure sits beside the family's own closure on the same day (#652).

4. **Source binding.** `attach_source_from_store`, `attach_source_from_emails`, `_gate_source_links`. Input: writer rows plus stored rows. Output: a message id and a subject, when they match exactly. Deterministic. The strict bind (`digest_controls_config.enabled`) defaults on. When it raises, `_ship_without_proven_links` logs and returns the letter unchanged, so a row with no proven link still ships. No character span. A calendar row has no family email to bind to.

5. **Amendments.** `reconcile_source_backed_schedule_amendments`. Deterministic when it can read the older and newer mail. It may change a day or a clock when a newer email says so. It does not change a price, and it does not close a to-do because a later email says "confirmed". If it misses the newer email, the old day or clock stays.

6. **Carry-forward.** `carry_forward.carry_forward`. On for every family since 2026-10-04 (code default; this doc did not read `/admin/flags`). Input: rows from the last delivered letter. Output: those rows put back in the stored wording, even when the writer did not retype them. Deterministic. Keeps the old message id. It reintroduces yesterday's paraphrase next to today's, which is a repeat, and it keeps a to-do the family already finished if no later step closes it.

7. **Reminder memory.** `reminder_memory.apply`. Code default is the founder's account only, so it does not run for the other families in the 12-to-15 count. On that one account it can tag a to-do the school asked about again, and it can add a "looks done" line. Hiding the to-do needs a second switch, and that switch defaults off. It does not replace an old price. AI is not this step.

8. **Date proof.** `date_proof.prove_letter_dates` inside `_prove_one_brain_dates`. Unset means shadow since 2026-10-05: it logs, the letter is unchanged. The reports match that: "watch-only, letters untouched", and the changes it would make are erases. When it acted (Sep 30 to Oct 4, issue #599) it moved a far-off date onto the email's send day and erased on the order of 70 real dates, and those rows then vanished. It is not a source span. It is a second guess about which day the text meant.

9. **Date proof, then the date second read, before the finalizer.** `_prove_one_brain_dates` runs `date_proof.prove_letter_dates` and then `date_second_read.read_letter`. Date proof is the step above: unset means shadow. The second read's code default is act, but only on a live build (`persist`, not a shadow, and not injected emails). Commit `420d7f56` (#647) is on `main`. Auto-deploy is off, and the Oct 17 note says it is waiting on the next release, so the Oct 16 letters did not have it. It is another model. Code applies a change only when the quote is in the source. It does not erase a date, does not touch a title, skips a published-calendar row, a parent-set date, and a row with no source email, refuses a clock that names a time zone, reads at most 80 rows and 8,000 characters of a source. If it wants to change more than a third of the rows and more than three, it changes nothing. Fail-open. A parked pregraded letter calls this with the model read turned off.

10. **The finalizer.** `finalize_one_brain_letter`. Deterministic plus the same-fact judge. It blanks a bad kid tag, undates a weekday that contradicts the date, folds rows on title overlap (`row_hygiene.are_duplicates`), hides parent-life and standing-rule rows, and asks `_one_brain_judge_same_fact` about near-miss pairs. That judge's code default is every family. It folds only when it returns "same" and the code finds a quote. Fail-open. A reworded detail line is not the same title, so it stays two rows. The rule grader is stricter than this fold: it also requires `letter_standard._html_twins`, so a pair the words would call the same can still print and still meet every rule.

11. **Opening-letter second read, then the date read again, then the fold again.** `first_letter_read.second_read`, first letters only. A model adds items it thinks the emails stated, after a quote check. `_prove_one_brain_dates` runs again over rows added after the finalizer (this pass does not re-fetch mail), then `refold_letter_rows` uses the same title overlap. The same blind spot remains. #649 is the miss this pass did not fill: a whole festival email, a photo-order deadline, a practice that is two weekdays stored as one date.

12. **Persist, including pending events.** `persist_one_brain_letter` writes the paraphrased row into `pending_events` and `action_items`, so dismiss, the hidden list, and the calendar still work. Its own note says stored policy must not edit the letter just built. A database dedup or a failed write must not remove a row. This step does not change a fact in today's letter. The store is tomorrow's memory. Carry-forward reads it, which is how a reworded row comes back the next day. Identity for "this is the same item" is exact title and date (`digest_control_rows`), so a reworded mention becomes a second stored row. `item_identity` links exact, same-source, and judged twins. A fold that is only word overlap is not linked, so tomorrow's memory offers both rows again. Its code default is the founder's account only, not the fleet.

13. **Render.** `digest_sender`, after both date reads. Deterministic. `_one_brain_resolve_undated` can still give an undated closure a date from the stored calendar. `row_hygiene.is_stale_todo` drops a to-do only after `STALE_TODO_GRACE_DAYS` (3), so a deadline that closed yesterday or the day before still ships. `todo_cap.prep_needs_own_row` (and the clean-letter twin `due_before_event`) then lifts a to-do that is due today, tomorrow, or overdue inside that same three-day grace out of its event and into the dated To do list. That is the path issue #655 points at: a window of Oct 14-15 showed up as due on the letter's day, Oct 16. This doc did not find a line that assigns the deadline to today. The parent-visible result is still a wrong day, and the grace plus the layout is what lets a closed window print. None of these copy a span. `todo_hygiene`, `todo_promotion`, and `digest_autofix.apply_autofixes` are on the old letter path. The one-brain renderer returns before them, and `_post_render_autofix` returns the HTML unchanged. They do not fold or rewrite a fact on today's letter.

14. **Safety and policy gates.** `digest_safety_gate.evaluate_and_act` runs after render and before send. On a regular letter it records findings and sends. It does not rewrite a date, a time, a place, or a to-do. A crash fails open and the letter still sends. A first letter can also run a separate review that may hide a row or blank a kid tag. That drops a row or changes a tag. It does not write a new fact. The rule check can drop a second copy of the same row and blank a pill. A parent-life hide drops a whole row. None of these change the words of a fact they keep.

15. **After send.** `business_report_quality` asks a model to compare the delivered letter to the source mail. That is the morning note's fact-check. `letter_standard` scores the hard rules. `morning_note` turns both into the note. Neither one blocks the send. The morning note prints up to one example per mistake type. It does not say how many of that day's families came from each step.

**Not on the letter path.** `todo_reasoner.reason_about_todos` runs only on `/admin/todo-reasoning/<email>`, read-only, and its comment says it must be judged before it touches a real digest. It groups and demotes. It never closes a to-do.

There is an older harness in `eval/schema.py` that already says a dated item with no `source_span` is a fabrication, and that production stores a message id, not a span. That harness is not what runs on a pull request, and the span is not what the letter stores.

## Where each mistake type comes from

The family totals above are not split by step. The reports do not contain that split. This section names the step. The next section counts the printed examples.

**Wrong to-do (10 to 16 families a day).** The writer turns a sentence into a task and is allowed to reword it. Nothing then checks the condition words against the source. Amendments do not close a task or replace a price. Reminder memory does not run for those families. Carry-forward puts the old task back. Neutral shapes from this window: "registration is confirmed" became "register for the session"; "call only if you want to discuss" became "call the school"; a newer price lost to the older price; "a pink top" became "any top". Issue #651.

**Made-up ask (5 to 12 families).** Same step. The model writes an instruction the email did not give ("drop the child off" when the email only asked whether that was allowed). The post-send fact-check sees it. Nothing before send requires the instruction's words to be a span of the source.

**Wrong date (7 to 15 families).** The writer paraphrases a range into one day, or adds a day the email did not name ("Oct 18-19" became "Oct 19 or 20"; a list of class dates was cut short). The prompt also tells it that an RSVP with no due date uses the event's date. A relative phrase ("this week") is resolved against the letter day instead of the email's sent week. Separately, a deadline that already closed still prints: the stale-to-do grace is three days, and the to-do layout promotes a just-overdue prep item into the dated To do list (issue #655). Date proof would erase dates and is correctly not allowed to act. The second read, once live, can fix a span it notices and can prove, and it runs before the finalizer and again after late rows are added. Render still runs after that and can date an undated closure from the stored calendar. The second read skips calendar rows and rows with no source email, and it gives up if too many rows look wrong. The Oct 14 shapes are named in `date_second_read.py`.

**Wrong time (4 to 14 families).** Rule 12a lets the model write "time to confirm" when it is unsure. A later email that simply has no clock is treated as a disagreement, so a stated "10:00 a.m." becomes "time to confirm" while the blurb still says 10:00. A clock in another time zone is shown as the family's own zone. The second read refuses a zone-named clock instead of keeping the zone. A newer email that moves the event can be missed, so the old clock stays. Issue #656.

**Wrong place (6 to 10 families).** One `location` field. The prompt does not forbid a footer, a signature, or the school name. So the hall named in the body loses to the street in the footer (and the event prints twice), a sidewalk named in the email becomes the school name, a stated field becomes a route sentence, and a drop-off place and a pick-up place collapse into the later one. No check requires the location text to appear in the body outside the footer. Issue #657.

**Repeats (14 to 18 families on Oct 14-16, and the "came back" lines of 16 to 38 earlier).** Two stored rows, two wordings, one fact. The one-brain fold uses title overlap. The rule grader also requires a stricter HTML twin test, so a reworded pair can print and the letter still "meets every rule". A word-only fold is not saved as one item, so carry-forward brings yesterday's wording back beside the writer's new wording. `item_identity` is not on for the fleet. A foreign calendar row beside the family's own closure is counted here too; folding it would hide the leak (#652, #648).

**Cross-account leak.** Step 3. One stored calendar, looked up by a folded school name, with no account id. #648. The required rule is below, and it is stricter than "match the city or the domain".

**Missed items (#649, one planted inbox, not the 56-family rate).** The writer skipped a festival email entirely (no event, no to-do, nothing stored). A photo-order deadline and a retake date never became a to-do. A practice that is two weekdays was stored as one date. A conference signup stayed a note. Recall and precision are different gates. A design that only drops unproven rows will not, by itself, find the festival.

## Which step the printed examples point at

The morning note prints one example per type. It does not say how the rest of that day's families split. This is a hand tally of those printed lines for Oct 14, Oct 15, and Oct 16. It is not a split of the 10 wrong dates on Oct 16, or of any other family total.

| Day | Type | What the printed line showed | Step that introduces it |
| --- | --- | --- | --- |
| Oct 14 | Wrong date | A game from an earlier week, called "this week" | Writer. The relative phrase was read against the letter day, not the email's sent week. |
| Oct 14 | Wrong time | A window shown as one earlier hour | Writer |
| Oct 14 | Made-up ask | A question turned into a required drop-off | Writer |
| Oct 14 | Wrong to-do | The reply path rewritten as a different task | Writer |
| Oct 14 | Date missing | A stated deadline left off | Writer. The note does not say the body was cut. |
| Oct 14 | Repeat | The same bring-list printed twice | Fold. Title overlap did not make them one row. |
| Oct 15 | Wrong date | A two-day window became a later day | Writer paraphrase |
| Oct 15 | Wrong time | An old morning clock stayed after a move to the afternoon | Amendments. The newer clock was missed. |
| Oct 15 | Wrong place | A camp name replaced the named center | Writer, the location field |
| Oct 15 | Wrong to-do | Confirmed registration still a register task | Writer, and no later step closes it. Amendments do not close a task. Reminder memory does not run for the fleet. |
| Oct 15 | Repeat | The same ticket line twice | Fold |
| Oct 16 | Wrong date | A closed window printed as due on the letter's day | Render. The three-day grace plus the to-do layout. Not a line that sets the deadline to today. |
| Oct 16 | Wrong time | A stated clock became "time to confirm", or a zone-named clock lost its zone | Writer |
| Oct 16 | Wrong place | A footer street, or the school name, replaced the place named in the body | Writer. No check rejects a footer or a signature. |
| Oct 16 | Wrong to-do | "Only if" became a required call, a newer price lost, or a color word was dropped | Writer. Amendments do not change a price. |
| Oct 16 | Repeat | The same ticket line twice | Fold |

Of these 16 printed lines, 11 point at the writer, 3 at the fold, 1 at amendments missing a newer clock, and 1 at the render grace. None of them was described as a shortened body. The shortened-email counts above are a separate column. They are not "this mistake came from the cut." Date proof and the date second read do not appear here: one is watch-only, and the other had not shipped on these letters. Pending events and the safety gate do not appear here either: neither one rewrites a fact in the letter just built.

## Why the earlier fixes did not hold

**Repeats, PR 584, notes in #601.** PR 584 is the same-fact judge. It is on the letter path, and the code default is every family. It folds a near pair only when the model says "same" and the code finds a quote. The answer key never calls it, and neither do offline renders. The one-brain fold uses title overlap. The rule grader also requires a stricter HTML twin test, so a reworded pair can print and the rule score stays high (and on Oct 10 and Oct 11 it was every letter). #601 added school-initial and audience-word cases. It did not make "two child tickets purchased" the same fact as "two child general admission tickets" when the titles do not overlap. There is no fixed eval of paraphrase pairs that fails the pull request. The answer key (`letter_answer_key.py`, workflow `answer-key.yml`) reruns the renderer's own fold on frozen letters and fails if a row that used to print now hides. Its own header says it does not check dates, kid tags, the to-do layout, or what the writer chose to write. Anyone can approve a new snapshot. A new wording that is not in the fixture never goes red. A fold that is only words is not stored as one item, so carry-forward brings both rows back the next morning, and `item_identity` does not run for the fleet. The morning "came back" count is a third test, which is why the note can say the repeat fix did not hold on the same day the rule check passed.

**Dates, #599 and PR 647 (`420d7f56`).** #599 made the acting date check safer after it had already damaged letters, and left it watch-only. The reports confirm it still only watches, and the actions it would take are erases. PR 647 puts a model on the letter path, before the finalizer and again after late rows are added, but that commit is not what sent the Oct 16 letters. It does not run on a shadow or on injected mail, and a parked letter turns it off. It was not measured on a frozen set of source-versus-letter dates that fails a pull request. After both reads, render can still date an undated closure from the stored calendar, and the three-day stale grace plus the to-do layout still put a just-overdue item in the dated To do list. The second read also bails out (more than three rows and more than a third of the letter, fail open, skip calendar rows and rows with no source email, stop at 80 rows and 8,000 characters), so a bad morning can ship untouched. The grader that found the wrong dates runs after send.

**To-dos and folding, #525 and #526.** #525 keeps both detail lines when two rows already fold. Pairs the comparator does not fold never reach that merge, so the extra detail is not kept because the rows never become one. #526 stopped cutting emails out of the window. The reports show emails are still shortened (125 to 474 on the days that printed a count). Even a full email is then paraphrased: the prompt tells the model not to restate the date and time, and to write "time to confirm" when unsure. No step closes a to-do because a newer email says "confirmed" or states a new price. `todo_reasoner` is not on this path.

**Places.** No shipped check requires the location to be a copy of the body, or to sit above the footer. The prompt's place rule is one line. Footer text, a signature, and the school name are in the model's context, so they become the place.

**The pattern.** Each fix patches one step, or only the grader that shares that step's blind spot. A later step is still allowed to write a new fact. Nothing fails the pull request when the morning fact-check gets worse, because that check is not in CI.

## The simpler design

Keep one job for the model: decide which things in this account's mail matter this week, and write a framing sentence that contains no fact. Facts are copies.

**A fact is a span.** Every letter item stores `account_id`, the message id, and a character start and end in that account's own copy of that email, or in that account's own copy of a calendar it fetched. Date, time, place, amount, and condition are slices of that span, copied word for word. The framing around them can be written. The framing is not allowed to contain a date, a clock, a place, a price, or a condition that is not one of those slices. "Time to confirm" is allowed only when no span in the item's emails contains a clock. A missing clock in a later email is not a conflict.

**The span is the full stored body.** The start and end index the account's stored copy from before the shortening in step 1. The picker that chooses the span sees that full copy. A shortened copy may be used only to frame. A deadline, a clock, or a place that exists only past the cut cannot be invented, and it cannot be filled in later from a guess. If the picker never saw a required item, the recall floor fails. The pre-send check blanks any fact that is not a slice of the stored full body. A span whose text belongs to another account is not a blank. It stops the send. See the check below. Shortening stops being a way to choose facts.

**A picture, a PDF, or an invite is a body too.** Much of a family's school mail is a flyer attached as an image or a PDF, read by the vision model, or a calendar invite file. Today those reads already exist (`attachment_transcripts` stores a complete read keyed by the exact bytes; the ICS prose is copied through the Gmail fetch). The stored copy of an email is therefore a set of named texts, not one string: the body, one transcription per attachment, and the invite text. A span names which text it indexes (`body`, `attachment:<sha>`, `ics`) plus start and end. A fact from a flyer is a slice of that flyer's transcription, and the row says so ("from the attached flyer") so a parent can check it. A read that came back partial, uncertain, or failed has no text, so no fact may be taken from it, and the row either waits for a complete read or ships without that fact. A fact whose only support is a picture nobody could read is not a fact. The eval set carries a flyer case for this.

**A relative date is computed, then checked.** "Next Wednesday" and "this week" are not copied into the date field as words. Code computes the calendar day from the email's sent date (the Date header) and the weekday, in the account's timezone. "This week" is the week of that sent date, not the letter's day. A range stays a range. The item stores the span of those words and the resolved date. Before send, the check recomputes the date from the sent date and the span. If the two do not match, the date is dropped and the row stays undated. The row is not sent with a guessed day.

**One source of truth.** An item is one record for one account. A newer email that contradicts a stated fact replaces that fact by an explicit supersede: the new message id, the old item id, and the new spans. Confirmations, reschedules, and new prices are supersedes. A repeat announcement does not contradict, so it is not a supersede. Steps do not change a fact on the way past.

**Same fact, more than one mention.** Two emails about the same tickets have different message ids and different spans. Matching the span does not make them one item, and neither email replaces the other. Identity does. Identity runs on this account's mentions only, before carry-forward, and the pre-send check runs it again.

A merge needs positive evidence that both mentions are the same event or task. Details that merely do not contradict are not that evidence. The event identity is the copied words that say which event or task this is. The day, the clock, and the place are not an identity. A generic noun alone is not an identity either. These words do not count by themselves: practice, class, game, meeting, rehearsal, session, event, reminder, activity, appointment.

Both mentions must state an identity, and those identities must match under the compare rule. "Ticket" and "tickets" match. "Soccer" does not match "piano". A clause that both spans contain, beyond a generic noun, is an identity. "Two child tickets" plus "the name will be on the guest list" in both spans is an identity. "General admission" on only one span is a detail, not a second identity.

If either mention has no identity, or the identities do not match, the match is unsure and the mentions stay two items. A clock, a place, an amount, or a count from one mention is never copied onto the other. After the identities match, every schedule fact both mentions state still has to agree. A different day, clock, place, amount, count, or kid blocks the merge.

"Soccer practice Monday at 10" and "piano practice Monday at Studio B" stay two items. Nothing joins 10 o'clock to Studio B. "Practice Monday at 10" and "practice Monday at Studio B", with no sport named, are unsure, so they stay two items too.

When the identities match, the item keeps every supporting span, including spans from different emails, and keeps a detail that appears in only one span. "Two child tickets purchased" and "two child general admission tickets" match on "two child tickets" and on the guest-list clause, so they are one item. Both spans stay. "General admission" and the venue stay. "Two child tickets" and "one adult ticket" do not match, so they stay two items.

This identity rule is still a rule about words: a stricter cousin of today's title overlap, with the burden of proof flipped. It makes a wrong merge much harder and a repeat rarer. It does not make repeats impossible, so the morning repeat count stays the number that decides whether it is working, and the one-week case rule below applies to it like any other type.

Carry-forward runs after that. It may attach a stored span only when that stored item's identity matches. An unsure pair stays two rows, and their fields are not combined. If today has no mention of that identity, carry-forward brings the one stored item by itself. Title overlap is not this rule.

**One compare rule, so cleanup cannot break a fact.** The substring check, and any dash or entity cleanup, use the same compare rules and no others:

- ignore letter case
- collapse whitespace
- treat a hyphen, an en dash, and an em dash as the same mark
- decode HTML entities before comparing
- treat "a.m." and "am" as the same, and "p.m." and "pm" as the same
- treat "Oct." and "Oct" as the same

"October" does not match "Oct." The characters mailed for a fact are the source slice. Cleanup may change only characters outside a fact span. Inside a span, the mailed characters equal the slice. So cleanup cannot break a fact the check already passed, and the check does not drop a correct "Oct. 14-15" or "10:00 a.m." over a dash or a dotted "a.m." `digest_autofix` is not on today's letter. If it is ever wired back, it uses this compare rule and it does not edit inside a span.

**Where a footer starts.** A place has to come from the event's own text. The footer cut is the earliest of these, in that account's stored body:

- the quoted-reply marker already used when a reply tail is stripped ("On … wrote:")
- a line that is only "--"
- a line that says "unsubscribe", "manage preferences", "view this email", or "sent from my"
- a sign-off line ("Thanks", "Best", "Regards", "Sincerely") when the lines after it are only a name and address-like lines

If the only place words are after that cut, the item has no location. A location span that starts at the cut, or after it, fails the check below.

**A deterministic check before send.** For every item about to send or about to show on the dashboard:

- the account id is the recipient's account
- every supporting source belongs to that same account. A source is the email body, an attachment transcription, or the invite text. One foreign source fails the item, even when the item's own account id is the recipient
- the span indexes that account's stored full body, that account's flyer or PDF transcription, that account's invite text, or that account's own calendar copy, not the shortened copy and not another account's copy
- every fact string matches its span under the compare rule above, and the mailed characters of the fact equal the slice
- a resolved relative date matches the date recomputed from the email's sent date and the span; if it does not, the date is dropped and the row stays undated
- a location span ends before the footer cut. A location span that starts at or after the cut is blanked and the row keeps no place. The place is not taken from a signature or an unsubscribe block
- an open to-do has no newer email in the supersede list that says it is confirmed, paid, closed, or replaced
- identity has already run. A second item folds into the survivor, and its spans move onto it, only when both state the same event identity. A pair that is only compatible on day, clock, or place stays two items. "Soccer practice Monday at 10" and "piano practice Monday at Studio B" stay two. "Two child tickets" and "one adult ticket" stay two.

**A failed check blanks the fact. It never deletes the row.** This is the rule in `docs/DIGEST_NORTHSTAR.md` (section 6, and the first of its three questions): losing a real event is worse than any duplicate, any clumsy title, any slightly fat letter, and a checker that can delete will eventually delete the dentist appointment. So: an unproven date leaves the row undated; an unproven clock leaves it with no clock (and "time to confirm" is written only when no span in its emails has a clock); an unproven place leaves it with no place; a to-do with a newer email that says confirmed, paid, or closed is kept with a "looks done" line, or hidden recoverably into the Hidden footer with one tap back, never deleted; a condition word ("only if") that cannot be proven leaves the to-do as a plain note rather than a required ask; a fold moves a twin's spans onto a survivor, which is not a loss. A row with every fact blanked still prints its framing sentence and its See email link, or hides recoverably. Two failures are not blanks. If the item's account id is not the recipient, or if any supporting source belongs to another account, the send fails closed before any row or link goes out: raise, alert, do not send. That source may be the email body, an attachment transcription, or the invite text. The framing sentence and the See email link do not reach the recipient either. Blanking stays the rule for every other failed fact.

This check is a deterministic substring test. The morning fact-check is still a model that compares the sent letter to the mail. They are not the same number. How the two stay tied is in Target and eval.

**Recall stays a separate gate.** The check drops what it cannot prove. It does not find what the writer skipped. The planted inbox from #649 is the recall floor: the festival and its signup deadline, the photo-order deadline, the second weekday of a practice, and the pickup ask must still appear. A change that cuts wrong to-dos by hiding real ones fails that floor. So does a change that leaves a required item's only span past the old character cut, if the picker never saw the full body.

### What is removed or merged

| Today | Becomes |
| --- | --- |
| Writer fields for date, time, place, amount, condition | Spans copied by code. The writer picks the span and writes framing only. |
| `source_quote` of 5 to 12 words | The span (message id + start + end) into the full stored body. The quote is the slice, not a sample. |
| Shortening a body before facts are chosen | Removed for fact selection. A shortened copy may frame. It may not be the text a span indexes. |
| Date proof that moves or erases, and the model second read that rewrites dates | Deleted once the span check is the only date writer. Until then, date proof stays watch-only. Do not turn it back on. |
| A check that can remove a row | A check that can only blank a fact, fold a twin into a survivor, or hide recoverably. The north star rule. An ownership failure is not this row: a supporting source from another account stops the send. |
| Paraphrase fold, `are_duplicates`, the same-fact judge, `item_identity` | Identity above. Mentions merge only when both state the same event identity. Compatible details are not enough. An unsure pair stays separate, before carry-forward and before send. A matched item keeps every span and every distinct detail. |
| Carry-forward of yesterday's sentence | Carry-forward of the item record, after identity. It attaches a span only when the identity matches. An unsure pair stays two rows. |
| `todo_cap` and the three-day stale grace (on today's letter) | They may order and cap. They may not change a date, a condition, or a price. A closed window is dropped or labeled with its real past day. It is never shown as the letter's day. |
| `todo_promotion`, `todo_hygiene`, `todo_reasoner`, `digest_autofix` | Not on today's letter. Leave them off it. If any is wired back, it may not edit a fact, and autofix uses the compare rule above. |
| Shared `school_calendars` row, `school_key` lookup across accounts, `find_calendar`, `merge_stored_school_days` reading another account | Removed as cross-account reads. The list that replaces them holds official public calendar URLs only. See the privacy rule. |
| Pending-event write of a paraphrased sentence | The item record, including its spans. The write still must not edit the letter just built. |
| Safety gate and the rule check | They may hold, drop a row, or blank a pill. They may not write a new fact. |
| Post-send model fact-check as the only comparison | Stays, as a model, after send. The pre-send check is the substring test. The two numbers are tied by the growth rule below, not by being the same test. |

`letter_standard` can stay as a layout check (length, a change leads, titles are whole phrases). It is not the accuracy number. The answer-key workflow stays as a fold regression test until the fact identity above replaces the fold. It is not this eval.

## Privacy

Nothing from one account may reach another account's letter or dashboard, even when two schools are the same school.

The only shared object is a versioned list of official public calendar URLs. A row in that list is a URL and nothing else. It has no school name, no parsing instructions, no events, no account ids, and nothing from an inbox or an upload. Which URL an account uses is stored on that account, after someone sets it there. Each account fetches the URL and stores its own copy of what came back. A calendar built from one account's email or upload stays with that account.

`school_key` may remain a label. It is not a lookup key. `school_calendars.school_key` loses its global unique constraint and becomes unique per account.

These three stores are in the #648 audit and are not given a pass here:

- Every `learned_marketing_senders` record is stored for one account, and every read filters to that account. That includes records that already exist. The table today is keyed by domain with no account, and the read loads every active domain for every family. A sender learned from one inbox must not be applied to another account. It can hide that family's school mail and leave a real item out of the letter. Dropping `sample_subjects` does not fix that. An existing row is copied onto the account it was learned from when that account can be proven, and deleted when it cannot. It is not left as a global domain.
- `judge_verdict_cache` is keyed by a hash of the full prompt and stores the raw model reply, with no account id. A lookup must not apply a cached reply to a different account. Scope it, or do not read it across accounts.
- `briefing_checkpoints` store a payload under a build that has an `owner_id`. Any read that uses `input_digest` and ignores the owner has to be removed or proven not to cross accounts.

The send-time account check is the backstop for all three. It also stops the send when any supporting source on an item belongs to another account.

## Target and eval

**Target.** Under 3 of 56 families with any fact mistake on a weekday, and zero items that carry another account's id or another account's source. Fact mistakes are wrong date, wrong time, wrong place, wrong to-do, made-up ask, and a missing date when the source stated one. Repeats of one fact count, including two emails with different spans. A foreign calendar row counts as both a leak and a mistake.

Today, on the days a report was found: 34 to 46 families, and at least one cross-account calendar reach (#648). Tue Oct 13 has no report.

**Morning baseline, already measured.** The Oct 16 note is the latest letter day. A later weekday is worse if its family count for a type is above this line. The line only moves down, after five weekdays under it, in a reviewed change.

| Type | Starting line (families) |
| --- | --- |
| Wrong date | 10 |
| Wrong time | 7 |
| Wrong place | 7 |
| Wrong to-do | 14 |
| Made-up ask | 9 |
| Repeat | 16 |
| Date missing | 6, from Oct 14, the last day that note printed it |

**Milestones (superseded Oct 19; kept as history).** The order below was replaced by the revised order of work at the end of this doc after Astra's review: measurement first, then complete source capture, then linked facts, then item state, then a controlled pilot, and only then deleting old rules one at a time. The dates here are the original targets.

1. **Week of Oct 20, 2026.** The eval below runs on every pull request and is red on today's code for each mistake type it covers. The cross-account case is red. The fixture baseline below is recorded from that red run. No production change yet.
2. **Week of Oct 27, 2026.** Per-account calendars and the send-time account check are live. The morning note shows zero cross-account items. Fact mistakes may still be high.
3. **Week of Nov 3, 2026.** New letters copy facts from spans, including a relative date computed from the email's sent date, and a place that cannot come from a footer. The pre-send check blanks any fact it cannot match and does not remove a row for a bad fact. A supporting source from another account stops the send. Wrong dates and wrong times are under 3 families a day for five weekdays, and the #649 recall floor is still green.
4. **Week of Nov 10, 2026.** All fact types together are under 3 of 56 families for five weekdays, the #649 recall floor is still green, and zero cross-account items.

If the span rewrite (week 3) slips, weeks 1 and 2 ship anyway. The isolation fix and the recall floor never wait on the rewrite; the rewrite waits on them.

**Eval set.** Checked-in cases. Each case is a short source text we wrote, the letter day, and the item that must appear or must not appear. No real inbox, no name, no address. Patterns taken from the reports and from #651, #652, #655, #656, #657:

- Email 1 says register. Email 2 says registration is confirmed. The letter has no register to-do.
- "Call only if you would like to discuss." No required "call the school". The condition stays if a to-do is kept.
- Email 1 says $12 and $5. Email 2 says $15 and $7. The letter shows $15 and $7 only.
- "Wear a pink top." The item contains "pink".
- "Turn-in Oct 14-15." Letter day Oct 16: the to-do is absent, or it shows the real past days. It is never dated Oct 16.
- "October 18-19." The item says Oct 18-19 and does not say Oct 20.
- A list of class dates through mid-December. The end date is the last date in the list.
- An email sent Thursday, October 8 says "next Wednesday." The date is Wednesday, October 14. It is not the Wednesday after the letter day.
- An email sent the week before the letter says "this week." The date stays in that sent week.
- The only copy of a deadline sits past the old character cap. The item is present, and its span is in the full stored body. A fact that is not in that body is dropped.
- The source says "Oct. 14-15" with an en dash, and "10:00 a.m." The letter keeps both. Dash cleanup does not change the characters inside the span. "October" in the letter does not pass when the source says "Oct."
- "Saturday, October 17, 10:00 a.m." The item says 10:00 a.m. and does not say "time to confirm". A later reminder with no clock does not remove 10:00 a.m. A newer email that says 11:00 a.m. wins.
- "1:00 PM Pacific" for an Eastern family. The item keeps Pacific, or shows both. It does not show 1:00 PM as Eastern.
- Body names a hall. The footer has a street, after a sign-off or an unsubscribe line. One item, location is the hall, the street is absent. A location span that starts at or after that cut is dropped.
- The email names a sidewalk. The location is that sidewalk, not the school name.
- Drop-off at one place and pick-up at another. Both stay, drop-off first.
- "Two child tickets purchased; the name will be on the guest list." and "Two child general admission tickets. The name will be on the guest list at the venue." The emails have different message ids. Both state the same identity, so identity, before carry-forward, makes one item. Both spans stay, and both "general admission" and the venue stay. "Two child tickets" and "one adult ticket" stay two items. Yesterday's letter already had the first line, and today's email is the second line: still one item.
- "Soccer practice Monday at 10." and "Piano practice Monday at Studio B." Two items. The letter does not put 10 o'clock at Studio B, and it does not put the piano practice at 10.
- "Practice Monday at 10." and "Practice Monday at Studio B." with no sport named. Two items. The clock and the place are not combined.
- Account A has a calendar built from A's mail. Account B types the same school name. B's letter and dashboard have none of A's events. The shared registry fixture is a list of official public calendar URLs and nothing else: no school name, no parsing instructions, no events, no account ids. A row that pairs a URL with a school name, or with parsing instructions, fails. B does not receive the copy A fetched.
- An item whose `account_id` is not the recipient is injected. The builder does not send.
- An item's account id is the recipient, but one supporting span belongs to another account. The span may be the email body, a flyer transcription, or the invite text. The send does not go out. No row, no framing sentence, and no See email link reaches the recipient.
- An item whose date is not a substring of its span loses the date and stays in the letter undated. The row is still present.
- A flyer attached as a picture states a date the body does not. The item carries that date, its span indexes the flyer's transcription, and the row says it came from the attached flyer. The same flyer with a failed read yields the row with no date, not a guessed one.
- A real appointment whose location span starts inside the footer. The row prints with no place. It is not removed.

**#649 recall floor**, from that issue's tally, as planted text in a fixture inbox, not as a copy of the test account's mail: the festival and its signup deadline, the photo-order deadline, the retake date, both weekdays of the practice, and the early-pickup ask must be present. The items that issue already says were captured must stay captured.

**#648 isolation** is the two-account case above. Matching on a folded name, a domain, a city, or a district is not a passing case. Sharing is not a passing case.

**On every pull request.** A job next to `answer-key.yml` runs this set. Each case is tagged with one mistake type. The first run against today's code is red. That run's failure count per type is written down as the fixture baseline. A later pull request fails if any type has more fixture failures than that baseline, if any recall item disappears, or if the cross-account case passes a shared row through. The fixture baseline only moves down, in a reviewed change. It does not wait for the first green run. The full pytest suite does not count as this gate.

**How the fixture score and the 56-family number stay tied.** They are different numbers. The fixture score is the substring cases above. The morning number is a model, after send, over the real letters. A weekday whose morning count for a type is above the morning baseline, or whose printed example is a shape no fixture covers, gets an anonymized case within a week. The note says which existing case already covers it when one does. The set is not allowed to freeze the way the answer key did, where a new wording never goes red unless someone approves a snapshot. Until that week's case is in, the morning number can move while CI stays green. The one-week rule is the deadline for closing that gap.

## What this doc does not do

It does not change code, flip a flag, or deploy. It does not claim `/admin/flags` was read. Code defaults and the delivered reports are the evidence for what is on. It does not split a day's family total across steps, because the reports do not. The example tally is labeled as examples. The urgent isolation fix is #648, and it should land before this design is built. This doc is the map and the gate for that work, and for the fact mistakes the patches have not moved.

## Revised order of work (Oct 19)

Written after Astra's review and sign-off. Where this section and an earlier section disagree, this section wins. It changes no code.

### Six rules that bind every change

1. **A fact is a copy, never a sentence.** A date, time, place, amount, kid or condition in a letter is a slice of the family's own email (message id plus position) or of the family's own copy of a school calendar. Each span also carries its **role** (event day, deadline, booking day, sent day, changed day), the kid or group it applies to, its condition and its status (open, cancelled, done, no action needed). The writer picks and frames; code copies; the pre-send check verifies the final meaning against the passage, not just the substring. Instruction sentences use fixed patterns; generated prose is limited to framing; titles, subjects and opening lines are built from facts plus a template. "Cancelled" and "no action needed" are facts with their own role. A fact the check cannot find in its passage is blanked and the row stays.
2. **Order of work:** trusted measurement, then complete source capture, then linked facts, then item state, then a controlled pilot, then deletion of old rules one at a time. Nothing later starts before the gate before it is green.
3. **No fold, floor, audit or date check is deleted before item state ships.** A newly failing fixture case is never an expected failure. Each old rule is deleted only after its replacement is shown to cover that rule's own cases in the answer set, and a rise in the category it guarded restores it the same day.
4. **The hiding contract.** A row leaves the active letter only when a span proves it is completed, cancelled or expired (history and the Hidden-footer undo are kept), or when the picker never selected it, which is not a hide. The picker exception applies to newly considered material only: an unresolved item already carried from an earlier letter still needs evidence of completion, cancellation or expiry to leave. A junk judgement is never a hide. Another account's source is never a hide either; it stops the send.
5. **Missing evidence has three visible states.** A confirmed ask with an unclear deadline stays in To do and says "deadline unclear". An unproven obligation or condition prints as a neutral, source-backed note, never as an imperative. A completed, cancelled or expired obligation leaves the active list and keeps its history. Blanked facts, uncertain items and "go check your inbox" lines are counted on the scoreboard, so the letter cannot look more accurate by becoming less useful. Nothing potentially urgent is buried under a catch-all heading.
6. **The scoreboard always says how many letters were fully checked.** An ungraded letter is never a clean letter. "About 40 of 56" is a reported signal from an AI fact check with incomplete coverage, not a measured prevalence. Under the headline: consequential wrong facts, missed required actions, repeats or clutter, delivery failures, source coverage, blanked or uncertain facts. Proposed release rule: no known consequential wrong fact, no missing required action and no account leak in the reviewed sample; one observed critical defect stops widening. "Under 3 of 56" is a management target only.

### The slices, their gates and their stop conditions

| Slice | Lands | Stop condition |
| --- | --- | --- |
| 0. Trusted measurement | Isolation fix (PR 668) merged. The three blind spots in the letter facts test fixed: a newly failing case fails the build; the real-writer cases run nightly and on demand for every release candidate, naming the writer vendor and model that ran; the display check reads the rendered row only, with a separate check of the stored record. Scoreboard shows checked and unchecked counts and the categories above. First complete-source sample verified complete, then graded. | Nothing else starts until a newly failing case fails the build and the live-writer run exists. |
| 1. Complete source capture | Immutable stored bodies, attachment bytes beside their transcription, and invites, per account; an input inventory per letter with a measured size and time limit and no silent cut; the footer cut taken from the end of the body backward; captures on for the pilot families; an independent answer set labeled from complete sources before any generated letter is read, with a hidden subset nobody building ever sees. | Any silent cut or any cross-account read found in the inventory stops the slice. A capture is "complete" only when its inventory lists every eligible source, original attachment, invite, failed input and the context available at send time; until then the sample is labeled incomplete or ungraded, never clean. |
| 2. Linked facts | The writer returns spans with roles beside its rows; code copies dates, times, places, amounts and conditions; relative dates computed from the email's own send date and timezone and checked against independently labeled examples; the pre-send check with the three missing-evidence states. Shadow first (logged, letters unchanged), then the pilot families. | A consequential wrong fact or a missed required action in the pilot sample stops widening. |
| 3. Item state | One lasting id per item; carry-forward by id; explicit change evidence (a newer message must state the change; silence is not a change); confirmations close only the matching task for that kid or booking; existing saved items migrated with a reversible transition (new fields added, old fields untouched until a later deletion step). An event and its sign-up deadline, each occurrence of a repeated class, pickup and drop-off, and separate purchases are distinct items. Stable source identifiers are preferred where they exist. | Yesterday's version returning, or a confirmation closing the wrong kid's task, stops the slice. |
| 4. Controlled pilot | Four to eight varied families, approved by Alix, on the new path end to end for at least two school weeks: new and pre-built letters, dashboard, See email links, calendar actions. Measured: fully checked letters with no consequential wrong fact; obligations still missed; what families still had to open their inbox for, check or clean up (asked weekly with concrete examples); then continued use and renewal at the offered price. See email taps are a supporting signal only, never proof of less work. | One critical defect pauses the pilot and widens nothing. Widening needs this evidence and Alix's approval. |
| 5. Delete redundant rules | One rule at a time, in this order: the two date checks; the acting powers of the checker and the second reader; the six folds and the repeat judge; the kid-tag audit; the junk floors; the old carry-forward and reminder matching. Each only after its replacement covers that rule's own cases in the answer set. | Any rise in the category the rule guarded restores it the same day. |

### Release requirement

Every release candidate needs its own fresh passing run of the letter facts check with the real writer, for that exact code, prompt and model, against the frozen answer set, read off the final displayed letter. A nightly job existing, or a pass on another version, is not a pass for the candidate. Routine frequency of the nightly run is a budget decision; the per-candidate requirement is not.

### What the honest harness found on its first run (Oct 19)

Reading the rendered row only, with no help from the draft, one case that used to pass fails: an ordinary (non-compact) one-brain event with a clock and a last day prints as one day ("Wed, Oct 21 · 10:00 AM" for conferences the email says run Oct. 21-22). The old display check credited the last day from the draft. That case is now recorded as failing in the fixture baseline with its reason, not as an expected failure, and the renderer defect is on the project card. The stored record also has no place column, so a carried row can never bring a location back; that is a finding for slice 3, not a harness choice.

### Still open, kept visible

Who labels the answer set (an independent reviewer from the checker's house is proposed; provider identity alone does not make a reviewer correct, so labels are made before any generated letter is seen, the held-back subset stays out of development, and consequential disputes are resolved independently). The storage cost of keeping original attachment bytes per account. Whether the live-writer run can be afforded nightly or three times a week. The pilot families, which Alix picks.

## Slice 2 design: what a fact keeps, and the independent reader (Oct 20)

Written before the next round of fact fixes, at Astra's request (her review of PR 689 at 993485d: request changes, design first). It binds the shadow path (`fact_copy.py`, `fact_reader.py`); no send path imports either.

### Identity comes first

The core of slice 2 is the source-linked record's **identity**: which events and obligations an email part supports, and which facts belong to each. Matching a few label words, or hiding dates from a hint, does not prove the same occurrence, child or obligation (Astra, 11:53pm ET on Oct 19: "Picture day is Friday, October 23" rendered as "Book fair" Oct 23, with the reader off and with a reader that tied the wrong facts). So identity is settled from the evidence before anyone compares:

1. **Pass 1, blind (its own call).** For every email in the window, including ones the writer did not use, the independent reader is shown the whole message (each forwarded or quoted part marked with its own send day, so a reply's "cancelled" above a quoted original is read) and nothing from the writer: no rows, no labels, no chosen words. It lists every event and obligation the message supports, keeping separate things separate (two activities, an event and its deadline, two occurrences, two children), each with its naming words, child, conditions, amount, ask, state, day, clock and zone, every fact quoted.
2. **Code checks each entry's facts belong to it.** A quote counts for an entry only if it is in the part and in the entry's own sentence, in a sentence anywhere in the part that names the entry (a closing "Correction: the fall fair ... is cancelled"), in a pronoun sentence right after it, in an "All times are ..." line earlier in the same part (a zone), or, for a condition, amount, clock or place, in a command or everyone-sentence of a one-item paragraph. A quote from a sentence about something else never counts ("Picture day is Friday" is not the book fair's).
3. **Pass 2, the match (a second call), checked by code.** Only after the inventory exists does the reader see the writer's labels, in a separate call that proposes which entry each row is. Code accepts a pick only when the evidence places that entry at the row (the entry sits in the sentence the row was copied from, or owns its copied day); a pick the evidence does not place is refused and counted. Without a match call, code matches by place and by name (that sentence names the row's label). Either way, a place match with the wrong name is a different item: the row agrees with nothing and the entry is reported as left out.
   "Done" closes a task only when its proof names the same kind of obligation (a payment is closed by a payment, never by a registration) and the same child, checked in code.
4. **Then compare.** A copied fact prints only when the matched entry reads the same value; a status, a "done" or a change prints only when both agree. Entries no row matched are "the reader found, the writer left out": reported, never added.

Without a reader, the copier applies the same identity rules on its own (a label not named in its sentence dates nothing; a neighbouring sentence lends only when it names the item, or is a command or everyone-sentence of a one-item paragraph), and every change or "done" stays open with a check line.

Blockers, not polish: losing a task (an unpaid task moving to history while the reader says open), a false instruction (a cost someone else pays shown as "pay"), a price borrowed from another activity, and a condition on the wrong item.

### What every item keeps

Every event and every obligation in a letter is one **item**. Each item carries, and every fact on it keeps, all of these. A fact that cannot keep one of them is blank, and the row stays.

| Field | What it is | Where it comes from |
| --- | --- | --- |
| Source | Message id, the part of the message (the email's own words, or one forwarded or quoted part), and the start and end of the words. An attachment's text is its own source. | The writer points; code finds the words. Words not in the source are not a fact. |
| Meaning (role) | Event day, deadline, booking day, sent day, changed day, place, amount, condition, ask, kid, status. Only an event day dates an event and only a deadline dates a to-do. | The writer labels; code refuses a role the words cannot carry. |
| Item and occurrence | Which item the fact belongs to, and which occurrence (this Tuesday's practice, not next Tuesday's; the sign-up deadline, not the event). Two items in one sentence each keep their own facts. | Code ties every fact to the item's own words: the same sentence or field block, and the nearest one of its kind to the item's own words. A label not named in that sentence dates nothing. |
| Child or group | Registered kids, a grade range, Family, or nobody. | The words name the kid or the grade; the writer's claim must match. |
| Condition | "Only if payment is outstanding", "for the U8 team only", a color to wear. Printed in the email's own words. | The item's sentence or its one-item paragraph. A condition never moves to another item. |
| Timezone | The zone written for that clock, or a zone line in the same email part. | The same part only: a zone from another forwarded email never applies. |
| State | Open, cancelled, postponed, moved, tentative, done, no action needed, expired. | Stated words only, and only for this item. A change or a "done" needs the independent reader to agree, or the row stays open with a "check:" line. |

### Hard rules (code, never a model)

1. A row citing another account's message stops the build. It is never hidden.
2. A row leaves the active letter only when two readers agree it is completed, cancelled or past (history kept). A failed, absent or unsure reader keeps the row open with a neutral "check:" line, and never keeps the stronger claim (never "canceled", never "done").
3. "Done" closes only the same obligation: a registration confirmation never closes a payment, and a confirmation for one child never closes a sibling's task.
4. An obligation stated plainly is a to-do. One stated with a condition stays a to-do and keeps its condition. One stated as optional, negated ("do not pay again") or as a question is never a to-do; it is a neutral note in the email's own words.
5. Missing evidence has three visible states, applied after every reader has run: a confirmed ask with no proven deadline says "deadline unclear"; an unproven obligation is a neutral note; blanked facts are counted.
6. No silent input cut. Any limit on what a reader is shown is recorded, and an item whose source would be cut is not checked against a partial text: it agrees with nothing and the cut is counted.
7. The pre-send check rebuilds every printed field (date, last day, clock, place, kid, amount, description) from the facts that passed, so text no fact supports never prints.
8. The copier only checks copies (review round 9). It verifies that each quote is in the family's own message as whole words (a message's body and attachments are one source) and that the value is inside that quote. It does not decide which item a fact belongs to, and it does not read corrections, moves, rain dates or lists.
9. With the second reader off, a fact prints only when its own quote holds this item's whole name (nothing but a verb or connector after it) and exactly one value of its kind after that name, no other row's name, no clause break, and no word the copier cannot read (if, rain, moved, instead, not, or, correction...). A day, clock or place also needs a message that says nothing changed anywhere. Everything else is blanked and counted, and the row stays. Over-blanking here is accepted: reader-off is the degraded state. It never comes from a forwarded or quoted part, and the item named anywhere else in the message (body, attachments, quoted parts) beside a different value of the same kind blanks it (review round 10).
10. With the reader on, identity and corrections come from agreement: a fact prints only when the writer's verified quote and the reader's own inventory entry give the same value for the same item. Same item means the two names' own words are equal in both directions ("Book fair setup" is not "Book fair"). An entry whose naming span holds another entry's is refused. The reader reports each item's latest stated day with a status: changed with no clear new day blanks the day and adds "check: may have moved"; a rain date or an "if" day is a condition, printed in its own words, never a replacement. Code still checks every reader quote is in the email. Identity is read from the reader's own verified quote, never its free-text label: a run of the quote's words must be the row's name, with only a prefix (school, PTA, PTO, the school's or sender's name), an article or a verb before it and only a verb, connector or day after it, so "setup" or "retakes" in the quote refuses the match. Hyphens split and ordinals fold ("Grade 4" is "4th grade"); a trailing parenthetical in the label is dropped unless the quote holds it. A value inside another entry's naming span stays with that entry. When the message says this item's day, clock or place changed, they print only if the reader read the change (date_status "changed") (review round 10).
12. Agreement covers the whole fact (review round 11): an amount agrees only with its unit ("$20" is not "$20 per child"); in a sentence holding two values of a kind, the reader's value must sit inside its own words for the item and on the same words the writer quoted; a rain or "if" day belongs to the event whose words hold it. A polite question ("Could you please return the form by Friday?") is a request. A request a later email withdraws ("sent in error; no payment is needed"), read by the reader with its quote and about the same obligation, leaves the active list and keeps its history; an unsure answer only adds a check line. A label never carries a condition ("cash only", "required for everyone"); conditions print only from accepted spans. Not yet done: the stored, source-linked item identity of the main pipeline; this shadow leaves an ambiguous match unresolved instead.
13. Review round 12: a withdrawal never closes a task in this shadow. Closing reuses item state's reviewed narrow-close rules (PR 687) once that lands; until then a withdrawal that passes every check (newer by its own part's sent day, not a quoted or forwarded part, request day known, no still-owed or reminder wording, no grade, class, teacher, trip or year word the row lacks, same obligation) only adds "check: may have been withdrawn". A newer email (by its own part's day, not quoted) that names the item with another value blanks the old one and says "check: may have moved"; with the reader on, a newer change the reader read with its quote prints the new day, copied from that quote. "Originally", "was set for", "will instead be" are change wording. A polite ask with an "if" is a neutral note; "pay attention" is not a payment. The evaluator compares values whole ("$15" is not in "$150", "1:00 PM" not in "11:00 PM"), and a missing condition passes only beside its own condition check line or in a neutral note.
14. Review round 14 (replaces the round-13 replacement rule): in this shadow a change NEVER prints a new value. A newer email (by its own part's sent day, not quoted or forwarded) that names the item and either states another value of a kind or carries change wording (moved, now, rescheduled, postponed, pushed, no longer, changed, new date, TBD) touching that kind blanks that fact, reader on or off, and the row says "check: may have changed (see <date> email)". The scan reads every email in the window, not only the reader's entries. No newer email is ever skipped as being about another grade, school, class or year (review round 16: every skip rule leaked a stale value; a narrow roster-based skip waits for Astra's approval with evidence). A newer cancellation never hides the row: it blanks the day and says neutrally "check: see <date> email". "If it rains ..." is a condition printed in its own words, never a change. Known usefulness cost: a real change shows no new value until Astra approves a replacement path with real-model evidence; word matching also blanks some facts that did not really change.
15. Review round 17: a newer change is bound to THIS item and THIS kind of fact. The sentence must name the item, or start with "it / this / that / they" right after a sentence that names it. It blanks only the kinds it touches: a stated day, clock, amount or place touches that kind; with no value stated, event-move wording (moved, rescheduled, postponed, new date, TBD) touches the day and the clock, a cancellation touches every kind, and a bare "has changed" touches nothing. A price correction leaves the day. A polite ask whose "if" only says who still owes it ("if payment remains outstanding") stays a dated task carrying its condition; "if you are able" or "if you have one" makes it a neutral note. A withdrawal later in the same email adds the check line. The evaluator fails any wrong condition the row prints, even beside a check line or under a neutral-note title. Agreed final withdrawal behaviour, to come from item state's close rules (PR 687) once approved: a confirmed request with an unclear deadline stays a task and says so; an unproven obligation becomes a neutral source-backed note; a proven completed, cancelled or expired obligation leaves the active list with its history kept.
16. Review round 18 (fail safe, replaces parts of round 17): change words are stems (push*, bump*, relocat*, resched*, postpon*, delay*, mov*, shift*, chang*, cancel*, instead, no longer, new date/time/location/place/venue). A newer email binds a change sentence to the item when its subject names the item, when it names this item and no other tracked item, when the sentence names it, or when a pronoun sentence follows the item named last in its paragraph (two items there: both blanked). Quoted parts and reply headers never bind. A bound change blanks the kinds it states or names (day, clock, place, amount); naming no kind blanks the day, clock and place, each with the check line. Any ask with an if/unless clause becomes a neutral note that keeps its deadline and the condition's words, except a closed list that only qualifies an existing obligation ("if payment remains outstanding", "if you haven't already", "if not yet paid/returned/submitted/signed"), which stays a dated task with the condition. A withdrawal later in the request's own email is found after the request. The evaluator fails any printed condition that is not in the case's source emails.
11. A condition that cannot be confirmed is never cut silently: a to-do becomes a neutral note, an event carries "check: may be only for some families".

### The independent reader's contract

The reader is a model from another vendor than the writer (the letter checker's house), proven from the two models actually used. It is shown one whole email part, with that part's own send date, never the writer's rows, labels or chosen words.

- **Its own inventory first, blind.** It lists every event and obligation the part supports, each with its role, occurrence, child or group, conditions, amount, ask, state and zone, every value with a quote that code checks states that value and belongs to that entry. Built from the email alone, so it can find a task the writer left out.
- **Then the match, checked by code.** A second call proposes which entry each writer row is; code accepts it only when the evidence places that entry at the row (see "Identity comes first").
- **Agreement.** A copied fact prints only when the matched entry reads the same value. A row with no matching entry agrees with nothing. An inventory entry no row matches is reported as "the reader found, the writer left out". The shadow path reports it and never adds a row on its own.
- **Relationships, not just values.** Which event, payment, child and occurrence each fact belongs to, the amounts and what each is for, the conditions, whether the parent is asked, whether it is done or no action is needed.
- **Failure.** A failed, skipped, cut or unreadable answer agrees with nothing. Its cost, calls, failures and limits are recorded per letter.

### What this design does not claim

Canned reader answers prove the plumbing, not the reader's accuracy. Accuracy is measured only by a live run graded by hand against the original emails: per-field agreement, false "check:" lines, reader failure rate, deliberately mis-anchored rows, and real tokens, dollars, calls and minutes per family.
