# EXECUTION PLAN — September readiness (panel-reviewed, red-team-verified)

> **Historical plan.** Its Postgres tasks were retired on September 15, 2026.
> Use the Notion Codebase Cleanup project for current work.

Written 2026-07-25 at the founder's direction: a Gmail-caliber three-lens
review (extraction engineering, consumer product, SRE) of the Convergence
Plan + September Readiness Plan, adversarially verified claim-by-claim, then
merged into ONE ordered task list any Sonnet/Opus session can execute
autonomously. This is the 14-day execution layer UNDER the Convergence Plan
(which still governs; its amendments and moratorium remain binding). The
founder reads status as: the weekly number, plus this file's checkboxes.

Business context: ~50 families, mostly unpaid; paid ads imminent; CA school
starts ~Aug 10; NY flood Sep 2–15. Measured accuracy (founder inbox,
Sept-2025 replay): 37%→44% item hit-rate over 5 days; precision 0.5→0.8;
WRONG_DATE 0. Dominant failure: MISSED events. Fleet-wide 45-family run in
progress — but see P0: today's number is measured at the wrong stage by a
non-independent grader, so P0 lands before any number is treated as truth.

Verdict shorthand: every task below cites its origin (ENG/PM/SRE finding #)
and survived the red-team pass. Where reviewers conflicted, the resolution
is recorded inline.

---

## GOVERNANCE (unchanged, binding)

- Rule moratorium (Convergence Plan): no new tier/filter/guard without a
  deletion or corpus-backed sign-off. This plan DELETES three rules (T10).
- Deploy blackouts 6:30–8:30 AM/PM ET; batch pushes; check the clock as its
  own step. Freeze tiers: see T20.
- Reporting: every status to the founder leads with the number and its
  trend. "Fixed, don't worry" is banned output.
- Every task: tests first, stage only your own files, Notion Production Log
  row on push, verify in prod before marking done.

## FOUNDER-ONLY ACTIONS (≈35 minutes total — the two clicks that outrank everything)

- [ ] **F1. Flip Render Auto-Deploy to "After CI Checks Pass."** (SRE#2)
      2 minutes. Until this, any red push from any session reaches all 50
      families. Acceptance: a failing CI branch does not deploy.
      **CI-reliability precondition now MET (checked 2026-07-26):** the hub
      had been holding this flip because CI runs were hanging 90+ minutes,
      which would have stalled deploys behind a stuck queue. The last 8 runs
      all completed in minutes (7 green, 1 legitimate failure). Safe to flip.
- [x] **F2. R2 backup setup** (SRE#4) — **ALREADY DONE, DO NOT REDO.**
      Verified 2026-07-26 via `/admin/backup/status`: `backup_enabled: true`,
      9 logged runs, most recent 2026-07-26 07:30, 75.8MB encrypted,
      `ok: true`, no errors. The restore drill also passed end to end
      (261MB restored, integrity check clean, 52 users). All five Render
      values are in place. Zero founder minutes remaining here; T8 already
      runs autonomously.
- [ ] **F3. Ads-timing decision** (PM#5): recommendation = run acquisition
      as a founding-member waitlist with delayed-start trials ("we onboard
      founding families in waves so your first week is our best week");
      first cohort starts after the first clean September week. Cost per
      RETAINED customer is the metric. Founder decides; sessions build
      whichever variant she picks (T15).
- [ ] **F4. Approve dead-token rescue email copy** (SRE#6) — two households
      are currently half-unscanned; draft arrives with T13.

## P0 — MAKE THE NUMBER TRUE (days 1–3; everything else steers by this)

- [ ] **T1. Grader independence** (ENG#3, A1). One-line: sim grader model →
      Opus-class, independent of config.claude.model; log grader-vs-parser
      model ids in every report; blind founder sub-sample divergence metric.
      Acceptance: weekly report shows grader id ≠ parser id.
- [ ] **T2. Minimal render-manifest scoring** (ENG#1; conflict with SRE
      "over-engineering" resolved by red-team B1: build the ~1–2 day SUBSET,
      not the full fidelity kit). digest_sender emits one manifest row per
      rendered item (id, final text/date/kid, source ids); sim re-grades
      against the manifest so post-extraction suppression counts as a miss.
      Full conservation tooling + per-family matrices: October.
      Acceptance: a fixture item extracted-then-suppressed by the grade
      guard drops the published number.
- [ ] **T3. Grader/parser text parity** (ENG#7). Grader receives the SAME
      post-compaction body the parser consumed; per-email `truncated` flag
      the grader must not score OK. Acceptance: long-body fixture where the
      parser recovers a late event is not graded MISSED_EVENT.
- [ ] **T4. Light the C1 disposition ledger + drop attribution** (ENG#2a).
      Flip the source-ledger on; re-run founder window; /admin/gap-report
      attributes each of the 133 dropped in-window emails to the exact tier
      or AI-gate decision that dropped it. Acceptance: zero in-window drops
      with a null disposition.
- [ ] **T5. Re-baseline.** Re-run founder + 5 friendlies under T1–T4.
      Publish the corrected number with the old number beside it, no
      softening. This is Week-1's Monday number.

## P1A — TRUST SURFACES (days 2–6, parallel with P0; PM findings)

- [ ] **T6. Kill completeness claims** (PM#1, A6). Replace all ~17
      "Nothing missed / nothing slipped / all caught up" closers with
      parent-praising, coverage-honest copy; CI grep gate banning the
      phrases in customer-facing files. Acceptance: grep gate green.
- [ ] **T7. Landing/ads copy reframe** (PM#4): "Nothing missed" →
      consolidation + calm + transparency framing; run through
      conversion-copywriter + marketing-critic skills; keep the
      see-found/hidden/undo transparency block. Acceptance: no
      customer-facing surface asserts completeness.
- [ ] **T8. Coverage receipt** (PM#2; depends T4): every digest renders
      "Read N school emails from M senders today" linking to the list
      (data: processed_emails + lit ledger). Acceptance: 100% of digests
      carry it; counts match the ledger.
- [ ] **T9. Miss-report affordance** (PM#7): footer path for "I expected
      something that isn't here" (ties to forward-in). Every report becomes
      a recall test case. Acceptance: reports land in
      digest_quality_events kind='user_reported' tagged as miss-class.

## P1B — RECALL, WHERE THE ARITHMETIC SAYS IT IS (days 3–10)

- [ ] **T10. Three rule deletions** (ENG#6, A9): _extract_newsletter_dates
      (dead), Tier 6 + 6.5 promotions hard-suppress (superseded by 6.7),
      count_invented_name_attributions (inert telemetry). Golden test per
      deletion; number unmoved on the corpus. Moratorium credit: 3.
- [ ] **T11. New-sender capture hardening** (ENG#2b) — ONLY after T4 shows
      where the 133 drops actually died, and ONLY with the B4 guard: keep
      is_marketing_sender + Tier-6.7 domain veto, route unregistered
      school-shaped senders through the AI gate with a recall-biased
      school-window prompt — never a bare keyword/domain auto-include
      (B-13/945 lesson). Acceptance: new-sender in-window capture ≥90% on
      the corpus with marketing false-keep rate unchanged.
- [ ] **T12. Wire the EXISTING shadow date resolver** (ENG#8 as corrected
      by red-team A5/B5: date_resolver.py already exists in shadow — wire
      it, don't rebuild). Replaces the 10-day weekday-proximity pass.
      Friendly-allowlist soak first. The Phase-3 hard admission gate stays
      allowlist-only — its tray destination no longer exists (A4) and the
      product direction (PM#3) is show-with-marker, not withhold. Fleet
      ramp of any date-STRIP behavior is explicitly blocked pending a
      founder product decision on the confirm surface.
      Acceptance: C5 fixture — nearby-wrong-Friday is refused, resolved
      true date admitted.
- [ ] **T13. C2 per-inbox honesty + dead-token rescue** (SRE#6, PM#6,
      A10): finish the disclosure render (name the unchecked inbox +
      last-checked date, suppress all-clear), soak on founder household,
      flip on; send rescue emails to the 2 dead-token users (F4 copy).
      Acceptance: C2's own check.
- [ ] **T14. Eval off the web worker** (SRE#1, B7): sim grading moves to
      its own Render cron worker (LUP-aggregator pattern). Acceptance: full
      grading run with /health p99 <1s and scheduler cadence unchanged.

## P2 — LAUNCH MECHANICS + RUNWAY (days 7–14)

- [ ] **T15. Build the ads cohort variant F3 chooses** (waitlist/delayed
      start: landing variant + start_date on signup + cohort meter).
- [ ] **T16. Friendly canary cohort** (SRE#7, B4-lite): founder household +
      2–3 friendlies; any pipeline change soaks one full digest cycle there
      before fleet. No full staging before October. Acceptance: ≥1 real
      change observed on canary before fleet between now and Sep 2.
- [ ] **T17. Weekly cadence locked**: fleet number every Monday (T14 makes
      it safe), trend + failure classes, founder blind sub-sample.
- [ ] **T18. Postgres**: translation continues (now ~78%, A8 corrected —
      NOT 26%); prod cutover remains FROZEN until October (dual-write
      burn-in + founder-gated flip don't fit inside the freeze calendar).
      Decision recorded; no session self-authorizes an earlier cutover.
- [ ] **T19. Second worker: deliberately deferred** until Postgres is
      authoritative (SQLite write contention). Decision recorded.
- [ ] **T20. Two-tier freeze armed in DEPLOY_PROTOCOL.md** (SRE Q4):
      CA-affecting pipeline changes freeze Aug 8 (canary-soaked
      emergencies only); fleet freeze Aug 25 – Sep 15. Founder ack once.

## STRUCTURAL (explicitly OUT of the 14 days, recorded so no session freelances it)

- Thread/entity-level understanding (ENG#5): the per-email unit caps recall
  below ~95%. Thread-aware batching was red-teamed (B3) as V2-adjacent
  re-plumbing (source-id provenance + dedup assumptions break). It is the
  FIRST October project, designed properly, not a September patch.
- Full B1/B5/C4 measurement fidelity, full staging environment, V2
  single-pass parser: October+.

## EXIT (unchanged from the Convergence Plan)

95%+ manifest-scored hit rate, WRONG_DATE=0, EXTRA within cap, four
consecutive weekly runs, founder usefulness bar met. Until then the default
report is: not done yet — here is this week's number and this week's fixes.
