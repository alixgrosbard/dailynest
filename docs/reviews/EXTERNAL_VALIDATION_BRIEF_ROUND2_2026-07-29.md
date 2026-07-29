# Round-2 external validation brief — for a fresh LLM reviewer with GitHub access

You are an independent senior technical reviewer. You have no prior context
on this project; everything you need is in the GitHub repository
`alixgrosbard/dailynest`, and this brief tells you where to look. Your job
is to review a recovery plan called PLAN V2 — not to summarize it, but to
try to break it.

## IMPORTANT: which branch

The plan and its review documents live on the branch
`overnight/judge-shipready`, NOT on `main`. Read all `docs/reviews/*` files
from that branch. Code files are effectively identical on both.

## What this product is

DailyNest (dailynest.io) reads a parent's Gmail, finds school/camp/activity
emails, and sends ONE daily digest of events, to-dos, and schedule changes,
attributed to the right child. Roughly 50 households, $240/year, 14-day
trial. The promise is passive: the parent does nothing and nothing slips.
Two product laws: the digest IS the product (it is read inside the email,
nobody clicks), and a confidently WRONG item (wrong date, wrong kid) is
worse than a missing one.

## What we are trying to accomplish

Back-to-school is the make-or-break window: California school mail floods
~Aug 10, NYC Sep 3-10. Paid Meta ads are already live, so strangers are
signing up into today's quality. Today's honest quality: ~30% window recall
/ 100% precision on the founder's own inbox (measured by replaying her real
September 2025 email through today's pipeline, graded by an independent
model); friendly-user households measure 56-80% recall at 37-58% precision.
The standing goal (docs/CONVERGENCE_PLAN.md, exit criteria) is ≥95% recall
with zero wrong dates, sustained four consecutive weekly measurements.
PLAN V2 is the route: make the measurement honest first, fix known
capture/extraction bugs before Aug 8, ship honesty surfaces to customers,
run architecture experiments in shadow only, and let any new engine earn
its way in by wrapping the incumbent — never by cutover on faith.

## The history you must know (it explains the plan's shape)

1. Four months of incident-driven patching produced ~64 special-case
   gates in the pipeline; the patches now interact and cause new incidents.
   A rule moratorium exists (no new guard without a deletion).
2. A ground-up rebuild ("Radar", June 2026) FAILED on real inboxes —
   89-108 rows where the live product showed 18 clean ones, 12 real items
   missing — and was abandoned. The founder then ruled the live pipeline
   is the engine; new intelligence wraps it
   (docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md).
3. AI work sessions here have a documented failure pattern
   (docs/handoffs/MISTAKES_LEDGER_2026-07-28.md): declaring things fixed
   after checking proxies (unit tests, flag defaults) while the customer's
   actual email was never checked. Assume the same pattern could be hiding
   inside PLAN V2's acceptance criteria and estimates.
4. PLAN V1 was already reviewed by another independent LLM, which REFUTED
   large parts of it (instrumentation that couldn't record drops, a worker-
   isolation pattern that didn't isolate, a "coverage receipt" that would
   have overstated coverage, unsafe forward-in enablement, cutover language
   violating the engine decision). PLAN V2 is the amended result and claims
   to have adopted 11 findings and corrected 2 overclaims.

## Where everything lives (all on branch overnight/judge-shipready)

THE DOCUMENT UNDER REVIEW:
- docs/reviews/PLAN_V2_2026-07-29.md — PLAN V2, including its adjudication
  of the round-1 review.

CONTEXT DOCS (read in this order):
- docs/handoffs/MISTAKES_LEDGER_2026-07-28.md — the failure pattern.
- docs/handoffs/HANDOFF_2026-07-28_EVENING.md — system state, the two
  grading systems, binding rules R1-R11, founder decisions in force (§4).
- docs/CONVERGENCE_PLAN.md — governing contract + exit criteria.
- docs/EXECUTION_PLAN_SEPTEMBER.md — the prior 14-day task list (T1-T20)
  PLAN V2 re-sequences.
