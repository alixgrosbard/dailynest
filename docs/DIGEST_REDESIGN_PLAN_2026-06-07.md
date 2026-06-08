# DailyNest Digest Redesign — Final Plan

**Date:** 2026-06-07
**Companion to:** `docs/DIGEST_SYSTEM_VISION_2026-06-07.md` (the north star)
**Status:** Plan of record. Built from the two-engineer design review. The first step is executed on a separate branch; no production code is touched.

---

## 0. What this plan is

The vision doc argued *where we're going*: from a stream processor that re-derives the family from raw email every morning to a **provenance-backed family world-model that the digest is projected from.** This doc is the disciplined version after a senior engineer pushed back hard on cost, latency, and the single-worker/SQLite reality. It says:

1. **What an A+ email actually is** — a concrete, scoreable rubric, because "flawless" is meaningless until it's measured.
2. **The architecture we agreed on** — evolve, not rebuild; entity identity + provenance on the store we already have.
3. **How we prove it works *before* building it** — the validation ladder.
4. **The sequence** — riskiest assumption first, each step shippable alone.

The two engineers converged on this. The disagreements that survived are called out explicitly in §6.

---

## 1. What an A+ email looks like (the scoreable definition of "flawless")

This is the target the eval scores against. Every dimension is a thing we can check on a real digest.

### 1.1 The five properties of an A+ digest

**A. Clear names — the right child, every time, named like a human.**
- Every item is attributed to the **specific child** it concerns (`Jack`), or to `Family` *only* when it genuinely concerns the whole household — never as a dumping ground for "couldn't decide."
- The **event title is a clean, human phrase** a parent understands at a glance: `Picture Day`, `Field trip to the Botanic Garden`, `Soccer practice`. Never a garbled fragment (`Charlie,louie`), never vendor boilerplate (`Spring Session Concludes`), never the parent's own name as a child.
- A child's name renders consistently even if stored as a near-variant (`Benji`/`Benjamin`, `Charlie B.`/`Charlie`).
- **Fail conditions:** wrong kid; `Family` used to hide an unresolved attribution; vague/garbled title; parent-name-as-child.

**B. Clear context — each item says what it is and what to do.**
- Every item carries, when the source provides it: **date, time, place, and the action.** A to-do states the actual task and its deadline: `Field-trip permission slip — sign and send back by Friday`, not `Permission Slip`.
- Logistics that belong to an event (bring a swimsuit, drop-off 8:30) are **attached to that event**, visibly, not folded into invisible description text.
- An item with a date behind a link gets a real breadcrumb (`RSVP for Mia's party — opens in Paperless Post`), never a silent drop and never a fabricated date.
- **Fail conditions:** missing the date/time/place that *was* in the source; bare title with no action; logistics dropped; a date that isn't in the source (fabrication).

**C. Affordances — the right buttons, on every item, including recovery.**
- **Per item:** `+ Calendar`, `Edit`, `Dismiss`, `Who's got it?` (co-parent assignment), and a quiet `See email`.
- **Recovery is first-class:** anything the system chooses to hide or trim appears in a `We set aside N items` footer with one-tap **Add** — collapse, never silently delete. Overflow (`+N more`) links work in the live path, not just a dead legacy path.
- **Undated/standing to-dos have a home** (an `Ongoing` bucket) and **persist until handled or past due** — an open permission slip re-shows every day until it's done, not just the day its email arrived.
- **Fail conditions:** an item with no way to act on it; anything removed with no recovery surface; an undated to-do that renders nowhere; a deadline to-do that stops appearing before its deadline.

**D. Ordering — the important things lead.**
- Sections in priority order: **Today → This Week → Coming Up → Ongoing (undated/standing) → Set aside (collapsed).** Within a section, sort by urgency: a deadline tomorrow beats a save-the-date in October.
- Time-sensitive, parent-action-required items (permission slip due, RSVP closing) lead over informational ones (newsletter recap).
- **Fail conditions:** a far-off item above an imminent deadline; an action-required item buried below informational noise.

**E. Trust — nothing missed, nothing invented, nothing duplicated.**
- **Never miss:** every real, kid-relevant item in the scanned window appears somewhere (a section or the recoverable footer). Completeness is auditable, not hoped for.
- **Never invent:** every dated item traces to a verbatim source span. No span, no date.
- **Never duplicate:** one real-world event is one row, even when five emails mention it and one reschedules it.
- **When unsure, flag — don't drop:** low-confidence items render in a small `Worth a quick check` block, not deleted.
- **Fail conditions:** any silent drop; any fabrication; any duplicate; an uncertain item discarded instead of flagged.

