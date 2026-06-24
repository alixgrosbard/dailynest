# Judge go-live plan — from shadow (now) to safe fleet apply

**Date:** 2026-06-24
**Current state (verified):** `JUDGE_RENDER_ENABLED=1`, `JUDGE_RENDER_SHADOW` unset → **shadow mode, fleet-wide, log-only.** The judge computes a verdict per item and logs what it *would* show/compress/hide/relabel; `apply_judge` mutates the digest **only when shadow=False**, so customer output is unchanged. Step 1 is done.
**Goal:** get the judge *applying* (the durable "block all marketing + fix attribution + protect privacy" fix) without hiding any real content — by widening exposure in watched waves, never one fleet flip.

---

## The contract already built (audit-verified)
`judge_consumer.apply_judge`: drop → recoverable **Hidden footer** (never delete); **fail-open** (any per-item error keeps the item shown); only `relevance=='drop'` hides; `self_sufficient=False` never drops; **over-blank guard** never erases a confident prior kid; attribution is additive; enrichment may only add, never downgrade. Gate PASS at 42 cases, cardinal rails green.

## Steps from here (in order — do not skip)

**1. ✅ Shadow on, fleet-wide.** Done. Let it run **a few digest cycles (~1–2 days)** so the `[judge-consumer]` shadow logs accumulate a real fleet before/after.

**2. Pull the fleet shadow diff.** Collect the per-item would-show / would-hide / would-relabel across all users → the candidate pool. (Read-only.)

**3. GATE A — re-run the Privacy + Real-content-loss lenses on POST-FIX shadow data.** The ramp panel found + fixed two blockers, but ran *before* the fixes — they're gate-verified, not lens-re-verified on real post-fix inboxes. Re-run both lenses on the shadow output. Must come back clean.

**4. GATE B — independent review of the would-hide pool vs the answer key.** Reviewer checks the shadow's would-hide list against `scratch/JUDGE_ANSWER_KEY_2026-06-23.md` + the breadth sample: **zero real kid/school/camp items hidden** (HCD theme day, Brearley, Green School/Southampton/Walden, birthday parties all must be would-SHOW). This breaks the "judge graded by its builder" circularity.

**5. ⛔ BUILD THE COHORT GATE — the blocker before any apply.** `apply_judge` is currently **global**: flipping `JUDGE_RENDER_SHADOW` off applies it to **everyone at once.** There is no founder-first/cohort capability. **Add a per-user allowlist** to the consumer (the dead-but-parked-allowlist pattern) so apply can be enabled for a cohort while everyone else stays in shadow. *This must exist before shadow is turned off* — otherwise the only options are "log-only" or "live for all," and the watched-wave rollout is impossible.

**6. Land the two founder rulings as golden cases** (both decided): enrollment does NOT override dropping an org's solicitations (transaction-direction wins even for your own camp); a clearly-kid party on a no-roster account → show BLANK.

**7. FLIP APPLY — founder-first, then watched waves.** With the cohort gate: enable apply for the **founder account only** → read the actual sent digests for a few days → expand to a small friendly cohort → watch → widen in waves → fleet **only after each wave stays clean.**

## Rollback (instant, at every step)
Re-enable shadow fleet-wide (`JUDGE_RENDER_SHADOW=1`, or just keep it unset) → the judge reverts to log-only for everyone immediately, no redeploy. Per-cohort rollback = remove the user(s) from the apply allowlist.

## Parallel, independent of the judge — retroactive transactional cleanser
For immediate relief on *already-extracted* order/receipt items (Fanatics, FreshDirect, etc.): an admin tool that finds existing `pending_events`/`action_items` matching the transactional signature and **recoverable-hides** them (not deletes), **dry-run → founder review → execute**, scoped to the bounded transactional class only (a retroactive *promo* sweep has the same over-drop risk as a forward one). Partly subsumed once the judge applies (re-judge cleans existing items), but useful now.

## What NOT to do
- Do **not** turn `JUDGE_RENDER_SHADOW` off until steps 3–5 are done (that's the judge live for everyone).
- Do **not** build a broad deterministic "block all promo" filter — it drops real kid content; that's exactly what the judge replaces.