- docs/reviews/FULL_STACK_REVIEW_2026-07-28.md — the four-lens internal
  review that produced PLAN V1.
- docs/reviews/EXTERNAL_VALIDATION_BRIEF_2026-07-29.md — the round-1
  reviewer's brief (its "traps" section applies to you too).
- docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md and
  docs/DIGEST_QUALITY_PLAYBOOK_2026-06-27.md §5 — the Radar record.

CODE THE PLAN'S CLAIMS REST ON:
- smart_scanner.py — email capture cascade; the fetch caps and truncation
  slices around lines 2275-2390; classification tiers ~1385-1820.
- claude_parser.py — AI extraction; 10-email batching ~3631-3740 and
  ~7059; the parser prompt ~6100-6400 (the six "or Family" contradictions
  the plan deletes: 6154, 6265, 6282, 6295, 6304, 6356).
- sim_september.py — the accuracy scoreboard; grader setup ~580-625;
  grader text truncation ~490; batching ~746-800.
- digest_sender.py (~20k lines) — rendering; completeness closers
  324-337; quiet-day proof line ~5628-5666; per-recipient rerender
  ~2680-2868.
- gmail_client.py — Gmail fetch + body extraction (threadId at ~255).
- database.py — SQLite schema/CRUD; processed_emails ledger columns
  ~1401-1420; single-source-id dedup ~6632-6706; the dark event_entities
  shadow store ~3230+.
- forward_in.py, sms_inbound.py — the two parent-powered capture channels
  (forward an email / text a photo); compare their date-safety gates.
- scheduler.py, main.py, web_server.py (~22k lines) — orchestration.
- render.yaml — hosting layout: ONE web service (single worker, SQLite on
  its persistent disk) + HTTP-triggered cron services. This constraint
  matters for the plan's eval-isolation section.

KNOWN TRAPS (they have caught every reviewer so far):
- Production env-flag state is invisible in the repo. Code defaults prove
  nothing. Label such claims UNPROVEN.
- Comments lie: date_resolver.py:6 claims to be "the single admission
  entry point every channel calls" — it has zero callers. Trust call
  sites, never docstrings.
- Docs go stale in hours. Cross-check any doc claim against code.
- "1-2 day" estimates in this repo have historically ballooned; treat
  every estimate as a claim to test.

## Your deliverables

1. AMENDMENT AUDIT: for each of PLAN V2's 11 adopted findings and 2
   corrections, judge whether the amendment ACTUALLY ANSWERS the round-1
   refutation or merely rewords it. Cite file:line. Flag any amendment
   that is unimplementable as written.
2. FRESH HOLES: at least three material problems ROUND 1 DID NOT RAISE.
   Round 1 focused on instrumentation and sequencing; look where it
   didn't — e.g. the intake-census schema under SQLite write contention on
   a single worker; the per-recipient manifest's cost inside the send
   path; the 72-hour sequence's feasibility against the deploy blackout
   windows and founder-greenlight gates; failure modes of the "wrap the
   incumbent" evaluation; the churn math of publishing an honest low
   number while ads run.
3. SEQUENCING CHECK: the plan runs Aug 8 / Aug 25-Sep 15 freezes. Verify
   each workstream's items are actually shippable inside their window
   given the greenlight gates (parser prompts, schema changes, customer
   copy all need founder approval) — or name what silently slips.
4. THE 20% QUESTION: if you could delete 20% of the plan to make the rest
   more likely to land before Sep 3, what goes?
5. FINAL VERDICT: RUN / AMEND (with the specific amendments) / REJECT
   (with the replacement), and what YOU would do in the next 72 hours if
   this were your company, given ads are live and CA floods in ~12 days.

Rules: every claim carries a file:line receipt or an explicit UNPROVEN.
Do not be polite. If your review could have been written without reading
the code, start over.
