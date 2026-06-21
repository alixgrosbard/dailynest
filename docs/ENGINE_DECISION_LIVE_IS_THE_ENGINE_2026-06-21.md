# DailyNest — Engine Decision: the Live Pipeline is the Engine (Radar paused)

**Date:** 2026-06-21
**Decision (founder):** The **live digest pipeline is DailyNest's engine.** The Radar rebuild is **paused as a full replacement** — not deleted. We port Radar's genuinely-good *cleanups* onto the live pipeline, build the universal attribution rules into the live pipeline, and pay down the live pipeline's *real* debt instead of replacing it.
**This reverses the earlier "Radar is the future engine" direction — deliberately, on evidence.**

---

## Why (the camp deep-dive, condensed)

A deep-dive on one real camp (Ramapo) settled it. On the **single most valuable content** — the bus pickup time and what-to-bring — the **live digest is correct and Radar is worse.** Tracing why exposed the real shape of the problem:

- **The engine's job is *substance* (right content, right date, right kid), not *cleanup*.** Radar's edge is cleanup (multi-kid merge, de-cluttering). Cleanup is polish; substance is the product.
- **The live pipeline's "complexity" is mostly earned substance, not treadmill cruft** — and that was the wrong assumption the rebuild was founded on:
  - **`link_fetcher.py`** — a hardened module that follows links (incl. Constant Contact redirects) and extracts from PDF/Word/Excel/image/HTML, with SSRF + byte-cap guards. The camp's what-to-bring + theme days live *behind a link*, not in the body. **Radar never calls `link_fetcher` — so it never had that content.**
  - **`recover_camp_dates` + `_KNOWN_CAMP_FIRST_DAY` + `camp_lookback`** — safe, *principled* date inference: pin dateless camp logistics ("first day" items, the dateless bus email) to a **verified** camp first-day anchor, with a wider-window rescan to catch guides that arrived before the daily window.
- **Radar's founding principle actively fights the product need.** `radar_extract` is built to *"NEVER guess, infer, or borrow a date"* — anything without a mechanically-verifiable date is demoted to dateless **by design**. That strictness was a reaction to the phantom-date bugs — but it overcorrected into refusing the *safe, anchor-verified* inference the product actually needs. The live pipeline already solved "infer dates safely"; Radar threw it out.

**Net:** reaching substance-parity in Radar means re-integrating `link_fetcher` **and** re-deriving safe camp-date inference *against Radar's own grain* — months of work to get back to where the live pipeline already is, shipping worse the whole time. Not worth it.

---

## What this means concretely

### PAUSE (not delete) — Radar as a full replacement
- The cutover roadmap is **halted**: A1 affordances + intelligence-layer rewiring, consolidation-pass deletion, multi-kid-in-resolver — all deprioritized.
- **Keep on the branch:** the Radar engine, the golden cases, the parity soak, and the one-click proof harness. They're the resumption plan + reusable test tooling (see "Carry over").
- Prior Radar docs (`RADAR_CUTOVER_CHECKLIST_2026-06-21`, `RADAR_A1_AFFORDANCE_INTELLIGENCE_DIRECTIVE_2026-06-21`, `RADAR_RESOLVER_DELETION_GATE_2026-06-14`) are **parked as the resumption plan**, not active work.

### PORT — Radar's genuinely-good cleanups onto the live pipeline (surgically, at existing seams)
1. **Multi-kid merge** (highest value — fixes the real "worked for Lucie not Jack" attribution defect): same date + same org (distinctive-token match) + differs only by kid → one event, union the kids, cleanest non-kid title. Build into the existing live consolidation seam (`event_consolidation.py` / `entity_resolution.py`), **not** a new render hack. Reuse `reconcile_guard.distinctive_conflict` so it can't over-merge.
2. **Theme-day boilerplate strip + calendar de-clutter** — render-layer, contained. Keep every day-specific actionable row (theme days stay); strip the repeated newsletter boilerplate.

### RE-HOME — the universal attribution rules we were going to build in Radar's resolver, now built into the live pipeline
3. **Parent-level → no kid pill** (Invariant #7): committee/PTA/volunteer/governance events lose the kid tag. Build into live attribution (`attribution_rules.py`). Universal rule, non-camp generalization test required.
4. **Universal actionable-vs-reference classifier** (the #4 relevance gate + the #2-B logistics handful — same semantic call): one batched classification pass on the live pipeline. Actionable/kid-critical → keep; reference/low-value → compress to "see email"; no-kid-no-school-no-program → recoverable drop. **Not** a keyword vocabulary. This is the durable, high-leverage piece.

### CARRY OVER — Radar's good *ideas* into the live pipeline (the synthesis — best of both)
- **Date-provenance receipt check** (`date_reader`) as a **guard on the live pipeline's inferred dates.** Live does the inference (its strength); Radar's receipt-check makes it safe (kills phantom dates like the Ramapo Jun-22 bug). Live infers, the guard verifies the inference resolves to a real anchor.
- **The one-click proof harness + scoreboard** (`radar_comparator` / the dateless-proof endpoint) as a **regression tool for live-pipeline changes** — before/after on a real inbox, source-coverage check. Reuse it to vet every port above.

### PAY DOWN — the live pipeline's *real* debt (the legitimate reason Radar was started)
- The **14k-line `digest_sender.py`** render file — carve into modules incrementally (this is the actual maintainability problem; it's real and it stays).
- The **attribution flip-flop class** — addressed structurally by #3 + #4 above, not by more per-instance render hacks.

### UNCHANGED — the live reliability/quality track continues (it's about THE pipeline now)
- §1 deterministic auto-fix, §2 reviewer folded into the sampled spot-check, the **recall watchdog** (compare digest vs raw inbox — the "did we drop a real event" check, now the most important metric since substance is the whole game).

---

## What we are NOT doing
- Not deleting Radar (pause, keep the branch + tooling).
- Not throwing away the date-provenance idea — we're carrying it into live as a guard.
- Not chasing breadth (meals/groceries/calls — the Ollie/Ohai lane). Specialist + substance is the moat.

## Revisit trigger (so this stays reversible and evidence-driven)
Reconsider reviving Radar if, after paying down `digest_sender`'s debt, the live pipeline is still unmaintainable **and** the substance gap (link-reading + safe date inference) can be closed in Radar cheaply (e.g. by feeding Radar's cleanup/resolution from the live parser's extraction — the "middle path"). Until then, live is the engine.
