# DailyNest go-forward — August 13, 2026

> **Historical plan. Do not execute its Postgres work.** DailyNest continues
> to use SQLite on its Render persistent disk. The current company queue is the
> Notion Codebase Cleanup project. This file remains only as decision history.

**This was the governing plan for company order of work** (Postgres, CRM,
deploys). **Digest architecture is now
`docs/DIGEST_THAT_WORKS_2026-08-14.md`.** If a session wants to add a
scanner filter, a render fold, or a 219th flag, it is reading the wrong
file. Historical plans stay as history. They are not a to-do list.

Written by the new product + engineering team after reading the code, the last two weeks of git, the live site, and the existing CRM / Postgres / convergence docs. Notion and Resend plugins did not authenticate in this environment (see §7). Live site at review time: `https://dailynest.io/health` returned commit `4300746`, matching `origin/main`.

**Challenged 2026-08-13.** The founder then asked for a hard read of this plan, a ChatGPT CRM implementation prompt, and a review of Meg Vlasto and Becky Katz Davis's digests. Several calls below were wrong or too confident (Postgres-before-CRM as *today's* queue; "digest R&D is not the default job" collapsing looking-at-real-mail with adding-another-filter). The challenge, the CRM stop (Google Doc is 401; do not implement from inferred copy), and the hard-customer specimen read are in `docs/reviews/CRM_AND_DIGEST_CHALLENGE_2026-08-13.md`. That file wins where it disagrees with this one.

---

## 1. Plain English, for Alix

DailyNest already does the hard thing: it reads a parent's Gmail and sends one calm daily briefing. Parents pay when they trust that briefing. Trust is necessary. It is not the whole company.

For four months the previous team treated "a perfect digest" as the only job. That produced a tower of flags and filters, overnight agent runs that cost hundreds of dollars a night against a product that costs about $40 a day to run, and several competing plans that all claimed to be the plan. Meanwhile two other jobs sat half-done:

1. **Every deploy still takes the site down**, because the database is a file glued to one machine.
2. **The customer emails that protect money and conversion are paused or unbuilt**, while ads are running and the trial is 30 days.

We are stopping the spiral. Quality work continues, but only as a measured weekly loop, not as unbounded R&D. The next 30 days have three jobs, in this order:

| Job | Why it is next | What "done" looks like |
|---|---|---|
| **A. Stop the outage on every deploy** | You cannot ship, test, or hire against a site that 502s when you save an env var or hit Deploy. | Postgres rehearsal finishes; dual-write stays dark until October as already chartered; then a second web worker and daytime deploys. |
| **B. Turn on the CRM that already exists, then build the two emails that don't** | A parent whose Gmail connection drops currently hears nothing. A failed card currently hears nothing. A trial ending currently hears nothing unless a flag is on. Those are silent churn and silent chargebacks, not digest bugs. | Reconnect email on. Trial-ending email on (after the old drip backlog is expired). Failed-card and cancel-save emails built. Old "how to use buttons we removed" sequence stays off. |
| **C. Digest quality = one Claude briefing, not another flag** | Architecture: `docs/DIGEST_THAT_WORKS_2026-08-14.md`. Hour 0 is live: `/admin/oneshot-preview`. Compressed cutover (your inbox in days, friendlies this week, fleet when Meg is clean — not a Week-2 date). Do not add a scanner tier. | Founder prefers the oneshot to last week's mail; then per-account switch with memory + `link_fetcher` + conservation net. |

Everything else waits. That includes Sonnet 5 bake-offs, new judge ramps, sender-kid auto-binding, and any "while we're in there" digest patch.

---

## 2. What we actually found

### The product, as it runs today

- Flask app in one file (`web_server.py`), one gunicorn worker, SQLite on a Render disk at `/var/data/dailynest.db`.
- Deploys are **batched and manual**. `autoDeploy` is already off on the web service. Pushing to `main` does not take the site down. Calling the Render deploy API after every merge does — that is what made the site "always down" on 2026-08-14 (a dozen `trigger: api` restarts before 6am). Agents must not `trigger_deploy`. One Manual Deploy when the founder says so. Saving an env var also restarts the box, so flag flips ride in the same batch as the code.
- A Render disk can mount to only one instance. Render must stop the old copy before starting the new one. `healthCheckPath: /health` and `--graceful-timeout 600` shorten the bad window. They do not remove it. True zero-downtime requires leaving that disk.
- Customer lifecycle email is paused (`CRM_EMAILS_PAUSED`, on by default since 2026-07-28). Digests still send. Abandoned-billing and incomplete-onboarding rescues still send. The five-email nurture and the seasonal blast do not.
- Trial is 30 days. The old nurture was written for 14. The CRM redesign (`docs/CRM_REDESIGN_2026-07.md`) already names this and is waiting on founder go.

