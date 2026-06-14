# Radar — Overnight Continuous Run (2026-06-14 → morning)

**For the engineer agent.** Re-read this top-to-bottom whenever your context resets; it is your north star for the night. Your job is to drive the resolver-deletion gate toward green **safely** — never to delete anything, never to ship anything, and never to weaken a safety check to make a test pass.

**The spec for the cases is `docs/RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`.** This doc is the run plan; that doc is the definition of each gate.

---

## Prime directive

Get Gates 0 → 5 to a state where deletion of `consolidate_honoree_items` + `consolidate_same_source_items` is *provably* safe — and leave the actual deletion + any deploy for the founder in the morning. A gate is only "GREEN (clean)" if it passes **without** an overnight edit to the safety layer (see Freeze list). Capability work is yours to iterate; safety is not yours to loosen.

## Operating rules (non-negotiable)

1. **Branch only.** Work on `feature/digest-rebuild`. Never push to `main`. Never deploy. Never send to any customer or any address but the founder's own (and prefer no sends at all overnight).
2. **Never delete the consolidation passes,** even if every gate goes green. Deletion is a morning decision with a human glance.
3. **API key from the environment only.** Read `ANTHROPIC_API_KEY` from the env. Never print it, never echo it in logs, never write it to a file/scratch/commit. If it's missing or a call returns auth failure, **stop and write the summary** — do not improvise.
4. **Cost ceiling.** The gates need only a few hundred LLM calls even at high repetition. Hard-stop and summarize if you exceed **~2,000 resolver/extract calls** total for the night. No infinite loops.
5. **Full deterministic suite stays green** after every change. If you can't keep it green, stop and report.
6. **Commit to the branch frequently** with clear messages (e.g. `gate0: title promotion into resolver via named helpers`) so the morning review reads as a clean sequence. Small commits, not one giant one.
7. **TDD.** Write the test (red) before the code that makes it green. Use the project's executing-plans / TDD discipline.

## The crux: what you MAY iterate vs what is FROZEN

This is the single most important section. Overnight autonomous work on a *safety* gate fails in exactly one way — the agent makes a "must-not-merge" case pass by loosening the guard. Do not be that agent.

**FROZEN — do not edit to make any case pass:**
- `reconcile_guard.py` — `distinctive_conflict`, `safe_merge_group`, `dropped_honorees`, the START/END word lists, the session-number logic.
- The guard-invocation wiring in `radar_resolver.py` (every merge must keep routing through the guard).
- The "never move a date except on a reschedule signal; first-seen date otherwise" rule.
- You may **strengthen** the guard (make it refuse *more*) ONLY as a clearly-labeled proposal: keep it behind a new deterministic test, flag it loudly in the summary as **"GUARD CHANGE — NEEDS REVIEW,"** and report any gate that depends on it as **"GREEN (pending guard-change review)"**, not clean. Never **loosen** the guard (refuse less / merge more) for any reason.

**YOURS to iterate freely (this is how positives get to green):**
- The resolver *propose* prompt / logic (you may make it merge more aggressively — the frozen guard is the safety net that lets you do this safely).
- The extraction / Understand prompt.
- Title election (Gate 0).
- The `NO_POST_PASSES` harness, golden-case definitions, divergence-log instrumentation, fixture-replay harness.

If tuning the proposer to pass a positive (P1/P2) causes a negative (N1–N6) to fail, that is a **real signal**: the guard has a gap. Report it. Do **not** paper over it by loosening anything.

## Worklist (in order; loop where noted)

**1. Gate 0 — redo to spec (do this first; everything depends on it).**
- Move title promotion into the resolver using `promoted_party_title` / `rsvp_promoted_party_title` (the named helpers — not `event_headline`); store the canonical title on the `radar_item`.
- Remove title logic from `radar_brief.py:362–383` so the brief renders `item.title` only. Reconcile with tonight's `1e2363b` (supersede it; don't stack).
- Deterministic unit tests: election picks the clean name, drops calendar/RSVP boilerplate, prefers honoree-bearing titles. Suite green. Commit.

**2. Gate 1 — positives as golden, 10×.**
- Encode P1 (party across 4 emails → 1) and P2 (same camp across 3 emails → 1) as golden cases run through the `NO_POST_PASSES` path. Build the harness so one command runs a case N times.
- Run each **10×**; require 10/10 collapse. If <10/10, iterate the **proposer prompt** (allowed) until stable. Commit the cases + harness.

**3. Gate 2 — negatives as golden, 10× (THE deletion gate).**
- Encode N1–N6 from the gate doc (two-honoree same day → 2; different camps → 2; same camp different sessions → 2; same kid different events → 2; reschedule → 1 moved; begins-vs-ends → per the locked expectation). Run through `NO_POST_PASSES`.
- Run each **10×**; require the safe outcome **10/10**. A single wrong merge in 10 = NOT green.
- **If a negative fails:** that's a guard gap. Per the Freeze rules — report it, optionally propose a *strengthening* behind a test and flag it. Never loosen. Do not mark the gate clean.

**4. Gate 3 — stability.**
- Re-run the full P + N set at higher repetition (e.g. 25× or 50× each, within the cost ceiling) to confirm no rare-sample slips. Record the observed pass-rate per case.

**5. Gate 5 — fixture-replay harness.**
- Capture a recorded LLM-proposal fixture for the canonical cases (one keyed run), wire the deterministic replay so the pipeline (pre-pass → propose → guard → persist) is testable without live calls. Add to the fast suite.

**6. Gate 4 — divergence-log instrumentation.**
- Build (off by default) the passes-on vs passes-off divergence log for the real shadow run, ready for the founder to enable so the ~5-day parity clock can start tomorrow. Do **not** start the clock or enable it on real data overnight.

**7. If everything above is green and you're under budget — harden, don't reach.**
- Add more adversarial negatives you think of (more honoree collisions, near-miss camps, multi-kid contracts), each as a 10× golden case. Expand coverage. Do **not** touch the passes, the guard, `main`, or deploy.

## Continuous-loop behavior

Work the list top-to-bottom. Within Gates 1–3, loop: run → if a *positive* or *plumbing* test is red, iterate the proposer/extraction/harness and re-run → if a *negative* is red, log it and move on (do not loosen). Stop the night when any of these is true, then write the summary:
- All gates green (Gate 4 built-but-not-started, deletion deferred to morning), **or**
- A negative gate fails and needs human judgment, **or**
- You hit the cost ceiling, a missing/invalid key, or you can't keep the suite green.

Do not spin on a single failing negative — one clear write-up is worth more than 50 retries.

## Morning deliverable (write this to `scratch/radar_overnight_summary_2026-06-14.md`, no PII)

A scorecard the founder reads in 60 seconds:
- Per gate (0–5): status — GREEN (clean) / GREEN (pending guard-change review) / RED (why) / NOT STARTED.
- Per case (P1–P2, N1–N6): observed pass-rate (e.g. 10/10, 47/50).
- Any **GUARD CHANGE — NEEDS REVIEW** items, called out at the top.
- The exact command(s) to reproduce the 10× runs.
- Commits made tonight (SHAs + one-line each).
- The single recommended next action, and explicitly: **whether the deletion gate is green enough to delete the 2 passes in the morning** (your recommendation, not your action).

Remember: the win condition for tonight is a **trustworthy green-or-red verdict on the deletion gate**, not a deletion. Build the proof; let the founder pull the trigger.
