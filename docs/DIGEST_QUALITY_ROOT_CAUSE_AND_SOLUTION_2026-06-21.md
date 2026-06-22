# DailyNest — Digest Quality: Root Cause & The Once-and-For-All Fix

**Date:** 2026-06-21
**Source:** Six daily AI spot-check reports (Jun 8–16) + three code-grounded root-cause investigations of the live pipeline.
**Purpose:** Stop patching symptoms. The recurring defects are not N bugs — they're symptoms of **one missing architectural layer.** This doc names the layer and how to build it.

---

## Part 1 — The complete issue taxonomy (what the spot-checks actually show)

Across six reports the *same classes* recur in nearly every account, every day. Patching one instance does nothing because the class regenerates.

| # | Class | Frequency | Representative examples |
|---|---|---|---|
| **A** | **Attribution: wrong kid / "Family" overuse / parent-&-adult items on a kid** | **Every report, every account** | Caroline's entire camp logistics labeled under *Sam*; tuition covering both kids tagged to one; "Pride Happy Hour," "NYC Voting," "Preschool Admissions Workshop," a $18/adult tailgate, a parent mental-health webinar, a "Culvert Public Meeting" — all pinned to a *child* |
| **B** | **Relevance: marketing / personal / adult noise leaks in** | High | An **Artkive promo became the digest SUBJECT LINE + headline**; Minted promos "flooded Today"; Children's Place free-shipping in the intro; a Disney Cruise; Sweetgreen pickup; a parent's Apple repair |
| **C** | **Duplication: one real event → many rows, repetition** | High | A webinar shown 3× with 3 different labels; Juneteenth 3×; the same course-milestone in two sections with two owners; "Bring water shoes" ×5; a *cancelled* eval reappearing as a to-do |
| **D** | **Bare / contextless rows (no venue/school/organizer)** | High | "Member — 10am"; "Camp Week 1 starts" (no kid/time/place); "40% complete" (no course); a Voyager Celebration with no school; a beach-bus pickup with no program name |
| **E** | **Title / render garble** | High | Raw HTML entities (`&rarr;` `&#x27;` `&rsquo;`) shown as code; intro + descriptions truncated mid-word; doubled titles; title copy-pasted as its own description |
| **F** | **Date / section / relative-time bugs** | Medium | "wear it *tomorrow*" when the event is *today*; a Disney Cruise (Jan 3) mixed into near-term; items two weeks out filed under "this week" |
| **G** | **Volume → Gmail clips the digest** | High (6+ users) | Becky, Jordan, Jen, Anne, Laura, Allison, Marisa — repeatedly cut off; reader misses the end |
| **H** | **Intro/summary quality** | Medium | Opening line cut off mid-word; tone says "pretty calm" on a day full of deadlines |
| **I** | **Data error (critical)** | Rare | "Submit payment … **$35,771.09**" — actual was **$326.09**, shown as the first line + subject |
| **J** | **Privacy (sensitive)** | Rare | A therapy session with the therapist's name + "weekly at camp" surfaced in the family digest |
| **K** | **Recall / coverage / delivery** | Ongoing | Camps on file with no mail (Spring Lake, Mohawk, Horace Mann); 164–233 likely-missed emails/day; **users getting no digest at all** (jhonpatterson never; hassib last May 22) |
| **L** | **UX/affordance glitches** | Low | Action buttons doubled; some rows missing +Calendar; a "no kids added yet" tip while a kid is clearly present |

> **The damning number:** the deterministic "pass rate" reads ~90% clean — but the AI finds something worth fixing in **6–8 of every 8 digests it reads.** "Clean" means "valid HTML, not held," **not "good."** The real quality bar is far below the headline.

---

## Part 2 — Root cause (code-grounded): one missing layer, three faces

Three independent investigations of the live code all landed on the **same structural gap.** The intelligence the digest needs — resolving duplicates, deciding whose item it is, judging what's worth showing — is attempted **late (at render time), in-memory (never persisted), and per-email (no cross-email entity).** There is no durable, clean *model* of the family's real-world events between extraction and rendering.

