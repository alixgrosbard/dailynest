This report needs no further investigation — the findings are confirmed and grounded. I'll synthesize them directly into the report the founder asked for.

# What DailyNest Silently Hides From Users

## Executive summary

The single worst pattern across the whole system: **we drop real, parent-needed items before anyone — the parent, the AI, or even our own safety nets — ever gets a chance to see them, and we tell no one.** The three biggest hiding places are (1) **the scanner**, which throws away whole emails at the inbox-fetch and sender-prefix stage — every camp/school on a `.com` ESP subdomain, and every party invite Gmail files under "Social" — before our extraction even runs; (2) **the digest renderer**, where the live v3 layout routes *every undated to-do* (party RSVPs, "send in $5," unsigned permission slips) into zero sections, and where deadline-bound to-dos stop reappearing days before they're due; and (3) **over-aggressive dedup/dismiss matching**, which collapses two genuinely different events into one (a sibling's soccer practice, a second party the same day, a classroom-group split). The through-line: our "safety nets" (the completeness floor, the "we hid N items" footer) only rescue things that were *already extracted into the digest* — so anything dropped earlier is gone with no footer, no audit trail, and no way to get it back. We are quietly failing at the exact job the product exists to do: never let a parent miss the thing behind a link.

## Worst first

### P0 — silent, unrecoverable loss affecting real items today

**1. The scanner deletes camp/school emails just because they come from a normal mass-mail address.**
What's lost: Any school, camp, PTA, dance/music studio, or sports league on a `.com`/`.io`/`.net` domain that sends through a common mass-mail subdomain (`mail.`, `email.`, `news.`, `newsletter.`, `updates.`, etc.) is dropped *before* any of our "this is kid-related" checks run. Only `.org`/`.edu` are spared.
Example: A family registered for Steve & Kate Camp. The camp emails "Session 2 starts June 23, drop-off 8:30am, bring a swimsuit and lunch" from `hi@email.steveandkate.com`. We delete it on sight — the start date and packing list never reach our system. Same for a Soccer Shots season schedule and a private school's snow-day notice.
Recoverable: No. It never enters any list, never reaches the AI, never hits a footer.
code_ref: `smart_scanner.py:1125-1137`; `attribution_rules.py:151-181, 282-292`
Fix: Move this sender-prefix block to run *after* the kid-name/school/keyword checks (so a real school is never silently dropped), and run it on the collapsed domain, not the raw address.

