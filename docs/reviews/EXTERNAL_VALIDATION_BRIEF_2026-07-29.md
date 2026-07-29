# External validation brief — for an independent reviewer with codebase access

You are an independent technical reviewer with full access to this codebase
(DailyNest). Your job is to try to REFUTE a recovery plan written by another
AI (Claude). Do not validate it politely. The founder is commissioning this
review precisely because previous AI-written roadmaps were presented with
high confidence and then failed in execution. Assume this plan contains at
least three material errors and go find them.

## The track record you are guarding against

Read docs/handoffs/MISTAKES_LEDGER_2026-07-28.md first. It is a self-report
of nine failures by a prior AI session, and the headline pattern is the one
to hunt for here: verifying against a proxy (unit tests, flag defaults, a
plausible reading of the code) and reporting done, while the thing the
founder actually sees was never checked. Other documented patterns: fixes
aimed one layer away from where the output is produced; "1-2 day" estimates
that became months (the "Radar" precedent); metrics designed so they could
not see their own dominant failure mode; founder decisions lost across
sessions and re-derived wrong.

## Context (verify everything; take nothing from this brief on faith)

- Product: reads a parent's Gmail, sends ONE daily digest of school/camp
  events and to-dos. Roughly 50 households. Paid Meta ads LIVE since
  2026-07-27 ($120/day). California back-to-school mail flood starts
  ~Aug 10; NYC Sep 3/10. Today is 2026-07-29.
- The honest quality number: ~30% window recall / 100% precision on the
  founder-inbox September-2025 replay (2026-07-27 run, independent Opus
  grader). Friendlies measure 56-80% recall at 37-58% precision.
- The goal on file: docs/CONVERGENCE_PLAN.md exit criteria — ≥95% recall
  with WRONG_DATE=0 sustained four consecutive weekly runs, plus tray cap,
  zero incidents for 30 days, rule count halved, founder usefulness bar.
- Governing docs to read: docs/CONVERGENCE_PLAN.md,
  docs/EXECUTION_PLAN_SEPTEMBER.md,
  docs/handoffs/HANDOFF_2026-07-28_EVENING.md,
  docs/handoffs/MISTAKES_LEDGER_2026-07-28.md,
  docs/reviews/FULL_STACK_REVIEW_2026-07-28.md.

## The plan under review (five workstreams)

W1. TRUE SCOREBOARD (Jul 29-Aug 3). The September simulator
    (sim_september.py) currently grades raw parser output. Changes: grader
    receives the same post-compaction body text the parser saw plus a
    truncated flag; scoring moves to rendered output via a minimal render
    manifest; the C1 disposition ledger (columns exist on processed_emails,
    dark) gets lit so every dropped email records which rule dropped it;
    the grader compares assigned dates against source dates so WRONG_DATE
    means something; evals move off the single prod web worker to a cron
    (T14) — treated as critical path, not parallel; sent-digest bytes are
    reconciled against the Resend API (the delivered HTML is retrievable)
    so the nightly spot-check provably grades what customers received.
    Re-baseline published Aug 3, old number beside new, with explicit
    caveats for any axis still blind.

W2. RECALL ARITHMETIC BEFORE THE FREEZE (Aug 3-8). New-sender capture
    hardening through the AI gate (T11 in the execution plan; pre-committed
    no-go: if not canary-green by end of Aug 6 it waits until after
    Sep 15); first-scan fix (initial scan currently keeps the OLDEST 400
    of ~600 fetched messages — smart_scanner.py:2319-2346); MAX_FETCH=400
    truncation counted and alerted instead of a stdout print; six
    contradictory '"child": ... or Family' instructions deleted from the
    parser prompt (claude_parser.py:6154, 6265, 6282, 6295, 6304, 6356).
    Canary cohort (founder household + friendlies) stands up BEFORE these
    ship. CA-affecting pipeline changes freeze Aug 8.

W3. TRUST SURFACES (Jul 29-Aug 8). Completeness closers ("Nothing falling
    through", digest_sender.py:324-337) replaced with coverage-honest copy
    plus a CI grep gate; coverage receipt ("Read N emails from M senders")
    rendered on EVERY digest, not only quiet days (today gated at
    digest_sender.py:5648); a persistent digest footer: reply-to-add,
    forward to save@dailynest.io, report-a-miss (route exists at
    web_server.py:5632 but is unlinked from the digest); forward-in
    (forward_in.py, fully built, dark) switched on after the founder
    completes the DNS/inbound setup; "gets smarter"/"learns" drip copy
    removed (drip_emails.py:622, :628).

W4. LAB TRACK (August, zero customer exposure, only after T14). (a) Parser
    model-swap experiment: rerun the sim with a newer model (config.yaml
    claude.model is currently claude-sonnet-4-6) to size the ceiling of
    the current architecture — ~half-day. (b) Thread-grouping shadow
    prototype: regroup the parser's existing 10-email batches
    (claude_parser.py:3631/:3731, _format_emails_for_prompt :7059) by
    Gmail threadId (gmail_client.py:255) or sender+day, flag-gated,
    shadow-scored. Scores are DIRECTIONAL evidence for an October
    decision, never acceptance — a 2025 replay cannot contain 2026
    new-sender behavior.

W5. OCTOBER. The winning lab result gets built properly (including
    reconciling the single-source-id dedup path at database.py:6642 with
    the half-built multi-source machinery), canaried, cut over post-freeze,
    and then the four consecutive ≥95% weeks run. Honest calendar for
    declaring the 95% bar met: late October into November. What August
    buys instead: a climbing honest number, better precision and dates,
    and misses converted into captures via W3.

Explicitly rejected by the plan: shipping thread-level extraction to
customers in September; a two-pass extract-then-reconcile stage (a prior
version of this idea caused the 2026-06-07 incident and was rolled back).

## Traps that have already caught reviewers of this codebase

- Production env flags are invisible here. Code defaults prove NOTHING
  about what is live on Render. Any "X is enabled/disabled in prod" claim
  derived from code alone is UNPROVEN — label it so.
- Comments lie. date_resolver.py line 6 claims it is "the single admission
  entry point every channel calls"; it has zero callers. Verify wiring by
  call sites, never by docstrings.
- Docs go stale within hours. The 2026-07-28 evening handoff describes
  four commits as "local, unpushed" that were already on origin/main.
- The business numbers conflict: EXECUTION_PLAN_SEPTEMBER.md says "~50
  families, mostly unpaid"; the evening handoff says "~50 paying
  customers." Unresolved; do not build on either.
- web_server.py is ~22,000 lines and digest_sender.py ~20,000. Estimates
  that touch them have historically ballooned. Treat every "1-2 days"
  claim in the plan as a claim to test, not a fact.

## What to deliver

1. Per workstream W1-W5: CONFIRMED (right thing, feasible as scoped),
   REFUTED (wrong or infeasible — say why, with file:line), or UNPROVEN
   (cannot be established from the repo). Attack the estimates, the
   sequencing, and the acceptance criteria, not just the ideas.
2. The three biggest risks the plan misses entirely.
3. Anything in the plan that is theater: work that will not move what a
   customer sees or what the founder can verify.
4. The single highest-value change you would make to the plan.
5. Answer plainly, as if this were your own company and your own money:
   would you run this plan as written, amend it (how), or replace it
   (with what)? Given ads are live and the CA flood starts ~Aug 10, what
   would YOU do in the next 72 hours?

Rules: every claim you make must carry a file:line receipt or be labeled
UNPROVEN. If you find yourself agreeing with everything, you are not done.
