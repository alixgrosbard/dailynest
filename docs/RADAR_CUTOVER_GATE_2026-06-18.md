# Radar Cutover Gate

**Status:** v2 (bake-in). Defines the bar Radar must clear BEFORE it replaces the
live digest for any real user. Written to the same rigor as
`RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`.

**Changelog vs v1 (2026-06-18 first draft).** v1 was C1–C11 flat with an "any
fail resets" rule. v2 bakes in the review findings:
1. **U5 intelligence-layer criterion** (Dismiss wired + LUP + learning flows) — hard blocker.
2. **U4 "missing real content"** criterion (0 dropped dated events; ≤N dropped undated; auto via comparator `source_email_id` match).
3. **Cap rule fixed** (Q3/Q6): a cap means *nested-or-"+N more"*, NEVER a silent drop; required/high-value items always make the visible cut.
4. **Reset rule rewritten**: unrecoverable (hard-0, reset-on-any) vs quality (fix-and-continue, small tolerance), with **escalate-to-reset when a previously-fixed class reoccurs** (chronic-bug-laundromat guard).
5. **Auto-vs-sampled column** + a quantified human-sample size/cadence/owner (esp. at fleet).
6. **C3 → relative-to-live** Family-share + a separate **right-kid accuracy** metric.
7. **Latency criterion** (worst-case account, not p95; re-measured each ramp step).
8. **Regression SQL filled** (schema-valid proxy + the precise follow-up); **same-source tolerance lowered to the live fold floor of 3**.

## Why this exists

"Soak is green" ≠ "Radar is ready to cut over." The parity soak
(`radar_parity.py`) measures only whether the resolver's two consolidation passes
are deletable (passes-ON vs passes-OFF on ephemeral DBs). It says NOTHING about
whether Radar's *digest* is as good as the live one. Cutover is gated by THIS
doc, not by the soak.

## The instrument

Two read-only instruments, both run per account per ramp day:

- **Scoreboard** `/admin/radar/shadow-diff?mode=rendered`: diffs the **rendered
  Radar brief** (what the user would actually receive — post horizon / Later
  shelf / byte-cap / plate-cap) against the **rendered live digest**. Numbers
  from the OLD store-vs-digest diff (the "18 vs 108") are NOT valid here.
- **Comparator** (`radar_comparator` → `radar_compare_results`): matches Radar
  vs live by **`source_email_id`**, so "did a specific source email's content
  survive into Radar" and "did Radar attribute the same kid" are answerable
  automatically (not by title-guessing).

## Criteria

Every criterion is measured on the **rendered** brief. "Measured by" = **Auto**
(scoreboard/comparator, covers 100% of accounts) or **Sample** (human eyeball;
see the human-sample plan). A ramp day "passes" only if ALL Tier-1 hold and Tier-2
is within tolerance.

### Tier 1 — Unrecoverable (hard threshold; ANY single fail on ANY account resets the ramp-stage clean-day counter to 0)

These are the failures where the parent is *harmed*: misses a real obligation,
sees wrong info, or loses the ability to correct/learn.

| # | Criterion | Threshold | Measured by |
|---|---|---|---|
| **U1** | Marketing leaks rendered | **0** | Auto (scoreboard) + Sample |
| **U2** | Wrong-kid rows (kid positively wrong, not merely "Family") | **0** | Auto (comparator right-kid) + Sample |
| **U3** | Required dated forms / medication present | **100%** | Auto (comparator `source_email_id`) |
| **U4** | **Missing real content** — real DATED events dropped vs live | **0**; real UNDATED items dropped **≤ 2** | Auto (comparator `source_email_id` match: a source email whose live digest produced a row that Radar has none for) |
| **U5** | **Intelligence layer intact** (see below) | all three TRUE | Auto (presence/wiring checks) + Sample |

**U5 detail (the hard blocker the first draft omitted):** Radar must not cut over
with a lobotomized learning loop. All three must hold:
- **Dismiss affordance present and wired** to the learning signal — a user can
  dismiss a Radar row and that dismiss is logged as an engagement signal (today
  `radar_brief` is read-only; this must be wired before cutover).
