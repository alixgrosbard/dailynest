# New-engine (Radar) rollout plan

_2026-06-12 · branch `feature/digest-rebuild` · status: AUTHORIZED — founder: "start with
my email plans; do a test send tonight whenever the architecture is tested and ready"_

Spec: `docs/superpowers/specs/2026-06-10-radar-architecture-design.md`. Build status
context: the extract-powered pipeline (`radar_extract` → `radar_resolver` → `radar_brief`,
orchestrated by `radar_preview`) is live for the founder; the 5-account extraction trial
graded **74 things from emails the old parser turned into 135 rows, 0 boilerplate
(target 0), 100% date receipts**; the safety gate runs strict-mode default-ON
(`digest_safety_gate.py`); the daily comparator is source-aware
(`radar_comparator.py`, matches by source_email_id before titles, GREEN/YELLOW/RED in
the QA email, trend persisted in `radar_compare_results`).

Owner for every stage: engineering sessions. The founder approves stage exits; she never
operates anything.

**Standing rules across all stages**
- Deploy only on explicit "ship it" (explore ≠ ship).
- Never silently drop; merges obey `reconcile_guard`; dates need receipts; renderer
  computes nothing semantic (spec invariants 1–6).
- Every stage has a one-step rollback lever that requires no deploy (env var) or one
  trivial commit (allowlist/constant).
- Evidence = probes (`account_diagnostics` lanes), comparator verdicts, QA pass-rate
  topline, spot-check majors. No vibes.

---

## Cutover Gate — single source of truth

Every ramp stage below **cites** these criteria by number; **no stage restates them.**
If a definition changes, it changes here, once. (The gate floated free of git once
already — single-location is the discipline that prevents the two-copies-drift that let
it float.)

A criterion's **kind** decides what a miss does:

- **Class A — unrecoverable.** One occurrence on any account **resets the stage clock.**
  These are the harms entity-resolution exists to kill; there is no acceptable rate.
- **Class B — recoverable.** A miss is **fixed-and-continued** inside a small tolerance —
  it does **not** reset the clock. **But** a reoccurrence of a class already marked fixed
  (a regression of a closed item) **resets the clock and flags the fix didn't hold** —
  tracked per-class in a closed-items register. First sighting of a *new* Class-B class is
  fix-and-continue; a *fixed* thing breaking again is a reset.
- **Operational ceiling.** Latency/cost bounds, **re-measured at every ramp step** (a
  ceiling that holds at founder scale can break at cohort scale).

Each criterion is also **[auto]** (counted by the machine — comparator, receipts, gate
stats, `digest_jobs`, `claude_usage`) or **[sampled]** (needs human ground truth — the
classifier cannot flag what it itself misclassified). For **[sampled]**, "= 0 across the
fleet" means **"0 in the sample + 0 user reports," never a measured absolute.**

### Prerequisite (binary; checked where customers can act — Stage 1+)

- **P1 — Intelligence layer live.** Dismiss affordance present in the NEW email and
  emitting dismiss/engagement signals; LUP filtering preserved **or** consciously dropped
  in writing; learning signals flow after cutover. LUP *filtering* is a no-op today (0
  active patterns) — but the Dismiss button and the learning feed are not, and patterns
  may mature before fleet. The dismissal-target wiring is the same work tracked in
  **Risks → Legacy-sync dismissal mapping** (blocking for Stage 4). Cutting over without
  P1 silently kills the learning loop and strands users with no way to dismiss.

### Class A — unrecoverable (hard-0, reset-on-any)

- **C1 — Wrong-kid attribution = 0.** [sampled]
- **C2 — Real content dropped as marketing = 0** — for **both** bound and non-bound
  senders (a non-bound real camp dropped as marketing is the expensive silent
  false-negative; bound senders are additionally covered by the marketing
  regression-check). [sampled]
- **C3 — Required dated form dropped = 0** — permission slips, payment-due, RSVP-by,
  registration deadlines. [auto where the form is machine-detectable; sampled otherwise]
