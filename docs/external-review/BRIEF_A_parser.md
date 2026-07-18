# External review — Brief A: parser / extraction

*Paste this whole file into the model. Source excerpts are curated from the real
`claude_parser.py` and `date_provenance.py` as of commit `6718462` (2026-07-18).
Line numbers cite that commit. Examples use placeholder families — no real names.*

---

## 1. Product context (read first)

DailyNest is a daily email digest for parents of school-age kids (grades pre-K
through 8). It connects to a parent's Gmail, finds school / camp / activity
emails, and uses an LLM to extract three things per email: **events** (dated
things — field trips, picture day, back-to-school night), **action items**
(things the parent must DO — sign a form, RSVP, pay a fee), and **schedule
changes** (early dismissal, closures). It sends one clean digest a day.

~46 families use it today. The single most important window of the year is the
**first two weeks of September**: every school sends, in a burst, phase-in
schedules, supply lists, forms, teacher assignments, class lists, after-school
signups, picture day, and PTA onboarding — often from schools a kid has never
attended before, for a grade the kid didn't have last week. What we miss in
September, we miss for 46 families at once, in their first impression of the
school year.

**The two cardinal sins, in priority order:**

1. **A wrong date.** An event shown on the wrong day is worse than a missing
   event — the parent trusts it, plans around it, and misses the real thing. The
   system is built to *abstain* (show an event as undated, in a "Date to confirm"
   section) rather than ever show a guessed date.
2. **A silent drop.** A school email the parent never sees, with no recovery
   surface. The digest has a recoverable "We hid the following items…" footer for
   anything hidden *after* extraction; but an email that extracts to **nothing**
   (zero events, zero actions) simply vanishes with no footer entry.

Your job is to find the September email shapes that trigger sin #1 or sin #2 in
the parser.

---

## 2. Your mandate (adversarial)

You are a hostile reviewer. Assume the code is wrong until proven right. Your
deliverable is: **what will break when the September mail arrives.**

- Enumerate the concrete September email *shapes* that yield **zero extractions**
  or **wrong extractions** from the rules below.
- Find every place a date can be **minted that isn't anchored** in the source —
  a date that appears in the output but is neither stated in the email nor
  derivable from an explicit relative phrase + the email's send date.
- For **every** finding, give a **reproduction email shape**: a minimal fake
  email (sender, subject, body sketch, send-date) that triggers it. A finding
  without a reproduction is not actionable.
- Rank by severity using the rubric in §6.

Do **not** propose rewrites or new architectures. Find defects and prove them.

---

## 3. How the parser is structured (the map)

Emails are scanned by a first-pass classifier (out of scope for this brief), then
the survivors go to `parse_emails(emails)` which:

1. Batches emails (up to ~10 per LLM call) and runs a **main extraction pass**
   with the big prompt (rules 1–7, 2a–2m below). The batch response is one JSON
   blob with all emails' events/actions.
2. Runs a **completeness pass** (`_extract_completeness_items`) on any email that
   "looks multi-item" — a focused re-extraction that exhaustively pulls every
   dated bullet, resolving relative dates.
3. Runs deterministic **recovery backstops** (party invites, camp guides, camp
   dates) that can *synthesize* events.
4. Runs a **post-extraction validator pipeline** (~15 ordered steps) that routes
   attribution, filters past dates, and — critically — runs
   `date_provenance.strip_guessed_dates`, which nulls any date not grounded in the
   source (event becomes undated, never wrong-dated).
5. Dedups and persists.

The rules below are the *prompt text* the main pass sees. The provenance guard in
§5 is the deterministic net beneath the prompt.

---

## 4. The extraction rules (curated prompt text)

These are the load-bearing rules from the main-pass prompt
(`claude_parser.py:5236–5580`). Read them as instructions to an LLM.

> **2. EXPLICIT DATES ALWAYS WIN OVER RELATIVE PHRASES.** If an email contains an
> explicit "Month Day" date, THAT is the only date for that event. If the SAME
> email also contains "this Sunday", it refers to the SAME explicit date — do NOT
> create a second event. Only convert relative phrases to dates when there is NO
> explicit date anywhere.

> **2a. RELATIVE DATES ARE ANCHORED TO THE EMAIL'S SEND DATE — NOT TO TODAY.**
> Each email has a "Date:" header. "tomorrow"/"this Saturday"/"next week" are
> computed relative to the EMAIL'S SEND DATE. TODAY'S DATE is ONLY for filtering
> past events; it is NOT the anchor. Also: never carry "today"/"tomorrow"/
> "tonight" into the output *text* — rewrite to the absolute form ("tomorrow" →
> "Friday, Jul 17"), because the digest is read a day+ later.

