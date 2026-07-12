# To-Do Surface Cleanup Brief — pre-launch polish (2026-07-11)

You are the execution session for cleaning up the TODO_SURFACE "Ongoing" list
before its fleet debut. Read CLAUDE.md first and obey it: default-OFF flags read
at call time, recoverable operations only, dry-run gates, tests for everything,
Notion Production Log after every main push, NEVER git push 6:30-8:30 am/pm ET.
The advisor hub (Fable session) owns product decisions; surface anything
ambiguous to Alix rather than deciding.

## State as of 2026-07-11 afternoon

- TODO_SURFACE=1 is LIVE in Render (fleet). The founder may set it to 0 while
  cleanup runs; check before assuming. The Ongoing render section shows undated
  action_items with parent_actionable=1, cap 12, priority-sorted
  (digest_sender.py ~17240).
- fe0c86f fixed the durable re-load so stored undated pa=1 rows resurface
  (main.py ~2124). &force_todo_surface=1 on /admin/send-digest previews any
  user without the fleet flag.
- JUDGE_ACTIONABLE_FLOOR shipped dark (85e34f7 + 29b9c70): judge_relevance may
  not drop pa=1 ACTIONS when flipped. NOT flipped yet — founder flips it
  together with the launch. Until then every send can erode lists (observed
  live on zrousou 2026-07-11).
- The full preview of what every user's list holds:
  251 to-dos / 43 users, saved by the hub session. Founder verdict: "pretty
  decent," three noise classes to fix (below). Regenerate with:
  SELECT u.email, a.task, a.child_name FROM action_items a JOIN users u ON
  u.id=a.user_id WHERE a.parent_actionable=1 AND (a.deadline IS NULL OR
  a.deadline='') AND a.dismissed_at IS NULL AND a.done=0 AND a.hidden_at IS
  NULL AND u.is_active=1 AND date(substr(a.created_at,1,10)) >=
  date('now','-30 days') ORDER BY u.email;

## The three noise classes (founder-confirmed, fix the CLASS)

1. UNDATED NEAR-DUPLICATES. Anchor: blairfrosenberg has "Check Ramapo Camp
   portal for new message" FOUR times in wording variants; erica.s.cohn has the
   emergency-contact form and dismissal form twice each; jessanfang has "True
   Westchester Week 2 tryouts" twice. add_action_item's Stage-2 fuzzy dedup
   (40% word overlap + same deadline date) misses undated variants because
   NULL deadlines and re-worded tasks defeat the key. Build: (a) a stricter
   dedup pass for undated to-dos at ADD time (normalize: lowercase, strip
   punctuation, drop stopwords; consider same-source-sender + high token
   overlap); (b) a one-shot retroactive collapse for existing rows —
   RECOVERABLE (hide the losers with reason 'duplicate_todo', keep the newest),
   dry-run first, per the house rules. Fleet dry-run count goes to Alix before
   execute if > 120 rows.

2. MIS-TAGGED FYIs (should be parent_actionable=0). Anchor: "View Millie's new
   Mohawk Day Camp photo", "Review Jasper's tagged photos", "Watch the spring
   performance video" — pure consumption, the PARENT_ACTIONABLE_RUBRIC
   (todo_promotion.py) already says these are 0, the tagger missed. Build a
   deterministic post-tag veto: task starts with / contains view|watch|review
   photos|see photos|check .* photos|watch .* video etc. -> force pa=0
   (regex list, tests, conservative: only unambiguous consumption verbs +
   media nouns). Retroactive: UPDATE those rows' parent_actionable to 0 via a
   dry-run-gated admin endpoint (they stay visible in timeline, just not in
   Ongoing).