### Zero-downtime / Postgres — closer than it looks, stuck on one rehearsal

The migration is the actual path off deploy blackouts. Status:

- Phase 1 translation (`database_pg.py`) and Phase 2 backfill script are in the repo.
- Checkpoint 1: PASS, with conditions carried forward.
- Checkpoint 2 rehearsal against `dailynest_dev_pg` was run three times on 2026-08-03. Three
  real script bugs, all fixed. **The `claude_calls` root cause from attempt 3 is now confirmed**
  (a savepoint-per-duplicate-row lock storm on a resumed run — see `docs/postgres/CHECKPOINT_2.md`'s
  2026-09-01 entry for the full explanation) — this doc previously said "unconfirmed cause,"
  which was true as of Aug 3 but was never updated after the fix landed in the code Aug 10/11.
  A 2026-09-01 session validated that fix and added six more hardening fixes (a target-database
  guard, streaming reads, TCP keepalives, a point-in-time SQLite snapshot, a fix for the identity
  sequence never bumping on a resumed table, and a stricter "clean" verdict that no longer hides
  an unexpected insert error or a dropped column inside passing row-count math), plus a new
  independent parity checker (`scripts/postgres_backfill_verify.py`). All of it proven against a
  real local Postgres running the actual Alembic schema at head — not run against the real
  `dailynest_dev_pg` instance (this session holds no prod credentials per the migration
  charter). **The rehearsal is ready to re-run**, not paused on a mystery — see
  `docs/postgres/REHEARSAL_RUNBOOK.md` for the one-command sequence. SQLite is still the live
  database.
- Phase 3 dual-write exists (`dual_write.py`), default OFF, chartered not to enable before October.
- Charter is still right: dual-write during back-to-school is the wrong risk. Finishing the *rehearsal* is not dual-write. It is a read of SQLite into a empty-ish Postgres. That can happen in a quiet window without touching customers.

Until Postgres is the live database, every env-var save that restarts the service and every manual deploy is a 1–2 minute outage on the only worker, including live ad traffic. Treat deploys as scarce. Do not spend them on digest flags.

### CRM — the plan is good; almost none of it is live

`docs/CRM_REDESIGN_2026-07.md` is the right document. Rule: an email ships only if it proves the product, unblocks proof, or protects the money.

| Email | Job | Code status | Live? |
|---|---|---|---|
| C1 Reconnect Gmail | Protect — silent churn | Built (`send_reauth_reconnect_email`). Gated on `REAUTH_RESCUE_ENABLED`, default OFF. | No. Flip + watch. |
| T5 Trial ending / first charge | Protect | Built (`send_trial_ending_email`). Gated on `TRIAL_ENDING_EMAIL_ENABLED` **and** the global CRM pause. Three variants: no-card, no-card-final, card-on-file. | No. Needs flag + pause handling (see §4). |
| M1 / M2 Card failed | Protect | **Not built.** `billing.py` has no `invoice.payment_failed` handler. | No. Next build. |
| X1 Cancel-save | Protect | **Not built.** | No. Next build. |
| P1 Annual renewal heads-up | Protect | **Not built.** | Later. Annual only. |
| T1–T4 Trial nurture | Prove | Old drips still in `drip_emails.py`. Drip 8 still teaches Edit / Who's got it — controls the CRM doc says we removed. | Correctly paused. Do not unpause as-is. |
| R1 / R2 Onboarding rescue | Unblock | Already sending. | Leave alone. |

The expensive leak is C1. When Google drops the connection we pause the digest, email the founder, and tell the customer nothing. She thinks the product died. Then she cancels. That is not a quality problem.

### Digest quality — the spiral, named

The Convergence Plan (2026-07-19) was the right diagnosis: the pipeline manufactures its own future bugs; quality was never a number; there is no staging; extraction rides one mega-prompt corrected by a rule tower.

What happened after that diagnosis is the problem we are here to stop:

