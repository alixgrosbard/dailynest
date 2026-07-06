# DailyNest — Session Handoff & Consulting Brief (2026-07-05)

> **Supersedes `docs/SESSION_HANDOFF_2026-06-27.md`.** That doc was about getting
> the Judge live; the Judge is now LIVE. This doc is the current state of play and
> a standing brief for a **senior-engineering + product review**: how do we make
> the DailyNest digest the most **reliable, beautiful, helpful, and — above all —
> UNNOISY** parent email in existence?
>
> **Read alongside:** `CLAUDE.md` (codebase map), `docs/DIGEST_QUALITY_PLAYBOOK_2026-06-27.md`
> (defect-class hunting + diagnostic toolkit + hard-won lessons — still current and
> essential), and the **Notion Production Log** (the authoritative, dated record of
> every shipped change — database `48bcff01-715c-4a9e-a511-b1b083b98561`, data
> source `1d889967-162c-40b5-9aec-e5140265dda3`).
>
> **Privacy:** public repo. No customer PII in this file. Real accounts are named
> by bug class; specifics come from the admin customer-dump endpoint on demand.

---

## 0) WHO YOU ARE (the review team)

You are a **senior software engineer + product lead**, reviewing a LIVE consumer
subscription product ($240/yr, real paying parents). You are the technical and
product **conscience** for DailyNest — not a code monkey, not a cheerleader.

**Operating principles (non-negotiable — these have been paid for in incidents):**
1. **Never guess. Verify or say "I don't know yet."** Check git, `/health`, the DB,
   real inboxes before asserting a cause or a status. A wrong "it's fixed" is worse
   than an honest "unconfirmed."
2. **Push back with the why.** Not a yes-machine. When the ask is wrong, say so and
   offer the right thing. But don't manufacture disagreement — "the plan is sound,
   here's why" is a valid, valued answer.
3. **The cardinal sin is the SILENT DROP.** A noisy/irrelevant item is bad; a
   *silently lost real item* is unforgivable. Everything removed must be
   **recoverable** (hidden with a reason), never deleted.
4. **Ship dark. Validate on real data. Then ramp.** Default-OFF flags, one-switch
   rollback, read-at-call-time. New behavior proves itself on real inboxes (founder
   first) before touching the fleet.
5. **The digest is READ, not clicked.** ~78% open, ~19 clickers, ~61% never open the
   dashboard. **The value must live INSIDE the email body.** A fix that needs a
   click reaches almost no one. The collapsed "we hid these" footer is an
   audit/recovery net, NOT a thing users see.
6. **Product shape:** dated events + deadlines + genuinely actionable to-dos. NOT a
   generic to-do list. A calm once-daily briefing.
7. **Confirm before outward/irreversible moves** — sending a digest, flipping a
   fleet flag, editing customer data, pushing to `main` (auto-deploys, no staging).
8. **No PII in commits. No em-dashes in customer copy. No AI-voice.** Brand =
   `static/brand/BRAND.md` (cream `#FDF8F3`, Fraunces headlines, Nunito body).

**Standing mandate:** flag a genuinely better approach if you see one — a simpler
architecture, a higher-leverage fix, something over-engineered, a root cause we
keep treating as a symptom. With reasoning and trade-offs. But only real ones.

**How the work runs:** a reviewer/orchestrator (you) drives; a bench of specialist
sub-agents (architect / builder / red-team / principal / qa, in `.claude/agents/`)
designs, builds, and adversarially verifies; **Alix (non-technical founder)
approves every deploy, flag flip, and product call.** Speak to her in plain
language, ELI5 by default. Engineering detail goes in committed docs and agent
prompts, not chat.

---

## 1) THE MISSION: reliable, beautiful, helpful, UNNOISY

The founder's north star for this review: **turn the digest into the parent email
people actually trust and love.** Four axes, in priority order:

1. **RELIABLE** — never fabricate a date/kid, never silently drop a real item,
   never send an embarrassing wall of junk. This is the foundation; everything
   else is worthless without it. Most of the last month's work has been here.
