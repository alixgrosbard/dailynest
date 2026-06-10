# DailyNest — The Flawless Digest: A System Vision

**Date:** 2026-06-07
**Status:** Thinking exercise. Read-only. No code was changed to produce this.
**Author:** Claude (commissioned design doc)

---

## The one page

### North star

> A parent connects their email. Every morning, the digest perfectly reflects what their inbox said about their kids. Nothing real is missed. Nothing is wrong. Nothing is invented. Every item is on the right child. The important things lead. They trust it completely.

Treat anything short of that as a bug — not a tuning opportunity, a **bug**.

### The core reframe

The current system thinks in **emails**: classify an email, parse an email, then run a dozen heuristic passes to repair the damage that per-email thinking caused. Every memory file in this repo is one of those repairs. The 32-failure recall/hide audit, the eight dedup passes, the byte-cap that silently eats real events, the six attribution validators that silently re-route kids — these are not bad code. They are the **inevitable downstream cost of an architecture that never holds a coherent model of the family's world.**

The flawless system thinks in **a family**, not in emails:

> **Maintain one continuously-reconciled, provenance-backed model of this family's world. Each email is an event that proposes changes to that model. The digest is a daily *projection* of the model — not a fresh assembly from scratch.**

Email is the input stream. The product is the model. Today's architecture has no model — it re-derives the family from raw email every single morning and patches the seams. That is the root cause behind nearly every recurring failure, and no number of additional fix-up passes will close it.

### The single structural idea that makes "flawless" achievable

**Provenance as a write constraint.** No fact may exist in the canonical model without a verbatim source span (email id + the exact quoted text that asserts it). This one rule does an enormous amount of work:

- **Fabrication becomes impossible by construction.** A date with no span that contains it literally cannot be written. The Ramapo phantom "Jun 22/29" can't happen — there's nothing to cite.
- **"Never miss" becomes auditable.** A kid-relevant email that produced zero operations is a *visible, logged* "unreconciled" state — not a silent absence. Dropping requires a reason on the record.
- **The eval becomes mechanically checkable.** "Is this item grounded?" is answerable because every item points at its source text.

Provenance is the keystone of the *design*. But it is not the first thing to build.

### The single highest-leverage *move* (build this first)

**The eval harness + golden set + shadow-replay — before touching the engine.**

You cannot converge on "flawless" without being able to *measure* distance from it, and you cannot safely change a pipeline that serves live paying customers without a gate that proves a change didn't regress recall or introduce a fabrication. The repo already contains the raw material: the 32 confirmed silent-recall failures in `docs/RECALL_HIDE_AUDIT_2026-06-03.md`, plus every incident memory file, are ready-made golden cases. Freeze them as anonymized input→expected-digest pairs, write a deterministic scorer, run it as a CI gate, and run a shadow-replay over the last 30 days of real digests. **This is what makes the entire climb safe.** Everything else in this document is built on top of it.

### What I'd bet on

**Evolve, don't rebuild — but evolve toward a genuinely different architecture.** Every organ of the flawless system already exists in the repo in embryonic, founder-gated, bolted-on form: `date_provenance.py` is provenance; `semantic_reconcile` is holistic reconciliation; LUP is the learning loop; the Haiku verifier is grounding; `extracted_entities`/`kid_profile` are the beginnings of a family graph. The work is not to write a new system. It is to **promote these from gated patches to the load-bearing spine, delete the heuristic chain they were compensating for, and let the eval harness prove each promotion is safe.** That is an evolve story with a rebuild's ambition.

---

## Phase 1 — First principles, no constraints

Forget how DailyNest works today. If I were founding this engine this morning with a capable budget, here's how I'd build "email stream → perfect kid digest."

### How a brilliant human executive assistant does this job

Start here, because it's the real spec. Picture the world's best EA reading a parent's inbox every morning. What do they actually do?

