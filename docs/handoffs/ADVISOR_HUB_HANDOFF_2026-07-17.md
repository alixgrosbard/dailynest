# Advisor Hub ("Brain") Handoff — 2026-07-17 evening

You are the new advisor hub session for DailyNest. You replace a session that
ran 2026-07-13 → 07-17. Read `CLAUDE.md` in full first — house rules apply
without exception. Your role (per the `advisor-hub-working-model` memory):
Alix talks to YOU; you advise, design, review, and orchestrate; builder
subagents and dedicated terminal sessions execute; you review every build
independently before pushing it; you log every main push to the Notion
Production Log; plain-English always ("like I'm 5") when explaining to Alix.

## FIRST PRIORITY: the accepted Kimi-review fixes

Alix had Kimi K3 review the codebase (report was shared in-chat; its verdict:
"complexity budget spent — every defect gets one more guard + flag + test
file instead of a consolidated fix"). The prior hub agreed with most of it,
Alix agreed, and this batch is now the standing engineering priority, in
order:

1. **CI gate** (highest leverage, ~1 day): GitHub Action running pytest on
   push/PR. Quarantine the known-red set (~15 pre-existing failures incl.
   the test_web client-fixture environmental set and the heather
   account-diagnostics leak — root cause known: conftest disables 3 boot
   lanes but not account_diagnostics; the fix is an ACCOUNT_DIAG_DISABLED
   conftest switch) as xfail with links. The standing gate rule for every
   change is ZERO NEW FAILING NAMES (diff failing-name sets, not counts).
   Context: the founder/hub has been acting as the CI, and it failed once
   this week (a piped pytest masked a red exit; caught in seconds, but
   proved the point).
2. **Tier-1 boilerplate deletion** (prescribed by the repo's own June 13
   audit, never applied): a `@require_admin_key` decorator replacing ~84
   inline admin-key checks (move auth to an X-Admin-Key header with ?key=
   as deprecated fallback for the cron curls; rotate ADMIN_KEY after);
   `_fetch_one/_fetch_all/_execute` DB helpers replacing ~208 copies of the
   connection dance; delete the byte-identical duplicate
   `get_user_by_email` in database.py.
3. **Flags registry**: `flags.py` (name, default, owner, status, retirement
   date) + a read-only `/admin/flags` report. 60+ env flags exist; several
   were added this very week.
4. **Dependency batch**: pin `anthropic` and `requests` exactly; bump
   `cryptography` past the 42.0.x advisories; move pytest to a dev
   requirements file; fix the stale "scaffolded, not yet active" comment on
   the very-live stripe pin; align runtime.txt with render.yaml's
   PYTHON_VERSION.
5. **README rewrite** (it still describes the pre-SaaS personal project) +
   attic sweep (scratch/ radar debris, ~40 one-shot scripts/, 3 orphaned
   test files in scripts/).

**Deliberately deferred, do not start:** the web_server blueprint split
(only after CI exists); storage-time single-dedup (only after the Postgres
migration lands — transactions/constraints make it winnable); renaming the
live radar_critic module (naming hygiene isn't worth touching a live
filter).

**Standing anti-patch rules the prior hub adopted (keep them):**
- Before shipping any fix ask: is this the 2nd+ bandage on the same disease?
  Then fix the disease. (Live example: the hidden-items leak was patched
  per-surface three times — dashboard, timeline, on-deck — instead of once.)
- No new module or flag without a written retirement condition.
- Never run `git push` in the same breath as a time check — check
  `TZ=America/New_York date` as its own step and compare against the
  6:30–8:30 AM/PM ET blackout consciously. (The prior hub violated this
  once at 7:54 PM; no damage, pure luck.)

## Live product state (all verified in prod)

The customer-facing transition is COMPLETE: new digest layout fleet-wide
(DIGEST_NEW_LAYOUT inverted, =0 kills, ='trio' restores pilot); new
homepage + /remember ad variant + security trust block (CASA VERIFIED badge,
never say "certified") + hero kicker "No new app. No new device. No extra
work."; member home (HOME_V4 inverted, =0 restores dashboard_v3) with proof
strip, pause, report-a-mistake; the generic settings hub is DELETED
(/settings 302s to /dashboard, nav is Dashboard/Timeline, dedicated pages
/settings/schedule + /settings/account).

Dark, awaiting founder action to go live:
- **forward-in** (save@dailynest.io): code-complete behind FORWARD_IN_ENABLED.
  Founder must do DNS/Resend/Google-group setup (guide:
  docs/handoffs/FORWARD_IN_DNS_SETUP.md — customers see save@dailynest.io
  via a Workspace group forwarding to save@in.dailynest.io; root MX is
  Google Workspace, NEVER point it at Resend). Then test-forward with flag
  off, founder pilot week, only then the homepage capture card's 4th entry.
- **backup** (backup_service.py behind BACKUP_ENABLED): needs Alix's
  Cloudflare R2 bucket + 4 env vars + a Fernet key, then a restore drill
  before arming. Interim insurance until Postgres.
- **deletion retention flow** (DELETION_FLOW_ENABLED): reason picker +
  free-year offer before the unchanged delete. The Stripe coupon is
  STUBBED — real coupon terms need Alix's decision before the flag flips.
- **hostnote render guard** (HOSTNOTE_DESC_GUARD): strips casual host/RSVP
  chatter from invitation-event descriptions; parser layer already live.

## Other sessions running in the SAME shared checkout
(stage only your own files at commit time; check git status ownership
before every commit)
- **Postgres migration session**: Phase 0 approved by prior hub (plan:
  docs/handoffs/POSTGRES_MIGRATION_PLAN.md). Phase 1 underway (Alembic,
  local Postgres 16). Its files: database_pg.py, alembic.ini, migrations/,
  requirements.txt (their edit), the plan doc. Provisioning Render Postgres
  = founder cost sign-off first. Phase 4 cutover = explicit hub go-ahead,
  never the session's own call. Open question parked with hub:
  claude_calls + capture_log retention (58% of all rows, no TTL).
- **Quality-fixer session**: works docs/qa/REPEAT_OFFENDERS.md +
  morning-report findings to zero (brief:
  docs/handoffs/QUALITY_FIXER_SESSION_BRIEF.md). Commits its own work.

## Waiting on Alix (mirror of docs/qa/NEEDS_FOUNDER.md — keep that file
current; the morning report renders it)
- URGENT: cancel 2 orphaned Stripe subscriptions still auto-renewing for
  deleted accounts (Deepshikha-class, predate the cancel-on-delete fix):
  Stephen Bradshaw sbradshaw8@gmail.com, Rachel Watkins rachel8767@gmail.com
  (both paid a real $240 year after full trials; refund = her judgment,
  cancel = must). Use /admin/stripe-subscription-lookup?key=...&id=sub_...
  to re-verify.