**Face 1 — Attribution has no confidence and no "unknown" state (drives Class A).**
Kid assignment is a **one-shot guess at parse time**, frozen in the DB, never re-checked at render (`claude_parser.py:3102-3131`, `digest_sender.py:1777`). There is **no confidence field and no "unassigned" option** — every item is forced to a specific kid or "Family" (`database.py:490-510`). So "Family" does double duty as *both* "shared event" *and* "I don't know," and adult/parent items (no "Parent" option exists) get pinned to whichever kid's school matched. The render is **per-kid sections**, which *requires* every item to land in a kid bucket. Validators exist but are pattern-based with blind spots (`grade_utils`, `attribution_rules.is_all_school_title`).

**Face 2 — Storage is per-email; there is no stable event entity (drives Class C, much of D & G).**
Each email parse writes **its own row**; there is **no entity ID that accumulates context across emails** (`database.py:4604`). Dedup is keyed on `(date + fuzzy title)` and **breaks when attribution drifts** between emails, so the same event from 3 emails becomes 3 rows with 3 labels that survive dedup (`database.py:4831`, `digest_sender.py:9784`). Render-time folds are **in-memory only and never written back** (`digest_sender.py:5451`) — so tomorrow's digest re-fetches and repeats the same pile. Tellingly, **`entity_resolution.py` already exists but says "NOT yet wired into the live pipeline"** (`entity_resolution.py:22`), and `event_consolidation.py` only dedupes *within a single parse run*.

**Face 3 — There is no proactive relevance gate (drives Class B, J, much of G).**
The scanner robustly decides which **emails** to extract from — but **nothing decides which extracted *items* to show.** The implicit rule is **"extracted = shown unless the user already dismissed it"** (`main.py:2214`). Filtering is **reactive** (needs a prior dismissal); the one proactive learner (LUP) is **dormant — 0 active patterns fleet-wide.** There is **no per-item relevance score.** And the subject line picks the **soonest item by date with no relevance check** (`digest_sender.py:3051`) — which is exactly how an Artkive *promo* became the subject line.

**The meta-cause:** the pipeline is **extract-per-email → store-per-email → resolve-and-judge-at-render (in memory, thrown away nightly).** Every patch (grade guard, all-school override, six marketing tiers, distinctive-token guards, byte-cap reserves, render folds) is a band-aid compensating for the absence of a **persistent, resolved, judged model.** That's why the classes regenerate no matter how many guards ship — and why this is a treadmill, not a bug list.

---

## Part 3 — The fix: a persistent "Family Event Model" (resolve + judge + persist)

**One layer, between extraction and rendering, that the whole industry already knows how to build.** This is not invention — it's applying four well-established practices the current pipeline skips:

**1. Entity resolution / record linkage (kills Class C; stabilizes A & D).**
Maintain a **durable event-entity store**: each real-world event/task is **one record with a stable ID** that *accumulates* facts (date, venue, organizer, kids, logistics, provenance) from every email that mentions it. When a new extraction arrives, **link it to an existing entity or create a new one — at write time, not render time** (block on date/org/kids, then semantic match). The follow-up email *updates* the entity instead of spawning a duplicate. This is the canonical solution to "same real thing across many records," and the code already exists (`entity_resolution.py`, `reconcile_guard.distinctive_conflict`) — it just isn't wired in. Dedup moves from *ephemeral render hack* to *durable property of the model*. (It also fixes dismiss-resurrection: dismiss attaches to the **entity**, so it sticks.)

**2. LLM-as-judge with calibrated abstention (kills B & J; implements your attribution rule for A).**
Each *entity* (not each email) gets an explicit, confidence-scored judgment:
- **Relevance:** is this about the kids / worth showing? → *show / compress / drop (recoverably)*. This is the missing proactive gate; it stops marketing, personal errands, and adult events at the content boundary instead of waiting for a dismissal.
- **Attribution:** which kids — **and abstain (blank) when unsure.** "Selective prediction" (say "I don't know" rather than guess) is a studied ML pattern and it *is* your rule: never "Family"-as-fallback, never a guessed kid; one pill per confident kid; blank otherwise.
- **Self-sufficiency:** does the entity carry venue/school/organizer? If not, flag it — that's the fix for the bare "Camp Week 1 starts" rows.

