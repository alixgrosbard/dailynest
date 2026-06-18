# Radar Cutover Gate

**Status:** Draft — defines the bar Radar must clear BEFORE it replaces the live
digest for any real user. Written to the same rigor as
`RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`, because a reviewer correctly noted
that the trivial internal refactor (deleting two consolidation passes) had a
world-class gate while the product-defining cutover had only a hand-wave
("matches or beats production"). This is the missing gate.

## Why this exists

"Soak is green" ≠ "Radar is ready to cut over." The parity soak
(`radar_parity.py`) measures only whether the resolver's two consolidation
passes are deletable (passes-ON vs passes-OFF on ephemeral DBs). It says NOTHING
about whether Radar's *digest* is as good as the live one. Cutover is gated by
THIS doc, not by the soak.

## The instrument

All criteria below are measured with the **rebuilt scoreboard**
(`/admin/radar/shadow-diff`, post-rebuild): it must diff the **rendered Radar
brief** (post-horizon, post-Later-shelf, post-plate-cap — i.e. what the user
would actually receive) against the **rendered live digest** for the same
account+day, and exclude post-send dismiss/done activity from "missing." Numbers
from the OLD store-vs-digest diff (e.g. the "18 vs 108") are NOT valid for this
gate — they compare a raw store to a rendered digest and overstate the gap.

## Per-class pass criteria (per account, per day)

Every criterion is measured on the rendered brief. A day "passes" only if ALL hold.

| # | Criterion | Threshold | Rationale |
|---|---|---|---|
| C1 | **Marketing leaks** | **0** | The founder's #1 embarrassment. Any promo/sale/roundup rendered = fail. |
| C2 | **Kid misattribution** | **0** wrong-kid rows | A row pinned to the wrong child = fail. Family is acceptable (see C3). |
| C3 | **Family-share ceiling** | **≤ 35%** of kid-attributable rows are "Family" | Conservative-when-unsure is correct, but a digest that's mostly "Family" reads generic and undercuts "Bodie's week." Above the ceiling → investigate attribution, don't ship. |
| C4 | **Required dated forms present** | **100%** | Every required dated form/medication item the live digest shows must be present (medical forms, send-medication). A dropped required item is the worst miss. |
| C5 | **Over-extraction wall** | **0** piles ≥ 6 same-source rows | The multi-event wall. One email must not explode into a row pile. |
| C6 | **Dateless "On your plate" pile** | **≤ 5 rows** | The 61-item plate is the current failure. Calendar-only model must hold it down. |
| C7 | **Net row delta vs live** | within **±20%** of the live digest's row count | Radar shouldn't show dramatically more or less than the proven digest. |
| C8 | **Nothing in the past** | **0** elapsed/past rows rendered | Forward-looking only (Earlier-today deleted). |

## Ramp stages (each stage gates the next)

1. **Founder solo.** ALL of C1–C8 pass on `alixgrosbard@gmail.com` for **7
   consecutive days**. Any fail resets the counter. Founder eyeballs each day's
   side-by-side (not just the metrics).
2. **Friendly cohort (~5 accounts).** Re-expand `PREVIEW_ALLOWLIST` to the paused
   friendlies (shadow, no send-cutover yet). ALL of C1–C8 pass across the cohort
   for **5 consecutive days**. This is the diversity check the founder-solo N=1
   can't give.
3. **First real cutover cohort (~10–20 accounts).** Flip these from "live digest
   is the morning email" to "Radar brief is the morning email" behind a per-user
   send-time flag (instant Render rollback). Watch for **5 days**: zero support
   complaints, C1/C2/C4 (the unrecoverable-mistake classes) stay at 0/0/100%.
4. **Fleet ramp.** Expand in cohorts of increasing size, each behind the flag,
   each with the same 5-day clean watch, until 100%.

## Hard stops (any one halts the ramp and reverts the cohort)

- A real camp/school confirmation found in DISMISSED (C1 false positive) — the
  single most expensive mistake for this audience.
- A wrong-kid row reported by a real user (C2).
- A required form missing from a delivered digest (C4).
- Family-share trending up across a cohort (C3) — attribution regressing.

## Sign-off

The founder signs off on each ramp-stage transition. No automated promotion
between stages — the metrics gate eligibility, a human gates the ramp.

## Regression checks (add to the Production Log Recurrence-check set)

- `SELECT count(*) FROM radar_items WHERE status='dismissed' AND status_reason
  LIKE 'critic_drop:marketing%' AND <sender matches a known camp/school binding>`
  → must be **0** (no real camp/school dropped as marketing).
- A daily scoreboard summary row per ramp account: the 8 criteria as booleans,
  so a regression on any day is visible without re-running the diff by hand.