### 1.2 Annotated A+ example (target render)

```
DailyNest — Thursday, June 11

▸ TODAY
  Jack · Field Day
    9:00 AM · ECFS lower field · wear class color (blue)
    [+ Calendar] [Edit] [Who's got it?] · See email

▸ THIS WEEK
  Lucie · Ballet recital
    Sat Jun 13 · 2:00 PM · Brooklyn Music School
    Bring: tights, hair in a bun
    [+ Calendar] [Edit] [Who's got it?] · See email

▸ COMING UP
  Jack · Steve & Kate Camp — Session 2 begins
    Mon Jun 23 · drop-off 8:30 AM · bring swimsuit + lunch
    [+ Calendar] [Edit] · See email

▸ ONGOING — needs you
  Sarah · RSVP for Mia's birthday party
    Opens in Paperless Post · no date in email — tap to view
    [Add to calendar] [Mark done] [Who's got it?] · See email
  Jack · Field-trip permission slip
    Due Fri Jun 12 · sign and send back
    [Mark done] [Who's got it?] · See email

▸ SET ASIDE  (2)  ›   ← collapsed; tap to expand, each has one-tap Add
```

What makes it A+: every row names the real kid; every row has date/time/place/action *as stated in the source*; camp logistics ride with the camp event; the undated Paperless Post RSVP has a home and an honest "no date in email" instead of a fabricated one or a silent drop; the permission slip persists with its deadline; nothing is deleted — the two set-aside items are one tap from returning.

### 1.3 The scoring rubric (what the eval computes per digest)

| Dimension | Metric | Gate |
|---|---|---|
| **Completeness / no-drop** | recall = (expected items present) / (expected items) | **≥ baseline; never regresses.** Headline metric. |
| **No-fabrication** | count of items with no grounding span | **0. One fabrication fails the case.** |
| **Attribution** | (items on correct child) / (items) | ≥ baseline |
| **No-duplication** | (distinct real events rendered once) / (real events) | ≥ baseline |
| **Ordering / lead** | nDCG of render order vs expected priority | ≥ baseline |
| **Title/context quality** | LLM-judge rubric score (names clear, action stated) | ≥ baseline |
| **Recoverability** | (hidden items reachable via footer) / (hidden items) | **1.0 — nothing hidden without recovery** |

Recall, fabrication, attribution, duplication, and recoverability are **deterministic** (set comparison over canonical items + their spans). Ordering and title quality use an **LLM judge** — the only subjective dimensions, and the lowest-weighted.

---

## 2. The architecture we're building toward (decided)

**Evolve the relational store we already have into the authoritative family model. Do not introduce event-sourcing, a graph DB, or a rewrite.** The destination, in concrete terms:

1. **Entity identity.** A real-world event has a stable identity (`kid + canonical-title + date-proximity + thread`). New mentions **resolve to and update** the existing entity instead of inserting a near-duplicate row. This is the change that retires the 8 dedup passes and makes re-scans idempotent. *The acceptance test is evidence-based: the eval shows zero new duplicates and shadow-replay proves each removed dedup pass is now redundant — we delete on evidence, never as a target.*

2. **Provenance as a three-state trust label** (not a binary existence gate):
   - clean source span → dated event, shown normally;
   - weak/ambiguous span → dated event, shown in the **flag block** (`Worth a quick check`);
   - no date at all → an **undated task with a home**, never a fabricated date.
   - Guardrail: if more than a small ceiling of items land in the flag block, the span-matcher is broken — that's a stop-ship signal, not something to tune later.

3. **Holistic, incremental reconciliation.** One bounded reasoning pass per family per digest reads **today's delta against the existing canonical state** (not the whole inbox from zero), pre-grouped cheaply by thread/sender, and emits operations (create / update / cancel / confirm). Concentrate the AI budget here; fund it by deleting the dozen cheap per-email validator/dedup calls. **Runs in the background, never on the gunicorn worker.**
   - Because incremental state *accumulates* error where today's stateless re-derivation self-heals, this is paired with a **periodic full reconcile** (the ≥35-day re-scan) to flush drift.

