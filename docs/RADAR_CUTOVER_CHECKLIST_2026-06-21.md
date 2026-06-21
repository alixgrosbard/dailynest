# Radar — Cutover Checklist (the one definition of "ready for a customer")

**Date:** 2026-06-21
**Purpose:** The single source of truth for "is Radar allowed to serve a real customer yet?" Today the answer lives in scattered docs and people's heads — that's how "branch-only until ready" becomes a forever-workshop with no defined finish line. This doc IS the finish line. Radar serves a customer **only when every box in §A is green**, founder-signed.

**No code changed by this document.** It rolls up two existing partial gates and adds the decisions from the 2026-06-21 review.

---

## The discipline that keeps this from becoming its own treadmill

Two failure modes, equally bad:
1. **Ship too early** — Radar serves customers with a forgetful brain (no dismiss/learning) or drops a real event. Guard: §A blocks cutover.
2. **Never ship** — the checklist grows forever; every nice-to-have becomes a "blocker"; the engine stays in the workshop while competitors ship. Guard: **§A is closed.** Only items in §A block a customer. Everything else is §B (ships independently) or §C (explicitly not a blocker). **Adding a new §A item requires a founder decision, in writing, here.** Default answer to "should this block cutover?" is *no*.

A box is "green" only with a name + date + how-verified next to it. "Looks done" is not green.

---

## §A — Cutover blockers (ALL must be green before any customer sees Radar)

### A1. Intelligence layer survives the cutover
*(Full detail: `docs/INTELLIGENCE_LAYER_REVIEW_2026-06-14.md` §6. Summarized here so this doc is the index.)*

