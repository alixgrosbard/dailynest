# Spec: Conflict heads-up + School calendar spine

**Date:** 2026-08-15. Founder go: "Let's try 1 and 5... Let's try it for me."
**Scope: founder account only.** Both features are Digest 2.0-native — they
ride `oneshot_digest.py` (prompt + Remember block), never the old pipeline.
No new scanner tier (moratorium), no promoter, no render-time content
mutation. Per house policy: default OFF, read at call time, OFF is
byte-identical, sunset condition stated at birth.

---

## Feature A — Conflict heads-up

**What the parent sees:** one line above the Today section when two
commitments collide: *"Heads up: Wednesday Sept 8 — Jack's baseball
(3:30) overlaps Lucie's gymnastics (3:30–4:30)."* Nothing renders on a
conflict-free day.

**Why this is nearly free:** the manual Hour 0 run on the founder's
inbox (2026-08-14) already caught the Sept 8 Wednesday-3:30
double-booking across both kids — the model does this when it sees the
whole picture. We are exposing a judgment it already makes, not building
a detector.

### How to code it

1. **Prompt** (`oneshot_digest.py`, the numbered rules block ~line 340):
   append one rule:
   > If two items on the same date have overlapping times — different
   > kids at different places, or one kid double-booked — report it in
   > a top-level `conflicts` array: `{date, time_window, summary,
   > children: [...]}`. `summary` is one plain sentence naming both
   > commitments and both times. Only report a genuine time overlap you
   > are confident about: same real-world event from two emails is NOT
   > a conflict, back-to-back is NOT a conflict, and two items where
   > either time is unknown is NOT a conflict. An empty or absent array
   > is the normal case.

2. **Schema:** `conflicts` is a new OPTIONAL top-level key in the parsed
   JSON, sibling to `events` / `action_items`. Missing/empty = render
   nothing. It is display-only — never persisted to `pending_events` /
   `action_items`, so shadows (persist=False) exercise it fully.

3. **Render** (`digest_sender.py`): new `_v2_conflict_callout(parsed)`
   emitted directly above the Today section, oneshot path only, flag on
   only. Style = the existing pullquote pattern (3px coral left rule +
   Fraunces italic, tokens from base.html — no new hex). One callout,
   multiple conflicts = multiple lines inside it. Plain-text variant
   gets a `HEADS UP:` line. No buttons on the callout (it references
   rows that render below with their own buttons).

4. **Deterministic guard — telemetry, NOT a writer.**
   `find_time_overlaps(events)`: pure function, same-date + parsed-time
   overlap + not `_titles_match`. Used in two places only: (a) tests;
   (b) after a run, if code finds an overlap the model didn't report,
   log `[conflict-shadow] model_missed=...` and emit one quality event.
   It never injects a line into the digest — "code does not edit content
   it disagrees with" includes additions. If the model keeps missing
   overlaps, we edit the prompt, per the plan.

5. **Flag:** `CONFLICT_HEADSUP_ENABLED`, default OFF, read at call time,
   gated to a founder-only frozenset with the existing
   `_narrow_allowlist` idiom (env may only narrow). OFF = byte-identical
   (pin with a test). **Sunset:** once ON 2 clean weeks with no false
   positive the founder objects to, fold the rule into the unconditional
   prompt and keep the renderer path; the flag deletes.

6. **Golden:** the Sept 8 Wednesday-3:30 case (two kids, overlapping
   activities) must produce exactly one conflict; a fixture with
   back-to-back items and a two-source twin must produce zero.

---

## Feature B — School calendar spine

