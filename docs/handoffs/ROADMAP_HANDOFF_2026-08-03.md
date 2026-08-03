# Digest Quality Roadmap — Execution Handoff (2026-08-03)

**Founder-agreed 2026-08-03, overnight session.** This is the governing plan for
digest-quality work until superseded. The executing session works items IN ORDER,
one at a time, each proven before the next. Read `docs/CONVERGENCE_PLAN.md` first;
its rule moratorium is still in force.

## The North Star (founder's words, recorded in session memory)

"You can't filter things out like that when they could obviously apply to my kids."
Anything plausibly about a registered kid must never be silently filtered. When
unsure, SHOW. Noise costs a glance; a miss costs the obligation — and trust.

Refined 2026-08-03 with two tiers:

- **School: zero-miss.** Everything from the school shows. Only two filters are
  allowed, both recoverable-hide (never delete): (1) events for a grade the kid
  is not in, (2) all-school boilerplate ("all-school welcome back assembly",
  "Thanksgiving assembly"). Grade and name attribution on school mail must be
  airtight.
- **Programs/camps/activities: ledger-driven.** In the relationship ledger →
  treated like school. Not in the ledger → marketing rules apply.

## House rules that bind every item

- Every fix: worktree build → independent adversarial review → full suite →
  merge. No self-certified merges of production code.
- Flag-gated default-OFF unless the change can only ever SHOW content (the
  reviewed precedent: silent-delete fixes ship unflagged).
- Anything suppressed must be recoverable via the hidden-items footer.
- Verify completion against the DATABASE, never a job's own summary
  (a 500-row default limit silently truncated a "complete" recovery tonight).
- After any bulk repair: re-count the remaining population directly.
- Deploys: manual, via Render MCP (`srv-d5m2rpn5r7bs73csaq00`, workspace
  `tea-d5m2pp94tr6s73cbi0i0`). Verify `/health` commit after. Env-var saves do
  NOT restart the service — a deploy is required to pick them up.
- Production Log + Roadmap rows in Notion for every shipped change.
- Marker accounts (founder-designated): meg.murphy07, laurajill.altman,
  heather.n.soffer, alixgrosbard. Check them against DELIVERED BYTES after any
  meaningful change; report unprompted.
- Single gunicorn worker: never run synchronous heavy admin loops; background
  everything; three outages were caused this way on 2026-08-01.

## DEPLOY FREEZE — read this first

**No deploys, no service restarts, no flag flips, no heavy admin calls without
the founder's explicit go-time.** Live ad traffic (Instagram) hits the site in
the evenings; the single-worker service blips ~1-2 min on every deploy. The
2026-08-02 deploy went out 49 minutes before the agreed window — coordinator
error, owned in-session. Do not repeat it. Env-var saves do NOT restart the
service (safe to stage anytime); a DEPLOY is what applies them. The founder
names the quiet window; nothing touches the running service outside it.

## The quiet-window sequence (~20 min, runs when founder says go)

1. Stage env vars in ONE update (merge semantics, never replace=true):
   `CONDITIONAL_POLICY_DEMOTION=1`, `HIDDEN_ORG_PILL_ENABLED=1`,
   `CLASS_AUDIT_PHASE_IN_FLOOR=1`. All three are reviewed, validated,
   show-only or instrument-only.
2. Trigger ONE deploy (`trigger_deploy`, service `srv-d5m2rpn5r7bs73csaq00`).
   Verify `/health` commit AND `/admin/flags` effective states after.
3. Run the SMS bench (server-side, real model, ~1 min):
   `/admin/sms/extraction-bench?key=...&user=alixgrosbard@gmail.com&rule=on`
   — `save_the_date_camp_flyer` must land as EVENT on 2026-10-04;
   `rsvp_deadline_stays_a_task` must stay an action. `&rule=` is per-request;
   no env change needed. PASS → `DEADLINE_VS_OCCURRENCE_RULE=1` staged for the
   NEXT quiet window (or same one if founder approves a second restart).
4. Launch fleet audit v3: `nohup .../fleet_audit_v3.sh` (path below), strictly
   sequential, ~3-5h, writes `fleet_audit_v3_results.jsonl`. Compare pooled
   (sum/sum, never per-user averaged) against `fleet_audit_v2_results.jsonl`.
