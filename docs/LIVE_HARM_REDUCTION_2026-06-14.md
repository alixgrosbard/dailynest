# DailyNest — Live Digest Harm Reduction (during the Radar soak)

**Date:** 2026-06-14
**Goal:** While the Radar parity clock soaks (~5 days), reduce the most *embarrassing-to-a-customer* defects in the **live** digest — subject line, missing camp/summer emails, one-email-split-into-many, and the other issues flagged in the past two weeks.
**Hard constraint:** only **render-layer or pre-send** changes are safe to ship now. The resolver / parser / consolidation passes are the "brain" the parity clock is measuring — touching them perturbs the soak. Those fixes wait for Radar / post-soak.
**No code changed by this doc. Nothing auto-ships — each item is a recommendation for founder sign-off.**

---

## TL;DR

Good news first: **most of the defenses are already in place and working.** The subject line is solid, and the title/dedup/truncation guards are largely there. There's no fire.

The safe, worthwhile moves during the soak, ranked by visible-impact ÷ risk:

1. **Lower the same-source fold threshold (4 → 2/3)** — directly kills the most common visible eyesore: one email rendering as several rows. *(render-layer, the big one)*
2. **Add a bounded per-camp reserve to the byte-budget pass** — so a far-future *camp start date* stays visible in the body instead of behind "+N more" during camp season. *(render-layer; a refinement, not an emergency)*
3. **Extend the pre-send safety gate into an "embarrassment net"** — a few cheap, deterministic ALERT checks that catch the long tail (and future regressions) without touching the brain. *(pre-send; the creative durable move)*

Can't safely fix now (parser/attribution): **adult/community events attributed to a kid** → Radar's job / post-soak.

---

## What's already solid (so we don't "fix" what isn't broken)

- **Subject line** (`digest_sender.py`): past-dated items are hard-excluded from the lead (`3049–3076`); the "+N more" count is **body-true** — captured after all folds + trims, and *omitted* if unavailable rather than guessed (`2974–2992`); the empty-day fallback names the **next upcoming** item, never a flat "DailyNest" (`3127–3194`); the per-day date stamp prevents Gmail thread-collapse (`1709–1727`, idempotent). **No change needed.**
- **Title hygiene:** mid-word truncation, trailing dates, ALL-CAPS de-shout, embedded addresses, calendar boilerplate, and person-name-only rows are all handled in `_v2_sanitize_title` / the render-sanity filter. **Working.**
- **Marketing leaks:** `_v2_org_prefix_promo_title` is a robust multi-gate guard that only prefix-enriches, never drops. **Working** (optional one-word add: `'roundup'` to `_TITLE_PROMO_CUE_RE` at `1288`).
- **Generic-token over-merge (the Gabe/Celina P0 class):** action dedup carries the distinctive-token guard (`8932`); event dedup carries the possessive-honoree guard (`9840`). The dangerous case is covered.
- **Camp ingestion:** scanner Tier 1.5 force-includes camp emails (sender/detected-domain/logistics) **before any drop tier**, live fleet-wide (`smart_scanner.py:1281–1331`). Camp emails aren't silently dropped at capture.

---

## Ship-now candidates (safe during the soak)

### 1. Same-source fold threshold 4 → 2 (or 3) — the "one email = many rows" fix
**The gap:** `SAME_SOURCE_FOLD_MIN = 4` (`digest_sender.py:1278`) means a **2–3 row** pile from one email skips the fold and renders as separate rows. The safety gate only flags **≥6** (`UNFOLDED_SOURCE_MIN = 6`), so 2–5 is invisible today. This is the most common visible eyesore.
**Fix:** lower the fold min to **2** (catches all splits) or **3** (more conservative first step). The fold never drops data (extra rows become nested sub-lines), and `classify_same_source_bucket` already decides *one-thing vs distinct events* — so two genuinely different events on the same day from one sender still render separately. Optionally align the gate's `UNFOLDED_SOURCE_MIN` down to ~3–4 so it catches what the fold misses.
**Risk:** low, but it changes visible grouping for *many* users — so: ship with a test, and **eyeball your own digest** the next morning. Recommend trying **4 → 3 first**, then 3 → 2 if clean.
**Why safe during soak:** render-layer only; doesn't touch resolution.

