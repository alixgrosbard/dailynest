# The recurring slot ("Mondays at 3:30pm") — what modelling it actually costs

Follow-up brief from FIX #4 of the September class audit (2026-07-29).
Deliverable (3) of that task: **assess, do not build.** Nothing in this
document has been implemented. It exists so the architect can decide with the
real cost in front of her instead of re-deriving it next session (ledger cause
#4: decisions that don't survive session boundaries).

Companion: `docs/qa/SEPTEMBER_CLASS_PREAUDIT_2026-07-29.md` GAP 4a, which named
this gap from code reading. This brief prices it.

## The founder's need, stated exactly

> "Ballet starts Oct 6, Mondays at 3:30pm."

One activity email carries THREE facts: a sign-up **deadline**, a season
**start**, and a **recurring weekly slot**. The audit's `activity_signup`
scorer treats all three as demanded, and the founder's checklist treats the
third as a first-class need — it is the fact she plans the week around.

## What ships today (measured, 2026-07-29 corpus run)

`activity_signup` scored **0% EXTRACTED_FULL**. No email in the corpus produced
a recurring slot. Not "produced a wrong one" — produced none.

## What exists in the code

- **Schema.** `pending_events` (database.py:751-765 plus the inline column
  adds) has `start_time`, `end_time`, `all_day`. There is no `rrule`,
  `recurrence`, `series_id`, `until`, or `byday` column, and nothing
  equivalent on `action_items`.
- **Prompt.** Before this session, rule 4 was one narrowing line: *"For
  'weekly' or 'recurring' mentions from official providers: only create ONE
  event for the next upcoming occurrence."* One occurrence, then silence.
- **Entities.** `entities` accepts `type: "activity"` ("ongoing recurring
  practices/clubs/lessons") and `type: "season_period"`, which persist into
  `kid_profiles.current_activities`. That records THAT ballet exists. It does
  not record WHEN.

Net: the weekly slot has no home. It survives only if the model happens to put
it in a description, and after the start date passes nothing regenerates the
next occurrence.

## The interim shipped in FIX #4 (NOT recurrence)

`SEASON_START_EXTRACTION` (default OFF) rewrites rule 4 to (a) emit the stated
program START as an event and (b) copy the recurring slot phrase **verbatim
into that start event's `description`**.

Be precise about what that is and isn't:

- It IS: the slot stops being silently dropped, and both the digest and the
  audit's slot check read the description, so the fact reaches the parent once.
- It is NOT: recurrence. There is still exactly one row. Week two of ballet
  does not exist anywhere in the system. On Oct 7 the parent has nothing.

Do not let the interim be mistaken for the fix — that mistake is how the
scoreboard starts reading better than reality (ledger M6/M7).

## Three candidate designs, honestly priced

### Option A — carry the slot as text (SHIPPED, dark)

The interim above. Cost: two prompt lines. Buys: the fact is visible once, and
`activity_signup` can reach EXTRACTED_FULL. Buys nothing structural.

### Option B — store the rule, expand at read time

Add `recurrence_rule` (an RFC-5545 RRULE string) + `recurrence_until` to
`pending_events`, inline in `database.py:_init_db` per house convention. The
parser emits the rule only when the source states it. Nothing is materialized;
the read paths expand the rule into occurrences inside the requested window.

What has to change, each one a real seam:

1. **Parser.** New schema field + a rule that maps stated cadence to an RRULE
   and NEVER invents one. This is where the danger sits (see the provenance
   section below).
2. **Every read path.** `get_week_ahead_events` (database.py:6526) is a raw
   `SELECT * FROM pending_events` with a 60-day window and a dedupe on
   `(date[:10], normalized_title)`. An expander has to sit between the SELECT
   and that dedupe, or the dedupe silently collapses every occurrence of a
   series into one row — the failure would look exactly like the bug we are
   trying to fix. Same treatment needed for `_build_on_deck_items`
   (web_server.py), the kid timeline, and the digest bucketing in
   `digest_sender._v2_bucket_items`.
3. **Dedup.** Today's key is (date, normalized title). A second email about the
   same class ("reminder: ballet Mondays 3:30") re-mints a second series unless
   the key learns about series identity. Expanded occurrences also have no
   stable `event_id`, so anything keyed on `event_id` (dismiss, unhide,
   calendar add, LUP engagement logging) needs a synthetic occurrence id.
4. **Dismiss semantics — undefined and user-visible.** Does dismissing
   "Ballet 10/13" kill that Monday or all Mondays? Both answers are defensible;
   picking silently is how you lose trust. `filtered_items` and the LUP
   dismiss-learning pipeline both assume one row = one thing.
5. **Calendar add.** `confirm_event` (database.py:6615) writes one
   `calendar_event_id`. Google Calendar does support RRULE, so a real recurring
   event is possible, but "Add to calendar" would go from creating 1 event to
   creating 30 — a one-click action with a much bigger blast radius, and no
   undo path today.
6. **Grading.** `sim_september` and `september_class_audit` count extracted
   events. A series that expands to 30 rows changes every recall/precision
   number overnight and makes week-over-week comparison meaningless unless the
   graders learn to count series, not occurrences. Changing the metric and the
   behaviour in the same deploy is how you end up unable to tell which one
   moved the number.

### Option C — materialize N occurrences at extraction

Write 12 (or 30) real `pending_events` rows at parse time. Read paths need no
change, which is the entire appeal.

**Recommend against.** Every row after the first carries a date the source
email never stated. `date_provenance.strip_guessed_dates`
(date_provenance.py:151) exists specifically to null a date that is not
verbatim or derivable in its source, and `date_authority` exists to record
where a date came from. Materialized occurrences are, by construction, dates
we invented. That is the M7/M8 class — a hallucinated date is the one failure
mode worse than a miss — multiplied by twelve, and it would also flood the
60-day window, the dedupe, and the digest.

## Recommendation

1. **Keep Option A as the interim** and validate it on the next corpus run.
   The measurable question is narrow: does `activity_signup` slot coverage move
   off zero with `SEASON_START_EXTRACTION=1`? That is one number from an
   existing harness, no new machinery.
2. **Do not start Option B this cycle.** It is a data-model change touching
   parser, schema, four read paths, dedup, dismiss semantics, calendar add, and
   both graders. Per THE_PLAN's phasing that is Phase 3 work (post-95%,
   alongside the moat features), not a September patch. Starting it during the
   Aug 8 CA freeze run-up buys a half-migrated recurrence model, which is worse
   than none.
3. **Never Option C.** If someone proposes materialized occurrences, the
   answer is date provenance: we would be minting dates no email ever wrote.
4. **When Option B does start, sequence it as: dismiss semantics decision →
   schema → expander behind a default-OFF flag → graders → read paths.** The
   founder decision (dismiss one vs dismiss series) comes FIRST because it
   determines the id scheme, and re-deciding it after the id scheme exists
   means rewriting the id scheme.

## The open founder decision, isolated

> When a parent dismisses one occurrence of a recurring class, do they mean
> that day or the whole series?

Everything structural in Option B hangs off this. It is one question and it is
cheap to answer now and expensive to answer later.