4. **Observable suppression.** Every byte-cap trim, learned-pattern hide, and dedup collapse becomes a **logged disposition with a user-visible recovery surface.** Render is a projection of a store where nothing exists without a disposition; "silent drop" becomes unrepresentable.

5. **Ingestion recall first.** None of the above matters for "never miss" if we never scanned the email. Widen the scan window (cheap, `processed_emails` keeps it idempotent), stop dropping `.com` ESP camp/school senders and Gmail-"Social" invites before the kid checks run, and honor forwarded/self-forwarded capture.

These five map directly onto the recall/hide audit's 29 findings and onto the existing founder-gated experiments (`date_provenance`, `event_consolidation`, `canonical_assembly`, LUP) — this is promotion of what exists, not green-field.

---

## 3. How we prove it works before building it (the validation ladder)

Each rung is a gate. Climb only on green. Nothing reaches a customer — including the founder — before offline evidence on real history says it works.

**Rung 0 — Eval harness + baseline (offline, no pipeline code).**
Build the harness; score the *current* system to get a baseline (recall, precision, attribution, duplication, ordering, recoverability). Seed the golden set from the 29 recall-audit findings + a sample of normal days. **This is Step 1 of execution.**

**Rung 1 — Spike the load-bearing assumption (offline script).**
Hand-label ~200 real reschedule/duplicate cases; implement *only* the deterministic entity-resolution key; measure match rate vs the labels.
- ≥95% → cheap upsert is real; the moves are separable.
- ~70% → resolution needs the LLM; the architecture's shape changes. **This gates the whole roadmap.**
Run the parallel spike: cost of relocating canonical-assembly logic (grade guard, family-noise) out of `main.py` into the store.

**Rung 2 — Replay the new engine over real history (offline, pure function).**
Build the engine as `emails → canonical digest` with no DB writes/sends. Replay 30–60 days of real mail for the founder + consented accounts, **chronologically** (which also tests drift accumulation). Diff against the golden set and against what we actually sent; **human-judge only the deltas.** Measures quality *and* latency/cost on real data, zero customer exposure.

**Rung 3 — Founder live, shadow mode.** Wire into the live pipeline but **don't send** the new digest — log it to `/admin` alongside the real one. Founder compares daily ~1 week.

**Rung 4 — Founder live, real send.** Founder receives the new digest for real (the proven `date_provenance`/`semantic_reconcile` ramp pattern). ~1 week.

**Rung 5 — 2 friendlies, shadow then live.** Pick deliberately: **one must be the highest-volume inbox** (Becky, 29-row days) where reconciliation and latency are actually stressed.

**Gates between rungs:** recall ≥ baseline, **zero fabrications**, attribution ≥ baseline, p95 latency under the per-family budget, flag-block under its ceiling. Any red → drop back to offline, fix, re-replay. Never debug a regression on a customer that a script could have caught on the laptop.

---

## 4. The sequence (highest-leverage first, each shippable alone)

Ordered for **risk and independence**, front-loading cheap wins that don't depend on the rebuild.

1. **Eval harness + shadow-replay + baseline.** (Rung 0/2 tooling.) Near-zero customer AI spend; runs off-worker. Everything depends on it. **← Step 1, executed now on a branch.**
2. **Two gating spikes** (Rung 1): entity-resolution accuracy, and the `main.py` assembly-migration cost. *These decide whether the rest of the sequence is even the right shape.*
3. **Ingestion recall** — widen scan window + re-scan; re-route the `.com` marketing-sender block below the positive kid/school tiers; stop excluding Gmail "Social" invites; honor forwards. *(Recall-audit findings 1, 3, 5, 6, 17.)* Cheap, independent, directly serves "never miss."
4. **Observable suppression** — undated-to-do bucket, durable "still open" resurfacing, "+N more" in the live path, every drop routed to the recoverable footer. *(Findings 2, 11, 16; dismiss-overreach 4, 15.)* Biggest trust win per line; independent of the rebuild.
5. **Provenance write-constraint** (three-state) — promote `date_provenance` off the founder gate, eval-gated ramp. Kills fabrication.
6. **Entity-identity upserts** — replace the `(date,title)` fuzzy insert with identity-resolved upsert; delete dedup passes *as the eval proves each redundant*. Kills duplication + re-scan drift.
7. **Holistic incremental reconciliation** (+ bounded completeness critic for newsletter sampling, + bounded link/PDF fetch for trusted camp senders) — promote `event_consolidation`/`semantic_reconcile` to the spine, clustered + incremental, background only. Where the AI budget concentrates; funded by deleting validators.

