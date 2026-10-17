# Why letters still get facts wrong

Root-cause analysis and the design that replaces the patch loop. Written for GitHub issue #653. Docs only. No code change, no deploy.

This doc uses counts, mistake types, and short made-up examples. It does not name a family, quote a real inbox, or copy an address.

## The answer

We do not read an email and copy the facts. A model writes a new sentence. Later steps rewrite, merge, carry, or fill that sentence. Almost none of them keep the exact words and the exact spot in that family's own email.

Two different graders then disagree. On the days below, about 50 to 54 of 56 letters passed the rule check (repeats, titles, "a change goes first"). On those same days, 35 to 46 of 56 families still had a fact a parent would notice was wrong. The fixes we ship are measured against the rule check, and against a frozen fold test that does not look at dates, places, or to-dos. The number in the morning note is the other grader. It runs after the letter has already been sent. So a fix can "pass" and the morning number does not move.

A cross-account leak is a separate hole with the same shape: a fact is allowed into the letter without proof it belongs to this account. See #648.

## What was read

Delivered founder reports, not a local preview.

| Letter day | Report | Families with a mistake | Letters that met every hard rule |
| --- | --- | --- | --- |
| Tue Oct 6 | daily report, Oct 7 | 46 of 57 | 50 of 57 |
| Fri Oct 9 | daily report, Oct 10 | 41 of 56 | 54 of 56 |
| Mon Oct 12 | daily report, Oct 13 | 43 of 56 | 53 of 56 |
| Wed Oct 14 | morning note, Oct 15 | 42 of 56 | 51 of 56 |
| Thu Oct 15 | morning note, Oct 16 | 35 of 56 | 51 of 56 |
| Fri Oct 16 | morning note, Oct 17, HTML | 40 of 56 | not stated in that short note |

The Oct 16 note was read as the HTML Resend sent. The Oct 14 and Oct 15 notes were read as the delivered text of the same send. The three older rows were read as the delivered daily-report text. Those reports say some letters were not fact-checked at all ("checked letters may still have unchecked parts"), so 35 to 46 is a floor, not a ceiling.

Fact counts on those days (families, not rows):

| Letter day | Wrong date | Wrong time | Wrong place | Wrong to-do | Made-up ask | Date missing | Repeat, a shipped fix that came back |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Oct 6 | 15 | 6 | 8 | 14 | 11 | 15 | 25 families on one repeat fix, 31 on another |
| Oct 9 | 15 | 13 | 8 | 12 | 5 | 11 | 33 and 37 |
| Oct 12 | 13 | 10 | 10 | 15 | 8 | 5 | several repeat fixes, 5 to 7 families each in the lines that were printed |
| Oct 14 | 11 | 12 | not in the top of that note | 12 | 12 | 6 | 14 |
| Oct 15 | 11 | 8 | 9 | 13 | not in the top of that note | not in the top | 18 |
| Oct 16 | 10 | 7 | 7 | 14 | 9 | not in the top | 16 |

Week-over-week lines in those notes say wrong dates stayed near 12 a day, wrong to-dos near 13, wrong times near 11 then down to 7, wrong places near 7 to 8. Nothing in this window broke the pattern.

The Oct 12 report also said the repair queue was 788 new mistake groups, 0 being fixed, 0 fixed and proven. The Oct 6 and Oct 9 reports said the same thing with smaller totals (605 and 692 new, 0 proven). Fixes are not closed against the next morning's letters.

A second check, the nightly digest spot-check, graded 8 letters a night in this window and flagged 7 or 8 of them. Its own text says those flags are possible problems, not confirmed errors. It is not the 56-family number, and it does not fail a pull request.

Other counts from the same reports, used below: on Oct 6 the writer was handed 5,221 emails and 242 were shortened inside 8 letters; on Oct 9, 294 emails shortened inside 10 letters; on Oct 12, 125 shortened inside 5 letters. No email was left out of the window. The date check, still watch-only, would have erased 10 to 12 dates on each of those three mornings and moved none. The Oct 17 note says a second date check is waiting on the next release.

Reports for Oct 7, 8, 10, 11, and 13 were not opened for this doc. The six days above are enough to see the level and the stall.

## Where a fact is born and rewritten

The live letter is Digest 2.0, one brain, in `oneshot_digest.run_oneshot_digest`. Order on that path:

1. **Gather this account's mail.** `oneshot_digest` fetches the window. Some bodies are shortened before the model sees them (the counts above). Input: this account's Gmail. Output: email dicts, some truncated. Deterministic. Keeps a message id. Does not keep a character span. Can drop a time or a deadline that sat in the cut-off tail (wrong time, missing date, missed to-do).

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

12. **Persist.** `persist_one_brain_letter`. Writes the paraphrased row. Identity for "this is the same item" is exact title and date (`digest_control_rows`), so a reworded mention becomes a second stored row. `item_identity` links exact, same-source, and judged twins. A fold that is only word overlap is not linked, so tomorrow's memory offers both rows again. Its code default is the founder's account only, not the fleet.

13. **Render.** `digest_sender`, after both date reads. Deterministic. `_one_brain_resolve_undated` can still give an undated closure a date from the stored calendar. `row_hygiene.is_stale_todo` drops a to-do only after `STALE_TODO_GRACE_DAYS` (3), so a deadline that closed yesterday or the day before still ships. `todo_cap.prep_needs_own_row` (and the clean-letter twin `due_before_event`) then lifts a to-do that is due today, tomorrow, or overdue inside that same three-day grace out of its event and into the dated To do list. That is the path issue #655 points at: a window of Oct 14-15 showed up as due on the letter's day, Oct 16. This doc did not find a line that assigns the deadline to today. The parent-visible result is still a wrong day, and the grace plus the layout is what lets a closed window print. None of these copy a span. `todo_hygiene`, `todo_promotion`, and `digest_autofix.apply_autofixes` are on the old letter path. The one-brain renderer returns before them, and `_post_render_autofix` returns the HTML unchanged. They do not fold or rewrite a fact on today's letter.

14. **After send.** `business_report_quality` asks a model to compare the delivered letter to the source mail. That is the morning note's fact-check. `letter_standard` scores the hard rules. `morning_note` turns both into the note. Neither one blocks the send.

**Not on the letter path.** `todo_reasoner.reason_about_todos` runs only on `/admin/todo-reasoning/<email>`, read-only, and its comment says it must be judged before it touches a real digest. It groups and demotes. It never closes a to-do.

There is an older harness in `eval/schema.py` that already says a dated item with no `source_span` is a fabrication, and that production stores a message id, not a span. That harness is not what runs on a pull request, and the span is not what the letter stores.

## Where each mistake type comes from

**Wrong to-do (12 to 15 families a day).** The writer turns a sentence into a task and is allowed to reword it. Nothing then checks the condition words against the source. Amendments do not close a task or replace a price. Reminder memory does not run for those families. Carry-forward puts the old task back. Neutral shapes from this window: "registration is confirmed" became "register for the session"; "call only if you want to discuss" became "call the school"; a newer price lost to the older price; "a pink top" became "any top". Issue #651.

**Made-up ask (5 to 12 families).** Same step. The model writes an instruction the email did not give ("drop the child off" when the email only asked whether that was allowed). The post-send fact-check sees it. Nothing before send requires the instruction's words to be a span of the source.

**Wrong date (10 to 15 families).** The writer paraphrases a range into one day, or adds a day the email did not name ("Oct 18-19" became "Oct 19 or 20"; a list of class dates was cut short). The prompt also tells it that an RSVP with no due date uses the event's date. A relative phrase ("this week") is copied from an email that is already old. Separately, a deadline that already closed still prints: the stale-to-do grace is three days, and the to-do layout promotes a just-overdue prep item into the dated To do list (issue #655). Date proof would erase dates and is correctly not allowed to act. The second read, once live, can fix a span it notices and can prove, and it runs before the finalizer and again after late rows are added. Render still runs after that and can date an undated closure from the stored calendar. The second read skips calendar rows and rows with no source email, and it gives up if too many rows look wrong. The Oct 14 shapes are named in `date_second_read.py`.

**Wrong time (6 to 13 families).** Rule 12a lets the model write "time to confirm" when it is unsure. A later email that simply has no clock is treated as a disagreement, so a stated "10:00 a.m." becomes "time to confirm" while the blurb still says 10:00. A clock in another time zone is shown as the family's own zone. The second read refuses a zone-named clock instead of keeping the zone. Issue #656.

