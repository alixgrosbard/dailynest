# THE PLAN — one document, founder GO 2026-07-29

**This is the single entry point.** Founder approved and ordered execution
started ("GO", 2026-07-29). Everything below is in force. Detail lives in
the linked docs; if they ever disagree, THIS doc wins and gets fixed.

GitHub: https://github.com/alixgrosbard/dailynest/blob/overnight/judge-shipready/docs/THE_PLAN.md

## The goal

The best parenting tool on the market. Four pillars: (1) it never lies,
(2) it misses almost nothing (95% recall, honestly measured, sustained),
(3) it knows your family (right kid, remembered teachers, five emails =
one story — the moat Gmail can't copy), (4) it meets parents where they
live (email/text/forward, zero new habits). Full arc:
docs/ROADMAP_BEST_PRODUCT_2026-07-29.md.

## The anti-patch law (always in force)

Four months of patch-on-patch made the mess; a ground-up rebuild (Radar)
failed on real inboxes. So: no new scanner tiers/filters/guards without a
deletion (moratorium); every fix names its CLASS; nothing counts as done
without a real artifact (rendered digest, measured number, fired alert);
new engines earn their way in by WRAPPING the live one with weeks of proof
(docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md); the number leads
every report and "fixed, don't worry" is banned
(docs/CONVERGENCE_PLAN.md governs; exit = 95%/WRONG_DATE=0 x4 weeks +
usefulness bar).

## The three phases (compacted per founder, 2026-07-29)

PHASE 1 — THIS WEEK (→ Aug 8 CA freeze): floor + honest instrument.
PHASE 2 — AUGUST: capture loop live, recall climb by evidence, the
understanding leap BUILT AND SCORED IN SHADOW (not deferred to October),
September class audit executed.
PHASE 3 — SEP 15+: shadow winner wraps the live engine (founder household
first, fleet after 4 clean weeks), 95% declared, then the moat features.
Detail: docs/ROADMAP_BEST_PRODUCT_2026-07-29.md.

## Interim grading cadence (founder directive 2026-07-29)

Until eval leaves the web worker: grading runs ONLY in the quiet windows
between sends (sends: 7 AM local; 12 PM ET one user; 7/8 PM mostly ET).
Nightly sent-digest grading moved to 03:30 ET (render.yaml, digest-qa
cron). Heavier sim/audit runs: schedule inside ~10 PM–6 AM ET, never
deploy during a run (R5), one run at a time.

## The work — briefs B1-B8 (docs/execution/SONNET_BRIEFS_2026-07-29.md)

| Brief | What | Status |
|---|---|---|
| B1 | Newest-first initial scan (ad signups see this week's mail) | agent running |
| B2 | Six "or Family" prompt contradictions deleted | SHIPPED 2026-07-29 (08a8ca5 lineage), verifying on renders |
| B3 | No-digest watchdog on existing sweep (+30 min alert) | agent running |
| B4 | Capture-log honesty: metadata/body-fetch failures + list truncation recorded | agent running (after B1, same files) |
| B5 | Honest-copy swap (closers, landing/FAQ, drips) + grep gate | agent preparing the before/after table for founder approval |
| B6 | Grader/parser text parity + truncated flag | agent running |
| B7 | Data repairs: repair queue workthrough, 19 wrong dates (#269), reattribution re-run | BLOCKED: needs ADMIN_KEY session + per-repair founder yes |
| B8 | September class audit vs Sept-2025 corpus (welcome-back/teacher capture, phase-in schedules, holidays+PD days, activity signups+season starts, first-class marking) | agent building harness + code-level pre-audit NOW; corpus run needs one founder curl or key |

Already shipped this cycle: spot-check repair queue + lifecycle (a4f99ff),
plain-English nightly QA email + overdue-subject escalation (3d98f84),
scan-crash fix for nested-table newsletters (#270), B2, QA-cron quiet
window.

## Measurement honesty still owed (from the reviews; Phase 1-2)

Grader text parity (B6); drop accounting (B4); assigned-vs-source date
grading (kills false WRONG_DATE=0 — follows B6); Resend submitted-payload
reconciliation for the nightly check; eval off the web worker (design:
likely nightly-backup copy; until then, quiet-window protocol above).
Deferred deliberately: dual-table intake census (post-freeze; capture_log
substitute now), per-recipient manifest as blocking gate (October-grade),
lab track scheduling (runs only when free under the protocol).
Full adjudicated detail: docs/reviews/PLAN_V2_2026-07-29.md (3 review
rounds: internal panel, ChatGPT, Grok — all folded in).

## Churn protection for existing users (standing, until 95%)

Repair queue worked daily (now visible in the nightly email + subject
escalation when stale); B7 data repairs on founder yes; no un-canaried
pipeline change reaches existing users; honest copy so a miss costs trust
once, not the relationship; capture loop so a parent can fix a miss in
one gesture.

## Founder decisions — done and open

DONE: B2 prompt greenlight (2026-07-29). OPEN: (1) ads call — pause /
throttle / waitlist (all three reviews: hour zero); (2) B5 copy approval
when the table arrives; (3) ADMIN_KEY session for B7 + the B8 corpus run;
(4) Render Auto-Deploy → "After CI Checks Pass" (2 min); (5) forward-in
setup + personal pilot when ready (docs/handoffs/FORWARD_IN_DNS_SETUP.md).

## How execution runs without founder prompting

The hub session dispatches builder agents per brief (isolated worktrees),
integrates their commits, tests, pushes via scripts/safe_push.sh outside
blackouts, verifies /health, logs every ship to the Notion Production Log
AND Roadmap (two-database rule), and reports status leading with the
number. Harness tasks track B1-B8 so any session can pick up the state.
Agents idle without delivering are pinged for their report; silence means
read their transcript, never assume.