### 2. Bounded per-camp reserve in `_v2_enforce_final_byte_budget` — keep the camp start date visible
**The gap (corrected from the first-pass review):** nothing vanishes *silently* — the active byte-budget pass protects everything ≤14 days and trims farthest-first **with a "+N more" signpost** (`9080–9234`). But it has **no per-camp reserve**, so for a high-volume parent in peak season, a far-future **camp start date** (>14d) gets trimmed behind the signpost like any generic far-future row. The camp start date is higher-value than a generic far-future item.
**Fix:** before the farthest-first trim, reserve the **soonest 1–2 rows per camp** (keyed on `_is_camp_row` / `_camp_sender_key`, which already exist at `444`/`475`), bounded by a hard ceiling so the reserve can never push the body past Gmail's clip. This re-introduces the *idea* of the old (now-neutralized) per-camp reserve, but inside the **safe** final pass — which keeps the signpost + the ≤14d protection that made the old one unsafe.
**Risk:** low, ~25–40 LOC, isolated to one method.
**Why safe during soak:** render-layer only.
**Note:** this is a *refinement* (high-value camp date stays in the body vs behind "+N more"), not a silent-drop emergency. Worth doing in camp season; not urgent.

### 3. The "embarrassment net" — extend the pre-send safety gate (the creative, durable move)
The pre-send gate (`digest_safety_gate.py`) is the *one* place that can catch embarrassment of **any** class — cheaply, deterministically, before send, **without touching the brain**. It already holds/alerts on visible HTML entities, title repeats, clipping, hero truncation, render-swallowed, em-dashes, and ≥6 unfolded same-source rows. Add a few high-precision **ALERT** checks (all sub-millisecond, no AI, single-worker safe; alert-not-hold so they never block delivery):
- **Row-level mid-word truncation** — today only the hero is checked; extend the same `looks_truncated()` detector to every row title/description. Catches "Science Fair Proj…" style garble.
- **Comma-jammed names** — regex for `Charlie,louie`-style name-jams in visible text (constrained so it won't fire on "Cambridge, MA"). Catches multi-kid rendering failures.
- **Subject vs body "+N more" mismatch** — extract the subject's claimed count, compare to the final operational row count; alert if they disagree. Catches any future cache-coherence regression in the subject.
- *(Tier 2)* **Junk/marketing sender in a rendered row** — alert if a row's `source_sender` matches a small denylist (`noreply@`, `marketing@`, known promo platforms).

**Why this is the high-leverage move:** it's a *net*, not a point fix — it catches the long tail and **future regressions** you haven't thought of yet, it can't make the digest worse (alert-only), and it lives entirely in the pre-send layer, so it's both soak-safe and Radar-safe (the gate runs for both engines). This is the durable insurance.

---

## Can't safely fix now (parser/resolution → Radar / post-soak)
- **Adult/community events attributed to a kid** (synagogue galas, JCC adult programming on "Jack"). The wrong attribution is baked into the structured data at parse time; a render-layer keyword hack would be fragile and risks suppressing real kid events. This needs family-org detection in the resolve step — **Radar's job.** Don't band-aid it at render.
- Loose reminders with no parent event, context-less titles ("swim Spring Session Concludes"), party-invite → no-event-extracted — all parser/resolution. Wait.

---

## Discipline (so this helps the transition instead of fragmenting it)
- Each ship-now fix is its own **small commit + a test**, deployed individually, with a **founder eyeball** on the next morning's digest (these change every customer's email).
- **Mirror each into a Radar golden case** so the new engine inherits the fix and never regresses it (this is the maintenance-mode rule: fix the live product *and* feed the test net).
- **None of these touch the parity clock** (all render/pre-send, not resolution) — so they're safe to ship mid-soak. They do require a prod deploy each, which is the founder's call.

## Decisions for you
1. **Fold threshold:** 4 → 3 (conservative first) or straight to 4 → 2? (Recommend 3 first.)
2. **Camp reserve:** worth the ~30 LOC this season, or let Radar handle it? (Recommend doing it — it's cheap and it's peak season.)
3. **Embarrassment-net checks:** all three Tier-1 ALERT checks, or start with row-truncation + comma-names? (Recommend all three — they're tiny and alert-only.)