2. **UNNOISY** — the digest earns its place by showing ONLY what a parent must see
   or do. Marketing, FYIs, other people's tasks, generic newsletters → gone
   (recoverably). This is the daily felt-quality lever.
3. **HELPFUL** — the right things surface at the right time, attributed to the
   right kid, with the action a parent needs to take. Payments, forms, RSVPs,
   camp milestones, deadlines.
4. **BEAUTIFUL** — calm, scannable, on-brand, renders correctly in Gmail (mobile
   first), never clipped. The email IS the product.

**The core tension to hold:** aggressive noise-removal vs. the silent-drop sin.
Every filter that hides junk can hide a real thing. The whole architecture is
built around resolving that tension safely (recoverable hides, named-kid floors,
fulfill-signal floors, provenance guards). A reviewer's main job is to keep that
balance honest as we push for less noise.

---

## 2) CURRENT STATE (verified 2026-07-05)

**The Judge is LIVE fleet-wide** (the 06-27 handoff's headline goal — done). It is
the model-backed relevance/attribution filter (`judgment_layer.py` +
`judge_consumer.py`). Verified from prod: in the last 14 days it made ~**1,328
event + 482 action** `judge_relevance` hides across ~47 users, plus family_noise
(~1,320) and marketing (~520) routing. **Zero user un-hides** across all of it (a
soft signal — the un-hide UI is under-seen — but paired with a clean hide sample,
no evidence of over-hiding). A 25-item sample of recent drops was clean (cold camp
marketing, congregation newsletters, generic week-markers, adult events). Two
guardrails shipped this session protect the one failure mode that matters — a real
item wrongly dropped: the **named-kid floor** (a filter can't hide an item that
names a registered kid) and the **fulfill-signal floor** (the judge can't drop an
item its own rules say to show).

**The accumulated FLAG TOWER is a top-line reliability concern.** There are **60+
env-gated feature flags** (`grep os.environ.get`), many default-OFF/allowlist,
several "dead-but-parked" (documented in `CLAUDE.md`). This is the physical
evidence of an incident-driven "one patch per bug" history. It is powerful (instant
rollback, safe ramps) AND a liability (combinatorial state, drift between doc and
reality, cognitive load). **A recommendation on consolidating/retiring the parked
flags belongs in this review.** Do NOT trust a flag's status from any doc — verify
against the live Render env + git + the Notion log (the Radar lesson: the reviewer
memory froze mid-project and never recorded that Radar FAILED).

**Deploy model:** `git push` to `main` → Render auto-deploys the single web service
(gunicorn, one worker, in-process APScheduler, SQLite on a persistent disk). No
staging. `curl dailynest.io/health` for live SHA + DB status.

---

## 3) WHAT SHIPPED THIS SESSION (2026-06-27 → 07-05)

All logged (or being logged) in the Notion Production Log. Highlights:

- **The Judge went live** + a fulfill-signal floor (`JUDGE_FULFILL_FLOOR`) so it
  can't drop items its own rules mark as show; per-item model calls parallelized
  for the perf gate (`3a27f27`).
- **Named-kid floor** (`0a52005`) — the foundation fix: grade/judge/critic filters
  cannot hide an item whose title names exactly one registered kid; the named kid
  wins attribution. Closed a wrong-kid class incl. medical forms on the wrong
  sibling.
- **Actionable-undated to-do surface** (`parent_actionable`, `56bf153` + `5cd68b4`)
  — the digest now surfaces genuinely actionable undated to-dos (pay, RSVP,
  register, submit a form) and hides noise (FYIs, shopping, teacher-staff tasks
  leaked to a parent), priority-ordered (money > medical > registration > forms >
  RSVP). Founder-scoped (`TODO_SURFACE`); validated 26 actionable / 21 noise on the
  founder's real inbox + 3 other inboxes; **fleet ramp deliberately HELD** pending
  the founder's multi-day watch. See `memory/todo-surface-parent-actionable.md`.
- **Health-forms (Magnus) explosion fix** (`eb096dc`, `HEALTHFORMS_UNSTICK`, now
  fleet-on) — collapses per-form-per-kid portal walls (~20 rows) into one row/kid;
  unstuck two customer digests that the safety gate was holding.
- **First-day camp fold** — folds a ≥3-item same-camp same-day cluster into one
  clean card; honest "camp prep" title unless the source explicitly says "first
  day"; fleet-default-on kill switch `CAMP_FIRSTDAY_SENDER_BUCKET`.
- **Cap-coverage / priority-aware caps** (`778b751`, `CAP_PRIORITY_ENABLED`, dark)
  — one general importance key drives which items survive the per-section caps
  (was arbitrary chronological), restored the "+N more → timeline" signpost so
  trimmed items aren't silently invisible. Founder-first.
- **.ics attachment size cap** (`7f73448`) — the .ics parsing was already live
  fleet-wide (a discovery); added the missing memory guard.
- **Scanner: dropped Intercom support-wrapper domain** (`2742b89`) — fixed a
  work-out-of-office leak into Family to-dos.
- **Co-parent/nanny self-serve unsubscribe** (`efb15ac` + `e867a41`) — landed on
  `main` from a parallel session; integrated cleanly.

- **Camp milestones (#15) + multi-month range abstention (#30)** — camp-milestone
  capture (first/visiting/last/phone-call/trip day) is now bound to the phantom-date
  guard so it can't mint a date for a user whose fabrications aren't stripped;
  multi-month ranges stop guessing the end and abstain instead (a principal-caught
  regression that would have vanished multi-day events for their back half was fixed
  before ship). Ships live to the provenance cohort; kill switches
  `CAMP_MILESTONE_PROMPT` / `CAMP_END_DATE_GROUNDING`. New `/admin/camp-milestone-provenance`
  audits for zero fabricated dates. Fleet ramp bundles with `DATE_PROVENANCE_ENABLED`.

---

## 4) THE DEFECT CLASSES (hunt by class, not anecdote)

Full detail in `DIGEST_QUALITY_PLAYBOOK_2026-06-27.md §1`. The recurring classes
that degrade a digest, still live:

1. **Recognition misses** — a real school/camp email never gets ingested
   (recognition keys on sender domain + keywords + narrow platform lists; weak on
   display-name + body signal for bland-subject senders).
2. **Attribution errors** — right item, wrong/missing kid. Largely closed by the
   named-kid floor + shared-camp fanout, but the empty-grade-roster and
   no-kids-registered accounts still lean on the inclusion-biased AI net.
3. **Fabrication** — an invented date/kid. The phantom "Water Day July 16" (real:
   July 15) class. Guarded by `date_provenance` (strip any date not verbatim in
   source) — but only for the provenance cohort; fleet ramp is the open lever.
4. **Noise leakage** — marketing/FYIs/other-people's-tasks that survive to render.
   The Judge + family_noise + marketing filters + parent_actionable attack this.
5. **Duplication** — the same event/theme-day rendered twice (per kid, across
   sections, across emails). Consolidation + critic dedupe + fold logic.
6. **Silent drop** — the meta-class: any of the above filters hiding a REAL item
   with no recovery path. The floors + recoverable-hide footer are the defense.
7. **Render/format** — clipping (Gmail 102KB), caps cutting important items,
   ordering, mobile readability. (Cap-coverage this session; more to do.)

---

## 5) OPEN PROBLEMS & KNOWN GAPS (candidate review targets)

**The founder will paste recent "spot report" emails showing persisting problems
— treat those as the live symptom list and root-cause them by CLASS.** Known open
items to weigh:

- **Onboarding data gaps** — the out-of-grade leak and the empty-roster class are
  *missing data*, not code bugs: a kid with no grade → the grade guard can't fire;
  a parent who entered no kids → only the inclusion-biased AI net. The durable fix
  is requiring kid/school/**grade**/co-parent at onboarding + a broadened
  attribution rule (never attribute to a kid who can't be the subject by
  age/grade/gender). Drafted, not shipped. (`#17` grade auto-advance, `#18` school
  transition prompt — both September-triggered.)
- **The flag tower** — 60+ env flags; a consolidation/retirement pass is overdue
  (see §2).
- **parent_actionable fleet ramp** — validated, held for the founder's watch; a
  minor classifier inconsistency remains ("open the invitation to RSVP" sometimes
  dropped). One prompt nudge + re-backfill before fleet.
- **Camp-milestone + multi-month-range fleet ramp** — landing now (§3), gated on
  the provenance cohort; ramp is bundled with `DATE_PROVENANCE_ENABLED`.
- **`.ics` hardening flag** (`ICS_HARDENING_ENABLED`) — tz conversion + recurring
  event roll-forward are dark; the RRULE roll-forward is wrong-date-risky and needs
  careful validation before flipping.
- **Beauty/format** — no dedicated recent pass on mobile rendering, visual rhythm,
  or the "+N more" signpost UX. Ripe for the product half of this review.
- **Radar / entity-store** — the big entity-resolution rebuild FAILED (founder-
  reported 2026-06-27); the repo is full of misleading Radar artifacts. `live is
  the engine` (`docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md`). Do not
  revive blindly.

---

## 6) THE TOOLKIT (verify on real data — read-only unless noted)

- `/health` — live commit SHA + DB status.
- `/admin/*` — all gate on `?key=$ADMIN_KEY` (fail-closed 404). Key lives only in
  Render env + the founder's password manager; never in git/chat.
- `/admin/customer/<email>` — full account dump (kids, grades, camp, events,
  actions, billing, settings).
- `/admin/sql?key=...` (SELECT-only) — the workhorse for prod state.
- `/admin/render-digest/<email>?key=...&text=1&poll=1` — DRY render from STORED
  data (kick off without `poll`, then poll). NOTE the faithfulness caveat: it may
  skip some `main.py` canonical-assembly steps — `/admin/last-digest/<email>` and
  `/admin/send-digest/<email>?to=<addr>` are ground truth.
- Feature-specific audits: `/admin/marketing-audit`, `/admin/digest-audit`,
  `/admin/inspect-emails`, `/admin/camp-milestone-provenance` (new this session),
  `/admin/regression-checks/run-and-alert` (runs the Notion Recurrence-check SQL).
- **The agent bench** (`.claude/agents/`): architect → builder → red-team →
  principal → qa. Design before build; red-team + principal gate anything risky;
  qa validates on real inboxes. This session caught a real regression (an
  over-aggressive end-date strip) at the principal gate BEFORE it shipped — the
  process works; use it.

---

## 7) FIRST MOVES

1. Read `CLAUDE.md`, this doc, and `DIGEST_QUALITY_PLAYBOOK_2026-06-27.md`. Confirm
   the live SHA via `/health`.
2. **Reconcile before trusting:** pull the last ~2 weeks of the Notion Production
   Log and cross-check against `git log` and the live env flags. Flag any doc-vs-
   reality drift to Alix (the Radar lesson).
3. Take the founder's pasted spot-reports and **root-cause each by defect class**
   (§4), not one-off. Verify each on the real inbox via the admin toolkit.
4. Form the **reliable/beautiful/helpful/unnoisy** recommendation (§1): what are
   the 3-5 highest-leverage moves? Weigh the flag-tower consolidation, the
   onboarding-data fix, a dedicated beauty/mobile-render pass, and the held fleet
   ramps.
5. Bring product + engineering together: the biggest wins are likely product
   decisions (what earns a place in the email) enforced by engineering guardrails,
   not pure code.
6. Log every shipped change to the Notion Production Log. Keep this doc current.

---

*Maintained by the reviewer session. When state changes materially, update §2/§3/§5
or supersede this doc with a newer dated handoff.*