Steps 3 and 4 are pure recall/trust wins shippable immediately behind the eval — they don't wait on the spikes. Steps 5–7 are gated on Rung 1 coming back green.

---

## 5. Where the AI budget goes

> One strong **incremental** reconciliation pass per family per digest (Step 7), funded by deleting the dozen cheap per-email validator/dedup calls. Reserve cheap models (Haiku-tier) for the two bounded sub-checks only — the completeness critic and the grounding verifier. All of it in the background job; none on the request path.

This is higher quality-per-dollar than N cheap calls + 12 heuristic passes, and it's where cross-email context (the "I remember Tuesday's email" reconciliation) actually lives.

---

## 6. Disagreements that survived the review (called out honestly)

- **"Delete the 8 dedup passes" as a success metric.** Rejected as a *target*; accepted as an expected *result*. Some passes guard cases the per-entity upsert won't see (cross-inbox household dedup, render-time exact-datetime noise). Delete on shadow-replay evidence, not on principle.
- **Provenance fail-closed recall risk.** Resolved by the three-state model (clean → shown; weak → flagged; none → undated task), not by weakening the constraint — with a hard ceiling on the flag block.
- **Completeness critic vs. link-fetch.** They are different holes (sampling vs. PDFs). Both kept, but the critic is folded into the reconciliation pass as one bounded verify step, not a separate open agent. It must prove it catches sampling on the golden set before it ramps.
- **"Incremental = fast" hides a cost.** Stateful reconciliation accumulates error; stateless self-heals. Incremental daily is paired with a periodic full reconcile (the re-scan) to flush drift.

---

## 7. Rebuild vs evolve — the call

**Evolve.** Every organ of the target already exists in the repo, founder-gated or bolted-on: `date_provenance.py` (provenance), `event_consolidation.py`/`semantic_reconcile` (reconciliation), `canonical_assembly.py` (the projection seam), LUP (learning), the Haiku verifier (grounding), and the `pending_events`/`action_items`/`extracted_entities` tables (the store). The work is to promote these to the load-bearing spine, delete the heuristic chain they compensate for, and let the eval prove every step. A from-scratch rebuild would throw away the edge-case knowledge encoded in those experiments and is the wrong move for a solo founder on SQLite + a single Render worker.

---

## 8. Step 1 — what gets built now (on a separate branch, no production code touched)

The eval harness, as **new files only**:

- `eval/` package: golden-case schema, a deterministic scorer for the §1.3 rubric, an LLM-judge stub for the two subjective dimensions, and a diff-replay runner skeleton.
- `eval/golden/` seed cases authored from the recall-audit findings (real failure shapes, anonymized).
- `tests/test_eval_harness.py` so the harness itself is regression-guarded and fits the existing pytest convention.
- A short `eval/README.md` describing how to add a golden case and run the scorer.

No import of or change to `main.py`, `digest_sender.py`, `claude_parser.py`, `smart_scanner.py`, or any other production module. The harness reads digest-shaped data structures; it does not run the live pipeline yet. That keeps Step 1 a pure, additive, zero-risk foundation — exactly the safety rope the rest of the climb hangs from.

---

## 9. Senior review — corrections applied (this is the final plan)

An independent senior engineer reviewed §1–8 against the real code and found the plan was written against a **stale and partly fictional picture of the repo.** The corrections below are now part of the plan. They don't change the strategy (eval-first, evolve, provenance, entity-resolution) — they fix where it's wrong about reality.

**9.1 — Branch from `main`, not from here. (Load-bearing.)**
Verified: the working branch `feature/sms-capture` is **332 commits behind `origin/main`**. Every architecture module the plan leans on (`date_provenance.py`, `event_consolidation.py`, `canonical_assembly.py`, `semantic_reconciliation.py`, `grade_utils.py`, `attribution_rules.py`, `family_filters.py`) is **absent here and present on `main`**, and `docs/RECALL_HIDE_AUDIT_2026-06-03.md` (the golden-set seed) is **only on `main`.** Therefore Step 1's branch is cut from `origin/main`, in an isolated **git worktree** so the in-progress SMS work in this tree is untouched. Also corrected: the module is `semantic_reconciliation.py` (not `semantic_reconcile`); `kid_identity_resolver.py` is **not a module** even on main (resolver logic is inline in `main.py`) — the plan must not reference it as a file.