**What the parent sees:** every no-school day, half day, PD day and
conference within the next **30 days** sits in the digest so childcare
can be planned (founder, 2026-08-15: "30 days notice for days off so
they can plan, not one week") — from the school's *published* calendar,
before any email mentions it.

**Goal is fleet coverage, not a founder toy** (founder, 2026-08-15:
"we should make sure we have the calendars for every customer's
schools"). Founder-only is the test phase, not the scope. Calendars are
therefore **school-scoped and shared** — one ECFS feed serves every ECFS
family — and the build includes a coverage ledger over every school in
`children.school`.

**The founder's live anchor:** ECFS email 2026-08-11 (kyle@ecfs.org,
"Summer Updates from ECFS", gmail id `19ff1241ab07208d`): the school
retired a server, ALL families must **resubscribe** to the calendar
feeds at `https://www.ecfs.org/family-portal/calendar/`. So the source
is **ICS subscription feeds, not a PDF** — machine-readable and
self-updating. Same email confirms first day of school: **Thursday
9/10**.

**Verified 2026-08-15 (web search; only the dev sandbox's egress is
blocked, prod can fetch freely): the ECFS calendar is PUBLIC.** The
short-calendar page (`/family-portal/calendar/short-calendar/`) is
indexed by search engines and lists the year's dates — first day
Thu 9/10, fall sports Aug 24, **Yom Kippur school closed Mon 9/21**
(first live golden beyond opening day). The events pages
(`/events/category/...`) are WordPress "The Events Calendar," which
exposes standard public ICS export feeds (`?ical=1` pattern). No login,
no founder action required to obtain the feed. The `needs_user` path
below stays for schools where this is not true.

### How to code it

1. **Tables** (inline migration in `database.py:_init_db()`, house
   pattern — `CREATE TABLE IF NOT EXISTS`, mirror in `database_pg`):

   **School-scoped, not user-scoped** — one feed serves every family at
   that school:

   ```
   school_calendars(id, school_key, school_name, feed_url, source,
                    status, last_fetched_at, last_error, created_at)
     -- school_key: normalized name or sender domain ('ecfs.org');
     --   UNIQUE. One row per school, shared across all its families.
     -- source: 'email_link' | 'web' | 'manual' | 'user_upload'
     -- status: 'active' | 'needs_user' | 'error'
   school_calendar_events(id, calendar_id, date, end_date, title,
                          kind, raw_uid,
                          UNIQUE(calendar_id, date, title))
     -- kind: 'no_school' | 'half_day' | 'break' | 'pd_day'
     --       | 'conference' | 'first_last_day' | 'event'
   ```

   User → calendar resolution at read time: normalize each of the
   user's `children.school` values (and the school sender-domain map
   where one exists) to a `school_key`; no join table in v1. A school
   name that resolves to no calendar row is exactly what the coverage
   ledger (below) surfaces.

2. **Module `school_calendar.py`:**
   - `fetch_ics(url)` — requests GET, 15s timeout, verify content looks
     like ICS (`BEGIN:VCALENDAR`). An HTML response = login wall →
     status `needs_user`, never parsed. Also accept `webcal://` (swap
     scheme to https).
   - `parse_ics(text)` — minimal VEVENT walker (DTSTART, DTEND, SUMMARY,
     UID; both `VALUE=DATE` and datetime forms; skip RRULE in v1 —
     school closure calendars are overwhelmingly single dated events).
     ~60 lines, **no new dependency**.
   - `classify(summary)` — keyword table → kind: no school / closed /
     holiday / recess / break → `no_school`; professional development /
     staff development / faculty → `pd_day`; half day / early dismissal /
     noon dismissal → `half_day`; parent-teacher / conferences →
     `conference`; first day / last day → `first_last_day`; else
     `event`. Table-driven so additions are data.
   - `refresh_for_user(db, user_id)` — for each `active` calendar with
     `last_fetched_at` older than 6 days: fetch, parse, upsert (the
     UNIQUE key makes it idempotent), stamp. **Every failure is
     non-fatal**: log, keep stored rows, set `last_error`. Called at the
     top of the user's digest run so the feed self-refreshes; a dead
     feed degrades to stale data, never a failed digest.

