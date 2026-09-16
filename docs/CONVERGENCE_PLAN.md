# The Convergence Plan — ending the patch cycle

> **Historical plan.** Its Postgres tasks were retired on September 15, 2026.
> Use the Notion Codebase Cleanup project for current work.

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

## Amendment Set B: measurement architecture (BOUND, founder approval 2026-07-19)
Seven items binding the scoreboard to what the family actually receives and
giving grounding a place to prove out before it ramps. Founder said "go on B"
on 2026-07-19; the set is BOUND. Each item is part of the plan and attaches to
the phase named; the phases above are read as further amended. Set B and Set C
compose: C4 (denominator honesty) and B1 (census scoring) are the same
rendered-output basis approached from two sides, and B5 depends on B1.

B1. CENSUS SCORING END-TO-END (attaches to Phase 1 MEASURE). The weekly number
    is ultimately computed over the RENDERED digest for the FULL email census,
    not a sampled or parse-stage proxy. Mechanism: the incumbent renderer emits
    a render manifest (one row per rendered item: row id, final text, final
    date, final kid, contributing source email ids), and a conservation check
    asserts the manifest and the sent HTML agree (every manifest row appears in
    the HTML, every operational HTML row traces to a manifest row). The grader
    scores against the manifest, so the number reflects what the reader saw
    after every hide, dedup, and cap. Composes with C4 (same rendered-output
    basis); provenance: the ChatGPT-round review that first proposed scoring on
    rendered output rather than `_parse_batch`.
    Acceptance check: a weekly run produces a manifest whose conservation check
    passes (no manifest row missing from HTML, no operational HTML row without a
    manifest row), and the published number is computed from the manifest.

B2. RELATIONAL DATE-OWNERSHIP GROUNDING (attaches to Phase 3 GROUND). A date
    span must anchor to the SAME sentence or row as the event it dates and the
    kid it belongs to, not merely appear somewhere in the email body. This
    closes the "right date, wrong event" and "date borrowed from an unrelated
    line" failures that a body-wide span search admits.
    Acceptance check: a fixture where the correct date sits in a different
    sentence/row from the event is NOT admitted on that date; admission
    requires the span, the event, and the kid to share the same local unit.

B3. DEPLOY-ONLY-ON-GREEN (attaches to Phase 4 ISOLATE). Render Auto-Deploy is
    set to "After CI Checks Pass" so a red CI run cannot reach the customer
    base. Status: founder-approved; the flip is pending Render connector
    re-auth or the founder's manual click (card 4 of her checklist).
    Acceptance check: with a deliberately failing CI run on a branch, Render
    does NOT deploy that commit; a green run deploys as normal.

B4. MINIMAL STAGING SERVICE + FRIENDLY CANARY (attaches to Phase 4 ISOLATE;
    gate on the grounding ramp). A minimal staging instance of the web service
    plus a friendly-canary cohort exists and receives changes BEFORE the
    grounding gate ramps to the fleet. Status: approved; creation pending the
    same Render re-auth as B3.
    Acceptance check: the grounding gate's fleet ramp is blocked until a change
    has soaked on staging and the friendly canary without a new wrong-date or
    silent-drop report.

B5. TWO METRICS PER FAILURE FAMILY (attaches to Phase 1 MEASURE). The weekly
    report carries BOTH shipped-precision (of what we shipped, how much was
    correct) and end-to-end-recall (of what the family should have received,
    how much we shipped), cut per failure family (MISSED_EVENT / WRONG_DATE /
    WRONG_KID / MISSED_TASK / EXTRA_ITEM). Partially landed by C4a (commit
    42c2cf9, which added the aggregate precision + recall pair); the remaining
    piece is the per-family cut AND moving both onto the B1 rendered-output
    basis.
    Acceptance check: the weekly report shows shipped-precision and
    end-to-end-recall broken out by failure family, both computed from the B1
    manifest, not parse output.

B6. REPLAY USES STATE-AS-OF-DATE (attaches to Phase 1 MEASURE). When the
    simulator replays a past day, it reconstructs the roster and settings as
    they were ON that day (kids registered, grades, category toggles,
    schedule, household membership), not today's state. A replay scored against
    today's roster manufactures phantom misses and phantom hits.
    Acceptance check: replaying a day before a kid was added does not score
    that kid's items as missed, and replaying a day when a category was off
    does not score its suppressed items as drops.

