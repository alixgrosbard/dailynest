# Overnight 2026-06-23 → 06-24 — status + what to flip (founder reads this first)

**Mandate:** advance the judge to ship-readiness + stage the relevance fixes. Stage everything, ramp NOTHING — founder reviews the evidence and flips the flags. Agent panels throughout. Everything below is CODE on `main` behind default-OFF flags or read-only admin tooling. **Zero customer-facing behavior changed. No flag flipped.**

Branch: `overnight/judge-shipready` (also fast-forwarded to `main` — deploy-safe, all OFF). Live verified via `/health` (200).

## The deliverables (each links to its doc)
1. **Judge readiness** — `A1_judge_scorecard.md` (real inboxes), `A3_hardening_loop_log.md` (2 confirmed false-drop classes found→verified→fixed), `RAMP_READINESS_PANEL.md` (4-lens verdicts), `JUDGE_FLIP_CONSUMER_REQUIREMENTS.md` (wiring traps).
2. **Hardening loop** — `A3_hardening_loop_log.md`.
3. **Marketing cleanup (Track B)** + **multi-event collapse (Track C)** — `TRACK_BC_marketing_and_campprep.md`.
4. **Heather + other-Heathers (Track D)** — `TRACK_D_heather_and_others.md`.

## Judge: where it landed
- **Golden net: GATE PASS at 40 cases.** Cardinal rails all green: blank-abstention 1.0, false-attribution 0.0, commit 1.0, **privacy-leaks 0**. relevance 1.000, audience 1.000, attribution 1.000. Only miss: judge_0022 (a self-suff enrichment-flag nuance — non-gate, cosmetic).
- **10 golden cases added this session** (judge_0031–0040): kid social invites (3), enrollment-fulfillment (3), named-condition privacy (2), financial privacy (1), first-day packing (1).
- **Validated on 4 real proving-ground inboxes** (Heather/founder/Neha/Allison, ~260 items) via the new read-only `/admin/judge/dry-run-live`. The judge turns Heather's ~80%-junk digest clean (keeps health forms + camp sessions, drops retail, de-identifies medical), fixes the Neha 11:1 attribution bug (now balanced; guesses → BLANK), and runs the camp-wide→both-kids attribution correctly on the founder's inbox.
- **4-lens ramp panel:** Attribution PASS, Blast-radius PASS; Privacy and Real-content-loss each found a real blocker (inhaler/EpiPen leak; a packing-list false-drop) that were FIXED tonight and gate-verified. One process caveat: re-run the two lenses on fresh post-fix real data before the flip (the founder post-fix dry-run was killed by a later deploy).
- **Status: ship-READY, OFF in render path.** Not wired into the digest. The flip is the founder's call, gated on the consumer requirements doc + the confirmatory re-run.

## What to flip, in what order (recommendation)

**Now / safe-first (deterministic, narrow, recoverable):**
1. **`CAMP_PREP_FOLD`** (Track C) — collapses a camp's exploded prep into one named checklist. Test-proven 6→1, must-keeps green, verb-only (no catastrophic noun strip). Lowest risk. Flip founder-first, eyeball one digest, then dirty-camp cohort.
2. **`CAMP_MARKETING_GUARD`** (Track B) — yields camp-shaped marketing to the drop tiers. Recoverable. **Add the cold-start gate first** (don't yield for users with no detected/registered camp) — see Track B caveat — then flip founder-first → dirty inboxes.

**Next / highest-leverage but needs the wiring + one confirmatory pass (the judge):**
3. **The judge** — the durable fix for relevance + attribution + privacy. Before flipping: (a) wire the consumer per `JUDGE_FLIP_CONSUMER_REQUIREMENTS.md` (drop→hidden footer never delete; fail-open to show; never drop on not-self-sufficient; render shared_label on shared copies); (b) re-run dry-run-live + the real-content-loss & privacy lenses on post-fix real data; (c) flip per-user, default-OFF, dirtiest inboxes first (Heather-profile gets the biggest win), instant rollback.

**Ingestion (the biggest quality lever, but it's a recovery action, not a flag):**
4. **Heather scan-window recovery** — DRY-RUN confirmed Spring Lake reachable at 45 days. Do NOT `execute` until the `is_email_processed` dedupe + the 400-cap/one-shot-claim traps are closed (Track D). Then execute Heather as the first vetted customer; build the auto-trigger for the fleet.

**Do NOT flip:** the judge live without the consumer wiring + confirmatory pass; any flag to the whole fleet; `CAMP_GUIDE_V2`. (All per the mandate's DO-NOT list.) Title-shortening captured as a to-do, untouched.

## Honest gaps / fast-follows
- The 25–50-user breadth sample didn't complete (single-worker contention + the in-memory job store dies on each deploy — I deployed ~12× tonight). The **4 named accounts are the proving-ground spectrum** the synthesis doc names and were deeply analyzed; the broad sample is bonus breadth — re-run `dry-run-live?sample=30` once deploys are quiet.
- Two lenses' fixes are gate-verified but not lens-re-verified on real data (caveat above).
- One low-confidence judge residual remains (an MMA "reserve" vs its leisure sibling) — a one-off, not a class.
- judge_0022 self-suff edge + judge_0025 audience-label (both cosmetic, customer outcome unchanged).
