# Execution handoff — 2026-07-28

Written by the advisor hub session at the founder's direction. Execution work
moves to FRESH sessions that start from this document. The hub session stays
for review and decisions only.

Why fresh sessions: the 2026-07-28 overnight session's error rate rose with
its length, and every late error was a skipped-verification error. Long
context also gets summarized, and reconstruction from summaries is where
invented detail comes from (a customer was reported under a name that does
not exist). Fresh sessions + this brief + the task list remove the
dependence on any session's memory.

## Required reading, in order

1. This document, fully.
2. `docs/handoffs/MISTAKES_LEDGER_2026-07-28.md` — REQUIRED before touching
   attribution, dates, rendering, or the simulator. It is a self-report of
   nine mistakes from the quality-fixer session. Its headline pattern
   (verifying against a proxy and reporting done while the founder's actual
   surface was never checked) is the single most likely way YOU will fail
   too. Read it as a mirror, not as history. Do not re-litigate it; the
   rules below already encode its lessons.
3. `docs/CONVERGENCE_PLAN.md` — the governing contract. The rule moratorium
   is in force.
4. The task description for whatever item you picked up. The tasks carry
   full file:line evidence precisely so you do not need any prior session's
   memory.

## Binding rules (mechanisms and gates, not advice)

R1 — RECEIPTS. No factual claim reaches the founder or a commit message
without direct evidence: the command run, the query output, the rendered
bytes. "I read code that says X" is not a receipt; running it is. If you
cannot produce the receipt, say "unverified" out loud.

R2 — RENDER IS THE ACCEPTANCE TEST. For anything the founder can SEE in a
digest, the definition of done is a before/after render of an affected real
user showing the change. Green unit tests are necessary, never sufficient.
This rule exists because "blank when unsure" was declared fixed twice while
the screen was unchanged (ledger M1).

R3 — EVERY FIX NAMES ITS CLASS AND ITS COST. Before proposing: which known
defect class is this, does the fix ADD or REMOVE behavior, and if it adds,
what gets deleted to pay for it. Cannot name the class = do not propose the
fix yet. (Founder rule, 2026-07-28. The moratorium ledger, task #261, is
paid down by the camp deletions in the queue below — do not spend that
credit twice.)

R4 — MECHANISM OVER MEMO. Push ONLY via `scripts/safe_push.sh`, never raw
`git push` (it enforces the deploy blackout and has already blocked three
real violations). A rule violated twice the same way gets a mechanism, not a
stronger reminder.