**9.2 — Most "founder-gated experiments awaiting promotion" are already ramped fleet-wide.**
On `main`, `event_consolidation` and the `canonical_assembly` seam (grade guard, dismiss-scoping) and `family_filters.apply_family_noise_guard` (with recoverable `mark_event_hidden` dispositions) are **already live for all users.** Only `date_provenance` and `semantic_reconciliation` remain genuinely founder-gated. Consequences: (a) §2/§7's "promote the five organs" is partly *already done* — "observable suppression" (Step 4) is partly built, not greenfield; (b) Steps 6–7 would be **rewriting already-ramped code**, so the eval baseline must be measured on `main`'s *real current behavior*, or every "≥ baseline" gate compares against a fiction.

**9.3 — Step 1 cannot auto-score real pipeline output yet; the grounding metric has a circular dependency. (Honest re-scope.)**
Two facts from the code: (1) parsed events carry `source_email_id` (a Gmail message id) but **no persisted verbatim span** — so the scorer's "no grounding span → fabrication" gate and the vision's "every item points at its source text" keystone have **nothing to read** today; `date_provenance` re-derives grounding at digest time, it doesn't store a span. (2) Both "faithful" paths emit **HTML, not structured data** (`/admin/last-digest/<email>` = stored sent HTML; `/admin/render-digest/<email>` is explicitly *not* faithful — skips `main.py` canonical assembly). So:
- **Step 1 is a `golden → golden` harness**: hand-authored *expected* digests scored against hand-authored *captured* outputs. It does **not** pull live pipeline output, and it does not import production code. That keeps the "no production code touched" guarantee real.
- Two prerequisites are split out as **Step 1.5 (touches production code, not part of Step 1):** (a) persist a **provenance span** on the event write path; (b) add a **structured-export seam** in `main.py` so the harness can later score real runs. Until 1.5 lands, "no-fabrication" is scored only on golden cases authored *with* spans — the eval gates the architecture change it also depends on, so the dependency is sequenced explicitly rather than pretended away.

**9.4 — "Deterministic set comparison" hides a recursive entity-resolution problem.**
Matching an *expected* item to an *actual* item is itself fuzzy (the whole point is that titles change: `Spring Session Concludes` → `Swim session ends`). A loose matcher hides recall regressions; a strict one reports false fabrications on pure rewording. Correction: the alignment step is **not** claimed deterministic. Match on `(kid, date)` first, fall back to a normalized-title similarity threshold, and **report items unmatched on either side separately** rather than folding them silently into recall/fabrication. Determinism is claimed only for metrics computed *after* alignment is fixed.

**9.5 — Golden set: size, balance, and the anonymizer are real deliverables, not a bullet.**
Seeding only from the 29 recall-audit findings is **failure-biased** — it won't catch a regression on a normal, currently-correct day. Corrections: target **150–200 cases with ≥60% normal days** before the eval may *block* a merge; until then it's **advisory only**. The **anonymizer is its own deliverable inside Step 1**, unit-tested, with a PII-review checkpoint — scrubbing names/addresses/schools while preserving the logic-path-determining structure (relative dates, sender-domain→kid signal, forwarded headers, attachment bodies) is hard and slow, and it's the single biggest schedule risk in the whole plan. Treat it as such.

**9.6 — Rung 1 needs a real middle-case rule (the ~85% outcome).**
Given documented brittleness (`camp_match_substring_brittle` word-order failures, grade sentinels), the spike will likely land between 95% and 70%. Decision rule:
- **≥95%** → pure deterministic upsert.
- **80–95%** → deterministic key as **candidate-generator only**, with a bounded LLM tiebreak on *ambiguous pairs only*.
- **<80%** → resolver is **LLM-primary**; the cheap-upsert story is dead and the architecture shape changes.
And deleting any dedup pass (Step 6) requires the eval to show **no new duplicates on the normal-day population**, not just on the failure-seeded cases.

**9.7 — Resequence Steps 3 & 4; they are not cleanly independent of the rebuild.**
- **Step 3 (ingestion):** the Gmail-"Social" invite carve-out is **already shipped** (`smart_scanner.py`), and the marketing-sender cascade is a tuned, fleet-wide hot path where re-ordering tiers is a **precision/recall tradeoff**, not a free win. Treat the cascade reorder as a gated precision experiment with its own before/after on the marketing-suppression audit.
- **Step 4 (observable suppression):** its byte-cap/dedup recovery work edits the **same `add_pending_event` fuzzy-dedup and render byte-caps that Step 6 rewrites** → doing it first creates rework. Correction: keep only the genuinely additive parts of Step 4 early (undated-to-do bucket, durable "still open" resurfacing — these append to `action_items`, outside the dedup path); move the byte-cap/dedup recovery work to **after Step 6.**

