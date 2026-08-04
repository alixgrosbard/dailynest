# Overnight quality plan — night of 2026-08-04 (for the executor session)

Written by the evening session for an overnight executor. Scope: DIGEST
QUALITY progress that is safe to make while the founder sleeps. THE_PLAN.md
governs; its 2026-08-03 night update lists the order of work this follows.

## HARD RULES — read before any task

1. **ONE deploy allowed, in the quiet window (04:30-05:30 ET), founder
   pre-approved 2026-08-04.** Scope: whatever is on main at that moment that
   has passed principal review — all of it is dark (default-OFF flags) or
   founder-ordered (the kid-discovery removal). Deploy via Render
   (trigger_deploy on srv-d5m2rpn5r7bs73csaq00), then verify `/health`
   returns the deployed SHA == `git rev-parse origin/main`, then smoke-check
   `/settings/children` renders (logged-out 302 is the pass) and one
   read-only admin endpoint. If /health does not come back within 5 minutes,
   report loudly in the morning summary; do NOT retry-deploy in a loop.
   After the deploy, clear Grey's junk school via the new
   `/admin/set-child-school/juliegessin@gmail.com?...&name=Grey&clear=1`
   (founder-ordered tonight, endpoint ships in that deploy). No OTHER
   deploys, no env-var changes, no flag flips.
2. **No customer-visible sends of any kind.** No emails, no SMS, no
   unhides, no prod data writes except where a task below explicitly says
   dry-run first and even then DRY RUN ONLY overnight. A roster blast is
   already scheduled for 10:00 local via Resend — do not touch it, do not
   reschedule it, do not cancel it.
3. **No flag flips.** Flags are founder-only. Build behind default-OFF flags;
   flipping is her morning decision.
4. Every behavior change: default-OFF env flag read at call time, registered
   in `web_server._KNOWN_FLAGS`, OFF proven byte-identical by a real
   differential (a byte-identity claim on this branch was false once already:
   336 diffs / 79,936 cases).
5. Diagnose → adversarially refute → build → independent principal review.
   Two findings were reversed by the refute step tonight alone. Do not skip
   it. An agent's report is an input, not a conclusion.
6. **No git stash / reset / tree-wide checkout.** Commit only the specific
   files you touched. Other sessions may share this checkout.
7. Log every shipped change to the Notion Production Log AND tick/add
   Roadmap rows (CLAUDE.md protocol).
8. Rule moratorium: prefer narrowing/deleting an existing mechanism over
   adding one. No new scanner tiers, filters, or sender lists.
9. Terse. The founder reads results, not narration.

## CONTEXT YOU NEED (verified tonight, do not re-derive)

- Prod runs `0b93fa7` + whatever she deploys next; `main` is ahead at
  `b6d61d0`. Check `/health` before claiming anything is live.
- `AUTOFIX_TRUNCATION_HARD_ONLY=1` is SET in Render and deployed — tonight
  is its FIRST NIGHT live.
- `sim_september`'s number is RETIRED. Do not quote recall/precision from
  it. The calibrated instruments: pill census, September class audit,
  nightly spot-check.
- The weekly-number instrument (`weekly_number.py`, commit `d7eea52`) is
  built but reads from the retired sim. `WEEKLY_NUMBER_ENABLED` stays OFF.
- Admin key: `cat` it from the path in the session scratchpad notes; never
  print it. `/admin/sql` is read-only SELECT/WITH.
- The family-noise A/B replay is scheduled to hit
  `/admin/family-noise-replay?days=60&limit=120` at 03:30 ET from a local
  nohup script; result lands in the evening session's scratchpad as
  `replay_result.json`.

## TASKS, IN ORDER