- **C4 — Real dated event dropped vs live = 0** — live-rendered, Radar didn't, excluding
  marketing/dismissed. This closes the "win by being too sparse" hole: fewer rows is the
  point *only* via merge/dedup, never via dropping a real distinct event. [auto —
  comparator by `source_email_id`]
- **C5 — Fabricated/guessed date = 0** — every date carries a receipt. [auto — receipts]

### Class B — recoverable (fix-and-continue, tolerance T; closed-class regression resets)

- **C6 — Real non-dated content dropped vs live ≤ N** (proposed N=1/account/day,
  tunable). [auto — comparator]
- **C7 — Overflow discipline.** Display caps (plate ≤5, total ≤16) hold by **nesting
  under the parent thing or signposting "+N more" — never by silently dropping.**
  Required/high-value items (anything Class-A-protected) always make the visible cut;
  explicit tie-break over the cap. A cap that hides the pile instead of the extractor
  eliminating it is a **fail, not a pass.** [auto + sampled]
- **C8 — Same-source rows ≤ 3** — aligned to the live fold floor (was 5; Radar is not
  held to a looser bar than the system it replaces). [auto]
- **C9 — Stray past-dated rows ≤ T** (proposed T=1, tunable). [auto]
- **C10 — Duplicate rows ≤ T** (proposed T=1, tunable). [auto]

### Quality — relative + positive (not absolute tails)

- **C11 — Family-share within +X pts of live's family-share for the same account** — a
  regression bound, not an absolute (genuinely family-heavy households differ;
  35%-absolute was arbitrary). X set from the live baseline before Stage 4. [auto vs live]
- **C12 — Right-kid accuracy ≥ live's rate** — the positive attribution metric, so the
  gate measures quality, not just the C1 failure tail. (C1 and C11 pull against each
  other — tightening wrong-kid pushes items into Family; C12 + the relative C11 keep that
  honest.) [sampled]

### Operational ceilings (re-measured at every ramp step)

- **C13 — Worst-case per-digest latency within X of live** — the **slowest account in the
  cohort**, not just p95 (the single-worker wedge is a tail event triggered by a whale
  digest, not the median). Proposed X = 1.5× live worst-case, tunable. See **Risks →
  Extraction latency**. [auto — `digest_jobs` wall-clock]
- **C14 — Token cost/account/day within X of live.** See **Risks → LLM cost**. [auto —
  `claude_usage`]

### How [sampled] is measured (scales with the ramp)

| Stage | Sample | Reviewer |
|---|---|---|
| 0–2 (founder, preview) | her own account, every day | founder |
| 3 (friendlies) | all 5–7 preview accounts, every day | founder (friend-relayed) |
| 4 (25%→100%) & 5 (fleet) | **fixed 15 random accounts/day** | founder or named delegate |

At fleet scale "founder eyeballs each day" stops being true — without the fixed
N-random-accounts/day sample, **[sampled] silently becomes [unmeasured].**

### Daily readout (must stay one-glance)

The spec above is deep on purpose. The **operational artifact is not**: one row per
sampled account, criteria compressed to their bands, so the daily check stays scannable —
or no one runs it.

```
ACCOUNT       A(C1-5)  B(C6-10)  Q(C11-12)  OPS(C13-14)   =
becky@…          ✓        ✓          ✓           ✓      GREEN
jp@…             ✓      C9:1*        ✓           ✓      YELLOW   *new stray-past, fixed+logged
rachel@…       C1:1       —          —           —      RED      ← reset (wrong-kid)
```

GREEN = all bands clean. YELLOW = Class-B fix-and-continue (clock survives). RED = any
Class-A, or a closed-class regression (clock resets). Spec deep, readout simple.

---

## Stage 0 — Tonight: founder validation send

Both emails on the current architecture, arriving together with the architecture
verification in her inbox.

- **ENTRY:** `founder-2026-06-13-a` in `code_test_sends.TEST_SEND_QUEUE` +
  `preview-probe-2026-06-13-a` in `account_diagnostics.PREVIEW_PROBE_QUEUE`; same-boot
  send-dedup tests green (`tests/test_same_boot_send_dedup.py` — exactly one OLD + one
  NEW + one probe report regardless of lane order); deploy on her go.
