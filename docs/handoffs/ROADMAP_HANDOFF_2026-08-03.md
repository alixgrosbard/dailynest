# Digest Quality Roadmap — Execution Handoff (2026-08-03)

**Founder-agreed 2026-08-03 (overnight session). Governing plan until superseded.**
Work the roadmap IN ORDER, one item at a time, each proven before the next.
Read `docs/CONVERGENCE_PLAN.md` first; its rule moratorium is in force.

This document has three parts: I. Strategy (what and why). II. Execution detail
per item (how, with anchors). III. Reference (flags, endpoints, accounts,
gotchas). A cold session should be able to execute from this file alone.

---

# PART I — STRATEGY

## What we're building, and why now

DailyNest reads a parent's Gmail, finds everything about their kids — school,
camps, activities — and sends one clean daily digest so working parents (kids
5-12, suburban moms, NYC/LA/DC) never miss a form, a deadline, or a first day.
$20/month billed annually, 30-day free trial, live at dailynest.io. ~46 active
customers.

**The stakes right now:** paid Instagram ads are running and trial users are
NOT converting to paying customers. The founder's read, which this roadmap
serves: they don't convert because the digest misses things or gets things
wrong — a parent who catches ONE miss stops trusting it, and trust is the whole
product. **Back-to-school is the season this product most needs to be right,
and in our target geos it STARTS IN AUGUST** (LA, DC-area, much of the suburban
South/West; NYC runs to early September): registrations, first days, phase-in
schedules, supply lists all land at once, starting now. Every item below exists
to make back-to-school digests trustworthy. That is the business goal; accuracy
is the strategy.

What "right" means, in order: (1) never miss anything real, (2) correct kid on
every item, (3) correct date from the actual email, (4) junk stays out. A wrong
show costs a glance; a wrong drop costs the obligation and the customer.

## OUR GOALS, STATED PLAINLY — nothing here is optional

1. **The business goal:** trial parents become paying customers. They pay when
   they trust the digest; they trust it when it never misses and never lies.
   Every technical goal below exists to serve this one.

2. **The product promise:** a parent reads ONE email a day and knows
   everything about her kids' lives — every form, deadline, first day, change.
   She stops checking her inbox in fear. That feeling is the product.

3. **Back-to-school must be perfect, and it has ALREADY STARTED.** Target
   geos include districts that start in AUGUST (LA, DC-area, much of the
   suburban South and West); NYC runs into early September. So the make-or-
   break window is NOW through mid-September, not "next month." Registrations,
   phase-ins, supply lists, first days are landing in customer inboxes today.
   There is no runway left — every fix ships into the season, which is why
   proof gates and reversibility matter as much as speed.

4. **Never miss anything real.** The cardinal sin is silent loss — an item
   deleted, hidden without recovery, or invisible through a side door. When
   unsure, show. Noise costs a glance; a miss costs the customer.

5. **Right kid on every item, and never guess.** A kid's name now determines
   whether content survives filtering, so wrong-name is wrong-visibility.
   No evidence → no name. Unlabeled beats wrong, always.

6. **Right date from the actual email.** A date that appears nowhere in the
   source is fabricated, and a wrong date is worse than no item. Dates must be
   grounded in the text.

7. **Build a better brain, not patches.** No phrase lists, no per-customer
   special cases, no N+1th filter tier. General rules that understand; rule
   count goes down or stays flat with every fix. (Full section below.)

8. **The brain's memory is the family, not the email.** The system should KNOW
   each family — who the kids are, their grades, their schools, which programs
   they actually use (the Relationship Ledger) — and judge every email against
   that knowledge, the way the parent herself would. Per-email cleverness is
   the old way; accumulated family context is the new way. And it learns:
   receipts build the ledger, dismissals teach the filters, corrections stick.

9. **No claim without a measurement.** Accuracy statements come from the fleet
   audit on real mail (pooled math, same window before/after), fixes are
   proven on real specimens, and "done" requires database- or Resend-level
   proof. A number from a broken instrument is worse than no number.

10. **Never hurt the running product.** One worker serves live ad traffic:
    deploys only in founder-approved windows, heavy work backgrounded,
    everything reversible in one switch, suite stays at zero failures.

## Working with the founder (Alix — non-technical, moves fast)

- **Explain like she's 5.** Plain words, no jargon, lead with the answer.
  Short. She reads outcomes, not diffs — say what changed for customers.
- **Very succinct.** She will redirect you; don't pre-explain everything.
- Broad goals, then iterate: build, show her, she redirects. "Fix it" means
  fix it, not explain it.
- Never say "done" without proof (her standing verification rule). Report
  failures plainly with the evidence. She catches overstatements — several of
  today's best findings came from her asking "you sure?"