> **2c. WEEKDAY SANITY CHECK.** Before finalizing each date, verify the weekday
> name in the email matches the computed date. If "Saturday party" computes to a
> Sunday, recompute or skip.

> **2d. NEVER FALL BACK TO TODAY'S DATE OR THE EMAIL'S SEND DATE FOR A NEW
> EVENT.** If you can't find an explicit Month Day for when an event takes place,
> DO NOT create an event with a guessed date. Skip it or surface as an action.

> **2e. CAPTURE TIME-OF-DAY ON DEADLINES.** "Monday morning" → 09:00,
> "afternoon" → 14:00, "evening"/"dinner" → 18:00, "night" → 20:00, "EOD" →
> 17:00. Format "YYYY-MM-DD HH:MM" when a time word is present.

> **2e-EVENTS. CAPTURE THE EVENT START TIME.** When an event states any clock
> time ("2:00 PM", "doors at 6", "from 3:30–4:20"), the event's `date` MUST
> include it. A date-only event can't be time-filtered, so a 2pm party still
> shows as "upcoming" in a 7pm digest. For a time RANGE, use the START.

> **2f. ALL DEADLINES MUST BE IN THE FUTURE OR TODAY.** A past computed deadline
> means you computed it wrong — re-derive or skip.

> **2g. CANCELLATION / POSTPONEMENT / RESCHEDULE — DO NOT EMIT A GHOST EVENT.**
> When the email says an event is cancelled / postponed / rescheduled / "moved
> to", the original event at the original date is DEAD. CASE A (cancelled, no new
> date) → emit a `schedule_changes` closure entry, NO event. CASE B (replacement
> date in same email) → ONE event at the NEW date only. CASE C (postponed
> indefinitely) → same as A. Do NOT also emit an action item restating a
> cancellation.

> **2h. MULTI-DAY / DATE-RANGE EVENTS — ONE EVENT WITH end_date.** A contiguous
> span (Spirit Week, Spring Break, multi-day camp) = EXACTLY ONE event with
> `date`=start, `end_date`=end. Do NOT split into N daily events.
> **CROSS-MONTH RANGE — ABSTAIN, NEVER GUESS THE END.** Resolve each endpoint
> independently and ONLY from what the source states:
> - Both endpoints name a month (or unambiguous same-month compact where end day >
>   start day) → set end_date. ("June 25 – August 14", "April 6-10", "July 7-11".)
> - End is a bare day SMALLER than start with NO month ("June 25 - 14") → emit the
>   START only, end_date null. Do NOT assume the next month.
> - End is a bare MONTH with NO day ("June 25 - August") → START only, end_date
>   null. Never invent a day.
> - Never emit an end_date earlier than the start.
> Always still emit the start event; abstention only ever removes an ambiguous
> end_date.

> **2i. INVITATION-SERVICE EMAILS (Paperless Post / Evite / Greenvelope /
> Partiful / Punchbowl).** Two-step:
> **STEP 1 (ALWAYS FIRST) — IS THERE A DATE IN THE BODY?** Look for: (a) a
> "** When" block with an abbreviated date ("Sat. May. 30"); (b) schema.org
> JSON-LD `"startDate"`; (c) a "When:"/"Date:" line; (d) prose "…on May 31st";
> (e) any "Saturday, May 30" formulation. If ANY present → extract a real event
> with that date. Description carries LOGISTICS ONLY (address, what to bring, RSVP
> deadline); OMIT the host's casual message.
> **STEP 2 (FALLBACK, only if STEP 1 found nothing)** — no date anywhere → emit
> an ACTION ITEM "Open <service> invitation to RSVP for <title>", urgency medium,
> deadline null. Never a guessed-date event.

> **2j. REMINDER / RSVP-FOLLOWUP / CONFIRMATION / UPDATE / CLARIFICATION.**
> Same STEP 1 date-in-body check as 2i (the follow-up subject shape is NOT a
> reason to skip). "Reminder to RSVP" → emit EVENT + the RSVP action. "You are
> confirmed" / "Update:" / "Clarification:" → EVENT only. **STEP 2 (no date in
> body) → skip entirely.** Do NOT emit an event from "this Sunday" in a reminder;
> the original invite is the source of truth.

> **7. NEWSLETTERS WITH MULTIPLE EVENTS.** School/activity newsletters list
> several dates in a "Reminders"/"Upcoming" section. EXTRACT EVERY DATED BULLET as
> its own event, even 5–10 of them. Do not stop after the first few.

### The flagged rules (2k, 2l, 2m) — camp + multi-date

Three rules are appended to the prompt *only when their env flag is on*. Their
flag state matters to your review:

- **2k CAMP MILESTONE / SPECIAL DAYS** (`claude_parser.py:788–833`, gated by
  `CAMP_MILESTONE_PROMPT`, and only emitted when date-provenance is on for the
  user). Extracts first day / visiting day / last day as milestone events, but the
  title MUST name the camp, and provenance strips any date not verbatim in the
  source. **The coupling is deliberate: the rule can only ship where the
  provenance net catches its fabrications** (`:752–770`).
- **2l CAMP RECAP / NEWSLETTER — ACTION-REQUIRED ONLY** (`:840–911`, gated by
  `CAMP_ACTION_REQUIRED_EXTRACTION`). From a camp recap, extract ONLY what a
  parent must act on; a deterministic backstop hides staff-recognition content.
- **2m MULTI-DATE LISTS — ONE EVENT PER FUTURE DATE, NO INVENTED ORDINALS**
  (`:876–911`, gated by `MULTI_DATE_LIST_EXTRACTION`, **default OFF**). Handles
  "Fall soccer: Sept 9, 16, 23, 30" — N separate dates under one heading. Distinct
  from 2h (a contiguous *range*). **Known anchor bug when 2m is off:** the main
  pass produces ONE event dated to the LAST date in the list, with an invented
  "#1" ordinal, and the middle occurrences vanish (`:740–747`).