- **What happens on boot:** the test-send lane runs her full digest pipeline (OLD email,
  self-only) and its preview hook builds the NEW email; the probe lane runs the
  instrumented `run_preview` and emails the full trace (SUCCESS line + stage
  checkpoints). The per-day send claim (`radar_preview.SEND_CLAIM_FMT`) makes whichever
  lane reaches the send first deliver the ONE NEW email; the other defers and says so.
- **EXIT:** founder reads the side-by-side and approves the NEW one ("the NEW email is
  right / better") with **zero Class-A flags (C1–C5)** on her account. (P1 not yet
  required — preview only, no customer can act on it.)
- **Rollback:** none needed — nothing changes for any customer; worst case is one bad
  preview email to her own inbox. Kill: `RADAR_PREVIEW_ENABLED=0`.
- **Cost:** one digest run + ~1 extract call per scanned email + resolver pennies.
- **Evidence:** the probe report (trace + claim table + radar counts) + her verdict.

## Stage 1 — Founder primary

The NEW email becomes her main digest; the OLD one is demoted to a "legacy copy" she can
keep receiving (default, for the comparison habit) or drop. Daily extract runs are her
pipeline: scheduled runs extract → resolve → brief for her account.

- **ENTRY:** Stage 0 exit; **P1** on her account — dismiss/done/hide verbs verified to act
  on radar entities (status sync covered by resolver tests); NEW email carries the digest
  affordances she actually uses (See email link, Dismiss; per the read-only memory: build
  for the read).
- **Mechanics:** a `RADAR_PRIMARY_ALLOWLIST` (founder only) flips send order/labeling in
  the hook — NEW is the digest, OLD is suffixed "legacy copy". No fleet code path
  changes.
- **EXIT (all four, same 5-consecutive-morning window on her account; [sampled] = founder
  daily):**
  1. **Cutover Gate GREEN** — Class A (C1–C5) = 0, Class B (C6–C10) within tolerance with
     no closed-class regression (her flag log is the closed-items register).
  2. Source-aware comparator GREEN (`radar_compare_results`: missing=0 AND
     merged_differently=0) — the [auto] evidence behind C4 and C6.
  3. No safety-gate CATASTROPHIC finding against the NEW render in the same window.
  4. **P1 verified live** — her Dismiss acts on a radar entity and emits the signal.
- **Rollback:** remove her from `RADAR_PRIMARY_ALLOWLIST` (one-line) or
  `RADAR_PREVIEW_ENABLED=0`; OLD pipeline never stopped running, so rollback is instant
  and lossless.
- **Cost:** ~10–40 extract calls/day for one account (~$0.05–0.20/day) + resolver
  pennies.
- **Evidence:** comparator trend rows, her flag log, gate logs.

## Stage 2 — Structure-first parsing

`radar_extract` consumes JSON-LD (`schema.org` startDate), `.ics` attachments, and
structured invite markup BEFORE prose AI — the Paperless Post class. Receipts become
machine data (the span is the structured field itself), so the party-invite failure
class (`party_rsvp_root_cause`) dies at the source instead of via cue-near heuristics.

- **ENTRY:** Stage 1 exit; golden cases written for the invite class (Paperless Post,
  Evite, calendar-invite, JSON-LD newsletter) from the real defect corpus in
  `eval/` + the 27 anonymized goldens.
- **Mechanics:** a deterministic pre-extract pass in `radar_extract.extract_document`
  (reuse `ics_parser`, the existing JSON-LD signals from parser rule 2i, `date_reader`
  as validator); things found structurally are emitted with machine receipts; prose AI
  runs only on the remainder of the document.
- **EXIT:** invite-class golden cases pass with ZERO prose-AI involvement on structured
  emails (assertable: the stub LLM is never called for those fixtures); the
  extraction-trial grader re-run shows receipts stay 100% with no boilerplate regression;
  and the **Cutover Gate stays GREEN on her live account** across the parsing change (no
  C4/C5 regression introduced by the structured pre-pass).