- Her questions are product signal, not interruptions: Art Farm, Miss Rachel,
  and the December-signup window each reshaped this roadmap. When she flags a
  specimen, treat it as an anchor case and generalize the class.
- Decisions that are hers alone: anything customers see (email copy, sends),
  deploy timing, flag flips on customer-visible behavior, money.

## The Notion Production Log is the memory — read it, write it

The Production Log (data source `1d889967-162c-40b5-9aec-e5140265dda3`) is the
complete engineering record — one row per shipped change, including this whole
incident's history with commit SHAs. **Consult it before re-diagnosing anything
that smells known.** And it is NOT optional output: every shipped change gets a
row THE SAME SESSION (What / Date / Type / Status / Commit / Theme / AI Summary
/ Needs verification, per CLAUDE.md's protocol), and the 🗺️ Roadmap DB
(`b9c83210-b7a4-4ecb-972e-e8d127fd81ec`) gets Done ticked + ship date on
completion, a Backlog row for anything named-but-deferred. If it touched the
product and isn't in Notion, it didn't ship.

## HISTORY — what we already tried, and how each approach failed

Learn these or repeat them. Each is a real incident with its record in the
Production Log.

**1. Keyword and sender filters (the first brain).** We enumerated marketing
words, boilerplate phrases, and bad-sender domains. It failed both ways:
school newsletters sent via Mailchimp carried "marketing" fingerprints and got
SILENTLY DROPPED (the B-13/"945" incident — real school mail deleted at scale),
while dual-use senders defeat sender rules entirely (Paperless Post sends both
kids' birthday invites and adult cocktail parties; the same Girl Scouts
newsletter bundles troop events and senior fitness classes). Sender identity
and surface vocabulary cannot classify intent. Residue: tier upon tier of
scanner filters and dead-but-parked allowlists that CONVERGENCE_PLAN's
moratorium now walls off.

**2. Per-customer special cases.** Hardcoded the founder's kids' names as
stopwords — every other family lost those words AND lost the protection
(fixed via KID_NAME_STOPWORDS_DERIVED). Allowlisted features per-friendly-user
until nobody remembered which gates were load-bearing. Anecdote-fixes
("this email broke, add a clause for it") accreted a 9,500-line parser prompt
whose rules interact unpredictably — the "save the date" phrase rule was
almost the N+1th; the founder rejected it by name.

**3. Vocabulary lists pretending to be rules.** The conditional-policy guard
listed openers: "if you need" caught, "if you have" missed — a split no one
could defend. Grammar (protasis/apodosis) replaced it and caught everything
the list missed. Same lesson as save-the-date: enumerate surface forms, lose;
state the underlying distinction, win.

**4. The judge (the second brain) — right idea, wrong grounding.** Built an
AI relevance judge so semantics, not keywords, decide. But its drop rules were
written from the SENDER'S perspective ("registration language = solicitation")
without family context, so it deleted 1,740 real items across 49 customers —
gymnastics classes, last-day-of-camp, after-school starts — the exact content
the product exists to catch. Its own prompt literally said dropping "register
for the fall" from YOUR OWN child's camp was correct. It ran unmonitored for
5 weeks because its flags weren't even registered as readable. The floors and
rescue nets we built are band-aids; the rails are the premise correction; the
LEDGER is the real fix, because the judge's true failure was judging emails
without knowing the family.

**5. Instruments that lied.** The v1 fleet audit measured the wrong field
entirely (reported meaningless "capture rate"); the class-audit tagger
silently dropped whole batches on one JSON error and reported a confident
0%; the hidden-rows query silently returned events-only for its entire life
(a column that never existed, swallowed by try/except); per-user averaging
inflated small samples; a 500-row default limit made a half-done recovery
read as complete. Every wrong number drove a wrong priority. Hence goal 9:
validated instruments, pooled math, DB-verified completion — a broken ruler
is worse than none.

**6. Silent deletion as a failure CLASS.** Four separate code sites nulled a
deadline without setting the flag that lets undated items render — each one a
"safe cleanup" that invisibly deleted customer tasks (a required physics
calculator, a tutoring confirmation). Nobody named the invariant, so it
recurred. Now it's named, chokepointed, and enforced by a repo-scan test. The
meta-lesson: when the same bug appears twice, stop fixing instances and name
the class.

**The through-line:** every failure came from judging emails one at a time
with rules about SURFACES (words, senders, phrasings) instead of knowledge
about the FAMILY. That is why the Relationship Ledger is the centerpiece —
it's the first mechanism that gives the system what the parent has: memory.

## NO PATCHES — we are building a better brain

Founder's standing directive, said in her own words twice today ("I don't want
another patch"). The failure mode this codebase keeps paying for is the patch
tower: a phrase list for this week's bug, an allowlist for that customer, an
N+1th scanner tier. Every one of those makes the system dumber and harder to
change. The goal is the opposite: fewer, more general rules that UNDERSTAND —
deadline-vs-occurrence instead of a "save the date" phrase list; a relationship
ledger instead of per-sender special cases; grammar instead of an opener
vocabulary.

Operating test for every fix: **does the rule count go DOWN or stay flat?**
Tonight's save-the-date fix removed three narrow rules and added one general
one. That is the standard. If a fix needs a new keyword list, a hardcoded name,
a domain allowlist, or a special case for one customer — stop, find the class,
fix the class. The CONVERGENCE_PLAN moratorium (no new scanner
tier/filter/guard without deleting one) is the enforcement mechanism; this is
the reason behind it. When a builder's report says "no special case was
forced on me," that is the success signal.

## The North Star (founder's words, in session memory as `north-star-never-filter-plausible-kid-content`)

"You can't filter things out like that when they could obviously apply to my
kids." Anything plausibly about a registered kid must never be silently
filtered. When unsure, SHOW. Noise costs a glance; a miss costs the obligation.

Refined 2026-08-03 into two tiers:

- **School: zero-miss.** Everything from the school shows. Exactly two filters
  allowed, both recoverable-hide (never delete): (1) events for a grade the kid
  is not in, (2) all-school boilerplate ("all-school welcome back assembly",
  "Thanksgiving assembly"). Grade and name attribution on school mail must be
  airtight.
- **Programs/camps/activities: ledger-driven.** In the Relationship Ledger
  (item 2) → treated like school. Not in it → marketing rules apply.

Founder's calibration cases, use them as the permanent test pair:
- **Heather × Art Farm** (negative): her kids don't attend; Art Farm blasts
  "Register for Summer Camp" → stays filtered. She never paid them; they never
  enter her ledger.
- **Lucie × Dance with Miss Rachel** (positive): enrolled, but the ONLY email
  naming Lucie is one old billing email. Weekly Miss Rachel mail never names
  her. Every generic "Fall Session starts!" from Miss Rachel must SHOW (family
  proof: a signed policy agreement naming only the parent) and carry Lucie's
  name (kid proof: the one billing email). One proof, permanent binding.

## DEPLOY FREEZE

**No deploys, restarts, flag flips, or heavy admin calls without the founder's
explicit go-time.** Instagram ad traffic hits evenings; every deploy blips the
single-worker service ~1-2 min. The 2026-08-02 deploy went out 49 min early —
coordinator clock error, owned. Env-var saves do NOT restart the service (safe
to stage anytime); a DEPLOY applies them. Founder names the window.

## The roadmap in one screen

1. **Turn the fixed judge on** — A/B-gate the rails, flip, re-arm filtering,
   finish the 585 held-back actions.
2. **The Relationship Ledger + right-name attribution** — the centerpiece.
3. **Collect missing grades** (20 May-cohort parents) — founder approves copy.
4. **Ground every date in the source email** — the invented-dates class.
5. **Polish**: truncated titles, duplicate events, no-provenance rows, CE-webinar
   leak, marketing-expiry dates, test hygiene.

Overnight ambition (founder directive: "be more ambitious"): items 2's build,
3's build-to-approval, the magnet-kid investigation, and 1's prep can ALL be
built dark tonight without touching the running service.

---

# PART II — EXECUTION DETAIL

## Item 1 — Turn the fixed judge on

**State:** rails merged (`judgment_layer.py`, constant `JUDGE_RELEVANCE_RAILS`,
flag `JUDGE_RELEVANCE_RAILS_ENABLED`, default OFF, registered in /admin/flags).
Three rails: (1) registration/enrollment/schedule content SHOWS on any family
co-signal, explicitly superseding the "EVEN to your OWN child's current
camp/school" drop sentence; ambiguous → SHOW; (2) a week/session marker drops
only when the bare marker IS the whole title; (3) the parent is the addressee,
the child is the subject — adult/personal only when an adult is the SUBJECT;
CE webinars ("Trauma and the Brain (Live CE)") explicitly stay drops.

**Cache-hash property (verified):** `judge_prompt_version()` fingerprints
`active_judge_prompt()`. OFF hash = `4d671498339b22aa` = pre-change formula, so
the verdict cache stays valid across deploys. ON changes every key. Rollback
re-validates pre-rail entries. Mid-call env flips are safe (prompt+fingerprint
resolved once per call).

**The A/B gate** (also in `tests/test_judge_relevance_rails.py` docstring; the
flag NEVER flips without passing all of it):

1. Off-arm: `GET /admin/judge/dry-run-live?key=$K&all=1&limit=40` (or
   `&sample=30` busiest). Returns `{job, poll}`; poll
   `...?key=$K&job=<token>` until `status:done`. READ-ONLY — never `execute=1`.
   Save the full result (per-item before/after with relevance verdicts).
2. On-arm: stage `JUDGE_RELEVANCE_RAILS_ENABLED=1` + deploy (founder window!),
   re-run the IDENTICAL target, save. There is NO per-request rails override —
   the ON arm rails live judge calls too (safe direction: shows more). Quiet
   window; unset + redeploy after if not going straight to pass.
3. RECALL: these must flip drop→show: "Register for Southampton Soccer Camp -
   Amagansett week", "Register child for 2026-27 North Texas Soccer ODP
   Tryouts", "Metro North Monthly Train Pass Enrollment Deadline for GCDS",
   "Purchase required football equipment", "Summer Suzuki Early Childhood
   Education - Wednesdays end", "Dance with Miss Rachel - UWS Fall Session",
   "The Greatest Showman Musical Theater Workshop", "Storytime at the Pool",
   "Cheers and Tears - Last Day of Camp (Week 8 End)", "Week Start - Explorers:
   Woodworking NORY-lympics", "Flag Football League Season Begins", "Fall After
   School Classes Begin at ECFS", "Precision Gymnastics Beginner Girls Class".
4. PRECISION: zero movement on: the mayoral-candidate fundraiser, "Raebo's
   Rooftop Bar & Grille Summerfest 2.0", news briefings ("AM: Budget vote..."),
   "Trauma and the Brain (Live CE)", "CBT Strategies for Suicide (Live CE)".
5. Hand-inspect the ENTIRE show→drop set (items showing before that drop
   under rails). The only harmful direction. Must be empty or each justified.
6. Declare a soft-marketing leak budget BEFORE the run (newly-shown cold
   promos per N items) and measure against it. Include a cold
   "Fall X Registration Open!" specimen — that phrasing is Rail 2's known edge.

**After PASS:** flip rails on (founder window) → build+run the railed-judge
replay over the ~585 still-hidden no-signal ACTIONS (below) → set
`JUDGE_RENDER_SHADOW=0` to re-arm filtering.

**The 585 replay needs a SMALL BUILD** — no existing endpoint does it.
`/admin/unhide-judge-participant` replays `participation_reason` (deterministic
floor), not the judge; `/admin/judge/dry-run-live` walks LIVE items, not hidden
ones. Build: an admin endpoint in the shape of `/admin/fulfill-floor/shadow`
(web_server.py:~12738) that feeds hidden `judge_relevance` ACTION rows through
the railed judge (model calls — background it, daemon thread + job token like
dry-run-live), reports keep/drop per row, then `&execute=1` un-hides the keeps
with the same five write-guards as `/admin/unhide-judge-participant` (reason
still judge_relevance, dismissed_at NULL, done=0, hidden_at set, user match —
all re-checked in the UPDATE's WHERE). Population predicate:
`action_items WHERE hidden_reason='judge_relevance' AND hidden_at IS NOT NULL
AND dismissed_at IS NULL AND done=0` (~585 rows; sampled 60% real / 40% junk —
that junk ratio is why they were NOT blanket-restored).

## Item 2 — The Relationship Ledger (centerpiece; build tonight)

**Design (founder-approved verbatim, 2026-08-03):** two look-backs, because
relationships outlive content. 30 days of "what's happening now" (existing
content scan) + **12 months of "who does this family already belong to"** — a
targeted SEARCH, not a parse: payments, registration confirmations, signed
agreements/waivers, class assignments. Dozens of messages, not thousands.
December signup with June registration: content pass skips it (event over),
relationship pass catches it (program is theirs).

**Semantics:**
- ONE enrollment-grade proof ⇒ "this family uses this program", permanent
  until contradicted. Parent-only signature (policy agreement) proves the
  FAMILY tie: program mail SHOWS, **unlabeled** — never guess the kid.
- ANY email ever naming the kid (one old billing receipt counts) completes the
  binding program↔kid, durable; generic program mail then carries the name.
- Weight by SIGNAL STRENGTH, not count. The existing aggregator
  (`cron_sender_bindings` → `sender_kid_signals` → `sender_kid_bindings`,
  thresholds ≥5 distinct emails + ≥70% dominant kid) is mention-grade thinking;
  one receipt outweighs fifty newsletters. Extend it, don't duplicate it —
  moratorium prefers generalizing the existing mechanism.
- Negative case stays negative: no payment/registration/waiver from a sender ⇒
  no ledger entry ⇒ marketing rules apply (Heather × Art Farm).

**Build notes:**
- ARCHITECT PASS FIRST (dn-architect style agent). Schema likely needed —
  a ledger table (suggest: user_id/household_id, org key (domain + resolved
  name via `digest_sender._v2_extract_org_name`), evidence_kind
  (payment|registration|waiver|assignment|mention), evidence_email_id,
  kid_name NULLable, strength, first_seen, revoked_at). Migrations go inline
  in `database.py:_init_db()` per house convention.
- Evidence discovery: (a) backfill pass over `processed_emails` +
  `pending_events`/`action_items` source_subject for receipt-shaped signals;
  (b) a 12-month targeted Gmail search at onboarding and via
  `/admin/deep-rescan`-style fetch (subject terms: receipt, confirmation,
  registration, invoice, enrolled, waiver, "is registered", "payment
  received"); (c) forward: smart_scanner tags enrollment-grade evidence at
  scan time.
- Consumers to wire (each flag-gated): `judge_consumer.family_org_names` /
  `_org_match` (participant floor + rails family-tie), kid attribution in
  `claude_parser` (Miss Rachel → Lucie), and `attribution_rules`
  marketing decisions (ledger membership beats sender-list heuristics).
- Acceptance: the Lucie/Miss Rachel case binds from one historical billing
  email; the Heather/Art Farm case stays out; a parent-signed waiver shows
  program mail unlabeled.

**Magnet-kid investigation (same item, the "wrong name" twin):** kid names are
now RESCUE CREDENTIALS (620 of 714 first-wave rescues rode `attributed_kid`),
so a wrong name resurrects junk and a missing name buries truth.
- Fleet evidence distribution (60d, kid-pinned rows):
  `attribution_evidence`: NULL 1368 / inferred 515 / named_in_source 134 /
  enrolled_program 111 / single_kid_household 63 / user_binding 3.
- Known bad specimens: Meg's four adult Paperless Post/social events pinned to
  Eddie, all `evidence='inferred'`; "Sit & Be Fit" / "Strength Training for Men
  over 60" / "Yogalates" pinned to one kid (user 2f98fcab, Girl Scouts
  newsletter bundling kid + adult community classes); "RSVP to Stevie's 36th
  Birthday" pinned to Ari; task #26's "Charles's pickup form" labeled Luca.
- Charlie (Meg's 3rd grader): ZERO solo items in 21 days — the inverse failure.
- Hypothesis to test: for mixed-content senders, the parser stamps one kid on
  every extracted item. Measure per-sender: items from one email split across
  kid labels vs all-one-kid. Fix direction: NEVER-GUESS — low-evidence
  `inferred` on non-kid-shaped content → unlabeled, not named. But MEASURE
  first; `inferred` is also right often, and stripping it wholesale would
  un-protect real items.

## Item 3 — Collect the missing grades (build tonight, send on approval)

- Cohort: 20 active parents / 39 kids with NO grade, +4 partial (24 of 46).
  100% signed up May 2026, before grade became required in onboarding.
  All later cohorts are clean — onboarding is NOT leaking, no product change.
- Why it matters: grade-scope sibling resolution and the school-tier
  wrong-grade filter are inert without grades.
- Build: one-tap email (each grade a link, K-12) + a dashboard prompt card.
  Write path exists: `GET /admin/set-child-grade/<email>?name=<kid>&grade=<g>&confirm_season=1`
  (writes children.grade INT + current_grade TEXT). Read:
  `/admin/child-grades/<email>`. Copy MUST ask for the CURRENT 2026-27 grade
  (grades just rolled over) and be one tap, not a form.
- **FOUNDER APPROVES copy + send list before ANY send.** Laura
  (laurajill.altman@gmail.com — Eleanor/Sawyer/Tatum, all NULL) is
  individually pre-approved. No exceptions to the approval gate.

## Item 4 — Ground every date in the source

The invented-dates class (a bus policy dated 2027-05-01 from thin air).
Two live holes, confirmed (flags on in prod):
- `date_provenance.strip_guessed_dates` walks only `events`
  (`main.py:~1995`, `list_keys=('events',)`) — action deadlines are NEVER
  grounded on the digest path (SMS path DOES ground them: `sms_inbound.py`).
- It exempts `_promoted_from_todo` rows (`date_provenance.py:~178`) on the
  unvalidated comment "a to-do promoted takes its date from a real deadline" —
  the one path converting an unchecked date into an event date is the one path
  exempt from checking.

Plan (prior builder's, in task #46 record + 2026-08-02 Production Log):
- **Half A (XS):** delete the `_promoted_from_todo` exemption; ground promoted
  rows like any event. Small blast radius (TODO_SURFACE promotes only
  camp-tied dated to-dos).
- **Half B (M, shadow week first):** extend `strip_guessed_dates` to
  `action_items.deadline`. Reuse the `DATE_RESOLVER_SHADOW` idiom
  (`main.py:~2007`) + its report shape (`web_server.py:~35440`). Fail-OPEN on
  the digest path (unreadable signal keeps the item) — the SMS fail-CLOSED
  choice is correct there only.
- **Load-bearing invariant:** any pass that nulls an action's deadline MUST
  force `parent_actionable=1` or it silently deletes the row (undated actions
  render only via `todo_promotion.on_your_list_member`, which requires '1').
  Chokepoint exists: `todo_promotion.strip_action_deadline`. A repo-scan test
  (`tests/test_deadline_strip_invariant.py`) fails on any open-coded strip —
  route new strips through the chokepoint. Note the scan covers STRIPS only,
  not MINTS (measured: a mint scan would be 29/32 false positives); a producer
  minting undated actions must set parent_actionable itself (precedent:
  `digest_sender.py` `_v2_bucket_items` bring-items fix).

## Item 5 — Polish (evidence-ranked, not order-fixed)

- **Truncated titles** (#13): 34 findings, cut mid-sentence. Render caps
  descriptions ~180 chars (`digest_sender.py:~9430`).
- **Duplicate adjacent-day events + day-grid collapse** (#14): "Kindergarten
  Transition Day 1..5" collapses to one row under `_dedup_titles_similar`.
  The repaired class-audit now reports this as EXTRACTED_PARTIAL — measure
  via the fleet audit before designing.
- **59 no-provenance rows** (#48): producer is the nightly child_history
  backfill cron (`web_server.py:~872` `_backfill_pending_events_tick`,
  hardcodes source_sender=None; stitcher via processed_emails misses exactly
  these — pruned/co-parent/synthetic ids; all 59 confirmed no processed_emails
  row). Provenance is GONE — no backfill possible. Fix the WRITER: the cron
  reads child_history which HAS child_name, yet 32/59 rows lost the kid —
  make it inherit kid correctly (that puts them under the floor's protection),
  and stop re-minting rows it cannot provenance OR give child_history the
  columns. Its title-only dedup also mints near-duplicates of sender-bearing
  rows (16/59 have a sibling with sender).
- **Laura's CE-webinar leak** (#43): DELIBERATELY DEPRIORITIZED until rails
  enforce cleanly (pushing the judge to drop MORE during an over-drop cleanup
  is the wrong direction). Never suppress a plausible school-counselor email.
- **Marketing-expiry dates**: "Save $20 ... expires 8/2" class. The gap is
  promo RECOGNITION (`family_filters.is_promotional_content` scores "Save $20
  on" only one weak hit; the strong `$N off` pattern needs the literal "off"),
  not the date. "expires <date>" as a STRONG signal would misfire on
  "registration expires" — corpus-check first.
- **Test hygiene** (#50 + Roadmap row): SMS fork budget test asserts the whole
  prompt (input-dependent — multi-kid users already exceed 3000) instead of
  the fork's own text; self-tuning clip fixture (full probe-validated design
  in the 2026-08-02 task record: bidirectional filler tuning + fixed-core
  OFF−ON delta floor ≥4k); ~14 latent hardcoded dates in test_row_title_echo.

---

# PART III — REFERENCE

## Current state (verify, don't trust: /admin/flags?key=$K is the authority)

- Prod: commit `7f5b664` deployed 2026-08-03 02:1x UTC. `/health` → `{commit,
  database, status}`. main since moved to `2b7a6eb` (docs only — no deploy
  needed for docs).
- Suite baseline: **ZERO known failures** (9,694 passed as of 7f5b664).
  Any red test = real breakage. Keep it zero.
- ON in prod (last verified): JUDGE_RENDER_ENABLED=1 with
  **JUDGE_RENDER_SHADOW=1 (filtering DISARMED — deliberate, stays until item 1
  passes)**, JUDGE_PARTICIPANT_FLOOR=1, PROFILE_SIGNAL_GRADE_SCOPE_ENABLED,
  FIRST_SESSION_MARKING, CONTENT_QUALITY_FIXES, DATE_PROVENANCE_ENABLED,
  TEXT_DATE_AUTHORITY, TODO_SURFACE, PROGRAM_PREFIX_ENABLED,
  AVAILABILITY_DATE_SEMANTICS, SMS_DEDICATED_EXTRACTION_PROMPT,
  JUDGE_VERDICT_CACHE_ENABLED, JUDGE_HAIKU_SHADOW_ENABLED, JUDGE_MAX_PER_LIST=50.
  DUAL_WRITE_ENABLED off (SQLite authoritative).
- Dark, merged, awaiting gates: JUDGE_RELEVANCE_RAILS_ENABLED (item 1 A/B),
  DEADLINE_VS_OCCURRENCE_RULE (SMS bench), CONDITIONAL_POLICY_DEMOTION
  (validated, quiet-window flip), HIDDEN_ORG_PILL_ENABLED (validated,
  quiet-window flip), CLASS_AUDIT_PHASE_IN_FLOOR (flip with fleet audit).
- Recoveries DONE and DB-verified: 2,346 items (714 + 1,223 signal-matched +
  377 founder-authorized blanket, batch `restore_20260803T011245` in
  judge_restore_log + 32 via editor_actions 'availability_actionable_repair').
  Zero upcoming judge-hidden EVENTS remain. ~585 no-signal hidden ACTIONS
  remain (item 1 finishes them). ~183 past-dated hidden events left alone.

## The quiet-window sequence (~20 min, founder gives go-time)

1. `update_environment_variables` (Render MCP, service
   `srv-d5m2rpn5r7bs73csaq00`, workspace `tea-d5m2pp94tr6s73cbi0i0`, MERGE
   semantics — never replace:true): CONDITIONAL_POLICY_DEMOTION=1,
   HIDDEN_ORG_PILL_ENABLED=1, CLASS_AUDIT_PHASE_IN_FLOOR=1.
2. `trigger_deploy` same service. Poll `get_deploy` / `curl /health` until the
   commit updates. Then verify all three via `/admin/flags?key=$K`.
3. SMS bench (~1 min, server-side real model):
   `/admin/sms/extraction-bench?key=$K&user=alixgrosbard@gmail.com&rule=on`
   PASS = `save_the_date_camp_flyer` → EVENT on 2026-10-04 AND
   `rsvp_deadline_stays_a_task` → action item. Then stage
   DEADLINE_VS_OCCURRENCE_RULE=1 for the next deploy.
4. Launch fleet audit v3 (see script path below): `nohup bash
   fleet_audit_v3.sh > v3.log 2>&1 & disown`. Sequential by design — the
   class-audit poll endpoint exposes ONLY the newest result; concurrent
   triggers lose data. ~3-5h. Compare POOLED (sum FULL / sum measurable)
   against fleet_audit_v2_results.jsonl; never average per-user rates.
5. Morning: audit the four marker accounts against DELIVERED digests
   (digest_history / the real HTML), report unprompted.

## Key admin endpoints (all gate on ?key=$ADMIN_KEY; 404 on miss)

- `/admin/sql?key=&q=` — ad-hoc SELECT/WITH only (writes physically rejected;
  the word "insert" anywhere in the text is rejected too). ≤5000 rows.
- `/admin/flags?key=` — every registered flag's set/on/effective state. THE
  authority on live flag state; never read code defaults as prod state.
- `/admin/judge/dry-run-live?key=&user=|&users=|&sample=N|&all=1&limit=40`
  → `{job}`; poll `&job=`. READ-ONLY default; `&execute=1` is a retroactive
  hide sweep — do not use.
- `/admin/unhide-judge-participant?key=&days=60&limit=5000[&execute=1]` —
  participation-floor-based un-hide; dry-run default; job-token polled;
  coverage self-reporting (covers_oldest_hidden_row).
- `/admin/judge/restore-false-drops?key=&execute=0|1` POST
  `event_ids=/item_ids=` — explicit-allowlist restore, logs to
  judge_restore_log for re-hide.
- `/admin/repair-availability-actionable?key=[&execute=1]` — pa=1 repair,
  audited in editor_actions.
- `/admin/sms/extraction-bench?key=&user=&rule=on|off[&case=NAME]` — real
  model; `&rule=` forces the flag per-request and restores it exactly.
- `/admin/september-class-audit?key=&user=&start=&end=&max=500&runs=1`, poll
  `&status=1` — NEWEST RESULT ONLY; strictly sequential fleet runs.
- `/admin/deep-rescan?key=&user=&sender=&days=N[&execute=1]` — re-parse OLD
  mail (fetches Gmail directly; forget-emails alone does NOT re-fetch old
  mail). `/admin/set-child-grade/<email>?name=&grade=&confirm_season=1`.
  `/admin/child-grades/<email>`. `/admin/judge-shadow/report?key=`.
- Single gunicorn worker: NEVER run synchronous heavy loops in a request
  (three self-inflicted outages on 2026-08-01: sync=1 digest, all_users=1
  Gmail loop). Background jobs + poll; `/admin/sql` reads for status.

## Marker accounts (founder-designated; check after every meaningful change)

| Account | Kids (grade) | Orgs | Known defects / cases |
|---|---|---|---|
| alixgrosbard@gmail.com | Jack, Lucie | ECFS/Fieldston Lower, Ramapo Country Day Camp | Ledger anchor: Lucie↔Dance with Miss Rachel (one old billing email). School mail often arrives from OTHER PARENTS' personal gmails, org only in subject ("P+T Weekly Announcements") |
| meg.murphy07@gmail.com | Louie (K), Charlie (3), Eddie (6) | Charlie+Louie "Ethical Culture Fieldston School", Eddie "Fieldston Middle" — ONE domain ecfs.org | sender_kid_bindings EMPTY; grade is the only tie-breaker. Charlie: ZERO solo items in 21d (defect). Eddie: adult socials pinned via evidence='inferred'; his bar/bat-mitzvah invites are CORRECT (he's 6th grade) |
| laurajill.altman@gmail.com | Eleanor, Sawyer, Tatum — ALL grades/school NULL (May cohort) | Little Gym of Spring House, GA | Therapist: her own CE webinars leak (child-topic trap). Grade-ask pre-approved for her |
| heather.n.soffer@gmail.com | Luca (K), Charles (2) | Trevor Day (?), Art Farm = NOT enrolled | Phase-in anchor specimen (Kindergarten Transition Schedule). Art Farm = ledger negative case. Charles-vs-Luca mislabeling history (task #26) |

## Hard-won gotchas (each cost real time or a real mistake)

1. **Verify completion against the DB, never a job's own summary.** A 500-row
   default limit silently truncated a "714 restored, 0 errors, covers-oldest
   true" run; 1,371 rows remained. Re-count the population after every repair.
2. **Env-var save ≠ restart.** Saving in Render does nothing until a deploy.
   After any flip, verify via /admin/flags, not assumption.
3. **main moves constantly.** 4+ pushes from other sessions in one evening,
   twice mid-integration. Always fetch immediately before push; integrate via
   cherry-pick in a throwaway worktree; read the colliding commit before
   resolving (one collision was a parallel fix for the SAME bug — the merge
   kept theirs OFF-state, subsumed it ON-state).
4. **The class-audit poll returns ONLY the newest result.** Fleet runs are
   strictly sequential or data is lost.
5. **Recoveries interact.** Un-hiding rows changed a later repair's candidate
   set 11→32 (hidden_at is in its predicate). Re-dry-run anything queued
   behind a bulk change.
6. **`/admin/sql` rejects the word "insert" even in a string literal.**
7. **Bash tool `run_in_background` still enforces its timeout** (10 min cap).
   Multi-hour jobs: `nohup ... & disown` + poll files.
8. **Pooled stats only** (sum/sum). Per-user averaging over-weights tiny-n
   users; this exact mistake shipped a wrong fleet number once.
9. **Kid names are rescue credentials now** — attribution errors are
   visibility errors. Both directions matter (wrong name resurrects junk;
   missing name buries truth).
10. **Prompt changes cannot be unit-tested.** The proof gates are the SMS
    bench (real model, frozen cases) and the judge dry-run A/B on real mail.
    Offline tests cover plumbing/byte-identity only.
11. **The founder reads dashboards, not diffs.** Report accuracy numbers and
    delivered-bytes evidence, not commit lists. Lead with what changed for
    customers.

## Where things live

- Prior session scratchpad (persists on disk; ADMIN_KEY inside scripts —
  NEVER commit it):
  `/private/tmp/claude-501/-Users-alix-GitHub-dailynest/2e894ebc-1c0a-4e33-8198-b62efada16c3/scratchpad/`
  → `fleet_audit_v3.sh` (ready to launch), `fleet_audit_v2_results.jsonl`
  (the broken-ruler baseline — counts comparable, phase_in NOT), restore ids
  and logs.
- **Render MCP is connected** (claude.ai connector): workspace
  `tea-d5m2pp94tr6s73cbi0i0`; web service `srv-d5m2rpn5r7bs73csaq00`
  (DailyNest, autoDeploy OFF, disk-mounted, 1 worker); 7 cron services
  (autoDeploy on commit — a docs push triggers their builds, harmless).
  You can read services/deploys/logs and update env vars + trigger deploys
  yourself — WITHIN the deploy freeze rules above. Verify state by reading it
  back; never assume a write took.
- **Resend MCP is connected — use it to see digests AS CUSTOMERS SEE THEM.**
  The definitive check of any digest fix is the final rendered email in
  Resend (list/get sent emails per recipient), not DB rows and not local
  renders. The morning marker-account audit should read the actual sent
  digests there. (Send tools exist too — NEVER send anything; founder approval
  gates all outbound mail.)
- Notion: Production Log data source `1d889967-162c-40b5-9aec-e5140265dda3`;
  Roadmap `b9c83210-b7a4-4ecb-972e-e8d127fd81ec`. Every shipped change gets a
  Production Log row; completed Roadmap items get Done ticked + ship date;
  deferred work gets a Backlog row. Same session, not later.
- Session memory (auto-loaded): the North Star file, verify-before-recommending,
  measurement-parity, explain-like-im-5 (founder communication style).
- 2026-08-02/03 Production Log rows carry the full incident + fix history with
  commit SHAs if archaeology is needed.

## Review discipline (non-negotiable)

Every production diff: worktree build → independent adversarial review → full
suite → hub integrates and pushes. Builders NEVER push. The review layer caught
a confirmed false positive, a live silent-delete sibling, a cache-poisoning
edge, and a promo bypass in separate changes in ONE day. Its cost is justified.
Reviews verify claims independently (rerun the suite, rerun the repro, recompute
the hash) — a review that trusts the builder's report is not a review.