### T1 — First-night watch on the autofix flag (start immediately, recheck ~06:00 ET)
The truncation autofix now only acts on hard evidence. Reviewer reasoned a
`hero_truncated` HOLD is unreachable but could not prove it on a rendered
digest. Check `/admin/digest-gate/held` (read-only) now and again after
06:00 ET. If ANY digest is held with reason `hero_truncated`: do not fix
around it — write a clear incident note in the morning report and STOP the
watch there (a held digest is the safe failure mode; releasing is the
founder's call). Expect and ignore: more `row_truncated` ALERTs, lower
`auto_fixed` counts. That is the defect becoming visible, not a regression.

### T2 — Read the 03:30 family-noise replay result (after 04:30 ET)
Read `replay_result.json` from the evening scratchpad. Summarize:
flips_to_keep vs still_dropped, and — the part the founder cares about —
how many flips are LOGISTICS-FOR-ENROLLED (bedding lists, spirit-day
dress-up, consent forms, tuition for a named kid's program) vs OPEN
INVITATIONS (marketing hooks: "save $50", "spots filling", "early bird").
Her line: open invitations SHOULD stay hidden. Recommendation allowed;
building anything from it is NOT overnight work.

### T3 — Retroactivity sweep, DRY-RUN BUILDER ONLY (the P0 Roadmap row)
The biggest structural finding: fixes only apply forward; 1,189 future
events sit hidden under rules that have since been fixed. Build (behind a
default-OFF flag, admin-only, read-only by default):

- `/admin/retro-replay?key=...&reason=grade_mismatch&dry=1` — replays
  currently-hidden, future-dated, never-parent-touched items through the
  CURRENT versions of the rule that hid them, and reports which would now
  be KEPT. Start with exactly two reasons, the ones proven wrong tonight:
  `grade_mismatch` on kids with no grade on file (32 items incl. a kid's
  chess season), and `family_noise` rows carrying a REGISTERED kid's name
  (41 items — the guard's own admission test says those were never its to
  hide).
- Rules: parent decisions are FINAL (skip anything dismissed_at or
  user-touched). No execute path runs overnight — `&execute=1` may exist in
  code but must refuse unless a separate env flag is ON, which it won't be.
- Full agent pattern: architect the query, red-team it (the trap someone
  already fell into tonight: `user_unhidden_at` set by admin bulk sweeps
  looks like parent activity — do not treat it as parent-touched evidence),
  build, principal review, commit.

### T4 — Fix the lying instruments (B4 in THE_PLAN update)
All dark, no customer-visible change:
- The 4 dead safety-gate checks: 3 selectors pinned to markup the renderer
  moved off (17px vs 18px, `_DATE_LABEL_RE` margin, `_SCHEDULE_CHANGE_RE`
  16px) + `check_size` thresholds sitting above the renderer's own trim
  budget. Repin selectors, and add the test that pins them against a REAL
  stored digest_history row so the next markup drift fails loudly.
- The clip constant: one shared constant (measured true raw-HTML clip line
  ≈74,200 bytes; encoded/raw 1.34-1.43, base64) imported by gate + QA check
  + renderer comment, replacing the three disagreeing numbers (78,000 /
  95,000 / 102,000). Fix the clip check's `date('now')` same-day-UTC window
  (46% of sends never examined) to a rolling window.
- The 2 Notion regression checks with broken SQL (`source_sender` on
  action_items, `flag_type` on digest_jobs): fix the SQL in the Notion
  Production Log rows via the Notion API — verify column names against the
  real schema first.

### T5 — Weekly-number repoint: DESIGN ONLY, no build
Per THE_PLAN item 1: the instrument must read from the rendered-digest
basis (Convergence Plan B1 census scoring) or the class audit, not
sim_september. Overnight: produce a one-page design (which source, what
changes in weekly_number.py, what the migration invalidates in its 42
tests), red-team it, leave it as `docs/designs/WEEKLY_NUMBER_REPOINT.md`
for the founder's morning read. Do NOT rebuild the instrument overnight.

### T6 — Morning report (before 08:00 ET)
One email-length summary in plain language, written to the session and to
a Notion Production Log row (Type: Diagnosis, Status: Insight):
- T1 verdict (held digests: yes/no).
- T2 replay readout with the enrolled-vs-invitation split.
- T3/T4 what got committed (commit SHAs) and what awaits her flag flip.
- The 10:00 roster blast is scheduled (Resend, 40 emails: 16 A / 20 B / 4 C
  after skips) — she approved it; nothing for her to do unless she wants to
  cancel individual sends via Resend before 10:00 local.
- Anything that needs her decision, stated as a question she can answer in
  one word.

## WHAT IS EXPLICITLY NOT OVERNIGHT WORK
- Flipping any flag (incl. WEEKLY_NUMBER_ENABLED, judge apply-mode).
- The judge roster re-test (waits for the roster blast to land + a few days
  of replies).
- Any execute-mode retro sweep.
- Preheader fixes (rejected design needs re-scoping with the founder).
- The family-noise prompt clause edit (measure first — that is T2's job).