**2. Every undated to-do renders in zero sections of the digest — for all users.**
What's lost: Any to-do with no deadline date: party RSVPs (Evite/Paperless Post), "return the signed permission slip" with no stated due date, "send in $5 for the book fair," supply-list and volunteer asks.
Example: Sarah gets an Evite to a classmate's party. We store it as a dateless "RSVP for Mia's party." The live v3 digest sorts to-dos into today / tomorrow / this-week / late — and undated matches none of them, so it appears nowhere. Sarah never sees the RSVP and misses the party.
Recoverable: No.
code_ref: `digest_sender.py:7866-7885, 8035-8049, 8342-8354, 8438-8463`
Fix: Add an "undated to-do" bucket to the v3 path and render it (the renderer already knows how to label these "Ongoing"; it's just never called with them).

**3. Deadline-bound to-dos stop appearing days before they're due.**
What's lost: Any open permission slip, RSVP, form, or deposit deadline — after the single day it was first read. The durable "Needs you" block that used to re-show these is turned off, and the digest only shows *that day's* freshly-scanned email.
Example: Monday's email says "return field-trip permission slip by Friday." It shows Monday, then never again Tue/Wed/Thu — because the Monday email is outside the next day's scan window and nothing re-pins the open task. The slip silently stops appearing before its Friday deadline.
Recoverable: No.
code_ref: `digest_sender.py:808` (NEEDS_YOU_ENABLED=False), `3681-3696`, `8305`; `main.py:1388, 620`
Fix: Re-enable a durable "still open" surface that re-shows any not-done, not-dismissed to-do until it's handled or past deadline. This is the single biggest stored-item recall gap.

**4. Dismissing one event silently buries unrelated future events with similar names — for any kid, forever.**
What's lost: A real, often-dated event whose two-word "topic core" matches anything in the last 400 dismissals — for *any* child, at *any* time. No kid scoping, no time limit.
Example: A parent dismisses "Soccer Practice" for Maya in March. In June, a brand-new "Soccer Practice" for her sibling Leo (different kid, different team, different season) is silently removed. Same fate awaits next year's "Picture Day," "Book Fair," "Field Trip," "Spirit Week" once dismissed once. ("Maggie's Recital" and "Recital Maggie" also count as identical.)
Recoverable: No — the dropped item has a different ID than the dismissed one, so there's no undismiss link and no footer.
code_ref: `canonical_assembly.py:67-100`; `main.py:2481-2553`; `database.py:4465-4485`
Fix: Scope dismiss-matching to the same child and to recent re-sends only, require same activity/sender (not a loose 2-word match), and route any drop into the recoverable "we hid" footer.

### P1 — silent, unrecoverable loss; narrower trigger conditions

**5. Party/playdate invites are stripped at the inbox before we even look.** Every email Gmail files under "Social" (Evite, Paperless Post, Partiful, Punchbowl) is excluded at the fetch query — even though we explicitly built an auto-include list for exactly those senders. A Paperless Post "Maya's 8th birthday, Saturday 2pm, RSVP Friday" never reaches us. Recoverable: No. code_ref: `smart_scanner.py:1482`. Fix: Stop excluding Social, or carve out the known invite senders so they're always fetched.

**6. Forwarding a school email to capture it deletes the school content.** When a parent forwards a newsletter to their DailyNest inbox (an intended use), the quoted/forwarded body is stripped as if it were a reply, so every dated event in the forward is lost. Recoverable: No. code_ref: `claude_parser.py:2482-2484, 2506`. Fix: Only strip a quoted block when an actual reply marker ("On … wrote:") is present.

**7. West-coast parents lose same-day-deadline items on evening digests.** The to-do/packing-list deadline filter uses server (UTC) time instead of the parent's timezone. An LA parent's 7pm digest runs after midnight UTC, so a permission slip due *today* (their date) is judged "yesterday" and dropped — the highest-urgency case. Recoverable: No. code_ref: `claude_parser.py:3888, 3912`. Fix: Use the parent's timezone, like the events filter already does.

**8. Classroom-group splits collapse into one.** "Library day — Orange Group" and "Library day — Blue Group" from the same newsletter merge into one event; the Blue-group parent never sees Blue's day. This directly undoes a rule we wrote on purpose. Recoverable: No. code_ref: `claude_parser.py:2737, 2784-2810`. Fix: Don't strip the words "group"/"section" (they're the disambiguators) and require matching dates before collapsing.

**9. Two same-day events collapse when one couldn't be assigned to a kid.** Two birthday invites both on June 7, both tagged "Family" because we couldn't tell which kid was invited, merge to one — the family is invited to two parties but sees one. Same risk for a recital + a party on one day. Recoverable: No. code_ref: `claude_parser.py:2912-2930`; also `digest_sender.py:4289-4325`. Fix: Require title/honoree similarity before collapsing; don't treat "Family + Family" as a match on its own.

**10. A real event collapses into a same-day schedule change that shares generic words.** On the last day of school, a "Last day of school picnic at 2pm" is dropped as a duplicate of "Early dismissal … last day of school" because they share {last, day, school}. Parent sees the dismissal, never the picnic. Recoverable: No. code_ref: `digest_sender.py:4615-4653`. Fix: Require more distinctive shared words (excluding generic calendar terms) before dropping.

**11. Busy households silently lose their 9th+ to-do.** The to-do list is capped at 8 in the live v3 path with *no "+N more" link* (the overflow link only renders in the dead legacy path), and the completeness floor only rescues events, not to-dos. A household with 9+ near-term tasks loses the extras with no signpost. Recoverable: No. code_ref: `digest_sender.py:8060, 8069, 8072, 8470, 8500`. Fix: Render the "+N more" link in v3 and extend the completeness floor to re-add near-term to-dos.

**12. A kid's event is dropped forever when its stored name doesn't exactly match the registered name.** An event stored as "Charlie B." (before the parent finished registering "Charlie"), or "Benji" (when they registered "Benjamin"), fails an exact-name check at every future load and never appears in Coming Up. Recoverable: No. code_ref: `database.py:4546-4556, 4976-4979`. Fix: Run the stored name through the same name-resolver at load time, and keep (not drop) on no-match.

**13. Dateless and mis-dated events never enter the durable store.** An event the AI couldn't date (date was behind a link) is never saved, so it can never resurface — compounding the dateless-RSVP problem. A real June trip mis-stamped with a header date of January is dropped as "past." Recoverable: No. code_ref: `main.py:1880-1882`; `database.py:4518`. Fix: Save dateless events with an "undated" flag and a render home; validate a "past" date against the email's received date before discarding.

**14. A child's own ceremony is dropped when the grade heuristic misfires on a blank/wrong grade.** A kid registered with grade blank or mis-entered has "First Grade Step-Up Ceremony" silently hard-dropped from Coming Up — and unlike the parse-time path, this drop never reaches the "we hid" footer. Recoverable: No. code_ref: `main.py:2563-2576`; `grade_utils.py:498-565`. Fix: Route these drops through the recoverable footer; only hard-drop when the grade is reliably known.

**15. An action dismissal silently suppresses an unrelated dated event (and vice-versa).** Because a to-do's leading verb is stripped, dismissing "Submit Permission Slip" matches a later dated *event* "Permission Slip" (a different trip's deadline) and removes it. The dismissed-titles pool merges to-dos and events with no type distinction. Recoverable: No. code_ref: `canonical_assembly.py:77-85`; `main.py:2532-2535`; `database.py:4476-4484`. Fix: Don't let a to-do dismissal suppress an event of a different type; require full-title equality across types.

**16. A standing-decisions safety net that would catch undated to-dos is globally off.** The "Needs you" block — designed so open RSVPs/forms persist until handled — is disabled, removing the one surface that would have backstopped findings 2 and 3. Recoverable: No. code_ref: `digest_sender.py:808, 878-879, 8305-8308, 3681-3687`. Fix: Re-enable it for undated/standing items, or make the v3 undated-bucket fix source from open to-dos in the database (not just today's scan).

### P2 — real loss, but bounded scope, off-by-default, or recoverable in part

- **17. Self-forwards are dropped as "your own email."** Forwarding a camp PDF from your phone to your own Gmail (to capture it) is deleted because it's SENT-labeled. Recoverable: No. `smart_scanner.py:1407-1458`. Fix: Only exclude self-mail that carries our own digest/brand markers; treat other self-forwards as "capture this."
- **18. One AI miss can silence a whole sender for 90 days.** Two off-topic emails from a domain lock it to "skip"; a later real schedule change is dropped pre-AI. Recoverable: No. `smart_scanner.py:1648-1675, 1262-1267`. Fix: Reset the skip streak on any positive verdict; never skip a domain ever classified kid-related.
- **19. High-volume inboxes truncate the oldest in-window mail.** The fetch is hard-capped at 400 messages newest-first, so on a week-long recap a Monday camp email can fall off the tail unseen. Recoverable: No. `smart_scanner.py:1460-1493`. Fix: Paginate oldest-first or raise the cap for long-window scans; log truncation.
- **20. Paired-household dedup collapses two different kids' same-subject emails into one.** A portal sending "Your child's weekly update" for Mia and for Leo collapses to one (a dead date-key bug); Leo's update vanishes. Only affects paired households today. Recoverable: No. `claude_parser.py:87-88`; `smart_scanner.py:1519-1523`. Fix: Read the real date field; include body/snippet in the dedup key.
- **21. Reminder-style invites with no in-body date emit nothing.** "Reminder: see you Sunday!" with the date behind a link produces no event and no breadcrumb (first-time invites at least emit an RSVP action). Recoverable: No. `claude_parser.py:1167-1169, 1443-1449`. Fix: Emit a dateless "confirm RSVP" action for reminders too.
- **22. A real event deep in a long newsletter can be dropped by the fact-check pass.** The verifier only sees the first 6000 characters; a "Last Day of School — June 10" line at character 9000 gets a "can't find it" verdict and is dropped. Recoverable: No. `claude_parser.py:4074, 4117-4120`. Fix: Give the verifier the relevant chunk, or skip verification for newsletter-pass events.
- **23. A confirmed booking is dropped if its sender string contains a denylisted substring.** A venue routing through a subdomain containing "compass.com" (a real-estate denylist entry) loses the confirmed party event. Recoverable: No. `claude_parser.py:3857-3864`. Fix: Match full domains, not substrings; route to the recoverable footer.
- **24. A "bring water bottles" to-do is dropped when its words appear inside a same-email event's description.** The event renders but the explicit instruction can vanish if the event's one-line subtitle doesn't echo it. Recoverable: No. `digest_sender.py:5714-5809`. Fix: Match against the event title only, not title+description.
- **25. Events more than 30 days out are dropped with no "+N more" signpost.** A camp running 34 days out shows no dated event, so a parent may assume nothing's scheduled. Recoverable: Partly (it reappears once inside 30 days; lives in /history, which 61% of users never visit). `digest_sender.py:4791-4806`. Fix: Surface a "+N more on your timeline" link; don't trim a multi-day range whose end is within horizon.
- **26. 3+ "Family" events from one email collapse to the soonest.** A PTA email listing several real family events keeps only the first; the rest disappear from Coming Up (they stay in the DB but the digest is read-only). Recoverable: Partly. `main.py:2253-2285`. Fix: Only collapse true near-duplicates/series, or show an expander.
- **27. Open dateless to-dos age out and are deleted at 30 days; just-passed deadlines get zero grace.** A rolling "sign up for fall after-school" is purged at day 31 though enrollment is still open; a "pay camp deposit by Jun 1" vanishes Jun 2 though it can still be paid late. Recoverable: No. `database.py:4848-4850, 4917-4919, 8254-8264`. Fix: Add a 3–7 day overdue grace; lengthen undated retention or require an explicit dismiss before purge.
- **28. QC "merge" drops are not recoverable; QC "vague" restores don't stick.** When the quality-check pass is enabled (off by default, 3-email allowlist), a wrongly-merged distinct item has no footer link, and tapping "Add" on a wrongly-dropped item has no durable effect — the same deterministic check re-drops it next time. code_ref: `qc_quality_review.py:163-168`; `digest_sender.py:8536-8539`. Fix: Make QC drops durable (real hidden flag) and honor the user's restore so it's never re-suppressed.
- **29. QC item-identity collision drops two real items on one decision.** Two same-day "Pizza Lunch" rows for one kid (cafeteria day + PTA fundraiser deadline) hash identically, so one merge/drop removes both. Off by default. code_ref: `qc_quality_review.py:65-73, 127-129, 148-149`. Fix: Include the source email in the item identity; treat dismissed-titles as advisory, not "never resurface."

## Recommended fix order

Assuming **Paperless-Post-as-event** and the **camp linked-PDF** ingestion are already queued first, ship in this order — each step closes the largest silent-loss surface remaining:

1. **Re-route the scanner's marketing-sender block below the positive tiers (Finding 1).** Biggest single bucket of permanent loss: every camp/school/PTA on a `.com` mass-mail address. One change protects the core product content.
2. **Render undated to-dos in v3 (Findings 2, 16).** Add the undated bucket; this is all-users, all the time, and is the exact failure (missed party RSVPs) the product exists to prevent. Pair it with re-enabling the durable "still open" surface.
3. **Re-enable durable resurfacing of open deadline-bound to-dos (Finding 3).** Permission slips/RSVPs must keep showing until handled or past due — the highest-value recall gap.
4. **Stop excluding Gmail "Social" / carve out invite senders (Finding 5).** Unblocks every Evite/Paperless Post/Partiful invite at the fetch layer; directly compounds with steps 1–2.
5. **Fix the dismiss over-reach: scope by kid + recency + sender, route drops to the footer (Findings 4, 15).** Stops dismissing one thing from silently burying unrelated future events and cross-type items.
6. **Timezone fix for to-do deadlines (Finding 7).** Small, surgical, protects same-day urgency for every west-of-UTC parent.
7. **Stop deleting forwarded/quoted school content + honor self-forwards (Findings 6, 17).** Restores the "forward it to capture it" workflow we explicitly support.
8. **Tighten the dedup family (Findings 8, 9, 10, 24) and persist dateless events with a home (Finding 13).** Require similarity/date matches before collapsing; give undated events a durable render slot.
9. **Name-resolver and grade-guard at load time, both routed to the footer (Findings 12, 14).** Stop dropping a kid's own events on stale-name / mis-grade conditions.
10. **Cap, horizon, and overflow signposts (Findings 11, 25, 26) + retention/grace (Finding 27).** Render "+N more" in v3, add overdue grace, lengthen undated retention.
11. **Before turning on the QC quality-check pass, fix its non-recoverable drops and identity collisions (Findings 28, 29).** Do not enable QC for more users until merge drops are footer-recoverable and restores stick.
12. **Long-window scan robustness (Findings 18, 19, 20, 22).** Skip-streak reset, oldest-first pagination / higher cap with truncation logging, real dedup date key, chunk-aware verification — lower-frequency, ship as hardening once the above lands.