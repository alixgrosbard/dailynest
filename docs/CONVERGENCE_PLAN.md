# The Convergence Plan — ending the patch cycle

Written 2026-07-19 at the founder's direction: "Everytime I find problems,
you patch them up and give me a reason to not worry anymore. And we've been
doing that for 4 months. I need a technical plan to stop this cycle."

This document governs engineering priorities until its exit criteria are
met. Every session working on this repo reads it. It supersedes feature
work except founder-ordered items and live incidents.

## The diagnosis (agreed, not aspirational)

1. **The pipeline manufactures its own future bugs.** ~40 hand-written
   tiers/filters/guards/rescues sit atop the AI reader; the fractional tier
   numbers (2.05, 2.1, 2.15, 2.25, 6.5, 6.7) are the fossil record of
   incident-driven patching. Rules interact pairwise; the 2026-07-18 audit
   confirmed 20 live silent-drop interactions. Each patch adds a rule, each
   rule adds interactions, the interactions are next month's incidents.
2. **Quality was never a number.** No ground truth, no accuracy metric, no
   fleet-wide regression signal until 2026-07 (CI, render contract, golden
   sets, simulator). The founder's manual spot checks were the company's
   only measurement instrument — and kept finding a hit rate of "error in
   most samples inspected."
3. **No isolation.** One prod, no staging, single worker; every deploy is
   an experiment on the whole customer base.
4. **Extraction rides one mega-prompt** whose failures are corrected by the
   post-hoc rule tower (see 1) instead of being structurally impossible.

## The phases

### Phase 1 — MEASURE (week of Jul 20; standing thereafter)
- The September simulator (`sim_september.py`) runs WEEKLY across the
  founder's inbox + consenting friendlies (expanding to all consenting
  accounts), on a trailing window plus the Sep 2025 archive.
- Output: THE NUMBER — % of school emails correctly extracted, correctly
  dated, correctly attributed, and visible — with a breakdown by failure
  class (MISSED_EVENT / WRONG_DATE / WRONG_KID / MISSED_TASK / EXTRA_ITEM).
- Delivered to the founder every Monday, trend included, no narrative
  softening. WRONG_DATE > 0 is a same-day incident.
- Owner: hub. Exit of phase: first full-fleet baseline published.

### Phase 2 — SHRINK (August)
- Consolidate the scanner cascade + filter stack into a small set of
  decision points with ONE written precedence model
  (docs/PIPELINE_PRECEDENCE.md, to be created with the design).
- Method: shadow A/B — the consolidated pipeline runs beside the incumbent
  on the same real traffic (the simulator harness generalized); a rule is
  deleted when its removal does not hurt the Phase-1 number on the corpus.
- Targets: rule count at least halved; every surviving rule carries a
  golden test that fails if the rule is removed; the composition-pair
  matrix (docs/qa/SEPTEMBER_AUDIT_FINDINGS.md) recomputed and every SILENT
  cell closed or test-pinned.
- Owner: hub + dedicated builder sessions; principal + red-team gates.

### Phase 3 — GROUND (SEQUENCED FIRST — architect review 2026-07-19)
Ships BEFORE Phase 2, on the INCUMBENT pipeline: add `date_span` (quoted
source text) to the existing extraction schema and promote
date_provenance.date_in_source from advisory guard to hard ADMISSION GATE —
no mechanically-verified span, no digest entry; the item routes to the
confirm/ask tray. Kills the WRONG_DATE class this week without the rebuild
risk (the Radar lesson: never build the new engine before the safety
property is proven on the old one). Phase 2's triage consolidation follows
as its own measured change; the full single-pass V2 (design on file) only
after both prove out on the Phase-1 number.

### Phase 3-original text (context)
- Every extracted date and kid attribution must carry a SOURCE SPAN (the
  literal email text it derives from), mechanically validated
  (date_provenance generalized from advisory guard to admission
  requirement).