B7. EVAL AS A SEPARATE CRON WORKER (attaches to Phase 1 MEASURE / Phase 4
    ISOLATE). Grading runs in its own Render cron worker so the eval never
    blocks or contends with the single web process that serves customers and
    runs the digest scheduler.
    Acceptance check: a full weekly grading run executes without holding the
    web worker's request/scheduler slot; the web service's latency and
    scheduler cadence are unaffected while grading runs.

## Amendment Set C — adopted from the external Brief E review (bound 2026-07-19)
Six items the founder approved after the external Brief E review. Each is part
of the plan and attaches to the phase named; the phases above are read as
further amended.

C1. SOURCE DISPOSITION LEDGER (attaches to Phase 1 MEASURE). Every scanned
    email records its terminal disposition and the reason for it BEFORE any
    filter can drop it. Concretely: `disposition` + `reason` columns on
    `processed_emails`, written at the scanner's existing sink points (not a
    new state machine, no stage-event tables), and readable by
    /admin/gap-report and the simulator. This turns "the email vanished
    somewhere in the cascade" into a queryable fact.
    Acceptance check: for a scanned window, every `processed_emails` row has a
    non-null `disposition` + `reason`, and /admin/gap-report can list the
    dropped emails with the rule that dropped each.

C2. PER-INBOX HEALTH DISCLOSURE (small standalone build). When a paired
    household member's Gmail token is dead or stale, the digest says so ("X's
    inbox hasn't been checked since DATE") and drops all-clear framing. Today
    `main.py:341-346` skips the member silently, so the household reads a
    clean digest while half the inbox went unscanned.
    Acceptance check: a household with one dead/stale member token produces a
    digest that names the unchecked inbox and its last-checked date, and
    suppresses any "you're all caught up" language.

C3. FORWARD-IN GROUNDING PARITY (attaches to Phase 3 GROUND). Forwarded
    emails (`forward_in.py` `ingest_synthetic_email`) pass the same
    date-grounding gate the SMS channel already applies
    (`sms_inbound.py` `_grounded` / `_split_grounded`). The Phase 3 admission
    gate sits at a shared channel-agnostic point so no channel — inbox,
    forward-in, or SMS — can bypass grounding.
    Acceptance check: a forwarded email with an ungrounded date routes to the
    confirm/ask tray, not the digest; the gate is invoked from one shared
    function all three channels call.

C4. SCOREBOARD DENOMINATOR HONESTY (attaches to Phase 1; must land BEFORE the
    first published weekly number). (a) Correctly-empty captured emails must
    not inflate the hit rate (`sim_september.py:276-277` + `:664-671` —
    exclude correctly-empty OKs from the ratio, or use `should_have` as the
    denominator). (b) The score is ultimately computed on the RENDERED digest
    output, not `_parse_batch` output; this ties into the Amendment Set B
    census scoring and depends on it landing.
    Acceptance check: the weekly ratio does not move when a batch of
    correctly-empty emails is added to the corpus, and the published number is
    sourced from rendered-digest census, not raw parse output.

C5. RESOLVER-GRADE DATE MATH (attaches to Phase 3). The admission gate
    deterministically RESOLVES relative dates from the email's send date plus
    timezone; it does not merely verify that a span or weekday word exists.
    The weekday-proximity hole (`date_provenance.py:89-95` passes any date
    within 10 days whose weekday word appears) is a known WRONG_DATE residue
    the gate must close.
    Acceptance check: a fixture where the resolved date and the
    weekday-word-nearby date differ is graded WRONG_DATE unless the resolver
    lands on the true date; the 10-day weekday-proximity pass no longer
    admits a mismatched date.

C6. JUDGE_RENDER_RECONCILE VERIFICATION. The `JUDGE_RENDER_RECONCILE` flag was
    confirmed NOT SET in prod on 2026-07-19. Flipping it is a founder decision,
    pending. Until it is set, the resurrection class at `main.py:3397-3414` is
    LIVE and the plan treats it as an open WRONG_DATE / stale-item exposure,
    not a closed one.
    Acceptance check: the weekly report states the flag's prod value; while
    unset, the resurrection class is listed as a live exposure, not silently
    assumed handled.

## Considered and rejected (Brief E)
Recorded so future external reviews do not relitigate settled calls.

- The claims-ledger rewrite, the 8-package restructure, and the pure-renderer
  cutover were reviewed and rejected per the Radar precedent (playbook §5):
  do not build the new engine before the safety property is proven on the old
  one.
- The household-upcharge kill and the AI-headline kill were rejected as
  founder product calls, not engineering defects.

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