- Multiple documents all claim to be the plan (`THE_PLAN.md`, Convergence, the 08-03 quality roadmap, PLAN V2 which an independent review already **rejected**, overnight plans, next-session prompts). Sessions "went off the plan" because there were too many plans.
- Instruments graded a re-simulation of the pipeline, then the pipeline, then themselves. The 30% recall figure was retired as uncalibrated. A weekly-number cron was then built on the retired simulator. A delivered-mail grader (`resend_grader.py`, merged 2026-08-10) finally reads the email Resend actually sent. That is the instrument. Use it. Do not build a fourth.
- Flags shipped dark faster than anyone flipped them. Flip order is now a safety property (attribution: `DEDUP_SCOPE_ASYMMETRY_GUARD` then `SHARED_PROGRAM_CONTEXT` then `PROMOTION_RESPECTS_ABSTENTION`). Dark code is not a customer result.
- Fixes apply forward. Hidden rows stay hidden. That is why Alix keeps finding "the same bug." Retro replay exists and is read-only until she says execute.
- Cost: one documented night was ~$960 of Claude Code against ~$42.52/day of product AI. Overnight agent swarms reading 33,000-line files are how you spend tens of thousands without moving conversion.

Those two failures still matter. As of 2026-08-14 they are not the *path*. The path is `docs/DIGEST_THAT_WORKS_2026-08-14.md`: one Claude call over the inbox (the oneshot already on `main`), not another promoter, fold, or B4.x pass. A slightly messy row that is visible and recoverable is still better than a silent drop. It is not a reason to keep the committee.

---

## 3. The operating rules (in force now)

1. **One company plan, one digest architecture.** This file for Postgres / CRM / deploys. `docs/DIGEST_THAT_WORKS_2026-08-14.md` for how the briefing is produced. `docs/THE_PLAN.md` remains the historical ledger of what shipped in late July / early August. It is not the queue.
2. **One quality number, from delivered mail.** Monday, from the Resend grader on consented accounts. If it cannot run, we say "unmeasured," we do not quote a proxy. WRONG_DATE on a named child is still a same-day incident. **Delivered mail means the Resend HTML** (what Gmail shows), not the plain-text twin, not a snapshot, not a preview. Founder 2026-08-25: sessions keep grading the text dump; stop. Rule: `.cursor/rules/grade-shipped-letters.mdc`.
3. **Rule moratorium stays.** No new scanner tier, filter, guard, or rescue without deleting one, or a written exception in this file. Prefer flipping something already built and dark over writing a new flag.
4. **Deploys are scarce until Postgres cutover.** Manual, outside 6:30–8:30 AM/PM Eastern, never during the 11:00 UTC or 23:00 UTC send piles. An env-var save that restarts the service counts as a deploy. Check `/health` after.
5. **Single worker is a loaded gun.** Heavy admin only 02:00–08:00 UTC, minus the 07:15–07:50 backup. No synchronous fleet loops. `/admin` full page is not a debugging tool; `/admin/sql` read-only is.
6. **Cost cap.** Default: one agent, one branch, end the session when the ticket is done. No parallel overnight swarms. No "read the whole of `web_server.py`." If a session would spend more than a small multiple of a day's product AI bill, stop and ask.
7. **Customer email does not ship on green tests.** Copy is founder-approved. Preview endpoints first. The CRM pause stays the master switch. We expire or reschedule the drip backlog *before* any unpause, or the old sequence dumps on everyone at once.
8. **Do not wire the sender-kid binding aggregator.** Standing blocker: a dry-run would have bound a mother's work correspondent to her 10-year-old.

---

## 4. Thirty-day order of work

Work top to bottom. Do not start 3 until 1 and 2 have a next concrete date.

### Week 1 — money protection + unblock the Postgres rehearsal

**1. Flip C1 (reconnect).** `REAUTH_RESCUE_ENABLED=1`. Already built, already branded, already previewable at `/admin` reconnect QA. Watch 48 hours. This is a config change, not a build. Highest dollars per minute in the company.

**2. Prepare T5 so it can turn on without resurrecting the old drips.** Today `process_trial_ending_emails` honors `CRM_EMAILS_PAUSED` with no exemption. Two safe options; pick one in the same PR:

- (Preferred) Exempt T5 from the pause the same way the code already documents other transactional mail, **or**
- Expire / reschedule overdue nurture rows, then set `CRM_EMAILS_PAUSED=0` and `TRIAL_ENDING_EMAIL_ENABLED=1` together.

Do not set `CRM_EMAILS_PAUSED=0` while drip 8 still teaches removed buttons. Preview both T5 variants at `/admin/preview-trial-ending` before the flip.

**3. Resume Postgres Checkpoint 2 attempt 4** in a quiet window, on Render shell, against `dailynest_dev_pg` only. SQLite stays read-only. The diagnostic snapshot from attempt 3 should tell us whether `claude_calls` is fighting something else on the server. If it dies again, the next fix is skip-or-batch `claude_calls` (telemetry, not customer data) so customer tables can finish. Checkpoint 3 (dual-write on) stays October.