- **Rollback:** `STRUCTURE_FIRST_EXTRACT_ENABLED=0` env gate around the pre-pass; prose
  AI path is unchanged underneath.
- **Cost:** NEGATIVE — structured emails skip the Sonnet call.
- **Evidence:** golden-case run + extraction-trial re-grade.

## Stage 3 — Friendlies

The 4 paused friends (becky, jp, rachel.senio, samantha) re-enabled on the NEW preview.
Their radar stores are reset + extract-backfilled via the versioned-claim lane
(`radar-reset:{email}:vN` / `extract-backfill:{email}:vN` — bump the version to re-arm,
exactly-once per version, recoverable dismiss never delete).

- **ENTRY:** Stage 1 exit (founder living on it) + Stage 2 shipped for the invite class
  (friends' mail is invite-heavy); founder approves re-adding them (she paused them).
- **Mechanics:** restore the 4 emails to `radar_preview.PREVIEW_ALLOWLIST`; queue one
  preview probe per account so each gets a verified first send; their digests stay the
  OLD email — the NEW one is a preview alongside, exactly like the founder's Stage 0.
- **EXIT (all three; 7-consecutive-day window; [sampled] = founder daily across all 5
  preview accounts):**
  1. Per-account preview probes pass (SUCCESS line, no trace errors) on first boot.
  2. No friend complaint (relayed via founder) for the window.
  3. **Cutover Gate GREEN on all 5** — comparator pass-rate ≥98% day-account (the [auto]
     C4/C6 evidence, from `radar_compare_results`), no Class-A, no closed-class
     regression. (P1 binds at Stage 4, where friends' verbs first round-trip — here their
     digest is still the OLD email and the NEW one is preview-only.)
- **Rollback:** remove from `PREVIEW_ALLOWLIST` (the exact lever used 2026-06-11) or
  `RADAR_PREVIEW_ENABLED=0` fleet-wide.
- **Cost:** 5 accounts × extract + resolver ≈ $0.25–1.00/day total; one-time backfill
  ~60 emails/account ≈ $0.35/account.
- **Evidence:** probes, comparator trend, founder-relayed flags.

## Stage 4 — Compat layer for the OLD digest (every customer, invisible)

Radar things feed `pending_events` / `action_items` through a writer shim, so EVERY
customer's existing digest renders from clean entity-resolved data with NO renderer
changes. The old parser is demoted to fallback (runs only when extract/resolve fails for
a document). This is the spec's Phase 3 compat shim, pointed the other direction:
new engine writes old tables.

- **ENTRY:** Stage 3 exit; **P1 satisfied** — the dismissal mapping ships WITH the shim
  (Risks → Legacy-sync), so Dismiss/Done/Hide round-trip through the entity id and don't
  resurrect on the next shim write; the shim's mapping golden-tested (thing → event row /
  action row, facets → description, status round-trip); strict gate stays default-ON as
  the net; shadow-diff (`radar_shadow`) run on the 7 friendly accounts shows the
  shim-rendered digest ≡ current digest minus known defect classes.
- **Mechanics:** per-user env/allowlist `RADAR_COMPAT_WRITER` ramp (friendlies → 25% →
  100%); `processed_emails` parse_version bump marks shim-written rows; **legacy-sync
  dismissal mapping** (see Risks) ships WITH the shim, not after.
- **EXIT (14-day window at 100%; [sampled] = the fixed 15-random-accounts/day sample per
  the gate's sampling table — founder can't eyeball thousands):**
  1. **Cutover Gate GREEN at the fleet sample** — strict-gate hold rate ~0 (held_digests
     per day → 0; QA topline 100% clean for a stretch, the [auto] net behind C3/C4/C5);
     spot-check MAJOR <1/week (the [sampled] C1/C2/C12); no closed-class regression.
  2. **C13/C14 re-measured at the 25% and 100% ramp steps** and within ceiling —
     worst-case account, not p95 (Risks → Extraction latency / LLM cost).
  3. Patch retirement underway: each render-time fold/filter (the ~15: stale-today,
     cross-bin folds, same-source folds, dedup passes…) is deleted ONLY when its golden
     test passes against shim data — count of retired patches is the progress metric.
