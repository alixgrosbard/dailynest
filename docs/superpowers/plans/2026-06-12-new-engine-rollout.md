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
  right / better") with zero structural defects flagged (a structural defect = wrong
  date, missing thing, duplicate thing, boilerplate row, wrong-kid attribution).
- **Rollback:** none needed — nothing changes for any customer; worst case is one bad
  preview email to her own inbox. Kill: `RADAR_PREVIEW_ENABLED=0`.
- **Cost:** one digest run + ~1 extract call per scanned email + resolver pennies.
- **Evidence:** the probe report (trace + claim table + radar counts) + her verdict.

## Stage 1 — Founder primary

The NEW email becomes her main digest; the OLD one is demoted to a "legacy copy" she can
keep receiving (default, for the comparison habit) or drop. Daily extract runs are her
pipeline: scheduled runs extract → resolve → brief for her account.

- **ENTRY:** Stage 0 exit; her dismiss/done/hide verbs verified to act on radar entities
  (status sync covered by resolver tests); NEW email carries the digest affordances she
  actually uses (See email link, Dismiss; per the read-only memory: build for the read).
- **Mechanics:** a `RADAR_PRIMARY_ALLOWLIST` (founder only) flips send order/labeling in
  the hook — NEW is the digest, OLD is suffixed "legacy copy". No fleet code path
  changes.
- **EXIT (all three, measured over the same window):**
  1. 5 consecutive mornings with zero structural flags from her (flag log kept in the
     session notes; cosmetic copy nits don't reset the clock, structural ones do).
  2. Source-aware comparator GREEN on her account for those 5 days
     (`radar_compare_results`: missing=0 AND merged_differently=0).
  3. No safety-gate CATASTROPHIC finding against the NEW render in the same window.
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
  emails (assertable: the stub LLM is never called for those fixtures), and the
  extraction-trial grader re-run shows receipts stay 100% with no boilerplate
  regression.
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
- **EXIT (all three):**
  1. Per-account preview probes pass (SUCCESS line, no trace errors) on first boot.
  2. No friend complaint (relayed via founder) for 7 consecutive days.
  3. Comparator pass-rate ≥98% across the 5 preview accounts over the window
     (pass = GREEN day-account; computed from `radar_compare_results`).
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

- **ENTRY:** Stage 3 exit; the shim's mapping golden-tested (thing → event row /
  action row, facets → description, status round-trip); strict gate stays default-ON as
  the net; shadow-diff (`radar_shadow`) run on the 7 friendly accounts shows the
  shim-rendered digest ≡ current digest minus known defect classes.
- **Mechanics:** per-user env/allowlist `RADAR_COMPAT_WRITER` ramp (friendlies → 25% →
  100%); `processed_emails` parse_version bump marks shim-written rows; **legacy-sync
  dismissal mapping** (see Risks) ships WITH the shim, not after.
- **EXIT (all three trends, 14-day window at 100%):**
  1. Strict-gate hold rate ~0 (held_digests rows per day → 0; QA topline reads 100%
     clean for a stretch — the founder's own certification line).
  2. Spot-check MAJOR findings trending to zero (week-over-week decline to <1/week).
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

- **ENTRY:** Stage 4 exit; NEW email has feature parity for the verbs customers actually
  use (See email, Dismiss, calendar links, hidden-recovery page, co-parent recipients);
  announcement copy drafted for the founder.
- **EXIT:** 14 days fleet-wide with QA pass-rate ≥ Stage 4 baseline, no uptick in
  unsubscribes/complaints, founder calls it done. Then begin actual deletion of the old
  renderer + parser (retire, don't half-retire).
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