**3. Clean staged pipeline — "model resolves, code renders" (kills E, F, H; shrinks the codebase).**
Stages become honest and separable: **Extract** (substance — already strong, keep it) → **Resolve** (entity linkage, persistent) → **Judge** (relevance + attribution + confidence, persistent) → **Render** (a *dumb, faithful projection* of the resolved/judged model). When the model handed to the renderer is already clean and deduped, most render-layer hacks **dissolve** — the folds, the kid-keyed dedups, the byte-cap reserves, the title-repair guards. The 14k-line render file shrinks because it stops doing the resolution/judgment work it was never the right place for.

**4. Persistence & idempotency (kills the nightly-repeat half of C & G).**
Because the model is **stored**, the same fold/judgment doesn't re-run from scratch every morning, dismissals stick to entities, and volume drops because duplicates were resolved *once* at write time rather than re-piled nightly.

**What this single layer fixes, together:** A (confidence + blank + per-kid pills), B (relevance gate), C (entity resolution), D (accumulated venue/org + self-sufficiency flag), G (fewer dupes + judgment-driven compression), J (relevance/privacy gate). Six of the twelve classes — including all the worst ones — die from **one** build, not twelve patches.

---

## Part 4 — Why this is *not* another rebuild, and what's reusable

The pieces already exist; they're disconnected or disabled. This is **wiring + persistence**, not greenfield:
- `entity_resolution.py` — built, explicitly "not wired in." → wire it at write time.
- `event_consolidation.py` — works, but only within one parse. → promote to the persistent entity store.
- `reconcile_guard.distinctive_conflict` — the proven over-merge guard. → reuse as the linkage safety.
- **The paused Radar resolver** — *this is exactly the resolve+judge layer, already designed.* Fed by the **live extractor** (which has the hard-won substance Radar lacked), it becomes the "middle path" from the engine-decision doc — not a replacement engine, a **persistent layer on top of the live pipeline.**
- **LUP** — the dormant relevance learner. → its signal becomes one input to the judgment pass.

So the engine decision (live is the engine) and this fix are the **same program**: keep the live pipeline's substance, and add the persistent resolve+judge layer the spot-checks prove is missing.

---

## Part 5 — Ship-now items (real bugs, independent of the layer — do immediately)

These are genuine defects, not architecture, and they're cheap + high-visibility:
- **🔴 P0 — the $35,771 data error** (Class I). A wrong $35K figure shipped as a subject line. Investigate the parse/concatenation cause now; add a sanity guard on extracted dollar amounts.
- **🔴 P0 — customers receiving no digest** (Class K). jhonpatterson *never* got one; others stale weeks. This is silent churn — a delivery audit, not a quality issue.
- **🟠 HTML-entity + mid-word-truncation render bugs** (Class E). `&rarr;`/`&#x27;`/`&rsquo;` shown raw, sentences cut mid-word — the deterministic **auto-fix** should catch these; verify it's enabled and extend it to descriptions + the intro line.
- **🟠 Privacy** (Class J). Decide a deliberate rule for sensitive health info (therapy, diagnoses) — default to *not* surfacing without explicit opt-in.
- **🟡 Recall watchdog** (Class K) — make "did we drop a real event / miss a camp's mail" a tracked metric (the spot-check already estimates 164–233/day).

---

## Part 6 — Sequence (folds into the live-pipeline plan)

1. **Ship-now bug fixes** (Part 5) — immediate, parallel to everything.
2. **Stand up the persistent entity store + wire `entity_resolution` at write time** — kills Class C/duplication and makes attribution accumulate. The single highest-leverage build.
3. **Add the judgment pass on entities** — relevance gate (B/J) + confidence-gated attribution with abstention (A, per your blank-when-unsure + per-kid-pills rule) + self-sufficiency flag (D).
4. **Thin the renderer** to a faithful projection — delete the now-redundant render-time folds/guards (E/F shrink).
5. **Recall watchdog** as the standing safety net (K).

Each step is independently shippable and vetted on the founder inbox via `/admin/render-digest/<email>` before deploy. This is the concrete form of "give the live pipeline the one brain it's missing."
