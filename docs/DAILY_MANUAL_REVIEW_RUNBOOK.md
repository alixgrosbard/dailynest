# Daily Manual Digest Review — Runbook (interim, until the new architecture ships)

Founder directive 2026-08-14: every customer's digest gets human-grade review
every day until the new architecture replaces the pipeline (~1 week). This
runbook is the whole procedure; trigger it by telling the Cursor agent
"run the daily review". Budget is not a constraint; correctness is.

## Cycle (twice per day)

### Wave 1 — pre-send item review (run early UTC morning, before ~09:00 UTC)

1. Pull the roster: `GET /admin/customers.csv?key=$ADMIN_KEY`. Review every
   account with `total_digests > 0` (skip `hi@dailynest.io`).
2. For each account, fetch active items:
   `GET /admin/digest-audit?key=...&user=EMAIL&days=400` (+ kids context from
   `GET /admin/customer/EMAIL?key=...`).
3. Split accounts across parallel review agents (~12 per agent). Each agent
   READS every item and flags with row ids. RUBRIC (calibrated 2026-08-14 on
   real data — keep updating it with every mistake):
   - JUNK (`qa_marketing_manual`): retailer/deal promos, product-review
     requests, referral asks. NOT junk: school fundraisers/spirit gear/kids
     consignment sales, discount codes on real kid commerce (uniforms),
     Kids Bowl Free, kid-venue confirmations.
   - ADULT (`qa_adult_manual`): parent's adult life (women's/men's-only
     programming, galas, cocktails, adult birthdays/anniversaries, parent
     work/finance, pharmacy prescription pickups). NOT adult: parent-info
     events about kids, kid medication logistics (camp med forms, Magnus
     Health), "Parents Night Out" kid-dropoff programs.
   - NOTE ONLY (no hide): duplicates (render collapse handles), broken dates
     (`fix_dates` handles), wrong-kid suspicions (AI review handles),
     anything uncertain. When in doubt KEEP.
4. Supervisor spot-checks agent verdicts, then executes hides one row at a
   time: `GET /admin/hide-item?key=...&user=EMAIL&kind=event|action&id=ID`
   `&reason=qa_marketing_manual|qa_adult_manual&execute=1` (recoverable;
   refuses dismissed/user-kept rows).
5. Run the standing repairs and confirm both converge to zero/stable:
   - `GET /admin/retro-cleanup?key=...&execute=1&all_time=1`
   - `GET /admin/retro-cleanup?key=...&fix_dates=1` (dry) → review → `&execute=1`

### Wave 2 — post-send output review (after the morning wave, ~15:00 UTC; spot-check the 23:00 UTC evening wave too)

1. List the day's sent digests in Resend (subject lines are the first
   screen: no "All clear" with items, no junk leading the subject).
2. Open the worst-looking 10–15 digest bodies (plain text part is enough)
   and grade them; also always read the founder-flagged accounts and any
   FIRST digests sent that day (new customers are the make-or-break).
3. Anything that leaked: hide the rows (step 4 above), and add the miss to
   the rubric + (if deterministic) to the pattern lists in
   `retro_cleanup.py` / `family_filters.py` — batch code changes into ONE
   deploy per day (founder rule: no deploy-per-fix).
4. Log a one-row summary in the Production Log (plain English): accounts
   reviewed, items hidden by reason, misses found in sent mail, rubric
   changes.

## Standing rules

- Every removal is a RECOVERABLE hide with a reason tag; never delete.
- A real kid item wrongly hidden is worse than junk kept; when unsure, keep
  and note.
- Dry-run before every execute; read the samples, not just the counts.
- One batched deploy per day at most (site stability).
- The AI review-on-every-digest, adult veto, marketing tiers, duplicate
  collapse, truth-list, and year-sanity guards are all ON — the manual
  review is the safety net above them, and its misses are the flip/tuning
  agenda for those layers.

## Retirement

This runbook retires when the new architecture is live for all users and
one full week of Wave-2 reads finds zero manual hides needed.