**Flag reality as of this commit** (verify against these, don't assume): the
Track-1 audit reported `MULTI_DATE_LIST_EXTRACTION` was validated and turned ON in
prod, and `DATE_PROVENANCE_ENABLED` is on for an established cohort with a fleet
ramp available. Treat 2m as ON, provenance as cohort-on, when reasoning about what
ships — but flag any place where the *safety* depends on a flag being set.

---

## 5. The date-provenance guard (the deterministic net)

This is the whole of the anchoring logic — the net beneath the prompt. It nulls
any freshly-parsed event date that isn't grounded in the source. Source:
`date_provenance.py`.

```python
PROXIMITY_DAYS = 10

def date_in_source(event_iso, email_iso, text, proximity_days=PROXIMITY_DAYS):
    """True iff the event's date is plausibly grounded in the source email text.
    Returns True (don't strip) when there's nothing to check or we can't reason —
    legitimate dates are never lost; only clearly-fabricated dates return False."""
    ed = _parse(event_iso)
    if ed is None:
        return True                         # no date to validate
    t = (text or '').lower()
    if _explicit_date_present(ed, t):       # "June 12" / "6/12" / "2026-06-12" in text
        return True
    md = _parse(email_iso)
    if md is None:
        return True                         # can't gauge proximity -> don't strip
    if abs((ed - md).days) <= proximity_days:
        # A relative/weekday reference near the email date could resolve to it.
        weekday = ed.strftime('%A').lower()
        if re.search(r'\b' + weekday + r'\b', t):
            return True
        if any(tok in t for tok in _RELATIVE_TOKENS):   # today/tomorrow/this week...
            return True
    return False
```

`strip_guessed_dates(parsed_data, emails)` (`:138–231`) walks every event, folds
**subject + body** into the grounding haystack, and if `date_in_source` is False,
sets `date=''`, `all_day=True`, `_date_stripped=True`. Key carve-outs — events
that **skip** the guard entirely (their dates are trusted from elsewhere):

```python
if ev.get('_extracted_via') in ('completeness_pass', 'newsletter_pass') \
        or ev.get('_promoted_from_todo') \
        or ev.get('_recovered_from') \
        or ev.get('_theme_day_date_recovered'):
    continue   # trusted: date came from a resolving pass or fetched guide content
```

It also grounds `end_date` narrowly (task #30): an end in a *different* month/year
than the start, or *before* the start, that isn't explicitly present, is stripped;
a same-month compact tail ("April 6-10", end "10") is always kept.

A second guard, `demote_implausible_session_dates` (`:285–348`, gated by
`SESSION_START_WEEKEND_ABSTAIN`, **default OFF**): a session/camp-START event
dated on a **weekend** is demoted to undated unless the source explicitly places
the start on that weekend day. Anchor: "Camp late July/August session" mis-dated
to a Saturday.

### The truncation logic (where dates can be lost silently)

Long bodies are middle-truncated before the main pass
(`claude_parser.py:6535–6560`):

```python
_is_camp_aug = ('--- LINKED CAMP CONTENT' in body or _has_attachment_text(body))
_cap = getattr(self, 'max_camp_body_length', 30000) if _is_camp_aug else self.max_body_length  # 12000
if len(body) > _cap:
    head_budget = int(_cap * 0.4)
    tail_budget = _cap - head_budget - 64
    body = body[:head_budget] + "\n... [middle truncated; tail preserved] ...\n" + body[-tail_budget:]
```

So a body over 12k that is *not* a linked-camp-guide and carries no
attachment-marker keeps only head 40% + tail — **the middle is cut**. The
newsletter chunked second pass (`_looks_like_newsletter`, `:4512–4519`) is the
rescue for date-dense bodies; a fix (task #220) extended its detector to numeric
`M/D` forms. Verify whether the middle-cut still loses dates for tabular or
prose-heavy calendars that don't trip the newsletter detector.

### The batch transport (where a whole batch can zero out)

The main pass parses up to ~10 emails in one call. On a JSON parse failure the
batch is caught and its ids recorded (`claude_parser.py:3405–3410, 5998–6001`);
task #211 added a `max_tokens` split-retry and wired `_dropped_email_ids` to
delete those `processed_emails` rows so the next scan re-parses. Verify the
retry actually covers the "response truncated at `max_tokens=12000` → invalid
JSON for all 10 emails" path, and that a batch that *parses* but is *incomplete*
(model stopped emitting some emails' objects without a hard JSON error) is
detected.

---

## 6. Severity rubric (rank every finding by this)

- **CRITICAL** — a September school email produces a **wrong date** shown
  confidently to the parent, OR a **silent drop** (zero extraction, no footer/
  recovery surface) of a whole class of school mail.
- **MAJOR** — a silent drop or wrong-date that is bounded (one email shape, or one
  family shape) but has no recovery surface; or a correct item rendered so wrongly
  it misleads.
- **MINOR** — a miss that degrades quality but the parent can still recover from
  (item is undated-but-visible, or duplicated, or mis-titled).
- **NIT** — cosmetic / copy.

---

## 7. The specific questions

Answer each with concrete reproduction email shapes.

1. **Zero-extraction shapes.** What September email shapes yield **zero** events
   and zero actions? Consider: multi-kid class-list emails ("Room 202: [20 names]");
   PDF-only or portal-link-only schedules where the body is "see attached" / "log
   in to view"; HTML-table week-grid calendars; a batch of 10 heavy newsletters
   that overruns `max_tokens`.
2. **Wrong-date shapes.** Where does a date get **minted that isn't anchored**?
   Walk the carve-outs in §5 (`completeness_pass` / `newsletter_pass` /
   `_recovered_from` / `_promoted_from_todo` skip the provenance guard entirely).
   Can a resolving pass resolve a relative date *wrong* and then bypass the net
   that would have caught it? Can `PROXIMITY_DAYS=10` let a genuinely-fabricated
   date within 10 days of the send date survive because a stray weekday word
   appears in a long body?
3. **Rule interactions.** Where do two rules disagree? E.g. 2h (contiguous range)
   vs 2m (N separate dates) vs 7 (every bullet its own event) — what phrasing is
   ambiguous between them? Does 2g (cancellation) correctly suppress a
   *rescheduled* event that a recovery backstop then re-synthesizes?
4. **Truncation.** For each of: a 6-page tabular PDF calendar, a 15-event
   prose "Important Dates 2026-27" letter, and a batch of long newsletters — does
   any mid-document date get cut by the 12k middle-truncation before the
   chunked pass can see it? Is the newsletter detector's date regex complete for
   September formats (numeric `9/12`, `Sept.`, "12 September", weekday-prefixed)?
5. **Camp/September overlap.** The camp rules (2k/2l) are September-adjacent
   (many camps run into September; fall enrichment mimics camp shapes). Where does
   a *school* email get mishandled because it looks camp-shaped, or a camp email
   mint a date the provenance guard's camp carve-out (`_recovered_from`) lets
   through unchecked?
6. **Flag-dependent safety.** Which correct behaviors depend on a flag being ON
   (`MULTI_DATE_LIST_EXTRACTION`, `DATE_PROVENANCE_ENABLED`,
   `SESSION_START_WEEKEND_ABSTAIN`)? For each, state what breaks if that flag is
   OFF in prod during September.

---

## 8. Required output format

Return **one ranked table**, most severe first:

| # | Severity | Rule / location | September email shape (reproduction) | What breaks (wrong date / silent drop / other) | Fix direction (one line) |
|---|----------|-----------------|--------------------------------------|-----------------------------------------------|--------------------------|

Then, below the table:

- **Reproduction appendix** — for the top 5 findings, a full fake email (From,
  Subject, Date header, 3–8 line body sketch) that a test could be built from. Use
  placeholder families only (e.g. "Family A", "Kid 1 (rising 3rd grade)", school
  "PS 9" / "The Anderson School").
- **One-paragraph "what I'd fix first before Sep 2"** — your single highest-value
  recommendation.

Keep the whole response focused on *reproducible* defects. No architecture essays.