- No span → the item cannot enter a digest; it routes to the ask/confirm
  path (the SMS confirm-before-add pattern, generalized).
- This makes the wrong-date class architecturally inexpressible instead of
  individually patched.

### Phase 4 — ISOLATE (gated on September calendar)
- Postgres cutover (before Aug 25 or frozen to October), second gunicorn
  worker, and a staging instance of the web service so changes soak off the
  customer base. Deploy blackouts + batching remain.

## Governance (in force immediately)

- **Rule moratorium:** no new scanner tier, filter, guard, or rescue may be
  added without (a) deleting one, or (b) hub sign-off backed by corpus
  evidence that no existing mechanism can cover the case.
- **Postmortem rule:** every incident writeup names the CLASS and the
  measurement that would have caught it; if that measurement doesn't
  exist, building it is part of the fix.
- **Reporting rule:** status to the founder leads with the Phase-1 number
  and its trend. "Fixed, don't worry" without a number is banned output.
- **Stall clause:** if the number does not improve for two consecutive
  weeks, this plan itself goes under review with the founder.

## AMENDMENTS — internal red-team 2026-07-19, BINDING
The plan as first written was refuted on six seams. Each amendment below is
part of the plan; the phases above are read as amended.

A1. INDEPENDENT GRADER. The simulator's grader must run on a DIFFERENT
    model family than the parser (Opus-class grader vs Sonnet parser), plus
    a weekly founder-audited blind sub-sample; founder-vs-AI verdict
    divergence is itself a tracked metric. The AI number is never the sole
    gate. (Refuted: grader and reader were the same model — shared blind
    spots reproduce "green suites, founder finds errors.")
A2. TRAY HONESTY. Add a DEMOTED_TO_TRAY grading class (a truly-dated item
    stripped to undated/tray = partial miss), a tray-rate metric with a cap
    in the exit criteria, and EXTRA_ITEM (hallucinations) in the scored
    denominator. (Refuted: the number rewarded shunting uncertainty to the
    parent and didn't charge for made-up items.)
A3. COVERAGE BEYOND HISTORY. The weekly number includes synthetic
    adversarial fixtures (new-sender, image-PDF, numeric master schedule,
    Social-platform mail); the grader receives the SAME body text the
    parser saw, and parser-side truncation is flagged, never silently
    scored OK. (Refuted: replayed history structurally cannot contain
    new-sender September failures; the grader saw less text than the
    parser.)
A4. MECHANICAL MORATORIUM. The weekly report includes a live rule count
    (automated count of tier/guard functions); any week-over-week increase
    names the offsetting deletion or carries an explicit founder-signed
    exception. (Refuted: rules were added the same day the moratorium was
    adopted; an honor system already showed its failure mode.)
A5. USEFULNESS CRITERION. A weekly founder usefulness rating on a fixed
    small sample is exit criterion five — accuracy alone can be satisfied
    by a sparse, noisy digest.
A6. DAILY GROUNDING, BUDGETED FOUNDER. The grounding/wrong-date check runs
    DAILY on live/shadow traffic (the weekly run is the full scoreboard);
    the founder's verification duty is a fixed small weekly sample, never
    the de facto full-time grader.

## Exit criteria — when the cycle is DECLARED broken

All six, sustained:
1. Phase-1 number ≥ 95% with WRONG_DATE = 0, four consecutive weekly runs
   (grader per A1, scoring per A2/A3).
2. Tray-rate within the A2 cap for the same four runs.
3. Zero new founder-reported or customer-reported wrong-date / silent-drop
   incidents for 30 days.
4. Rule count reduced per Phase-2 target and frozen under the A4 counter.
5. Grounded extraction (Phase 3) enforced for 100% of shipped dated items.
6. Founder usefulness rating (A5) at or above its agreed bar, four
   consecutive weeks.

Until then, the default assumption in every report is: the cycle is NOT
broken, whatever was fixed this week.