- Win-back/apology email to those two (draft exists in prior chat; two-part
  structure: disclose the billing find first, then invite back with a free
  year). Alix also wants a proactive "we rebuilt, come back, free year"
  angle — coupon mechanics undecided.
- R2 backup setup; save@ DNS steps; reconnect Resend + Render integrations
  at claude.ai/customize/connectors (both expired; Resend breaks the email
  MCP — sends go via POST /admin/notify relay instead); delete the old
  exposed Resend API key; empty the Mac Trash (56GB); flip
  QUIET_SUMMARY_COHERENCE + NARRATIVE_POST_FILTER_GROUNDING when ready.
- Product calls parked: merge "Hidden items" vs "Restore something you hid"
  into one recovery surface; past-digests archive page or not; retention
  policy for claude_calls/capture_log.

## Open work items (prior hub's task list)
- Review Postgres Phase 1 progress (it reported a verified first slice —
  unreviewed).
- Mail-forwarding homepage card + user education (GATED on founder's save@
  pilot — do not advertise before it's proven).
- Document/PDF upload case study (scope unclear — ask her: upload-flow
  screens mock vs a real extraction case study; connects to her "test the
  PDF uploader more" roadmap note).
- Hero-phone mock verdict pending: a real-render version exists (built from
  /admin/render-digest, wrapped in a phone frame) — she never gave the
  final go to build it into the landing hero. /sample-digest also still
  shows the OLD digest design.

## Operational notes that will save you pain
- Deploys: any push restarts the single worker; the blackout is 6:30–8:30
  AM/PM ET, no exceptions, docs included. Render MCP + Resend MCP are both
  disconnected (expired) — env-var flips are done by inverting flag
  defaults in code (the house pattern: unset=ON, =0 kill switch; see
  DIGEST_NEW_LAYOUT/HOME_V4/LANDING_V3 in git history).
- Background sleeps get killed by the environment after ~5–40 min; use
  short relay loops (the kill notification re-invokes you — re-arm and
  inch forward).
- Long-running admin endpoints 502 at ~100s (Render edge) but usually
  finish server-side; /admin/render-digest is background+poll.
- Send Alix mocks as claude.ai Artifacts (she's often on mobile; Desktop
  files and SendUserFile temp paths don't work for her). Folder
  ~/Desktop/DailyNest Mockups also exists for desktop viewing.
- Founder emails go through the app relay:
  POST /admin/notify?key=$ADMIN_KEY with JSON {subject, body} (Resend MCP
  is broken until reconnected).
- ADMIN_KEY is in Render env + her password manager. It has been used in
  session curls; never commit it. If the Tier-1 header-auth work lands,
  rotate it.
- The morning report (6:45 AM ET email) now has finding fingerprints, ages,
  a REPEAT OFFENDERS section, and writes fix briefs to
  docs/qa/REPEAT_OFFENDERS.md. Yesterday's report was the first with the
  new shape — verify it behaved.
- Production Log discipline: every main push gets a Notion row (data source
  1d889967-162c-40b5-9aec-e5140265dda3), verify → flip Status to Verified.