3. **Discovery, in order (founder-confirmed 2026-08-15: try the
   calendar directly, Google it if that fails, ask the user last):**
   - **(a) Email link scan** (the founder's case): admin endpoint
     `GET /admin/school-calendar/discover?key=...&school=KEY&days=90`
     — refetch recent messages from that school's sender domain across
     its families' accounts, regex bodies for `webcal://`, `.ics`, or
     an http(s) link within ±120 chars of "calendar"/"subscribe".
     Dry-run prints candidates; `&execute=1` stores the best candidate
     as `needs_user` until first successful fetch flips it `active`.
   - **(a2) Site probe:** given a school's domain, try the common
     public patterns before any human gets involved: the linked
     calendar page itself, WordPress The-Events-Calendar `?ical=1`
     export, Finalsite `calendar_ical`, a public Google Calendar
     `.../public/basic.ics`. First response that parses as ICS wins.
     ECFS resolves here — verified public.
   - **(b) Web-search concierge backfill — THE FLEET PATH, v1 not v2**
     (promoted per the founder's coverage directive). The distinct
     schools across all active users number in the dozens, not
     thousands: this is a one-time agent-assisted sweep, not product
     automation. Runbook: pull the coverage ledger (d), and for each
     uncovered school an agent session googles "«school» calendar,"
     finds the public feed or the published dates page, and calls the
     manual-set endpoint. A school with published dates but no feed
     gets its closure dates entered directly via
     `POST /admin/school-calendar/set-dates` (JSON list, same
     `school_calendar_events` rows, `source='web'`) — a feed is the
     preferred source, not a requirement. Budget: minutes per school,
     once per school year.
   - **(c) Manual set** (the guaranteed path):
     `GET /admin/school-calendar/set?key=...&school=KEY&url=...&execute=1`
     — validates by fetching once, prints the first 10 parsed dates
     for eyeball confirmation.
   - **(d) Coverage ledger:**
     `GET /admin/school-calendar/coverage?key=...` — every distinct
     normalized `children.school` across active users, with family
     count, resolved calendar row (or none), status, last fetch, and
     event count for the next 60 days. This is the "make sure we have
     every customer's school" instrument: the goal state is zero
     uncovered rows, and the ledger names each gap so the (b) sweep
     can close it. A weekly line in the founder QA email once the flag
     widens past the founder.
   - **(e) User upload — last resort, not step one. HOLD
     (founder, 2026-08-15).** Do not build a customer ask yet. Asking
     is right only after inbox + public + sweep have actually missed,
     and only then. `/upload` writes to `pending_events` (her pile),
     not `school_calendars` (the shared spine) — pointing her there
     would fill one digest and still leave every other family at that
     school uncovered. When this unblocks: ask once per *school* (not
     per user), never at the top of the digest, never "we couldn't
     find it," preview what she sends, do not auto-apply. Unblock
     when `coverage?sweep=1` has a real needs-human list and
     user-sent PDFs land on `school_calendars`.

4. **Injection — Remember block** (`oneshot_digest.py`, the MEMORY
   builder ~line 770), flag on only:

   ```
   SCHOOL CALENDAR (published by the school — authoritative for
   closures and school-day structure):
   - 2026-09-10: First day of school (ECFS) [first_last_day]
   - 2026-09-23: No school — Rosh Hashanah [no_school]
   ...
   ```

   Next **60** days, `no_school`/`half_day`/`pd_day`/`conference`/
   `first_last_day` kinds only (plain `event` rows stay out in v1 —
   the inbox already covers those, and this keeps the block small).

   **Notice policy — 30 days, standing (founder, 2026-08-15).** The
   companion prompt sentences: every no-school day, half day, PD day
   and conference within the next 30 days appears in Coming Up, every
   morning — these are childcare-planning dates, never noise to trim.
   One entering the 30-day window for the first time (absent from
   yesterday's sent briefing, which the model has) is called out as
   new ("Now 30 days out: no school Mon Sept 21 — Yom Kippur"). The
   day before one, it also appears under Tomorrow. Never re-date or
   contradict these entries — the published calendar wins over an
   email's paraphrase. (Remember carries 60 days so the model sees
   past the notice line; the 30-day rule governs what renders.)

5. **Flag:** `SCHOOL_CALENDAR_SPINE`, default OFF, read at call time,
   founder-only allowlist, `_narrow_allowlist` idiom. OFF =
   byte-identical (pin with a test). **Sunset:** widen allowlist to
   friendlies once the founder has 2 clean weeks (correct dates, no
   noise), then fleet once the coverage ledger is green for the
   friendlies' schools; the flag retires when calendar setup becomes a
   real onboarding/settings surface — at which point a customer-facing
   UI is its own project. The (b) concierge sweep over all customers'
   schools can run during the founder-only phase — coverage is data
   collection and touches no one's digest until their flag is on.

6. **Tests:** ICS fixture (dated events incl. `VALUE=DATE`, a holiday,
   a PD day, a half day) → parse + classify table; HTML response →
   `needs_user`, nothing stored; refresh idempotency (run twice, no
   dupes); Remember block golden with the flag on; byte-identical with
   it off; live goldens once the ECFS feed is set: first day Thu 9/10
   AND Yom Kippur closed Mon 9/21 (both verified against the school's
   published short calendar, 2026-08-15).

### Interaction between A and B

Free synergy, no extra code: calendar rows ride the Remember block, so
the conflict rule sees them — "half day Wednesday" + "dentist 1pm" is
now visible in one context. v1 does not special-case it; if the model
reports those, that's the feature working.

### Rollout — target: visible in the founder's digest TOMORROW morning

Founder go, 2026-08-15: "we'll test on me, tomorrow's digest."

Tonight, in order:
1. Build both features on this branch; merge; ONE batched deploy that
   also carries `5e85098` (horizon + adult-content) — per deploy
   policy, one restart for the whole pile, overnight is the right
   window.
2. Set the ECFS calendar: run discovery (a)/(a2) against `ecfs.org` —
   the feed is public, no founder action needed. Confirm the set
   endpoint echoes Sept 10 + Sept 21 in its parsed-dates preview.
3. Flip `CONFLICT_HEADSUP_ENABLED` + `SCHOOL_CALENDAR_SPINE` for the
   founder in the same Render save as the deploy.
4. Fire one founder preview/shadow run immediately after deploy
   (`/admin/oneshot-shadows/run?user=alixgrosbard@gmail.com&execute=1`)
   as the smoke test — don't wait for morning to find a bug.

What tomorrow's digest should show: the school-calendar section of
Coming Up carrying every ECFS closure inside 30 days (Yom Kippur
Mon 9/21 qualifies — 37 days out it would not, at ≤30 it must);
first day of school Thu 9/10; and a conflict callout only if a real
overlap exists in her window. Conflict detection needs no external
data and works from the first run; the calendar section proves the
whole spine end-to-end.

Nobody else's digest changes by a byte. Production Log row per feature
on ship, Roadmap rows per protocol.

---

## Stress-test notes (this branch, 2026-08-15)

Do not treat `https://www.ecfs.org/?ical=1` as the academic calendar. It
is public and it is ICS, but it is the WordPress **events** feed (coffee
with principals, etc.). Closures live on the public HTML page
`https://www.ecfs.org/ecfs-short-calendar/`. Rollout seeds those dates
via `/admin/school-calendar/set-dates?preset=ecfs-2026-27` (`source='web'`).
An ICS with zero `no_school` / `half_day` / `pd_day` / `conference` /
`first_last_day` rows is **not** stored as `active` — that would paint
the coverage ledger green on the wrong feed.

Clock math from Saturday 2026-08-15: first day Thu 9/10 is 26 days
(inside the 30-day Coming Up notice). Yom Kippur Mon 9/21 is 37 days
(Remember-only until it enters the 30-day window). The spec's "Yom
Kippur qualifies tonight" line was written against a different as-of
date; this morning's digest should show 9/10 in Coming Up, not 9/21.

`5e85098` (60-day horizon + adult programming) is already on `main` as
`c78c49e`. One deploy of this branch on current `main` is the batched
restart. Do not check out that SHA — it would drop synagogue, 7am
layout, See email, May 1, and the founder check-in.

---

## Addendum — founder review of `6572f54`, 2026-08-15

Two requirements the first build does not cover. Both founder-stated.

### C. Coverage means EVERY school, whatever the format

"Just making sure we have the school calendar for every school.
Whether it's been sent in a PDF or not." (founder, 2026-08-15)

`6572f54` ingests ICS feeds and hand-entered date lists. Schools mail
calendar **PDFs** constantly, and ECFS itself is currently a hardcoded
preset — so the automatic path has not yet succeeded against any real
school. Close both:

1. **PDF / attachment ingest** (`school_calendar.ingest_document`):
   reuse `link_fetcher` (already extracts attachment + linked-PDF text
   elsewhere — do NOT write a second extractor). Given a school key and
   a PDF's text, one Claude call returns the SAME shape `apply_dates`
   already takes: `[{date, end_date?, title, kind}]`. `source='pdf'`.
   Ambiguous year → resolve against the school year in progress, and
   drop any row whose date cannot be resolved rather than guessing.
2. **Discovery finds those PDFs**: extend `/admin/school-calendar/discover`
   to also match attachments and linked PDFs whose filename or link
   text hits `calendar|school year|important dates|year at a glance`.
   A hit becomes a `needs_user` candidate with its extracted dates
   previewed, never auto-applied.
3. **Work the ledger, don't just print it**: `coverage?...&sweep=1` runs
   discovery + site-probe for every uncovered school in one pass and
   reports per-school outcome (found feed / found PDF / nothing —
   needs a human). The remaining "nothing" rows are the concierge
   worklist, and that list should shrink weekly, not sit.
4. **Prove the general path before trusting it**: at least one school
   other than the ECFS preset must reach `active` through fetch or PDF
   ingest. Until then coverage is one hand-typed calendar, not a system.

### D. Say it at the top of her email

"Add to the top of the user's email that we have their school calendar
and made sure to input any days off or other major events they need to
take action for." (founder, 2026-08-15)

`_v2_school_calendar_assurance(parsed_data)` in `digest_sender.py`,
rendered above the conflict callout, oneshot path + flag only.

**Deterministic, never model-written.** This line is a claim about our
own coverage, so it is derived from stored state — an assurance the
model could hallucinate is worse than no assurance at all.

**Announced ONCE, then it only speaks when something changed**
(founder, 2026-08-15: "do we send this once so the user knows we have
it then never again?"). A static line pinned to the top of every
digest trains her to skip that region — and that region is where the
conflict callout lives, so a permanent assurance would cost us the
more valuable feature. Three states:

1. **Announcement (once per user per school).** First digest after
   that school's calendar reaches `active` for her. Copy (BRAND.md
   voice — calm, contractions, no exclamation): *"We've got Ethical
   Culture Fieldston's calendar. Two days off in the next 30 days are
   below."* Count = structure kinds inside 30 days; exactly one →
   "One day off"; zero → *"...no days off in the next 30 days."*
   Multiple schools → one line each, each announced on its own
   activation. Stamped in a new `school_calendar_announcements`
   (user_id, calendar_id, announced_at, UNIQUE(user_id, calendar_id))
   so it cannot repeat — and so a NEW school (second kid, next
   school year, re-activation after `error`) is a fresh "once."
2. **Change notice (recurring, only on real deltas).** After the
   announcement the line reports what moved, never itself. Diff each
   refresh against stored rows for that calendar:
   a date **added**, **removed**, or **moved**. Copy: *"Heads up —
   the Nov 25 conference day moved to Dec 2."* / *"Ethical Culture
   Fieldston added a closure: Fri Mar 5."* This is the highest-value
   half of the feature and only we can do it: her own subscribed
   calendar updates silently and she never sees the change. Diffing
   requires keeping the prior value, so `apply_dates`/`refresh` must
   record a change row rather than blind-upserting over it —
   `school_calendar_changes(calendar_id, date, old_date, title,
   change, detected_at, reported_at)`. Report each change once.
3. **Steady state → renders NOTHING.** The days off are already in
   Coming Up; the content is the proof we hold the calendar, so the
   claim does not need repeating.

- **No calendar → renders NOTHING**, in every state. Never "we
  couldn't find it" in the digest. The (e) ask is **held**
  (founder, 2026-08-15) — do not add a footer nudge until the
  sweep has been run and uploads write to the shared school
  calendar, not `/upload`'s personal event pile.
- The permanent, always-checkable "do we have your school's calendar"
  answer belongs on the **dashboard**, not in the daily email — that
  is where a static fact should live.
- Styling: eyebrow + one line, existing tokens. No new colors.
- Tests: first-digest announcement fires once and never again;
  second school announces separately; date-move produces one change
  notice and only one; unchanged refresh renders nothing;
  no-calendar empty in all states; flag off byte-identical.

**Sunset (C + D):** D retires when calendar coverage is universal
enough that saying it is no longer news — revisit at fleet. C does not
retire; it is the ingest surface.

---

## Addendum — email ICS + HTML follow, 2026-08-15

Founder: if the digest already showed a phase-in schedule, the camp PDF
reader exists. Gap C's attachment hunt is not the coverage path.

Year calendars in this inbox were **links** (kyle@ecfs.org → family-portal
calendar page), not attached PDFs. Camp already follows HTML "click here"
shells (Ramapo). Discover now does the same for school calendars, without
a second extractor:

1. **Email ICS / webcal** — `find_calendar_urls` on census bodies. A
   feed with structure kinds stores as `source='email_link'` on execute.
2. **One-hop HTML follow** — opaque `Click here` next to "calendar"
   (`find_calendar_page_urls`). Fetch the page, hunt nested ICS, then
   calendar PDFs, then published-dates HTML (Dalton/Brearley
   `/academic-calendar`). ICS with closures auto-stores; HTML/PDF still
   `needs_user`.
3. **Concierge seeds** — `SCHOOL_CALENDAR_PAGES` / updated Horace Mann
   ICS from an agent Google sweep of the known NYC schools. Not product
   automation. Remaining `coverage?sweep=1` `needs_human` rows are the
   next Google list.

Do not build the parent ask. Do not treat attached PDFs as fleet coverage.
