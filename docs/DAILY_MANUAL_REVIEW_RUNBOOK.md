# Daily Manual Digest Review — Runbook (interim, until the new architecture ships)

Founder directive 2026-08-14: every customer's digest gets human-grade review
every day until the new architecture replaces the pipeline (~1 week). This
runbook is the whole procedure; trigger it by telling the Cursor agent
"run the daily review". Budget is not a constraint; correctness is.

Founder adjustments 2026-08-14 (second pass):
- `DUPLICATE_COLLAPSE_ENABLED` and `TRUTH_LIST_TEXT_ENABLED` are OFF for the
  interim week (minimal render surface while the new architecture lands).
  Consequence: reviewers must catch duplicates and subject/body mismatches
  by hand — they are review items now, not solved layers.
Reviews happen inside a SEND-HOLD window, not in a race against the
scheduler: with `SEND_HOLD_FOR_REVIEW_ENABLED=1`, every rendered digest
parks in `held_digests` and sends on one-click approval or on timeout
(`SEND_HOLD_TIMEOUT_MINUTES`, default 45; first digests
`SEND_HOLD_FIRST_TIMEOUT_MINUTES`, default 10 — a new customer is
actively waiting).

**Doorbell (shipped 2026-08-15 after a silent 7am wave):** the first park
of a wave emails the founder immediately. Within a minute a roster email
lists every waiting briefing with a one-tap RELEASE link and a short
preview. If the 45-minute window ends with nobody looking, the digest
still goes out and a second email says it was unreviewed. Queue:
`GET /admin/send-hold?key=...`. Un-reviewed digests still go out on
time(ish) — the hold is a review window, never a dam. Silence is the
defect the doorbell exists to close.

**AI reviewer of record (founder directive 2026-08-16, flag
`AI_REVIEW_REPLACES_HOLD`):** the hold is not a queue for the founder.
With `AI_REVIEW_ALL_DIGESTS_ENABLED` + both first-digest AI flags on,
every digest gets the pre-render AI review + autofix
(`digest_safety_gate.run_first_digest_review_with_autofix`) before it
renders; with `AI_REVIEW_REPLACES_HOLD` also on, a digest whose review
COMPLETED CLEAN (successful model call, readable verdict, zero
unresolved findings — everything found was auto-fixed) skips the park
and sends immediately. The doorbell keeps ringing for everything else,
and those digests still park and follow this runbook:
  - digests the AI could not review (brownout, crash, unreadable or
    wrong-shape reply);
  - digests the AI FLAGGED but could not fix (the findings also arrive
    as a gate alert naming them — read it, hide/fix, then release);
  - Digest 2.0 live-allowlist sends (founder + the four friendlies):
    they skip the daily park (2.0 already ran its own check). They
    park only when that check says `severe` (the whole briefing is
    wrong).
Requires `DIGEST_SAFETY_GATE_ENABLED` on (default on) — with the gate
off the skip disarms itself and everything parks. Model:
`PRESEND_REVIEW_MODEL` env (default `claude-sonnet-4-6`; set
`claude-opus-4-7` for Chief-of-Staff-grade review — the founder's ask).

## Cycle (per send wave; the big waves are ~09:00–14:00 UTC and 23:00 UTC)

### Wave 1 — item review BEFORE the wave (fleet-wide, agents + supervisor)

1. Roster: `GET /admin/customers.csv?key=$ADMIN_KEY` — review every account
   with `total_digests > 0` (skip `hi@dailynest.io`).
2. Per account: `GET /admin/digest-audit?key=...&user=EMAIL&days=400`
   (+ kids context from `GET /admin/customer/EMAIL?key=...`).
3. Split across parallel review agents (~12 accounts each). RUBRIC
   (calibrated 2026-08-14 on real data — update it with every mistake):
   - JUNK (`qa_marketing_manual`): retailer/deal promos, product-review
     requests, referral asks. NOT junk: school fundraisers/spirit gear/kids
     consignment sales, discount codes on real kid commerce, Kids Bowl
     Free, kid-venue confirmations.
   - ADULT (`qa_adult_manual`): the parent's adult life — women's/men's-only
     programming, galas, cocktails, adult birthdays/anniversaries, parent
     work/finance/real-estate items, pharmacy prescription pickups. NOT
     adult: parent-info events about kids, kid medication logistics,
     "Parents Night Out" kid-dropoff programs.
   - DUPLICATES (`qa_duplicate_manual`): with the render collapse OFF,
     egregious repeats (same task 3+ times) get all-but-the-best-copy
     hidden by the supervisor. Keep the most informative phrasing.
   - NOTE ONLY: broken dates (`fix_dates` handles), wrong-kid suspicions
     (AI review handles), anything uncertain. When in doubt KEEP.
4. Supervisor spot-checks verdicts, then executes hides:
   `GET /admin/hide-item?key=...&user=EMAIL&kind=event|action&id=ID`
   `&reason=...&execute=1` (recoverable; refuses dismissed/user-kept rows).
5. Standing repairs, dry-run then execute, confirm both converge:
   - `GET /admin/retro-cleanup?key=...&execute=1&all_time=1`
   - `GET /admin/retro-cleanup?key=...&fix_dates=1` → review → `&execute=1`

### Wave 2 — held-digest review DURING the wave

1. The doorbell email is the trigger. Do not wait to be asked. Skim
   subject + preview (subject honesty, junk, duplicates, adult content).
2. Clean digest → tap RELEASE on that row. Problem digest → hide the
   offending rows first (step 4 above), then release: the release
   sends the EXACT snapshot, so for render-level problems prefer letting
   the timeout pass after hides and trigger a re-render, or use
   `/trigger-digest` semantics via the admin tools. Never let a known-bad
   digest time out unreviewed — that is the one way the hold can fail.
3. First digests (`:first` rows, 10-minute window) get priority — a new
   customer is waiting and it is the make-or-break email.

### Wave 3 — sent-output audit AFTER the wave

1. List the wave's sent digests in Resend; read the worst 10–15 bodies plus
   every first digest and founder-flagged account.
2. Anything that leaked: hide the rows, add the miss to this rubric, and
   (if deterministic) to `retro_cleanup.py` / `family_filters.py` pattern
   lists — batched into ONE deploy per day maximum (founder rule).
3. Log a one-row plain-English summary in the Production Log: accounts
   reviewed, hides by reason, leaks found, rubric changes.

## Standing rules

- Every removal is a RECOVERABLE hide with a reason tag; never delete.
- A real kid item wrongly hidden is worse than junk kept; unsure → keep+note.
- Dry-run before every execute; read the samples, not just the counts.
- One batched deploy per day at most (site stability, founder rule).
- Layers currently ON underneath this review: scan-door marketing tiers,
  adult-content veto, AI review on every digest, year-sanity guard, clue
  attribution, sensitive-ID redaction, judge cache. OFF for the interim
  week: duplicate collapse, truth-list text (reviewers cover both by hand).

## Retirement

This runbook, the send-hold flag, and the releaser job retire together when
the new architecture is live for all users and one full week of Wave-3
reads finds zero manual hides needed.