**Wrong place (7 to 10 families).** One `location` field. The prompt does not forbid a footer, a signature, or the school name. So the hall named in the body loses to the street in the footer (and the event prints twice), a sidewalk named in the email becomes the school name, a stated field becomes a route sentence, and a drop-off place and a pick-up place collapse into the later one. No check requires the location text to appear in the body outside the footer. Issue #657.

**Repeats (14 to 18 families on Oct 14-16, and the "came back" lines of 25 to 37 earlier).** Two stored rows, two wordings, one fact. The one-brain fold uses title overlap. The rule grader also requires a stricter HTML twin test, so a reworded pair can print and the letter still "meets every rule". A word-only fold is not saved as one item, so carry-forward brings yesterday's wording back beside the writer's new wording. `item_identity` is not on for the fleet. A foreign calendar row beside the family's own closure is counted here too; folding it would hide the leak (#652, #648).

**Cross-account leak.** Step 3. One stored calendar, looked up by a folded school name, with no account id. #648. The required rule is below, and it is stricter than "match the city or the domain".

**Missed items (#649, one planted inbox, not the 56-family rate).** The writer skipped a festival email entirely (no event, no to-do, nothing stored). A photo-order deadline and a retake date never became a to-do. A practice that is two weekdays was stored as one date. A conference signup stayed a note. Recall and precision are different gates. A design that only drops unproven rows will not, by itself, find the festival.

## Why the earlier fixes did not hold

**Repeats, PR 584, notes in #601.** PR 584 is the same-fact judge. It is on the letter path, and the code default is every family. It folds a near pair only when the model says "same" and the code finds a quote. The answer key never calls it, and neither do offline renders. The one-brain fold uses title overlap. The rule grader also requires a stricter HTML twin test, so a reworded pair can print and the rule score stays high (51 to 54 of 56). #601 added school-initial and audience-word cases. It did not make "two child tickets purchased" the same fact as "two child general admission tickets" when the titles do not overlap. There is no fixed eval of paraphrase pairs that fails the pull request. The answer key (`letter_answer_key.py`, workflow `answer-key.yml`) reruns the renderer's own fold on frozen letters and fails if a row that used to print now hides. Its own header says it does not check dates, kid tags, the to-do layout, or what the writer chose to write. Anyone can approve a new snapshot. A new wording that is not in the fixture never goes red. A fold that is only words is not stored as one item, so carry-forward brings both rows back the next morning, and `item_identity` does not run for the fleet. The morning "came back" count is a third test, which is why the note can say the repeat fix did not hold on the same day the rule check passed.

**Dates, #599 and PR 647 (`420d7f56`).** #599 made the acting date check safer after it had already damaged letters, and left it watch-only. The reports confirm it still only watches, and the actions it would take are erases. PR 647 puts a model on the letter path, before the finalizer and again after late rows are added, but that commit is not what sent the Oct 16 letters. It does not run on a shadow or on injected mail, and a parked letter turns it off. It was not measured on a frozen set of source-versus-letter dates that fails a pull request. After both reads, render can still date an undated closure from the stored calendar, and the three-day stale grace plus the to-do layout still put a just-overdue item in the dated To do list. The second read also bails out (more than three rows and more than a third of the letter, fail open, skip calendar rows and rows with no source email, stop at 80 rows and 8,000 characters), so a bad morning can ship untouched. The grader that found the 11 wrong dates runs after send.

**To-dos and folding, #525 and #526.** #525 keeps both detail lines when two rows already fold. Pairs the comparator does not fold never reach that merge, so the extra detail is not kept because the rows never become one. #526 stopped cutting emails out of the window. The reports show emails are still shortened (125 to 294 a day). Even a full email is then paraphrased: the prompt tells the model not to restate the date and time, and to write "time to confirm" when unsure. No step closes a to-do because a newer email says "confirmed" or states a new price. `todo_reasoner` is not on this path.

**Places.** No shipped check requires the location to be a copy of the body. The prompt's place rule is one line. Footer text and the school name are in the model's context, so they become the place.

**The pattern.** Each fix patches one step, or only the grader that shares that step's blind spot. A later step is still allowed to write a new fact. Nothing fails the pull request when the morning fact-check gets worse, because that check is not in CI.

## The simpler design

Keep one job for the model: decide which things in this account's mail matter this week, and write a framing sentence that contains no fact. Facts are copies.

**A fact is a span.** Every letter item stores `account_id`, the message id, and a character start and end in that account's own copy of that email, or in that account's own copy of a calendar it fetched. Date, time, place, amount, and condition are slices of that span, copied word for word. The framing around them can be written. The framing is not allowed to contain a date, a clock, a place, a price, or a condition that is not one of those slices. "Time to confirm" is allowed only when no span in the item's emails contains a clock. A missing clock in a later email is not a conflict.

**One source of truth.** An item is one record. A newer email replaces it only by an explicit supersede: the new message id, the old item id, and the new spans. Confirmations, reschedules, and new prices are supersedes. Steps do not change a fact on the way past. Carry-forward copies the record. It does not ask the writer to say it again in new words. Two wordings of one span are one item, and the detail that is not in the other span is kept (the #525 rule, applied because identity is the span, not the title).

**A deterministic check before send.** For every item about to send or about to show on the dashboard:

- the account id is the recipient's account
- every fact string is an exact substring of its span
- the span sits inside that account's email or that account's calendar copy
- an open to-do has no newer email in the supersede list that says it is confirmed, paid, closed, or replaced
- a second item does not carry the same span unless the spans state different facts (two tickets versus one ticket stays two)

If any check fails, that item is dropped. If the account id does not match, the send fails closed: drop, raise, alert, do not send. This is the same check the morning note runs after the fact, so the PR gate and the morning number are one number.

**Recall stays a separate gate.** The check drops what it cannot prove. It does not find what the writer skipped. The planted inbox from #649 is the recall floor: the festival and its signup deadline, the photo-order deadline, the second weekday of a practice, and the pickup ask must still appear. A change that cuts wrong to-dos by hiding real ones fails that floor.

### What is removed or merged

| Today | Becomes |
| --- | --- |
| Writer fields for date, time, place, amount, condition | Spans copied by code. The writer picks the span and writes framing only. |
| `source_quote` of 5 to 12 words | The span (message id + start + end). The quote is the slice, not a sample. |
| Date proof that moves or erases, and the model second read that rewrites dates | Deleted once the span check is the only date writer. Until then, date proof stays watch-only. Do not turn it back on. |
| Paraphrase fold, `are_duplicates`, the same-fact judge, `item_identity` | One identity: same span, or an explicit supersede. Title overlap is no longer how we decide. |
| Carry-forward of yesterday's sentence | Carry-forward of the item record. |
| `todo_cap` and the three-day stale grace (on today's letter) | They may order and cap. They may not change a date, a condition, or a price. A closed window is dropped or labeled with its real past day. It is never shown as the letter's day. |
| `todo_promotion`, `todo_hygiene`, `todo_reasoner`, `digest_autofix` | Not on today's letter. Leave them off it. If any is wired back, it may not edit a fact. |
| Shared `school_calendars` row, `school_key` lookup across accounts, `find_calendar`, `merge_stored_school_days` reading another account | Removed as cross-account reads. See the privacy rule. |
| Post-send fact-check as the only place we compare a letter to its source | The same comparison, before send, deterministic, and again in the morning note so we see misses. |

`letter_standard` can stay as a layout check (length, a change leads, titles are whole phrases). It is not the accuracy number. The answer-key workflow stays as a fold regression test until the span identity replaces the fold. It is not this eval.

## Privacy

Nothing from one account may reach another account's letter or dashboard, even when two schools are the same school.

The only shared object is a versioned list of official public calendar sources: a school name, the public URL, and how to parse that URL. That list holds no events, no account ids, and nothing from an inbox or an upload. Each account fetches and stores its own copy. A calendar built from one account's email or upload stays with that account.

`school_key` may remain a label. It is not a lookup key. `school_calendars.school_key` loses its global unique constraint and becomes unique per account.

These three stores are in the #648 audit and are not given a pass here:

- `learned_marketing_senders` is global and stores `sample_subjects`. Subjects are family data. Stop storing them, or scope the row to the account.
- `judge_verdict_cache` is keyed by a hash of the full prompt and stores the raw model reply, with no account id. A lookup must not apply a cached reply to a different account. Scope it, or do not read it across accounts.
- `briefing_checkpoints` store a payload under a build that has an `owner_id`. Any read that uses `input_digest` and ignores the owner has to be removed or proven not to cross accounts.

The send-time account check is the backstop for all three.

## Target and eval

**Target.** Under 3 of 56 families with any fact mistake on a weekday, and zero items whose account is not the recipient. Fact mistakes are wrong date, wrong time, wrong place, wrong to-do, made-up ask, and a missing date when the source stated one. Repeats of one span count. A foreign calendar row counts as both a leak and a mistake.

Today, on the days read: 35 to 46 of 56, and at least one cross-account calendar reach (#648).

**Milestones.** These are measurement gates, not a build estimate.

1. **First gate.** The eval below runs on every pull request and is red on today's code for each mistake type it covers. The cross-account case is red. No production change yet.
2. **Second gate.** Per-account calendars and the send-time account check are live. The morning note shows zero cross-account items. Fact mistakes may still be high.
3. **Third gate.** New letters copy facts from spans. The pre-send check drops anything it cannot match. Wrong dates and wrong times are under 3 families a day for five weekdays.
4. **Fourth gate.** All fact types together are under 3 of 56 families for five weekdays, the #649 recall floor is still green, and zero cross-account items.

**Eval set.** Checked-in cases. Each case is a short source text we wrote, the letter day, and the item that must appear or must not appear. No real inbox, no name, no address. Patterns taken from the reports and from #651, #652, #655, #656, #657:

- Email 1 says register. Email 2 says registration is confirmed. The letter has no register to-do.
- "Call only if you would like to discuss." No required "call the school". The condition stays if a to-do is kept.
- Email 1 says $12 and $5. Email 2 says $15 and $7. The letter shows $15 and $7 only.
- "Wear a pink top." The item contains "pink".
- "Turn-in Oct 14-15." Letter day Oct 16: the to-do is absent, or it shows the real past days. It is never dated Oct 16.
- "October 18-19." The item says Oct 18-19 and does not say Oct 20.
- A list of class dates through mid-December. The end date is the last date in the list.
- "Saturday, October 17, 10:00 a.m." The item says 10:00 a.m. and does not say "time to confirm". A later reminder with no clock does not remove 10:00 a.m. A newer email that says 11:00 a.m. wins.
- "1:00 PM Pacific" for an Eastern family. The item keeps Pacific, or shows both. It does not show 1:00 PM as Eastern.
- Body names a hall. The footer has a street. One item, location is the hall, the street is absent.
- The email names a sidewalk. The location is that sidewalk, not the school name.
- Drop-off at one place and pick-up at another. Both stay, drop-off first.
- "Two child tickets purchased; the name will be on the guest list." and "Two child general admission tickets. The name will be on the guest list at the venue." One item, and both "general admission" and the venue stay. "Two child tickets" and "one adult ticket" stay two items.
- Account A has a calendar built from A's mail. Account B types the same school name. B's letter and dashboard have none of A's events. The shared registry fixture has no event rows and no account ids.
- An item whose `account_id` is not the recipient is injected. The builder drops it and does not send.
- An item whose date is not a substring of its span is dropped.

**#649 recall floor**, from that issue's tally, as planted text in a fixture inbox, not as a copy of the test account's mail: the festival and its signup deadline, the photo-order deadline, the retake date, both weekdays of the practice, and the early-pickup ask must be present. The items that issue already says were captured must stay captured.

**#648 isolation** is the two-account case above. Matching on a folded name, a domain, a city, or a district is not a passing case. Sharing is not a passing case.

**On every pull request.** A job next to `answer-key.yml` runs this set. It fails the pull request if any mistake type has more failures than the frozen baseline in the repo, if any recall item disappears, or if the cross-account case passes a shared row through. The baseline starts at the first green run of the new check. Raising a baseline is a reviewed change, the same way `letter_answer_key.py approve` is a reviewed change. The full pytest suite does not count as this gate. The nightly fact-check keeps running so we see drift the fixture does not cover, and a weekday over 3 of 56 fails the morning note even when CI is green.

## What this doc does not do

It does not change code, flip a flag, or deploy. It does not claim `/admin/flags` was read. Code defaults and the delivered reports are the evidence for what is on. The urgent isolation fix is #648, and it should land before this design is built. This doc is the map and the gate for that work, and for the fact mistakes the patches have not moved.
