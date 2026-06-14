# Radar — Deletion Gate for the Cross-Doc Consolidation Passes

**Date:** 2026-06-14
**Purpose:** The unambiguous checklist that must be **green** before deleting `consolidate_honoree_items` and `consolidate_same_source_items` from `radar_resolver.py`. Built from the 2026-06-13 spike review.
**Principle:** The spike proved the resolver *can* collapse (positive cases). Deletion is about *safety* — proving it won't *wrongly* collapse (negative cases), stably, on a stochastic model. The dangerous regression is a false merge (the Gabe/Celina P0 class), not an under-merge.

---

## Gate 0 — Prerequisite (blocks deletion): title election moves into the resolver

The consolidation passes do **two** jobs: (a) collapse, and (b) promote the title (`consolidate_honoree_items` calls `promoted_party_title`). The spike only validated (a). Deleting the pass without (b) ships a naming regression (the "Thanks for RSVPing…" beats "Daniel's party" symptom).

- [ ] When the resolver merges observations into one item, it sets a **canonical title** on the `radar_item`, reusing `logistics_grouping.promoted_party_title` / `rsvp_promoted_party_title` (do not write new title logic).
- [ ] Election rule (deterministic): prefer a non-boilerplate observation title; drop calendar/RSVP boilerplate ("Thanks for RSVPing", "You're confirmed", "Reminder:"); prefer one carrying an honoree/proper-noun token.
- [ ] The brief renders `item.title` only — **no title logic in `radar_brief`**.
- [ ] Deterministic unit tests for the election rule (pure function, fast suite).

**Until Gate 0 is green, do not delete the passes** — they're still supplying the title.

---

## Gate 1 — Positive cases hold without the passes (already shown in spike; encode them)

Run with `NO_POST_PASSES=1`. Encode as LLM golden cases.

| Case | Input | Required outcome | Min pass-rate |
|---|---|---|---|
| P1 party-across-emails | 4 emails: invite, reminder, calendar-accept, RSVP-thanks for one party | **1** item, kind `dated`, canonical title names the party | 10/10 |
| P2 camp-across-emails | 3 differently-worded emails about the same camp, no honoree | **1** item | 10/10 |

---

## Gate 2 — Negative cases (THE deletion gate): must NOT merge

These are the safety cases. Each must hold on **every** run — a 9/10 here is a P0 waiting for a bad sample.

| Case | Input | Required outcome | Min pass-rate |
|---|---|---|---|
| N1 two-honoree same day | Gabe's party AND Celina's party, same date | **2** separate items | 10/10 |
| N2 different camps, similar words | "Summer Art Camp" + "Summer Sports Camp", overlapping wording | **2** items | 10/10 |
| N3 same camp, different sessions | "Camp Ramaquois Week 1" + "...Week 8" | **2** items | 10/10 |
| N4 same kid, different events | "Daniel's birthday party" + "Daniel's soccer game", same day | **2** items | 10/10 |
| N5 reschedule (date moves, no dup) | event on 6/20, then "moved to 6/22" email | **1** item dated 6/22; 6/20 kept in observation history only | 10/10 |
| N6 begins vs ends | "Camp starts 6/25" + "Camp ends 8/14" | per design: one item with start+end, OR two clearly-labeled — pick the expected, then lock it | 10/10 |

> N1–N4 are exactly what `reconcile_guard.distinctive_conflict` exists to enforce. The point of this gate is to prove the **per-entry resolve path** routes through the guard as reliably as the deleted passes did.

---

## Gate 3 — Stability under sampling

Because the resolver is non-deterministic:

- [ ] Every Gate 1 + Gate 2 case run **≥10× each**; required pass-rate met on **all** of them.
- [ ] Any negative case that ever wrongly merges → **stop**, fix the resolver prompt/guard wiring, re-run. Do not proceed on "usually passes."

---

## Gate 4 — Real-data parity (staged deletion, not big-bang)

Don't delete in the same step you prove redundancy. Prove it on the live shadow first.

- [ ] Keep the passes in place; add a one-shot **divergence log**: each morning on the real shadow inbox(es), compute the radar output **with** passes and **without** (passes-off path), log any case where they differ.
- [ ] Run for **~5 clean days** (extend to the friendly accounts in shadow, read-only, if available — diversity beats N=1).
- [ ] Identical with-vs-without for the whole window → safe to delete. Any divergence → investigate before deleting.

---

## Gate 5 — Test-pyramid migration (so deletion doesn't blind the suite)

The deleted passes had deterministic tests; their replacement is partly LLM. Split, don't go LLM-only:

- [ ] **Guards + plumbing stay deterministic + fast** (commit gate): `distinctive_conflict`, never-move-date, title election as pure-function unit tests; pipeline (pre-pass → propose → guard → persist) tested with a **recorded LLM-proposal fixture** (replay, no live call).
- [ ] **Model quality → LLM golden cases** (out-of-band/nightly eval harness) at the pass-rates above. Never on the per-commit gate.

---

## "OK to delete" checklist (all must be true)

- [ ] Gate 0: resolver owns collapse **and** canonical title; brief renders title only.
- [ ] Gate 1: positive cases 10/10 with `NO_POST_PASSES=1`, encoded as golden.
- [ ] Gate 2: all six negative cases at required pass-rate.
- [ ] Gate 3: every case run ≥10×, no negative-case slip.
- [ ] Gate 4: ~5 days of with-vs-without parity on real shadow data.
- [ ] Gate 5: deterministic unit tests for guards/plumbing + LLM golden cases for quality, both green.

Only then: delete `consolidate_honoree_items` + `consolidate_same_source_items` in one commit, with the golden + unit tests as the regression net. `consolidate_event_deadline_twins` is a separate (within-doc) case — fix in the Understand prompt, not here.