- [ ] **LUP filtering reimplemented in the resolve step** — sets `status='hidden'(reason='learned_pattern')`, reusing `learned_patterns.should_hide_item` + `_lup_log_filtered_item` + the four math protections. Recoverable status, never a hard drop. *(Note: LUP is 0-active fleet-wide today, so this hides nothing yet — but the wiring must exist or it silently regresses the day a pattern matures.)*
- [ ] **Radar rows have Dismiss + Done + (+Calendar) affordances**, wired to routes that (a) call `update_radar_item_status` by `item_id` and (b) emit `log_dismiss_signal` / `log_engagement_event` so the learning loop keeps getting signal. A read-only Radar email starves learning AND removes the user's ability to dismiss.
- [ ] **Dismiss writes straight to `radar_items`** — do **not** depend on `sync_status_from_legacy` post-cutover (it's one-way + obs-link-dependent; it freezes when the legacy digest stops).
- [ ] **Learning-signal continuity verified:** dismiss a Radar item → row lands in `dismiss_signals` → next aggregator run sees it.

### A2. Nothing is silently dropped (the founder rule, enforced on the Radar path)
- [ ] **Every drop is recoverable + visible.** The dateless-pile fix's "no covering event → drop" path lands the item in the "we hid these" footer with a **working one-tap restore** — not "recoverable in theory." For the shadow/eyeball phase the footer-visibility is enough; **the actual restore tap must be wired before a customer sees it** (same affordance work as A1).
- [ ] **Date-immune invariant holds and is tested:** anything the extractor tagged with a date can *never* enter the drop path. Only `dateless-and-no-match` can drop. A real deadline always becomes a row. *(Unit test: "an item with a date is never dropped, under any match outcome.")*
- [ ] **Recall floor (NEW — review #1):** Radar's output, run on the founder inbox for the eyeball window, drops **no real dated event** the live digest caught. Verified with the gap-report / scoreboard (raw inbox → did we lose anything real?), not just by reading the pretty output. *This is the scariest failure and the one nothing else on the board measures — see §B1 for the durable version.*

### A3. Output quality is at least as good as the live digest (founder eyeball)
- [ ] **Before/after on the real founder inbox**, the morning Radar brief is judged **≥ the live digest** for at least a few clean days — by the founder, not by a passing test suite. This is the human gate behind every automated one.
- [ ] Multi-kid labels correct (Invariant #7): one event for two kids → "Jack & Lucie", parent-level → no kid pill (golden cases 33/34 green).
- [ ] The dateless pile is gone (camp renders as one nested event; the 61-item "on your plate" dump is gone; dated medical/permission forms still surface).

### A4. The brain can't silently break in prod
- [ ] **A single rollback path:** one flag flips a customer back to the live digest with no data loss. (The live pipeline keeps running the whole time — keep it that way until A is fully green.)
- [ ] Re-soak rule honored: any consolidation-pass deletion that happens before cutover has its own fresh soak on the post-resolver-change code (see `docs/RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`). The 6-day clean soak was spent the moment the resolver changed.

---

## §B — Ships independently of cutover (do NOT gate these behind Radar; they make today's product better now)

### B1. Recall watchdog (review #1 — the most valuable thing on the board)
The whole quality system (§1 auto-fix, §2 reviewer, §3 pre-flight) checks whether the digest is **well-formed**. None of it checks whether the digest is **complete**. A beautifully formatted digest that silently omitted the dentist appointment is far worse than one with a weird dash — and it's structurally invisible to every check we have, because you can't see what isn't there.
- [ ] Make **recall the headline metric**, not formatting: a watchdog that compares the digest against the **raw inbox** ("did we drop something real?"), leveraging the existing `/admin/gap-report` tool. Runs on the live product today; doesn't wait for Radar.

### B2. §2 AI pre-send reviewer (branch `presend-ai-reviewer`, parked) — corrections before it's ever turned on
- [ ] **Swap in the real reviewer prompt** from the Notion Roadmap entry "Pre-send digest quality system" (the agent wrote a 4-check stand-in because it couldn't find the original).
- [ ] **Make the prompt judgment, not a 3-item checklist (review #3):** "flag anything a sharp parent would find wrong," not "check shredded/leak/wrong-kid." The three embarrassments are the last war; an open-ended judge catches the fourth.
- [ ] **Don't ship §2 as a second review-everything layer — extend the existing sampled spot-check (review #2, sharpened 2026-06-21).** A live, post-send AI review layer already exists in `digest_qa.py` and already **samples** (~8 digests/day, `select_sample(... n=8, quota=(3,3,2))`). §2 as built is a parallel layer that reviews *every* digest. Fold §2's smarter checks (real prompt + judgment-style detection) into the existing sampled spot-check instead of running two overlapping systems. This caps AI cost by construction and stops two review paths from drifting apart. *(Nothing reviews every digest in prod today; §2 is parked/off — so this is a pre-go-live design fix, not a live-cost emergency.)*
- [ ] **Owner + pre-committed threshold (review #4):** before §2 ships, name who reads the daily health number (founder, daily, 2 weeks) and pre-commit the §3 trigger ("if > X embarrassments/week slip through, build the pre-flight"). Decide the threshold *before* seeing the data. A dashboard with no owner is worse than nothing — it feels like safety.

### B3. Keepsake / kid-memory layer (the offense — must NOT be gated behind cutover)
- [ ] Treat as a **shipping track, not a perpetual spike (review #5).** Finding from the scoping doc: the memory substrate already exists and runs daily — **the gap is curation, not capture** — so this is cheap, not a six-month build.
- [ ] **Timebox:** spike done; thin shippable slice within ~3–4 weeks (e.g. one monthly "here's what your kid did" recap from data we already have). It's the one thing Ollie/Ohai can't copy; shipping a thin version while they sell utility is the whole point. Do **not** let it sit behind two reliability tracks.

---

## §C — Explicitly NOT cutover blockers (so the list can't grow forever)

- **Consolidation-pass deletion** (`consolidate_honoree_items`, `consolidate_same_source_items`). Internal hygiene, not a customer win. Deferred. Has its own gate (`RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`); does not block serving a customer.
- **LUP revival** (enabling Active promotion / Phase C). Dormant by design today; the cutover only requires the *wiring* (A1), not a decision to start hiding more aggressively. Separate product decision.
- **Track A dedup-resurrection fragility fix.** Worth doing for its own sake; a regression test, not a cutover gate.
- **Cosmetic polish** beyond "≥ the live digest" (A3). Parity is the bar, not perfection.

---

## §D — The never-resend rule, with one narrow exception (review, minor)
- Keep "**never resend**" for everything cosmetic. A mistake that ships rides; fix the cause for next time. No "oops" emails.
- **One carve-out:** a genuine **factual** error found *after* send (wrong date on a real medical/permission item a parent could act on wrongly) may get a single, founder-triggered, manual correction. Don't build resend machinery; this is human judgment for the one case where silence actually harms someone. Formatting errors never qualify.

---

## Sign-off
Radar serves its first customer only when **every §A box is green with a name + date + how-verified**, and the founder signs this line:

> Cutover approved by ______________ on ____________. Rollback path confirmed: ____________.
