# Retroactive Cleanup Brief — stored-data campaign (2026-07-11)

You are the retroactive-cleanup execution session for DailyNest. Read CLAUDE.md
first and obey it. Your mission: clean up the STORED rows minted before this
week's parser/render fixes. The fixes govern new mail; you repair the past.

ABSOLUTE RULES
- RECOVERABLE OPERATIONS ONLY: hides set hidden_at + a reason (they surface in
  the "we hid" footer with Add-back). NEVER DELETE rows. Never touch
  dismissed_at (that's the parent's own signal).
- DRY-RUN FIRST, EVERY STEP: save each dry-run's counts + a 10-row sample into
  your session notes BEFORE executing. If a dry-run proposes changes on more
  than 120 rows fleet-wide for a single step, STOP and surface to Alix.
- TIMING: execute steps only 10:00-16:00 or 21:00-23:00 ET. NEVER 6:30-8:30
  am/pm ET (send waves; also never git push in those windows).
- ONE STEP AT A TIME, verify between steps, Notion Production Log row (Type:
  Data cleanup) after each executed step.
- ADMIN_KEY comes from Alix / the Render env — if you don't have it, ask her
  to paste it into your session start (never commit or echo it).
- The prod SQL endpoint is SELECT-only; state changes go ONLY through the
  named admin endpoints below.

STEP 0 — PRECONDITIONS
Verify https://dailynest.io/health shows commit e88e016 or later (the batch
carrying the surgical endpoints). If not, STOP — the hub hasn't deployed yet.

STEP 1 — SURGICAL FAMILY CORRECTIONS (endpoints already built)
1a. GET /admin/fix-karyn-spotcheck?key=... (dry) -> review -> &execute=1
    Expected: dedupe the two Aug-9 Silver Music party rows, strip the invented
    '#1' ordinal, expand Babysitting-with-Dahlia to Etta,Hazel.
1b. GET /admin/fix-anne-spotcheck?key=... (dry) -> review -> &execute=1
    Expected: chess cancellation+confirm merged, generic title org-prefixed,
    waiver title URL stripped.
Verify each family's rows via SELECT after execute.

STEP 2 — DETECTED-CAMPS CLEANUP (both passes)
GET /admin/detected-camps-cleanup?key=... (dry) -> expect ~2 normalize
('Erik Landgren at ECFS' -> 'ECFS') + ~13 person-name soft-dismissals + the
domain-denylist junk -> review the exact list -> &execute=1.

STEP 3 — GRADE-LEVEL ATTRIBUTION SWEEP, FLEET
GET /admin/grade-attr-sweep?key=...&user=<email> per active user, DRY, and
collect all proposed moves into one table (user, before_kid, after_kid, title,
evidence). Every move must show from_kid_named_in_source=false. Present the
full table to Alix in one message for a yes; then execute per user. (jp was
already corrected 2026-07-09 — expect a no-op there.)

STEP 4 — MEG MURPHY ECFS-PACKET HIDES (founder-decided 2026-07-11)
Build a small surgical endpoint /admin/fix-meg-spotcheck following the exact
pattern of fix-karyn/fix-anne (key-gated, dry default): the 5 rows from
source_email_id 19ecd246a9088e83 (user meg.murphy07@gmail.com) get recoverable
hides (reason 'unenrolled_program'; if the hidden-footer query doesn't already
include that reason, use 'family_noise' instead — check
get_hidden_items_for_user_since to ensure footer visibility) AND the Jul-31
Olympics row's fabricated 'Eddie' pill is cleared to Unknown before hiding.
Do NOT touch her Takajo or Ramapo rows (all verified correct). Tests first,
commit (never push 6:30-8:30 am/pm), dry-run, execute.

STEP 5 — CAMP ZERO-YIELD BACKFILL (the "frozen old parse" cure)
Find camp-tier emails from the last 30 days that produced zero events AND zero
dated actions (join processed_emails against pending_events/action_items by
source_email_id, filtered to camp-platform senders + detected-camp domains).
For each affected user run GET /admin/forget-emails?key=...&user=<email>&sender=<domain>&days=30
(dry first: rows_forgotten count), in batches of at most 5 users, only in the
allowed windows. The next scheduled scan re-parses them with the live fixes
(date recovery, recap fold, no-fabrication). Do NOT trigger scans manually —
let the schedule absorb them. Log which users/domains were queued.

STEP 6 — VERIFY + REPORT
Next morning after Step 5's scans: count new camp events minted with
_routing_source='camp_date_recovery', confirm no held digests resulted, and
write one summary Notion row + a plain-language summary for Alix: rows fixed
per step, rows hidden (all recoverable), anything skipped with reasons.

EXPLICITLY OUT OF SCOPE (owned elsewhere — do not do these):
- The judge sweep fleet ramp / out-of-band rebuild (quality session's #1).
- Any parser/render code changes beyond Step 4's endpoint.
- The editor, its flags, or DIGEST_EDITOR_MODE.
- Anything touching users/billing/auth.