- **Rollback:** flip `RADAR_COMPAT_WRITER` off — the old parser is still in place as
  the fallback and resumes as primary; no data loss (radar tables keep accumulating).
- **Cost:** the big one — see Risks. Extract replaces the old parser call roughly 1:1
  per email, resolver adds pennies/household/day.
- **Evidence:** gate stats (`gate_day_stats`), spot-check reports, retired-patch count,
  comparator (now comparing shim-fed OLD vs radar projection — should converge to
  trivially GREEN).

## Stage 5 — Fleet brief

The NEW email replaces the old fleet-wide; the old renderer is parked for rollback
(dead-but-parked, per house convention — constant + gate function kept, returns the new
path for everyone).

- **ENTRY:** Stage 4 exit; **P1 at parity** — the NEW email carries every verb customers
  actually use (See email, Dismiss, calendar links, hidden-recovery page, co-parent
  recipients), all wired to the entity id; announcement copy drafted for the founder.
- **EXIT:** 14 days fleet-wide with the **Cutover Gate GREEN at the fixed fleet sample**
  (all bands; C13/C14 re-measured at fleet scale), QA pass-rate ≥ Stage 4 baseline, no
  uptick in unsubscribes/complaints, founder calls it done. Then begin actual deletion of
  the old renderer + parser (retire, don't half-retire).
- **Rollback:** `RADAR_BRIEF_FLEET=0` env returns everyone to the old renderer (which
  Stage 4 left rendering clean data, so rollback is cosmetic, not a data event).
- **Cost:** no marginal LLM cost over Stage 4 (the brief is a pure projection).
- **Evidence:** QA topline, spot-check, billing/engagement dashboards.

---

## Risks

- **LLM cost per account per day (Stage 4+ is the exposure).** Extract ≈ 1 Sonnet call
  per captured email; trial measured ~15 emails ≈ $0.08/account, so a busy account is
  roughly **$0.05–0.25/day**, fleet (~50 active) ≈ **$2.50–12/day ≈ $75–360/month** at
  the high end — comparable to today's parser+verifier spend since extract REPLACES
  those calls rather than adding to them. Stage 2's structure-first pass and the
  resolver's deterministic pre-pass both push the marginal cost DOWN. Watch
  `claude_usage` logs per caller; set a spend alert before Stage 4 ramps past 25%.
- **Extraction latency at 7 AM scale.** One sequential Sonnet call per email per user,
  inside the per-user digest run, on a single gunicorn worker's scheduler threads. At
  fleet scale the 7 AM cohort cannot serialize ~50 accounts × ~10 calls. Mitigations,
  in order: per-user batching (one call per N small emails), the Stage 2 structured
  short-circuit, stagger inside the hour (the scheduler already runs per-user jobs —
  spread offsets), and extract-at-capture (move extraction to scan time so 7 AM is
  resolve+render only). Decide before Stage 4's 25% ramp; measure wall-clock per run in
  `digest_jobs`.
- **Legacy-sync dismissal mapping gap.** User verbs (dismiss/done/hide) act on
  `pending_events`/`action_items` ids in the OLD email and on radar item ids in the NEW
  one. The resolver's `sync_status_from_legacy` maps legacy → radar, but the reverse
  (radar dismiss → legacy rows, and shim-written rows → stable verb targets) is
  incomplete. If unfixed by Stage 4, a customer's dismiss could resurrect on the next
  shim write — the exact bug class entity identity was built to kill. The shim must
  write a stable `radar_item_id` column onto both legacy tables and route both verb
  surfaces through the entity id. Blocking criterion for Stage 4 entry.
- **Comparator blind spot.** Source-aware coverage can mark a wrong-date rename as
  covered (golden case 0025's identity-swap caveat). Comparator GREEN is necessary, not
  sufficient — which is why every exit also requires founder/probe evidence.
- **Boot-lane sprawl.** Four deploy-triggered queues now exist (test sends, diagnostics,
  probes, trials). They share one claim table and are exactly-once, but each new lane
  adds boot work; prune claimed entries opportunistically and don't add a fifth lane
  without folding one.