3. RULES-ARE-NOT-TASKS. Anchor: "No stuffed animals or toys to Junior Camp",
   "Do not send child to Rolling Hills Day Camp wearing a smart watch", and one
   broken title "First Day of Horace mann". A prohibition/etiquette line is
   guidance, not a to-do. Deterministic veto: leading "No " / "Do not" /
   "Don't" / "Never" patterns -> pa=0. The broken-title class ("First Day of
   X" as an ACTION) -> pa=0 (it's an event echo). Same retroactive endpoint as
   class 2.

## Also in scope (founder-approved level-ups, build behind default-OFF flags)

4. "Did it" completion button on Ongoing rows. The /done/<id> route exists;
   the old coral "Mark done" chip pattern exists (digest_sender.py ~3068,
   removed from rows 2026-05-12 for zero clicks PRE-to-do-surface). Bring it
   back on ONGOING rows only, as the PRIMARY affordance (min 44px touch
   target). Exact label + visual treatment come from the design-refresh brief
   (DESIGN_REFRESH_BRIEF.md) — coordinate, don't invent. Done must feed the
   LUP positive signal path the same way calendar-add does (see
   memory/lup docs + log_engagement_event 'calendar_added' precedent; add
   'marked_done').
5. RSVP-to-event linking (soft dates). Parser already emits
   related_event_title. On render: an undated RSVP to-do whose linked event
   has a date shows "party is Jul 19" and sorts by that date; when the event
   date passes, auto-hide the to-do (recoverable, reason 'expired_rsvp').
   Flag: TODO_SOFT_DATES.
6. Dismiss->Hide label rename (founder decision 2026-07-11): the user-facing
   link text "Dismiss" becomes "Hide" EVERYWHERE a customer sees it (digest
   rows, dashboard, confirmation pages). Label only — dismissed_at plumbing,
   LUP semantics, and internal naming unchanged. Grep for user-visible
   'Dismiss' strings; do not touch code identifiers.

## FOUNDER-ORDERED ADDITIONS (2026-07-12, from her first real 'On your list' review — these gate ANY ramp beyond the 3-account test)

7. EXPIRE PAST-EVENT TO-DOS. "RSVP for Sophia's 7th Birthday Party" and
   "Arrange for Aaron to take Jack to Benny's party" rendered after the
   parties passed. Undated to-dos whose moment has passed must leave the
   list: (a) if related_event_title links to a dated event, auto-hide
   (recoverable, reason 'expired_rsvp') once that event's date passes —
   this is the TODO_SOFT_DATES item 5, now founder-ordered; (b) fallback
   for unlinked rows: an explicit date INSIDE the task text (or its source
   event extraction) that is past -> same expiry. Never touch dated rows
   (get_open_action_items already floors those).
8. ADMIN-RESIDUE VETO. "Review and accept required policies", "Verify
   parental consent for NBA 2K account access" — administrative
   acknowledgments are pa=0 (deterministic veto patterns: accept/review
   required policies, verify/give parental consent, accept terms,
   acknowledge handbook UNLESS a deadline or money attaches). Founder:
   "my worst nightmare is a parent seeing this list the first time and
   it's too noisy" — bias harder toward quiet for the undated surface;
   a wrongly-vetoed row still lives in the timeline.
9. EVENT-DERIVABLE TO-DOS FOLD. "Pack themed outfit for Lucie for each
   Ramapo Camp Theme Day" duplicates the theme-day EVENTS above it and
   will get redundant fast. Rule: an undated prepare-for-X to-do whose X
   already renders as one or more dated events for the same kid(s) is
   suppressed (recoverable hide, reason 'derivable_from_events'); its
   substance belongs on the event rows (V1.5 prep-notes). Also
   investigate its Lucie-only attribution when both kids attend Ramapo —
   check the source email before assuming a rule fix.

## Explicitly OUT of scope
- The design refresh variant (separate brief, separate session).
- Auto-clear-from-inbox (design it later; big win, needs its own spec).
- The judge floor flip, TODO_SURFACE flip, or any env change (founder-only).
- The Evite/invitation-service family-noise exemption (quality session's list).
- Anything touching users/billing/auth.

## Verification bar
- Tests for every veto pattern (positive + negative cases).
- Dry-run outputs saved for both retro passes; execute only 10:00-16:00 or
  21:00-23:00 ET; Notion row per executed step.
- After cleanup: regenerate the founder preview (the SELECT above) and give
  Alix the before/after counts per class. The launch gate is her reviewing
  that list again.