5. The judge A/B (item 1) needs its own window: the ON arm sets the global
   rails env + restart. Schedule with the founder; likely the following night.

## Overnight build list (NO service contact; build dark, review, merge)

Founder directive 2026-08-03: "be more ambitious." All buildable now:

- **The Relationship Ledger** (item 2 below) — architect pass first, then
  build. This is the centerpiece; do not let it wait for daylight.
- **Grade-ask email + dashboard prompt** (item 3) — build to one-approval-away.
  DO NOT SEND anything; founder approves copy + send list first.
- **Magnet-kid mechanism investigation** (item 2's twin) — find WHY one kid's
  name gets stamped on every item from a mixed email; fix dark.
- **Judge A/B prep artifacts** — target list, anchor checklist, leak-budget
  sheet, so the A/B is 30 minutes of execution in a quiet window.

## Session mechanics for the executing session

- This doc supersedes the prior session's in-flight state. That session's
  background monitors (morning-digest watch) DIED with it — re-arm your own:
  watch `digest_jobs` for the morning run, then audit the four marker accounts
  against delivered bytes and report.
- Prior session's scratchpad (scripts, audit results, restore logs) persists at
  `/private/tmp/claude-501/-Users-alix-GitHub-dailynest/2e894ebc-1c0a-4e33-8198-b62efada16c3/scratchpad/`
  — fleet_audit_v3.sh, fleet_audit_v2_results.jsonl, restore_ids.txt live there.
  The ADMIN_KEY is inside those scripts; never commit it.
- Review discipline: spawn a dedicated reviewer (dn-principal/dn-redteam class)
  for every production diff. The prior session's reviewer caught a confirmed
  false positive, a live silent-delete sibling, and a prompt-injection edge in
  separate reviews — the layer pays for itself. Builders report; reviews verify;
  the hub integrates and pushes. Never let a builder push.
- Cherry-pick integration in a THROWAWAY worktree off origin/main; main moved
  4+ times tonight mid-integration — always re-fetch before pushing, expect
  collisions, read the other session's commit before resolving.

## State as of this handoff

- Prod at `7f5b664` (verify against /health). Suite baseline: ZERO known failures.
- JUDGE_RENDER_SHADOW=1 (judge filtering DISARMED, deliberately — stays off until
  item 1 passes). JUDGE_PARTICIPANT_FLOOR=1 (live). Grade-scope, first-session,
  policy-demotion (CONDITIONAL_POLICY_DEMOTION), org pill (HIDDEN_ORG_PILL_ENABLED),
  save-the-date rule (DEADLINE_VS_OCCURRENCE_RULE), judge rails
  (JUDGE_RELEVANCE_RAILS_ENABLED) — check /admin/flags for live state; some flips
  are part of tonight's post-deploy sequence and may already be done.
- 2,346 wrongly-hidden items recovered and DB-verified. ~585 no-signal hidden
  ACTIONS deliberately not restored (60/40 real/junk) — item 1 finishes them.
- Fleet audit v3 (fixed instrument, July window) may be running or complete:
  `scratchpad/fleet_audit_v3_results.jsonl`. It is the before/after baseline.

## THE ROADMAP

### Item 1 — Turn the fixed judge on (finish the incident)

The rails (JUDGE_RELEVANCE_RAILS_ENABLED, default OFF) are merged. The flip gate
is pre-written in `tests/test_judge_relevance_rails.py`'s docstring and task #45:
A/B via `/admin/judge/dry-run-live` (read-only, never execute=1), off-arm vs
on-arm on the SAME target, minimum sample = all active users or ≥30 busiest;
the 384-class anchors must flip to show; the five named correct-drops (mayoral
fundraiser, Raebo's, news briefings, both CE webinars) must not move; the ENTIRE
show→drop set hand-inspected (must be empty or individually justified); a
pre-stated soft-marketing leak budget including a cold "Fall X Registration
Open!" specimen. Note: no per-request rails override — the ON arm sets the
global env (safe direction; quiet window; unset after).
PASS → flip rails on → replay railed judge over the ~585 hidden actions, restore
its keeps → JUDGE_RENDER_SHADOW back to 0. FAIL → tighten rail text, never widen.

### Item 2 — The Relationship Ledger + right-name attribution (the centerpiece)

**The founder's design, agreed verbatim tonight:**

Two look-backs because relationships outlive content: 30 days of "what's
happening now" (the existing content scan) plus **12 months of "who does this
family already belong to"** — a targeted SEARCH (not parse) of Gmail history for
receipt-shaped mail: payments, registration confirmations, signed
agreements/waivers, class assignments. Dozens of messages, not thousands.
December signup with a June camp registration: content pass rightly skips it
(event is over), relationship pass catches it (program is theirs).

Ledger semantics:
- ONE enrollment-grade proof establishes "this family uses this program" —
  permanently, until contradicted. A signed policy agreement with only the
  PARENT's name proves the FAMILY relationship: mail from that program SHOWS,
  unlabeled (never guess the kid).
- The moment ANY email names the kid (a billing receipt months ago counts),
  the binding completes: program ↔ kid, durable, and even generic mail from
  that program gets the kid's name. Founder's anchor case: Lucie ↔ "Dance with
  Miss Rachel", provable only from one old billing email.
- The existing sender_kid_bindings aggregator requires ≥5 naming emails — wrong
  weighting. One receipt outweighs fifty newsletters. Weight by SIGNAL STRENGTH
  (enrollment-grade vs mention-grade), not count.
- Counter-case that must stay junk: Heather × Art Farm. She never paid them;
  they never enter her ledger; their blasts stay filtered.

The ledger feeds: attribution (Miss Rachel → Lucie), the participant floor's
org signals, and the judge rails' family-tie test.

Also under item 2 (same root, "wrong name" class): the magnet-kid defects —
task #42 (Eddie absorbing adult items; Charlie with zero solo items), #49
(adult content carrying kid names: "Strength Training for Men over 60" labeled
with a kid — kid names are now rescue credentials, so a wrong name resurrects
junk), #16 (program/venue/grade → kid attribution). NEVER-GUESS rule: no name
without evidence; unlabeled beats wrong.

Design this with dn-architect BEFORE building. Likely schema addition (a ledger
table) — argue it properly against the migrations-inline convention.

### Item 3 — Collect the missing grades

20 May-2026-cohort parents (39 kids) have no grades; the grade-scope resolver
and school-tier grade filter are inert for them. One-tap ask, copy must request
the CURRENT (2026-27) grade. FOUNDER MUST APPROVE THE COPY AND THE SEND LIST
before anything sends. Laura (laurajill.altman) individually pre-approved.
Task #44 has the cohort analysis.

### Item 4 — Ground every date in the source

The invented-dates class (bus policy dated 2027-05-01). Two known holes, both
live: `date_provenance.strip_guessed_dates` never walks action_items in the
digest path, and it exempts `_promoted_from_todo` rows on an unvalidated
assumption. Half A (delete the exemption) is small; Half B (ground action
deadlines) needs a shadow week first — the prior builder's plan is in task #46's
record and the 2026-08-02 Production Log. The parent_actionable invariant is
load-bearing: any pass that nulls/strips a deadline MUST force
parent_actionable=1 (chokepoint: `todo_promotion.strip_action_deadline`; a repo
scan test enforces it — do not open-code strips).

### Item 5 — Polish, in whatever order evidence ranks them

- Truncated titles cut mid-sentence (#13)
- Duplicate adjacent-day events + day-grid collapse (#14; PHASE_IN day-collapse
  interacts — the class-audit will now start reporting it as EXTRACTED_PARTIAL)
- 59 no-provenance rows + the nightly backfill cron minting them (#48; fix the
  writer's kid inheritance first — the cron reads child_history which HAS
  child_name; 32 of 59 lost it)
- Laura's CE-webinar leak (#43 — deliberately deprioritized; only after rails
  have enforced cleanly; never suppress a plausible school-counselor email)
- Marketing-offer expiry dates (the "Save $20 / expires 8/2" class — needs its
  own corpus check; "expires <date>" as a promo signal would misfire on
  "registration expires")
- SMS fork budget test measures the wrong thing (#50); self-tuning clip fixture
  (Roadmap row exists, design in task record)

## Standing verification

Every morning: check the marker accounts against delivered digests. Weekly (or
after any pipeline change): fleet audit, sequential, one user at a time
(concurrent runs lose data — poll endpoint only exposes the newest result),
capture the SCORECARD not just counts. Lead status reports with the accuracy
number. If a fix ships, log it in the Production Log AND tick/add Roadmap rows
the same session.