**9.8 — Smaller but real.**
- **Budget arithmetic (§5) is wrong as stated.** The "dozen validators/dedup passes" are **deterministic Python, not AI calls** — deleting them frees almost no AI budget. The real trade is fewer-but-bigger Anthropic calls vs. current parser batches; re-derive it from `claude_usage.py`, don't assert it.
- **Latency is tested too late.** Add an explicit **p95-at-high-volume measurement at Rung 2** (on replayed data) rather than first discovering it at Rung 5 on Becky's live inbox.

**Net:** strategy unchanged; the plan is now branched correctly, scoped honestly (Step 1 = golden→golden, no production import; provenance span + export seam are Step 1.5), de-circularized, and resequenced so early steps don't get rewritten by later ones. Step 1 as executed below reflects all of this.

---

## 10. Field feedback — amendments from a live digest-fixing night (2026-06-07)

A second engineer spent the night hand-fixing real broken digests (Rachel's stale render, the dismissal-burial bug, the hardcoded `ramapocamp.com` bus backstop) and reviewed this plan against that experience. They signed off on the direction and confirmed the diagnosis from the inside: Rachel's digest was rendering events parsed days ago, *before* the fixes — because the digest re-derives from raw email instead of projecting a maintained model. "We fixed the parser ≠ the customer's digest is fixed" is the whole case for the world-model. Six amendments and one strategic reframe are now part of the plan.

**10.1 — Durable, resumable background execution is a first-class workstream, not an aside.**
The plan leans on "runs in the background, never on the request path" as if that settles it. It doesn't. On this single-worker + constant-deploy host, background jobs get **killed every few minutes by deploy restarts** — tonight that killed a camp backfill, camp re-parses, and render-digest poll tokens repeatedly. Move 3 (holistic reconciliation) and especially the §6 "periodic full reconcile" are large background workloads that **cannot just be 'background' — they must be durable and resumable**, backed by a DB queue with checkpointing and idempotent steps (a pattern that had to be hand-built tonight just to drain a one-time backfill). **New requirement:** before Move 3 ships, a durable-job substrate (DB-backed work queue, checkpoint/resume, restart-safe, observable) exists and is proven on a real backfill. Treat "durable background execution on a flaky single worker" as its own deliverable with its own tests. **Review correction:** scope this precisely. The *daily per-family reconciliation pass* is small and self-checkpointing (a restart loses at most one family's in-flight run) — it does **not** need the heavy substrate. The substrate requirement attaches to the **fleet-scale jobs**: the periodic full reconcile and the historical migration (10.2). And it is **not greenfield** — the LUP aggregator's cross-cron resumability and the `scan_jobs` table are existing prior art to generalize, not invent.

**10.2 — There is no story for the existing wrong stored data. Add a historical re-derivation section. (Biggest gap.)**
The plan is forward-looking — a better engine for *new* mail. But tens of thousands of already-stored events, parsed by the old pipeline, are **what renders today.** Ship the world-model and customers still see stale junk for weeks. Tonight proved fixing stored data is slow and operationally hard (a fleet camp backfill is ~15 hours and keeps getting killed). **New section / workstream — Historical state re-derivation:** a re-parse/re-reconcile of stored `pending_events`/`action_items` against the new engine, run on the durable substrate from 10.1, idempotent, resumable, observable, prioritized by *who renders something wrong now* (camp-season cohort first). This is the **bridge** between "new engine shipped" and "customers' digests actually fixed," and it's currently missing. It blocks the perceived value of every later Move. **Review corrections (two hard edges the feedback undersells):** (a) re-deriving a stored event's provenance span means re-fetching its original email — and emails that aged out of Gmail or the scan window **can never be backfilled with a span**; those stay *legacy-ungrounded* (kept, never deleted, never fabricated-into), so the migration is "re-derive what's re-fetchable, mark the rest." (b) If Rung-1 lands on LLM-primary resolution, re-running tens of thousands of stored events through the reconciler is a **real dollar cost** — the migration is a budget line, not just an ops line, and it should be priced before it runs. *(Embryonic tooling already exists: `/admin/forget-emails` + `/admin/reattribute-all` re-derive stored state today; generalize that onto the durable substrate rather than building migration from zero.)*