**4. Build M1 + M2 (failed payment).** Stripe `invoice.payment_failed` → two emails from the CRM doc. Small, money-protecting, no digest interaction.

### Week 2 — cancel-save + trial copy that matches the product

**5. Build X1 (cancel-save).** Fires on cancel. No discount fire-sale. Reply-to-Alix is the CTA.

**6. Rewrite T2 (how to read your digest) to the controls that exist.** Then, and only then, unpause T1–T4 as a group with 30-day offsets, not 14. T4 stays separate from T5 (charge notice does not ask a favor).

**7. One Monday delivered-mail grade** on the consented accounts, using `resend_grader.py`. Publish the number even if it is ugly. That is the scoreboard. Freeze further digest R&D until it exists.

### Weeks 3–4 — only if 1–7 are moving

**8. Attribution flag flip, in the documented order, one at a time, after the activity-routing bench is green:** `DEDUP_SCOPE_ASYMMETRY_GUARD` → `SHARED_PROGRAM_CONTEXT` → `PROMOTION_RESPECTS_ABSTENTION`. This is the wrong-kid class. It is already built. It is not a new patch.

**9. Retro replay numbers to Alix, dry-run only.** Un-hide is her call. This is how "I keep finding the old bug" actually heals.

**10. P1 annual renewal heads-up.** Annual only. Not monthly.

Postgres dual-write enablement is **not** in this 30 days. October, per charter, after the fall capture window.

---

## 5. What we will not do

- Chase 95% recall as a Q3 goal. The Convergence exit bar stays written down. It is not this month's queue.
- Add a scanner tier, a keyword list, or a per-customer special case.
- Unpause the current drip sequence as-is.
- Enable `DUAL_WRITE_ENABLED` before October.
- Wire sender-kid auto-bindings.
- Run Sonnet 5 vs 4.6 until there is a delivered-mail baseline and an explicit budget.
- Start a new engine, a staging fantasy that still shares the SQLite disk, or a fourth weekly-number implementation.
- Write another governing plan next week.

---

## 6. Decisions needed from Alix

These are the only things that unblock the queue. Engineering can do the rest.

1. **Is this the plan?** Yes means `docs/THE_PLAN.md` becomes history + this file is the queue. No means tell us what to cut.
2. **Turn on the reconnect email this week?** Recommended: yes. It only fires when the Gmail connection is actually dead.
3. **Trial-ending email: exempt from the CRM pause, or expire the old drips and unpause carefully?** Recommended: exempt T5 (it is transactional, like the digest). Keep nurture paused until T2 is rewritten.
4. **Failed-card and cancel-save copy in the CRM doc — ship as written?** If you want edits, mark them in that file. We will not invent a third voice.
5. **Postgres attempt 4:** pick a quiet window (not 6:30–8:30 AM/PM ET, not 11:00/23:00 UTC). We need Render shell on the web service. No customer impact if we keep `--execute` pointed at `dailynest_dev_pg`.

Not asked, because they are already decided and we will not reopen them: ads stay on; deploys stay manual; the live pipeline is the engine; pairing is free; trial is 30 days.

---

## 7. Notion and Resend from this session

You asked us to connect to both.

**MCP plugins:** Notion and Resend both reported `needsAuth`. Interactive MCP login is not available in this cloud-agent environment. It has to happen in Cursor desktop: Settings → MCP → authenticate those two servers. After that, desktop chats can use them. Cloud agents still will not.

**Direct API:** this environment does not have `NOTION_API_KEY` or `RESEND_API_KEY` in its secrets (they live on Render). We requested those two secrets for this environment so a follow-up can query:

- Production Log data source `1d889967-162c-40b5-9aec-e5140265dda3`
- Roadmap data source `b9c83210-b7a4-4ecb-972e-e8d127fd81ec`
- Resend `GET /emails` for recent digest subjects and delivery events (no customer bodies in chat)

Until those land, the Production Log protocol in `CLAUDE.md` still applies on sessions that *can* reach Notion. This session could not write the row.

---

## 8. First engineering tickets (after this doc is accepted)

Small, in order, each its own PR:

1. `REAUTH_RESCUE_ENABLED` runbook: preview, flip, 48-hour watch list (who got it, did they reconnect, did the next digest send).
2. T5 pause exemption (or drip-backlog expiry) + preview confirmation.
3. `invoice.payment_failed` → M1/M2 in `billing.py` + `email_service.py`, tests, preview route.
4. Cancel webhook → X1, same pattern.
5. Postgres attempt-4 operator notes in `docs/postgres/CHECKPOINT_2.md` (command, skip-`claude_calls` fallback, what "PASS" looks like).

No digest-parser PR in that list on purpose.
