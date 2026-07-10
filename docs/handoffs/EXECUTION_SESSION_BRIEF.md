# Execution Session Brief — digest quality + ops (start here)

You are an execution session for DailyNest. Read CLAUDE.md fully and follow it:
default-OFF env flags read at call time, fail-open, tests for every change, fix
the CLASS not the anecdote, everything recoverable (silent drop of a real item is
the cardinal sin), Notion Production Log after every push to main. The advisor
hub (a separate Fable session) owns architecture and product judgment — bring it
hard calls via Alix; do not relitigate decisions recorded here or in Notion.

## The quality machine you are stepping into (all live as of 2026-07-09)
- The JUDGE: per-send relevance filter (enforce, fleet) + founder-only durable
  sweep (JUDGE_SWEEP_SCOPE=founder; 'fleet' value exists, unflipped).
- The EDITOR (qc_quality_review.py): whole-digest review pass,
  DIGEST_EDITOR_MODE=shadow fleet-wide. It logs would-decisions
  (digest_quality_events kind='editor_shadow', run_summary heartbeat per send).
  DO NOT flip to founder-live/fleet — that graduation is the advisor hub's call,
  gated on a week of shadow agreement + the hand-labeled goldens.
- FLOORS (named-kid, fulfill incl. visiting/parents/family day), the assembly
  contract (observe), the safety gate (two false-hold exemptions: consolidation
  hold-91 class, beyond-horizon hold-92 class — the latter may still be
  UNPUSHED, check builder-gatehorizon's commit), canary harness (eval/canary),
  judge goldens + floor goldens (98 cases).
- Nightly rhythm: 23:45 UTC spot check email (findings persisted in qa_findings +
  /admin/qa/findings) -> 00:15 UTC cloud fixer agent (branch overnight-agent/<date>,
  never pushes to main, Gmail draft report) -> founder reads the draft.
- Attribution honesty stack (all flipped ON 2026-07-09): no-fabrication prompt
  rule, GRADE_LEVEL_ATTRIBUTION_VETO, CAMP_WIDE_KIDS, UNKNOWN_PILLLESS_ENFORCED,
  PILL_EVIDENCE_BAR (evidence stamped per new item; legacy rows grandfathered),
  CONTENT_QUALITY_FIXES, SECTION_DATE_COHERENCE, STALE_DATE_TEXT_STRIP,
  CAMP_EXTRACTION_FALLBACK, CAMP_RECAP_FOLD, CAMP_ACTION_REQUIRED_EXTRACTION,
  JUDGE_RENDER_RECONCILE, HIDE_AUTHORITY, MARKETING_LEAK_FIX, NAMED_KID_HIDE_FLOOR,
  JUDGE_FULFILL_FLOOR, INSTRUCTION_CROSS_DEDUP, DURABLE_JUDGMENT.
- Test baseline: full suite has ~50-59 pre-existing failures (googleapiclient/
  apscheduler sandbox gaps + a documented stale set). The gate for every change
  is ZERO NEW FAILING NAMES, verified by diffing failing-name sets, not counts.

## Standing worklist (check Notion Production Log for freshest state)
1. Editor shadow-week scorecard: build/run the agreement join (editor
   would-decisions vs next-day qa_findings) — the numbers that graduate the editor.
2. Verify the gate-horizon fix (hold-92 class) landed + pushed; watch held_digests.
3. Watch the first fully-protected mornings: invented-name counter volume,
   evidence-bar would-demote rate (~4% baseline), camp drop-layer metric in the
   nightly email, Ramapo newsletters re-extraction on the founder's account.
4. September prep (admin-triggered, founder fires ~Aug 18):
   /admin/grade-advance-batch dry -> execute -> send_email. Campaign pack drafts
   in docs/september/CAMPAIGN_PACK_2026-09.md await founder edit.
5. Known deferred: reply-to-fix (red-team-failed design, counter-measures
   documented in Notion 2026-07-07 — rebuild only with those), keystone assembly
   rebuild slices, contract observe->enforce graduation, canary live-Gmail
   accounts, golden fixture recording (needs ANTHROPIC_API_KEY once).

## Tools
- Read-only prod SQL: /admin/sql?key=$ADMIN_KEY (SELECT only). digest_history is
  ground truth for sent emails. /admin/qa/findings?date= for spot-check findings.
- ADMIN_KEY lives in Render env + Alix's password manager. Never commit it.
- Shared-tree discipline if multiple agents build: stage only your own files at
  commit time; never leave files staged.

## INCIDENT 2026-07-10 (morning wave outage) — your top priorities
Root cause: JUDGE_SWEEP_SCOPE=fleet put ~40 in-band judge calls inside every
send job; the 7am wave blew the 10-minute job timeout fleet-wide, compounded by
a deploy landing mid-wave (killed 14 in-flight jobs; zombie 'running' rows that
the watchdog would not retry). All families recovered by manual re-fire.
Sweep scope is back to FOUNDER. Three permanent fixes, in priority order:
1. MOVE THE SWEEP OUT OF THE SEND PATH: new nightly cron (mirror the
   lup-aggregator pattern — cron hits an admin endpoint ~03:30 UTC, paginated
   users, resumable) that runs judge_sweep per user OUT of band. Remove the
   in-band sweep call from main.py's send flow. Then and only then is
   JUDGE_SWEEP_SCOPE=fleet safe to re-flip (founder decision).
2. ZOMBIE-JOB RECOVERY: a digest_jobs row stuck in 'running' whose process died
   (deploy kill) is never retried by the stale sweep — fix the watchdog criteria
   so running-but-silent jobs older than ~15 min are re-queued.
3. DEPLOY BLACKOUT (discipline, both briefs): NEVER git push to main between
   6:30-8:30am or 6:30-8:30pm ET — deploys restart the single worker mid-wave.
   Queue pushes outside those windows.
4. CALM ALERTS (founder mandate 2026-07-10: "I don't want email alerts that
   scare me"): redesign every founder alert email. Rules: (a) subject leads
   with severity in plain words — [FYI] (self-recovered / no action),
   [WATCHING] (system handling it, founder informed), [ACTION NEEDED] (the
   only kind that should ever interrupt her); (b) body FIRST LINE = customer
   impact in plain English ("Meg got her digest; we blocked a duplicate"),
   then what the system is doing about it, then whether she must act; raw
   tracebacks go at the BOTTOM, collapsed under a 'technical detail' label;
   (c) INCIDENT BATCHING: N failures of the same class within 15 minutes =
   ONE email ("14 digests are delayed by a deploy restart; retries are
   running"), never N emails — today produced 50 identical alarm emails for
   one incident. (d) A blocked-duplicate (Resend 409 idempotency) is an [FYI],
   not a "Digest failed" traceback — reclassify that specific alert.