1. **They read the whole inbox at once, not one email in isolation.** When they hit "soccer moved to Thursday," they already remember the email from Tuesday that said Wednesday, and they reconcile — one event, updated. They never write the same appointment onto the calendar three times.
2. **They hold a running model of the family in their head.** They know Jack is at Brearley and Lucie does ballet with Miss Rachel. They don't re-learn this every day. A new email updates what they already know.
3. **They remember the senders.** After a week they know `info@ramapocamp.com` is always about Jack's camp, and `pta-blast@...` is usually noise. They don't re-judge cold each morning.
4. **They follow the link.** If the email says "details in the attached PDF" or "RSVP on Greenvelope," they *open it*. They don't write down "there's a link" and move on.
5. **They never silently drop anything.** If they're unsure whether something matters, they don't delete it — they flag it: "Not sure about this one, take a look." Absence in their summary means it genuinely wasn't there.
6. **They never make something up.** If they can't find a date, they say "date TBD — chase this," not invent one.
7. **They lead with what matters.** Permission slip due tomorrow goes to the top. A save-the-date for October goes to the bottom.

The current architecture matches the EA on **none** of these. It reads one email at a time (fails #1, #2), re-judges senders with a partly-cold cascade (#3 partial), doesn't follow links (#4), silently drops via byte-cap/LUP/dedup (#5), fabricates dates under prompt pressure (#6), and computes priority per-email instead of across the family (#7). The 10x system matches the EA on all seven — and the way you match an EA on all seven is to give the machine what the EA has: **a persistent, reconciled model of the family, and the discipline to cite a source for every fact and to make every drop visible.**

### Three architectural directions

These are not really competitors. They're three layers of the same answer, and the strongest design composes them. But it's worth seeing them separately to understand the tradeoffs.

#### Direction A — Holistic inbox reconciliation

Stop extracting per-email. Take the whole day's kid-relevant corpus and have **one strong reasoning pass** produce a reconciled set, with cross-email awareness baked in. The reader sees all mentions of "soccer" together and collapses them; sees the reschedule and the original and merges them.

- **Kills structurally:** duplication, schedule-change drift, the "one appointment → three rows" class. These die because there is a single reasoning pass that *knows about every mention* — dedup stops being a post-hoc repair and becomes an inherent property of reasoning over the whole set.
- **Tradeoff:** context-window limits for high-volume parents (Becky's 29-row days). Cost of one big call. Grounding is harder to enforce inside a big synthesis.
- **Where it lives in the repo today:** `SEMANTIC_RECONCILE_ENABLED`, founder-gated, verified working (per `parser_consolidation_tiers` memory). It's a real, tested seed.

#### Direction B — Persistent family world-model (event-sourced) — **the backbone bet**

The real insight. The digest is a **projection of a durable canonical store** — a "family graph" — not a daily re-assembly. Entities: `Kid`, `School`, `Activity`, `Sender`, `CanonicalEvent`, `Task`, `Thread`. Each incoming email is an **event** (event-sourcing sense) that an ingestion reasoner maps to **operations** on the graph: `create_event`, `reschedule_event`, `cancel_event`, `confirm_event`, `add_task`, `resolve_attribution`, `learn_sender`. The store is the single source of truth; the morning digest renders from it.

Why this is the structural fix for *every* failure class at once:

| Failure class | Why the world-model eliminates it |
|---|---|
| **Never invent** | Every fact carries a provenance span. The write path *refuses* a date without a citation. Fabrication is structurally impossible, not patched. |
| **Never miss** | Every email produces an explicit reconciliation record. An email with no operation is a logged *unreconciled* state — visible, reviewable. "Silent drop" stops existing as a concept. |
| **Never mis-attribute** | Attribution is a property of the resolved `Kid` entity, with evidence + confidence. A correction updates the entity (learning), not one row. |
| **No duplication** | A reschedule *updates the existing `CanonicalEvent`* (matched by entity resolution) instead of inserting. Re-scans are idempotent: same source span → same entity. The eight dedup passes collapse into one entity-resolution step at write time. |
| **Important things lead** | Priority is computed over the whole model with full context — deadline proximity, the parent's stated priorities, learned engagement — not guessed per-email from email *tone*. |

- **Tradeoff:** this is a real datastore + reconciliation engine, not a pipeline. The most ambitious of the three. But it is the *only* one that turns the four guarantees into structural properties rather than behaviors you hope hold.

#### Direction C — Agentic, self-verifying reader (re-read until confident)

Replace classify→parse→validate with an agentic loop that has **tools** — fetch attachment, follow link, look up the kid roster, check the existing calendar — and re-reads until a **self-critic** is satisfied that extraction is *complete* and *grounded*.

- **Kills structurally:** the under-extraction class (a completeness critic refuses to call a newsletter "done" until every dated bullet is an operation-or-explicitly-non-actionable) and the PDF/link gap (links and attachments are *tools the reader must exhaust*, not text it happens to have).
- **Tradeoff:** latency, cost, non-determinism. Wrong as a *standalone* architecture; right as the **ingestion reasoner inside Direction B**.

### The synthesis — what I'd actually build

Not a choice between three. A composition:

> **A provenance-enforced family world-model (B), updated by a holistic reconciliation pass (A) whose ingestion reasoner is an agentic, self-verifying, tool-using reader (C).**

- **B is the data architecture** — the spine. The canonical store with provenance-as-write-constraint.
- **A is the write discipline** — reconcile the whole day's corpus against current canonical state in one reasoning pass, emitting operations, not rows.
- **C is how you read** — an agentic reader with a completeness critic and link/attachment tools, so nothing is left in a PDF and no newsletter is sampled.

And wrapped around all of it, the thing that makes it *converge instead of regress*: **the eval harness (Phase 3).**

I'd bet on this composition over incremental improvement because incremental improvement is exactly what produced today's system. The repo is a monument to local fixes: each one correct, each one shipped, and the aggregate is a pipeline with 8 dedup passes and 32 documented silent-drop paths. You cannot reach flawless by adding a 13th validator. You reach it by changing what the system *is*: from a stream processor that repairs itself to a world-model that's projected.

---

## Phase 2 — Ground the vision in what actually breaks

Now the real code. Here's the current shape, then a class-by-class pressure test: does the vision *eliminate* the failure or just *move* it? I'll be honest where it only mitigates.

### What the code actually does today

**Ingestion + classification (`gmail_client.py`, `smart_scanner.py`):**
- Daily scan window is **24 hours** (`hours_back=24`); onboarding is 7–30 days. Future-dated mail that arrived in a no-scan gap is never captured (the Celina-invite class, `scan_window_24h_recall_gap`).
- Classification is a **7-tier first-match-wins cascade** (`_keyword_pre_filter`) ending in an AI call: blocklist → A1 dismiss-rule → vendor denylist → promotions telemetry → activity-platform allowlist → school-token → kid-name → AUTO_INCLUDE keywords → learned-senders cache → promotions hard-suppress → AI. **Unit of classification is one email**, on metadata + a 200-char snippet (full body not consulted for the kid-name tier).
- PDFs **are** extracted (pypdf) and appended to the body. **Links are not followed** (only photo-album URLs survive compaction).

**Extraction (`claude_parser.py`):**
- Batches of 10 emails per Claude call; **one-email-centric** reasoning. Body truncated to **12k chars** (40% head / tail-preserving). Model `claude-sonnet-4-6`.
- A **newsletter second pass** fires only on a heuristic (5+ explicit dates AND body > 2000 chars). A 4-event newsletter, or a dense one at 1800 chars, slips through and **gets sampled.**
- Date rules live as **prompt instructions** (explicit-wins, anchor-to-send-date, weekday sanity, "never fall back to today"). Then **~12 post-extraction validators** run in sequence: school routing, title-name routing, school promotion, sender-history routing, activity routing, user-name guard, promo backstop, weekday sanity, last-name normalization, past-deadline filter, urgency recompute, dedup.
- A **Haiku grounding verifier** checks each title+date against the source — **fail-open** (UNSURE/error → keep).

**Assembly + render (`main.py`, `digest_sender.py`):**
- `run_digest_for_user` is scan → parse → discovery → persist actions → persist events (`add_pending_event`, fuzzy dedup on `(user_id, date, title)`) → fetch week-ahead → render → send.
- **Eight-plus dedup passes** total: `dedup_raw_emails`, `_dedupe_events` (3 strategies), `_dedupe_one_off_events_across_emails`, `_dedupe_by_key`, the `add_pending_event` fuzzy insert, render-time cross-table dedup, `_v2_dedup_exact_datetime`. Parser-time *and* render-time.
- Render byte-caps: TODAY 15, REST_ACTIONS 8, REST_EVENTS 12, COMING_UP 8, plus `_v2_byte_cap_coming_up`. Overflow → a "+N more" link to `/history`.
- **Silent-drop surface** (per the second reader's audit and the recall/hide memory): byte-cap trim, LUP hide, dedup over-match, past-time filter, school-routing silent re-attribution, grounding-verifier drops, empty-date filter, discovery surfacing gate. The recall/hide audit found **32 confirmed silent-recall failures, 5 P0**.

### Pressure test, class by class

**1. Under-extraction (sampling multi-item emails; content stuck in PDF/.docx/links).**
- *Today:* heuristic newsletter pass + 12k truncation + no link following. The `camp_schedule_linked_pdf_gap` and `party_invites_no_event_extracted` memories are this class.
- *Vision:* **structurally addressed, with one honest residual.** The agentic reader's **completeness critic** replaces the heuristic trigger — a corpus isn't "done" until every dated/actionable line is an operation or an explicitly-logged non-actionable with a reason. Links and attachments are **tools the reader must exhaust**, so the Ramapo linked-PDF schedule and the Greenvelope party date are *fetched*, not skipped. The residual: genuinely enormous corpora still exceed a context window. The answer is chunked map-reduce extraction with a **provenance-bound merge** — which moves the problem to a bounded, auditable merge step rather than a silent truncation. Honest call: **eliminated as a silent failure; survives only as a visible, bounded merge cost.**

**2. Fabricated dates.**
- *Today:* three layers (prompt rules, weekday validator, fail-open Haiku) still produced the Ramapo phantom. `date_provenance.py` is the right idea — but it's founder-gated, digest-path-only, and forward-looking.
- *Vision:* **structurally eliminated.** Provenance-as-write-constraint *is* `date_provenance.py` promoted from a gated guard to the universal write path. "this Sunday" with no explicit date can become a **task** ("RSVP — date in linked invite") but cannot mint a **dated event**. There is nothing to fabricate from. This is the cleanest win in the whole document.

**3. Wrong-kid attribution.**
- *Today:* a parser guess plus six routing validators that silently re-attribute. `camp_match_substring_brittle` and `grade_sentinel_ints_attribution` are this class.
- *Vision:* **strongly mitigated and made observable; residual judgment remains.** Attribution becomes **entity resolution with evidence + confidence**, resolved once. The six validators collapse into one resolver with a learning loop: a low-confidence resolution attaches the item to "Family / not sure" **visibly**, with a one-tap "this is Jack's" that writes a durable `Sender→Kid` prior (so next time it's certain). Mis-attribution stops being a silent reset and becomes a surfaced confidence state that *teaches*. Honest call: the *hard* cases (two kids, ambiguous sender, common-word names like Mason/Riley) still need a judgment — but now a wrong judgment is visible and correctable-with-learning instead of silent.

**4. Silent drops.**
- *Today:* the worst class — 8+ vanish points, 32 audited failures.
- *Vision:* **structurally eliminated.** The canonical store is a **ledger**: every entity has a disposition — shown, collapsed-into-a-shown-item (with member list), or suppressed-with-a-logged-user-visible-reason. Render is a *projection* of a store where nothing exists without a disposition, so "silent" is unrepresentable. Byte-cap becomes "collapse + a 'N more' page that is genuinely complete." LUP hide becomes a visible "we left these out because you skip them — undo?" This directly answers `recall_hide_audit_2026_06_03` and `hidden_box_collapse_and_review_page`. The biggest structural payoff in the design.

**5. Duplication.**
- *Today:* 8 dedup passes still ship orthodontist ×3, Ramapo re-scan dups, scheduling-thread dupes (`scheduling_thread_and_loose_reminders`, `rescan_drift_dedup_gap`).
- *Vision:* **structurally eliminated.** Dedup stops being a pass. A new mention is **entity-resolved against existing `CanonicalEvent`s** (kid + canonical title + date proximity + thread) at write time → it **updates** the entity (richer title, added provenance) instead of inserting. Re-scans are idempotent because the same source span maps to the same entity — which is exactly the root cause `rescan_drift_dedup_gap` identifies ("same source_email_id + similar title + diff date = re-scan dup"). The fix the memory file asks for *is* the entity-resolution write path.

**6. Noise / vagueness.**
- *Today:* family-noise filter, vague titles ("Spring Session Concludes"), roundup-marketing leakage (`roundup_marketing_generalization`).
- *Vision:* **mitigated; residual judgment held only by the eval.** Title quality becomes **render-time synthesis from the canonical entity + its provenance**, against a quality bar the eval enforces. Noise becomes a learned property of the `Sender`/`Activity` entity (the learned-marketing system generalized and made *predictive* instead of reactive). Honest call: "is this noise?" and "is this title clear?" are irreducibly judgment calls. The world-model makes them *consistent and learnable*; the **eval set is what actually holds the line.** This is the class most dependent on Phase 3.

### Verdict of the pressure test

- **Structurally eliminated:** fabrication (2), silent drops (4), duplication (5). These are the classes where the vision changes what's *possible*, not just what's *likely*.
- **Strongly mitigated + made observable, with a residual judgment core:** under-extraction (1), attribution (3), noise/vagueness (6). For these, the vision removes the silent-failure mode and makes errors visible, correctable, and learnable — but a residual judgment remains that **only the eval loop can drive toward zero.**

That split is the honest answer to "does it eliminate or just move it?" Three classes die by construction. Three become visible, learnable, and eval-gated instead of silent and patched. Both are enormous improvements over a pile of patches — and the second group is *exactly* why Phase 3 is not optional.

---

## Phase 3 — The quality keystone (the eval/feedback loop)

"Flawless" is meaningless without measurement. This is the part that turns an ambitious architecture into one that *converges* instead of regressing — and it's the first thing to build (Phase 4 sequences it first).

### The golden set

A growing corpus of frozen cases: **real (anonymized) input emails → expected canonical digest.**

- **Seed it from what already exists.** The 32 failures in `docs/RECALL_HIDE_AUDIT_2026-06-03.md`, plus every incident memory (Ramapo phantom, orthodontist ×3, birthday-party stale-today drop, Russell's party, the Vega handbook dates) are *ready-made* cases — each is a known input with a known correct output. Day one, the golden set isn't empty; it's the entire institutional memory of every bug this product ever shipped.
- **Each case = frozen input + curated expected output.** Input: the raw kid-relevant email(s) for a day, anonymized. Expected: the canonical entity set the flawless system *should* produce — events (with dates + provenance spans), tasks, attributions, and an expected priority ordering.
- **Anonymization is non-negotiable** (these are real customer inboxes). A PII-scrubbing pass maps names → consistent pseudonyms, addresses → placeholders, schools/senders → stable aliases — **preserving structure** (relative dates, multi-kid relationships, thread shape) so the case still exercises the hard logic. Store *derived* cases, never raw inboxes.

### The scorer

Five dimensions, weighted, mostly deterministic:

| Dimension | How it's scored | Weight |
|---|---|---|
| **Completeness / recall (no-drop)** | Set comparison: every expected canonical item present in output. **Headline metric.** | Highest |
| **Precision / no-fabrication** | No output item lacks a grounding span in the input. A fabricated date is a **hard fail** (zeroes the case). | Hard gate |
| **Attribution accuracy** | Right kid on each item, by entity comparison. | High |
| **Ordering / lead** | nDCG of output order against expected priority. Are the urgent things in the lead slots? | Medium |
| **Title quality / no-vagueness** | LLM-judge against a rubric ("would a parent know what to do?"). | Medium |

Recall, precision, and attribution are **deterministic set comparisons over canonical entities** — which is *only possible because of provenance*. You cannot mechanically check "is this grounded?" without a source span to check against. **The eval and the architecture are co-designed:** provenance is what makes the scorer cheap and exact. Ordering and title-quality use an LLM judge (the one place subjectivity is unavoidable), but they're the lowest-weight dimensions.

### Run it as a gate

- **CI on every change.** A change that drops recall below threshold, or introduces a single fabrication, **cannot merge.** This is the structural guarantee that the system converges instead of regressing — the thing the current "ship a fix, hope it didn't break something else" loop fundamentally lacks.
- **Shadow-replay as the cheap continuous eval.** Before the formal golden set is large, run the new engine over the **last 30 days of already-sent real digests** and diff. Every divergence is triaged: a *new* item the new engine caught (a recall win), or a *lost* item (a regression to fix or a new golden case). This is the founder's daily instrument, and it costs no per-customer AI spend — it runs on frozen data.

### The feedback ratchet (this is what makes it self-correcting)

Every real-world miss becomes a new golden case — **anonymized and frozen — and the set only ever grows.** Founder spots a bad digest → it's a case. A user dismisses or corrects an item → it's a case. The set is a **ratchet**: every bug that ever escapes becomes a regression test that guarantees it can never silently return. This is the precise opposite of the current dynamic, where the same *class* of bug (generic-token over-match is documented at *three* separate sites in the memory files) keeps recurring because there's nothing that mechanically remembers the last instance.

> The eval harness is not QA tooling bolted onto the side. It is the **flywheel**. The world-model makes flawless *possible*; the eval ratchet makes flawless *inevitable over time*.

---

## Phase 4 — Reality and the path

Now the constraints: **solo founder, Render (single gunicorn worker — manual heavy calls already 502 the live site, per `holistic_endpoint_single_worker_caveat`), AI cost + latency, live paying customers, SQLite on a persistent disk.** The job here is not to shrink the vision. It's to find the **path** to it.

### Rebuild vs. evolve — the honest call

**Evolve. Emphatically.** Not because rebuild is too scary for a solo founder (though it is), but because **the spine already exists in the repo** — it's just gated, bolted-on, and compensating-for instead of load-bearing:

| Vision organ | Already in the repo as |
|---|---|
| Provenance write-constraint | `date_provenance.py` (founder-gated, digest-path-only) |
| Holistic reconciliation | `semantic_reconcile` / `SEMANTIC_RECONCILE_ENABLED` (founder-gated, verified working) |
| Learning loop | LUP (`learned_patterns.py`, live fleet-wide) + learned-marketing senders |
| Grounding check | the Haiku `verify_extractions` pass (live, fail-open) |
| Family graph seeds | `extracted_entities`, `kid_profile`, `child_history` tables |

The flawless system is not a new codebase. It is **these five, promoted from patches to the spine, with the heuristic chain they were compensating for deleted underneath them, each promotion proven safe by the eval.** A from-scratch rebuild would throw away three years of hard-won edge-case knowledge encoded in those gated experiments. Evolve.

### The 3–5 highest-leverage moves, in sequence

Riskiest assumption first. Each is shippable alone and behind the eval.

**Move 0 — The eval harness + golden set + shadow-replay. (THE KEYSTONE — DO FIRST.)**
- *Riskiest assumption it tests:* "we can actually measure flawless." If we can't, nothing else is safe.
- *What:* Freeze the 32 recall/hide failures + incident memories as anonymized golden cases. Build the deterministic recall/precision/attribution scorer + LLM-judge for ordering/title. Ship the shadow-replay as an `/admin` tool and wire the scorer as a branch CI gate.
- *Cost:* **near-zero per-customer AI spend** — runs on frozen cases, off the gunicorn worker. The cheapest move and the one everything depends on.
- *Why first:* it's the safety rope for the entire climb. Until it exists, every engine change is a blind bet on a live paying customer base.

**Move 1 — Provenance as a universal write constraint.**
- *Riskiest assumption (post-measurement):* "we can enforce grounding without killing recall."
- *What:* Extend `date_provenance.py` from founder-gate to the universal write path: no dated event without a source span. No span → it's a task, not an event. Use the eval (Move 0) to *prove* recall doesn't regress before ramping.
- *Why here:* kills the **fabrication** class by construction, and it's mostly a *constraint*, not a new model call — **the highest quality-per-dollar move in the document.**

**Move 2 — The entity-resolution write path (collapse the 8 dedup passes + fix re-scan drift).**
- *What:* Replace the `(date, title)` fuzzy insert in `add_pending_event` with an **upsert keyed on resolved entity identity** (kid + canonical title + date proximity + thread). A re-mention updates the entity; it never inserts a near-dup. Delete dedup passes as the eval confirms each is now redundant.
- *Why here:* kills **duplication** and **re-scan drift** structurally — this is the exact fix `rescan_drift_dedup_gap` asks for — and every deleted dedup pass is permanent reduction in the surface area that causes silent drops.

**Move 3 — The holistic reconciliation pass (promote `semantic_reconcile` to the spine).**
- *What:* One corpus-level reasoner per family per digest: input = the day's kid-relevant emails + current canonical state; output = operations (create/update/cancel/confirm) with provenance. Ramp off the founder-gate, eval-proven, behind a spend cap.
- *Where the AI budget goes:* **concentrate the spend here.** One strong reasoning pass per family per day, *funded by deleting the dozen cheap per-email validator + dedup calls.* This is better quality-per-dollar than N cheap calls plus 12 heuristic passes — and it's where reconciliation (the EA's "I remember the Tuesday email") actually happens.
- *Latency discipline:* runs in a **background job, never on the request path** — the single-worker 502 risk is real and documented. The digest is generated ahead of send time, not synchronously.

**Move 4 — Observable suppression (kill the silent-drop class outright).**
- *What:* Every byte-cap trim, LUP hide, and dedup collapse becomes a **logged disposition with a complete, user-visible recovery surface.** Render is a projection; nothing leaves the digest without a reason the parent can see and undo. Builds directly on the `hidden_box_collapse_and_review_page` work, generalized to *every* suppression point.
- *Why here (not earlier):* it's most valuable *after* Moves 1–3 have shrunk the number of suppression points — you're hardening a smaller surface.

**Move 5 — The agentic completeness reader with link + attachment tools. (LATER.)**
- *What:* Close under-extraction's residual: a completeness-critic loop that fetches linked PDFs/docs and refuses to finish a newsletter until every dated bullet is accounted for.
- *Why last:* highest latency and cost. Gate it to run **only on emails the cheaper pass flags as rich/uncertain** (newsletters, camp senders, invitation services), not the whole corpus. The `camp_check_every_link_for_dates` rule is the spec for its link policy.

### Where to spend the AI budget — the one-sentence rule

> **Spend on one strong holistic reconciliation pass per family per day (Move 3), funded by deleting the dozen cheap validator/dedup calls; reserve cheap models (Haiku) only for the bounded sub-checks — the completeness critic and the grounding verifier.**

That's the highest quality-per-dollar shape: concentrate reasoning where cross-email context lives, and stop paying for a long tail of heuristic passes that exist only because no single pass ever saw the whole picture.

### What's achievable now vs. later

- **Now (this quarter):** Move 0 (eval) is pure upside, near-zero cost, ship immediately. Move 1 (provenance) and Move 2 (entity-resolution writes) are both promotions of existing gated code, eval-gated, low incremental AI cost.
- **Next:** Move 3 (holistic reconciliation on the spine) is the big quality step but needs the eval mature and a spend cap — a staged ramp, founder → friendlies → fleet, exactly like every prior rollout.
- **Later:** Move 4 (observable suppression hardening) once the surface is smaller; Move 5 (agentic reader) once latency can be hidden in the background job and gated to rich emails.

### The honest bottom line

The flawless digest is not a question of trying harder at parsing. It's a question of **what the system is.** Today it's a stream processor that re-derives the family from raw email every morning and patches the seams — and the patches are excellent, and the aggregate is a system with 8 dedup passes and 32 documented silent-drop paths, because that architecture *cannot* be flawless no matter how good the patches get.

The bet is to make the system a **provenance-backed family world-model, projected daily** — built by promoting the five organs already in the repo, deleting the heuristic chain beneath them, and letting an eval ratchet prove every step and make every escaped bug a permanent regression test.

Three failure classes die by construction. Three stop being silent and start being learnable. And for the first time the system has the one thing it has never had: **a way to know, provably, how close it is to flawless — and a flywheel that closes the gap instead of letting it reopen.**

Build the eval first. Then climb.