R5 — NEVER DEPLOY DURING A MEASUREMENT. Before any push, check
`/admin/september-sim?...&status=1`. If a sim is running, wait. A deploy
restarts the single web worker and kills the run while the status page
still says "running" (task #262). Two of Meg's three measurement attempts
died this way.

R6 — NO BATCH FLAG FLIPS. Every flip is one flag, with its named check done
first and founder greenlight on record. ~110 dark flags exist; only two are
flip-ready; some attribution flags assign multiple kids to one item. See
memory `dark-flag-graveyard-not-warehouse`. A defect with more than two
flags aimed at it means pick one and delete the rest, not flip them.

R7 — TRACE FROM THE RENDERED BYTES BACKWARDS. When output is wrong, locate
the code that CHOSE those bytes before writing any fix. Fixes aimed one
layer away from the output failed three times in one week (ledger M1, M2).
One SQL query would have prevented the M2 wrong fix; run that query first.

R8 — DECISIONS ON FILE BEAT CODE MICRO-DECISIONS. Before "fixing" behavior,
check whether the founder already decided it: memory files, the decisions
list below, CLAUDE.md. The agreed answer may be SIMPLER than the problem
you are solving (ledger M9: "blank" needs no data; the session tried to
solve attribution instead). Never re-derive a decision at higher difficulty.

R9 — FOUNDER GREENLIGHT is required for: any flag flip, any deletion, any
parser-prompt change, any customer-facing send, any schema change. No
exceptions, including "it's obviously right."

R10 — FLAG TRUTH COMES ONLY FROM PRODUCTION. Assert a flag's state ONLY
from `/admin/flags?key=...` (the running instance's own registry) or from
observed production behavior. A local `os.environ` check or a code default
proves NOTHING — Render's env vars do not exist on the local machine. This
rule exists because a full session built a false "everything is switched
off" narrative from local checks while production had 30 of 51 registry
flags ON, and the founder caught it, not the process. Corollary: a defect
that coexists with its live fix is a COVERAGE finding (stale rows, narrow
scope, uncovered path), not a rollout finding. If a flag is not in the
registry, say "unknown in production" — absence is not OFF.

## Founder decisions currently in force (check code against these)

- Blank beats a guessed label. An item whose kid cannot be determined
  renders with NO pill. "Family" is a positive claim (genuinely
  whole-household), never a catch-all for ambiguity.
- Name the kid when knowable. Abstention is for genuine ambiguity, not a
  default. (The 2026-07-27 spot-check failures were mostly blank-where-
  knowable; do not "fix" one direction by worsening the other.)
- No "we learn from it" / "gets smarter" language anywhere customer-facing.
- No "sorted by kid"/"sorted by child" in any copy (guard test exists).
- No em-dashes in anything customer-facing (guard test exists).
- The digest carries zero growth/education content. The digest proves; the
  lifecycle emails ask.
- Customer lifecycle email outside onboarding is PAUSED
  (CRM_EMAILS_PAUSED, default on) pending the founder's review of
  `docs/CRM_REDESIGN_2026-07.md`.
- Wrong-date items are worse than undated items. An unverifiable date is
  stripped to "date to confirm", never guessed.

## The work queue (each has a task with full evidence)

1. **M1 render check** — resolve the open contradiction: the ledger says
   ambiguous-Family renders blank after `885f89a` (verified on Becky's
   digest); the hub's stub test disagreed but stubs have been wrong twice.
   Run a REAL render (R2) of Becky + one holiday-shaped case, report which
   claim is true. Nothing in attribution moves until this is settled.
2. **HALTED — camp flag deletions** (task #268, #261) — the deletion list
   was approved against a false premise: production's /admin/flags shows
   CAMP_EXTRACTION_FALLBACK (and the fan-out trio) LIVE, not dark. Deleting
   live behavior is a product change, not a cleanup. Re-derive the list
   from the prod registry, then re-ask the founder. Task #268 carries the
   corrected state.
3. **"Family" prompt contradiction** (task #266) — the parser prompt says
   the right rule once and the wrong instruction six times. Deletion of
   contradictions, not a new rule. Sim-visible; measure before/after.
4. **Date provenance end-to-end** (ledger proposal, accepted) — populate
   `date_authority` on every extracted date; refuse to render a date with
   no provenance; make the sim grade assigned-vs-source so WRONG_DATE=0
   stops being false confidence. The ramp decision on the existing guard
   (DATE_PROVENANCE_ENABLED fleet flip) is the founder's; the class check
   at `/admin/camp-milestone-provenance?user=all` already found one live
   fabricated date on an unguarded account (jessanfang, Aug 15 vs stated
   Aug 13).
5. **Decisions ledger** (ledger proposal, accepted) — turn the decisions
   section above into a versioned doc audited against code, so no session
   re-derives what the founder already ruled.
6. **T14: eval off the web worker** (ledger proposal, accepted; pull
   forward) — removes the deploy-kills-measurement class entirely.
7. **M2: Stevie duplicate line** — still unfixed; the stored description is
   EMPTY so the shipped guard targets the wrong element. Trace from the
   rendered bytes (R7). Do not write another guard first.
8. **Truncation flips** (task #267) — SUMMARY_TRUNCATION_GUARD_ENABLED and
   FACT_PRESERVING_TRUNCATION, each with its named check, each with
   greenlight (R6, R9).
9. **Sub-line Edit/Dismiss leak** (task #264) — specced and unblocked;
   ships together with the CRM rewrite so digest and emails teach one
   vocabulary.

Items AWAITING THE FOUNDER (do not start): the four decisions in
`docs/CRM_REDESIGN_2026-07.md`, the reconnect-email flip, the provenance
fleet ramp, Render connector re-auth.

## What NOT to do

- Do not add a scanner tier, filter, or guard without R3's named deletion.
- Do not flip anything to "see if it helps."
- Do not trust WRONG_DATE=0, "Synced" statuses in Notion, or any comment
  that says a code path is unreachable — all three lied this week.
- Do not touch `~/stubhub-*` or any non-DailyNest project.
- Do not run more than one heavy sim at a time, and never against a
  deploying worker (R5).