- **LUP filtering preserved or consciously dropped** — the live digest applies
  `learned_patterns.should_hide_item`. Radar must apply it too, OR there is a
  written, dated decision to drop it with the rationale. Silent loss is a fail.
- **Learning signals flow post-cutover** — dismiss + calendar-add (and any other
  signal the LUP aggregator consumes) are emitted from the Radar path, so the
  personalization that exists today does not regress the day a user is migrated.

### Tier 2 — Quality (fix-and-continue within tolerance; a NEW one-off fail does NOT reset the counter — BUT a class that was already fixed reoccurring escalates to a Tier-1-style reset; the "chronic-bug-laundromat" guard)

| # | Criterion | Threshold | Measured by |
|---|---|---|---|
| **Q1** | Family-share **relative to live** | Radar's Family-share ≤ live's + **10 pp** (don't penalize a genuinely Family-heavy household) | Auto (comparator) |
| **Q1b** | Right-kid accuracy | of rows live attributes to a SPECIFIC kid, Radar attributes the SAME kid ≥ **90%** | Auto (comparator) |
| **Q2** | Over-extraction wall | **0** same-source same-day piles ≥ **3** rows (the live fold floor, lowered from 6) | Auto |
| **Q3** | Dateless "On your plate" | ≤ **5 VISIBLE** rows; the cap is **nested-or-"+N more", NEVER a silent drop**; required/high-value always make the visible cut | Auto |
| **Q4** | Net row delta vs live | **no more than +10% OVER** live; no lower bound (fewer is the point; U4 protects the downside) | Auto |
| **Q5** | Nothing in the past | **0** elapsed/past rows rendered (all-day-today still shows in a morning send) | Auto |
| **Q6** | Glanceability | ≤ **16 VISIBLE** rows; same **nested-or-"+N more", never silent**; required/high-value always visible | Auto |
| **Q7** | No duplicate rows | **0** items rendered in two sections | Auto |
| **Q8** | Voice | no em-dashes, no exclamation stacks, copy matches `static/brand/BRAND.md` | Sample |
| **Q9** | **Cost / latency** | **worst-case account** (heaviest household, NOT p95) end-to-end preview under the ceiling; **re-measured at EVERY ramp step** (the worst case grows as cohorts expand) | Auto |

**Cap rule (Q3/Q6), explicit:** "cap" never means "vanish." Over-cap items are
nested under a parent OR rolled into a visible "+N more" signpost. A required or
high-value item (dated required form, medication, a confirmed dated event) is
**exempt from cap-trimming** — it always makes the visible cut, even if that
pushes total rows over the soft ceiling. Glanceability bends for a real
obligation; it never hides one.

## Reset rule (the chronic-bug-laundromat guard)

- **Tier 1 fail** → the ramp-stage clean-day counter resets to **0**. No
  exceptions. These are the harms.
- **Tier 2 fail, first occurrence of a class** → **fix-and-continue**: log it,
  fix it, the counter does NOT reset (within a small per-class tolerance). A
  cosmetic one-off shouldn't burn a 7-day clock.
- **Tier 2 fail, a class that was already fixed once reoccurs** → **escalate**:
  the counter resets AND that class is promoted to a hard blocker for the rest of
  the ramp. This stops "we keep fixing the same bug and never finishing" — a
  regression of a fixed class is treated as seriously as an unrecoverable harm.

## Human sample (quantified; pairs with the Auto-vs-Sample column)

Auto covers 100% of accounts every day. The human eyeball is a taste check the
metrics can't do ("correct but reads robotic"). Defined size/cadence/owner:

- **Stage 1 (founder solo):** founder eyeballs ALL 7 days.
- **Stage 2 (friendly cohort ~5):** founder eyeballs **≥ 1 day per account**
  across the 5-day window (every account seen at least once).
- **Stage 3 (first cutover cohort ~10–20):** **≥ 5 accounts OR 20% of the cohort
  (whichever larger), every ramp day**, reviewed by the founder (or a named
  delegate).
- **Stage 4 (fleet):** a **rotating random sample of 10 accounts/day** reviewed
  by the on-call owner. Auto still gates 100%; the sample is the taste net.

## Ramp stages (each gates the next)

1. **Founder solo** (`alixgrosbard@gmail.com`): all Tier-1 pass + Tier-2 within
   tolerance for **7 consecutive days**.
2. **Friendly cohort (~5):** re-expand `PREVIEW_ALLOWLIST` (shadow). Same bar for
   **5 consecutive days** — the diversity check N=1 can't give.
3. **First cutover cohort (~10–20):** flip from "live is the morning email" to
   "Radar is the morning email" behind a per-user send-time flag (instant Render
   rollback). **5 clean days**; zero support complaints.
4. **Fleet ramp:** increasing cohorts, each behind the flag, same 5-day watch,
   until 100%.

## Hard stops (any one halts the ramp and reverts the cohort)

- A real camp/school confirmation found in DISMISSED (U1 false positive) — the
  single most expensive mistake for this audience.
- A wrong-kid row reported by a real user (U2).
- A required form or real dated event missing from a delivered digest (U3/U4).
- The intelligence layer regressing — dismisses not logging, LUP silently lost (U5).
- A previously-fixed quality class reoccurring (the escalation rule).

## Daily readout (one-glance)

The whole gate must be a **single one-glance table**: one row per ramp account,
columns = each criterion as a boolean, plus the worst-case latency number and the
key counts (marketing leaks, missing-content, dupes). A regression on any day is
visible at a glance without re-running any diff by hand. (Implement as a summary
view over the scoreboard + comparator results, refreshed daily.)

## Sign-off

The founder signs off on each ramp-stage transition. Metrics gate eligibility; a
human gates the ramp. The human sample (above) runs at EVERY stage, not just
stage 1.

## Regression checks (Production Log Recurrence-check set)

**Marketing false-positive (schema-valid proxy, runs today).** `radar_items` does
not store the sender, so we proxy on title-mentions-the-family's-school. Must be
**0**:

```sql
SELECT count(*)
FROM radar_items ri
JOIN children c ON c.user_id = ri.user_id
WHERE ri.status = 'dismissed'
  AND ri.status_reason LIKE 'critic_drop:marketing%'
  AND c.school IS NOT NULL AND trim(c.school) <> ''
  AND lower(ri.title) LIKE '%' || lower(c.school) || '%';
```

**Precise version (follow-up, needs one schema add).** The proxy misses camp
(no `children.camp` column) and school emails that don't name the school in the
title. The real check is sender-based and belongs in the **comparator** (which
sees the source email's sender) OR requires denormalizing `source_sender` onto
`radar_items` at resolve time, after which:

```sql
-- AFTER adding radar_items.source_sender (resolver-populated):
SELECT count(*)
FROM radar_items ri
WHERE ri.status = 'dismissed'
  AND ri.status_reason LIKE 'critic_drop:marketing%'
  AND EXISTS (
    SELECT 1 FROM sender_kid_bindings b
    WHERE b.user_id = ri.user_id
      AND lower(ri.source_sender) LIKE '%' || lower(b.domain) || '%'
  );
```

**Daily per-account readout row** (the one-glance table above): the Tier-1/Tier-2
booleans + worst-case latency + counts, one row per ramp account per day.

## Planned follow-ups (tracked, not blocking the gate text)

- **U5 wiring** is the biggest dependency — Radar's read-only brief must gain a
  wired Dismiss + LUP application before any real cutover.
- **`radar_items.source_sender`** denormalization (enables the precise regression
  SQL above).
- **Bound-sender marketing recovery line** — when the floor drops a message from
  a sender matching a school/camp binding, surface ONE muted aggregate line
  ("We held 1 message from [Camp Walden] as promotional. Tap if that's wrong.").
  Only for bound senders; everything else stays silent. Turns the most expensive
  silent failure into a one-tap fix + a live correction signal.
- **`PLATE_CAP` 12 → 6** (reconcile the display cap with Q3's ≤5 target) when the
  resolver dateless fix lands.
- **Rename "On your plate"** to a less nagging phrase ("Loose ends" / "No date
  yet") — off-voice for "calm capable friend."