**10.3 — Elevate provenance-span persistence to Move 0.5 (right behind the harness).**
§9.3 correctly spotted that today's events carry only `source_email_id`, no verbatim span — so the eval's headline no-fabrication gate and the entire provenance-write-constraint have **nothing to read.** But it filed this as a side-step. It is the true load-bearing first dependency: almost everything downstream needs it. **Change:** promote span-persistence from "Step 1.5, later" to **Move 0.5**, sequenced immediately after the harness and before the ingestion/suppression work. (It's a small additive schema change — a `source_span` column populated at write time — and it unblocks deterministic grounding on **newly-written** events.) **Review precision:** Move 0.5 grounds *new* data only; the existing span-less corpus stays ungrounded until the migration (10.2) re-derives what it can. So "the eval scores real grounding" is true for new events on day one, and for old events only after the migration — sequence the claims accordingly.

**10.4 — Don't let the anonymizer block the flywheel.**
§9.5 rightly flags the anonymizer as the biggest schedule risk — and the night confirms the hard part: the very structure that makes a case hard (a CampSpot confirmation, a forwarded ECFS email, a dateless bus email) is exactly what's hard to preserve through scrubbing. **Change:** do **not** gate Move 0 on the anonymizer. Start the eval **this week on the founder's own inbox + a few explicitly-consented friendlies** (no anonymization needed) to get scoring + shadow-replay running immediately. The anonymizer becomes a **parallel track** for *scaling* the golden set to the ≥150/≥60%-normal gating bar later. Consent-first now; anonymize-to-scale later. **Review correction (privacy):** "no anonymization needed" is safe only for the **ephemeral shadow-replay on a laptop**. The moment a golden case derived from a real inbox is **committed to the repo**, a real kid's name/school/party details enter git history permanently — and consent-to-be-evaluated is not consent-to-be-in-a-repo. So: run unscrubbed locally, but **committed** golden cases are at least lightly scrubbed, or the real-data golden dir is gitignored / kept in a private store. (The seed cases in `eval/golden/` are already synthetic for exactly this reason.)

**10.5 — A clean store does not automatically produce an A+ render. Rebuild the projection layer explicitly.**
Tonight's *worst* failures were at the render/projection layer, not the store: the dismissal got buried by General-School demotion; the byte-cap ate real events; schoolwide compaction stripped the time; ordering was wrong. "Fix the model" would not have fixed the dismissal that was actually fixed tonight. The §1 rubric already scores these (ordering, titles, recoverability) — good — but the plan reads store-centric (§2). **Change:** name the **projection/render layer rebuild as its own workstream**, parallel to the store work, gated by the same eval. The store guarantees "nothing missing/invented/duplicated"; the projection layer guarantees "named clearly, led correctly, nothing eaten on the way out." Both are required for A+; neither is sufficient alone.

**10.6 — Add the cross-kid task-identity case to the Rung-1 spike.**
Tonight's Cocoon contract was *one task split across two kids* — is that one entity or two? The deterministic resolution key (kid + title + date + thread) won't obviously handle a single real-world obligation that legitimately fans out to multiple children. **Change:** the Rung-1 entity-resolution spike (§3, §9.6) must include cross-kid task-identity cases in its hand-labeled set, and the decision rule must cover them. This is a real hard case that could quietly break the "cheap deterministic upsert" story.

**10.7 — Strategic reframe: keep shipping the targeted fixes as the bridge, and make the eval score them.**
This is a multi-month arc and **camp season is now** — customers see broken digests *this week*. Move 0 → Move 7 is a long road; you cannot tell the summer-churn cohort "hold on, we're rebuilding." So the targeted patches (the bus, the dismissal) **keep shipping as the bridge** — and the moment the harness exists, **every patch gets a regression test in the golden set.** That reframes Move 0 from "future-engine tooling" into **"the thing that makes tonight's firefighting safe":** the patches aren't separate from the plan, they're the eval's *first customers*, and the day the harness lands the patch-treadmill stops being blind. **Concretely:** every targeted digest fix from here forward lands with a golden case that pins the bug fixed and guards against its regression. **Review guardrail:** the case's `expected` must encode the **A+ correct answer, authored deliberately — not a snapshot of what the hotfix happened to output.** A patch written under fire can be subtly wrong; if the golden case just records its output, the eval ratifies the patch and locks in its blind spot. "Every patch gets a case" stops the treadmill only when the case pins *correct*, not *shipped*.

### Revised sequence (incorporating §9 + §10)

0. **Eval harness + shadow-replay + baseline** — on founder inbox + consented friendlies (no anonymizer gate). *Every targeted fix from now on adds a golden case (10.7).* **← Step 1, done on this branch.**
0.5. **Provenance-span persistence** — `source_span` at write time; unblocks deterministic grounding on real data (10.3).
1. **Two gating spikes** — entity-resolution accuracy *incl. cross-kid task identity* (10.6); `main.py` assembly-migration cost.
2. **Ingestion recall** — scan window, marketing-tier order (gated precision experiment), forwards.
3. **Observable suppression — additive parts only** (undated bucket, durable resurfacing); byte-cap/dedup recovery deferred to after entity upserts.
4. **Durable background substrate** — DB-backed resumable queue, restart-safe, proven on a real backfill (10.1). *Prerequisite for 6, 7, and the migration.*
5. **Provenance write-constraint** (three-state) — eval-gated ramp.
6. **Entity-identity upserts** — replace `(date,title)` insert; delete dedup passes on evidence; then land the deferred byte-cap/dedup recovery from step 3.
7. **Historical state re-derivation** — re-reconcile stored events on the durable substrate, camp-season cohort first (10.2). *The bridge to customers actually seeing fixes.*
8. **Holistic incremental reconciliation + projection-layer rebuild** — the store engine and the render engine, both eval-gated (10.5). Completeness critic + bounded link fetch fold in here.

Parallel track throughout: **anonymizer** (to scale the golden set past the gating bar) and **continued targeted fixes** (each with its golden case).

---

## 11. Pace — faster than two weeks, without moving the gates

The "~2 weeks" figure quoted earlier was a *serial* reading of the validation ladder. That reading is wrong, and the real plan is faster — because the calendar compresses even though the gates never move. These two truths are not in tension:

> **Speed comes from parallelism and from the patches delivering value continuously. Correctness comes from the gates — green-before-ramp, zero fabrications, recall ≥ baseline — which do not move. The single move that destroys *both* is shipping a structural change to the fleet without the eval. That is the move that caused tonight.**

**Why it's already faster than it looks:**
- **Move 0 is done.** The harness was built tonight — green, on this branch. We're not at the starting line; we're past it.
- **The ladder is not serial.** Three tracks run at once from day one:
  - **Ship track (customer value *now*):** targeted fixes keep going (the bus, the dismissal), each landing with a golden case. Customers get fixes this week; the eval makes them no longer blind.
  - **Foundation track (days, not weeks):** Move 0.5 span column (additive, ~1 day) → eval + shadow-replay live on founder + 2 consented friendlies (no anonymizer gate) → Rung-1 spike scripts (1–2 days, incl. the cross-kid case). Every item is small and additive, so the whole track is ~1 week.
  - **Scale track (slower, non-blocking):** the anonymizer and the durable background substrate. These take longer but **block nothing on the critical path** — they gate *fleet ramp* and *fleet migration*, which come later regardless.

**Compressed first week (concrete):**
1. *Day 1–2* — commit Step 1; add the Move 0.5 `source_span` column; wire the structured-export seam on the founder account only.
2. *Day 2–3* — eval + shadow-replay running on founder + 2 consented friendlies; **real baseline numbers in hand.**
3. *Day 3–5* — Rung-1 spike (entity resolution incl. cross-kid task identity); read the result; lock the resolver shape (deterministic / candidate-gen+LLM-tiebreak / LLM-primary per §9.6).
4. *Continuous* — every hotfix ships with a golden case (pinning *correct*, per 10.7).
5. *Parallel/background* — anonymizer + durable substrate started, blocking nothing.

**By end of week 1 you have:** a green harness, real baseline numbers, shadow-replay on real inboxes, the entity-resolution question answered, and customers receiving targeted fixes that are now regression-guarded. That is materially faster than "two weeks of tooling before anything" — and it moves no gate.

**What "our only chance to get it right" forbids:** ramping any structural Move (provenance constraint, entity upserts, reconciliation, the historical migration) to more than the founder before its eval is green on the relevant population. Fast wall-clock, immovable gates. The patches buy the time; the gates spend it well.
