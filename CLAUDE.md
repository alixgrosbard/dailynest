# DailyNest — Project Context for Claude Code

> **Read this first.** Claude Code auto-loads this file at session start. It's the orientation map for the project. Skim, then open the file you need.
>
> **Talk to Alix ELI5, and keep it short. Always.** Answer only. A few short sentences. Never a play-by-play. Every sentence you type is stuffed back into the next turn as Conversation — she pays for it twice. This beats any other instruction to restate what you did. The PR and the board are the record. Chat is the answer. Also enforced by `.cursor/rules/voice.mdc`. Same lines in `AGENTS.md`.
>
> **Hard limits:** one-sentence answer first. Under 60 words. Never more than 4 short lines. No headers, no step lists, no tables, no file paths or flag names in the reply. **Always give times to Alix in ET** (founder 2026-09-02), never UTC — the logs and Render are UTC, so convert before you write.
> GOOD: "Fixed. The letter was skipping Lucie's field trip because it looked like a duplicate. It'll show up tomorrow."
> BAD: "I investigated and found `_v2_dedup_events` was folding the row. Here's what I did: 1)... 2)..."
> A `UserPromptSubmit` hook in `.claude/settings.json` re-injects this rule every turn so it can't drift out of context.
>
> **Directions for any agent live in `AGENTS.md`** (voice, which model does what, where the truth lives, the handoff). The shared memory for every agent is the DailyNest Notion page: https://app.notion.com/p/34a4f2f99ec5818a8cffec7e8e8fc44b (start with its "How agents work in this workspace" page). Cursor Tasks = live projects, Roadmap = the long to-do list, Production Log = what shipped. Each links back to that page.
>
> **Which model does what:** plan and decide with the best model available; write code with Sonnet-class subagents; review and grade with the best model again, never the one that wrote it. `.cursor/rules/models.mdc`.
>
> **Every session updates two Notion boards without being asked:** Cursor Tasks (what you are doing) and the Production Log (what landed). Write the row when it happens, not at the end. IDs and fields are under **Notion logging protocol** below. Skipping them is a shipping defect.
>
> **Must-do (2026-08-21):** New work starts as a Cursor Tasks card *before* code. When it merges or goes live, write a Production Log row the same day — “it started as WIP” is not a skip. Title and summary in words Alix would say to a friend (no flag names). **Every Notion card, row, page or event is named in plain English**, e.g. "Updated agent directions for using Notion" (founder 2026-09-06). Hand the writes to the **board-writer** subagent (`.cursor/agents/board-writer.md`). Cursor cloud sessions also read `AGENTS.md`; keep that file in sync with this box.
>
> **Grade the letter she actually got (2026-08-25):** Resend **HTML** (Gmail). Never the plain-text part of the same send, never `digest_history`, never a local preview. If Resend HTML is missing, say you could not see what shipped. Founder has had to repeat this. Rule file: `.cursor/rules/grade-shipped-letters.mdc`. Same line in `AGENTS.md`.

## What DailyNest is

A Gmail-powered "school inbox digest" for working parents (kids 5-12). Connects to a parent's Gmail, scans for school/activity emails, uses Claude to extract events + action items + flag what matters, and sends a clean daily summary email. Subscription: $240/year ($20/month billed annually, or $24/month), **30-day free trial** (was 14; changed 2026-07-30, single source of truth is `billing.TRIAL_DAYS`). One plan covers both parents' inboxes — the separate household tier was retired 2026-07-29. Audience: suburban moms in NYC/LA/DC. Live at **dailynest.io**.

## Brand

**Always follow `static/brand/BRAND.md`.** It's the source of truth for colors, typography, logos, and voice.

Quick rules to keep in working memory:

- **Page background is cream `#FDF8F3`** — never cool white. The old `#FAFBFF` and `#EDF2F7` tokens are deprecated.
- **Headlines use Fraunces.** Signature pattern: coral upright (`#E8726A`) + blue italic (`#4A7AE5`) emphasis. Example: `Every kid email. <em>One daily briefing.</em>`
- **Body uses Nunito.** Weights 400–800.
- **Logo wordmark is two-tone:** "Daily" blue, "Nest" coral. Never reverse, never recolor. Use SVGs from `static/brand/` — never recreate.
- **CTAs are blue pill buttons** with white text, Nunito 700, fully rounded.
- **Voice, to Alix:** explain like she's 5. Answer only. A few short sentences. Never a play-by-play — recaps refill Conversation and she pays twice. Contractions. No jargon unless she used it first. Same bar as product copy: calm, capable friend. No corporate phrases, no AI buzzwords, no exclamation stacks, no emojis in body copy.

### CSS variables

All colors defined in `templates/base.html` as CSS variables. Reference them — don't hardcode hex values. The full token list:

```
--blue, --blue-deep, --blue-soft
--coral, --coral-deep, --coral-soft
--cream, --cream-deep, --paper
--ink, --text, --text-dim, --text-mute
--line
--danger, --danger-bg
--good, --good-bg, --warn, --warn-bg
```

`--good`/`--good-bg`/`--warn`/`--warn-bg` were added 2026-08-02 for the kids-first
dashboard layout's status pill (green = active, amber = paused/needs-attention).
Only `templates/home_v4_kids.html` uses them today.

### Patterns to use

- **Pullquotes:** 3px coral left rule + Fraunces italic.
- **Eyebrows:** Nunito 12px / 800 / uppercase / 2.4px letter-spacing / coral.
- **Category pills (digest items):** tinted bg + dark tinted text. See `BRAND.md` for the full color table per category (MEDICAL, SCHOOL, SOCIAL, SPORTS, DANCE).
- **Cards:** white paper bg, `--line` border, 12–16px border-radius.

### Anti-patterns

- Cool whites or cool grays anywhere.
- Inventing new category colors instead of using the table in BRAND.md.
- Using the old v0 palette (plum, cream `#FFFDF9`, peach).
- Color logo on busy backgrounds — use the mono versions instead.
- Hardcoded hex values in components instead of CSS variables.

### When in doubt

Open `static/brand/BRAND.md` first, then ask the user. Don't guess.

## Tech stack

- **Web framework:** Flask (single file: `web_server.py`)
- **Database:** SQLite on Render persistent disk (`/var/data/dailynest.db`). No Supabase, no Postgres.
- **Scheduling:** APScheduler in-process inside the web service, plus one Render cron job for the briefing system.
- **Email send:** Resend API (`email_service.py`). Function name `sendgrid_send` is a misleading alias — it's Resend.
- **AI:** Anthropic Python SDK. Two callers: `claude_parser.py` (digest extraction) and `smart_scanner.py` (email classification). All on `claude-sonnet-4-6` (migrated 2026-06-10 off the June-15-retired Sonnet 4 snapshot; model set in `config.yaml` `claude.model`). The Chief of Staff briefing uses `claude-opus-4-7`.
- **Hosting:** Render (web service + cron). DNS is managed at Namecheap. Both `dailynest.io` and `join.dailynest.io` are CNAMEd to the same Render web service — no other host or CDN sits in front of the app.
- **Auth:** Google OAuth, verified/approved by Google — do not assume otherwise (corrected 2026-08-02, founder: "It is absolutely approved by Google"; this file previously said "in verification review" long after that had changed).
- **Payments:** Stripe (subscription + customer portal).

## Project structure (essentials only)

| File | What it does |
|---|---|
| `web_server.py` | All Flask routes — customer dashboard, onboarding, admin, billing, blog. Very long file (~33,000 lines, ~360 routes as of 2026-07-30) but flat and grep-able. Verify with `wc -l` before quoting a number; it grows weekly. |
| `main.py` | Per-user digest pipeline entry point (`run_digest_for_user`). |
| `database.py` | All SQLite schema + access methods. Migrations live inline inside `_init_db()`. |
| `scheduler.py` | APScheduler setup. **Per-user digest jobs.** Don't touch unless you understand the file lock + catch-up logic. |
| `claude_parser.py` | Email → structured events/actions extraction. |
| `smart_scanner.py` | First-pass classifier: is this email kid-related? |
| `email_service.py` | Resend API wrapper. |
| `digest_sender.py` | Builds digest HTML, calls send. |
| `invite_card.py` | Digest 2.0 gather: read the date off a Paperless Post card picture when the email words have none (Vivi, 2026-08-22). Fail-soft. No flag. SUNSET: stays as long as Paperless keeps dates on the card. |
| `drip_emails.py` + `drip_scheduler.py` | 4-email trial nurture sequence + co-parent / customization nudges. **Editable copy mirrored in the `Email drips` Notion database** (data source `4cb17bc4-08a7-4195-9422-66e2db625b30`). Alix flips a row's Sync Status to `Edited - needs sync` → asks Claude "sync the email drips" → Claude reads Notion, updates string literals here, pushes. Notion is editorial surface only; sends still use these files. |
| `billing.py` | Stripe checkout, subscription status, webhook handler. |
| `referral_codes.py` | Deterministic, HMAC-signed per-user referral codes for the `/r/<code>` link (no schema change, no backfill: the code round-trips back to the user_id). Also owns `REFERRAL_FLOW_ENABLED`, the kill switch for that flow. Separate from the older session-based `?ref=` mechanism used by the Mother's Day referral email, which is unaffected by this flag. |
| `partner_deals.py` | Named partner invite links (not the fleet referral program). `/r/lindsay` is live without flipping `REFERRAL_FLOW_ENABLED`. Lindsay Britt 2026-08-26: she gets a free month per new signup; they get 30+30 trial days and 20% off annual (or the cheaper public promo if one is on). SUNSET: delete her row in `PARTNERS` when the deal ends. |
| `auth.py` | Google OAuth flow. |
| `token_manager.py` | Encrypts + refreshes per-user OAuth tokens. |
| `blog_posts.py` | Blog content as Python list (no CMS). |
| `briefing_generator.py` | **Chief of Staff briefing engine.** See `CHIEF_OF_STAFF.md`. |
| `cron_briefing.py` | Render cron entry point for the briefing. |
| `notion_api.py` | **Notion API wrapper** for the Chief of Staff content pipeline. NOT named `notion_client.py` because that would collide with the `notion-client` package. |
| `blog_drafter.py` | Production drafter (Luckie voice + strategy). Also the Sunday cron façade (`run_blog_cron`) and the dashboard pipeline summary. |
| `content_engine.py` | Weekly growth picker + Alix's drag board. Picks the smartest parent moment this week (or the card she dragged to Draft this), writes a fresh draft, and includes an Instagram carousel. Dedups against live posts, not the unpublished pile. |
| `cron_blog_drafter.py` | Render cron entry point for the weekly content engine. |
| `notifications.py` | Founder email notifications (this week's post, draft ready, publish reminder) via Resend. |
| `cron_publish_reminder.py` | Render cron entry point for the daily publish reminder. |
| `weekly_number.py` + `cron_weekly_number.py` | **THE WEEKLY NUMBER** — the standing Phase 1 instrument (`docs/CONVERGENCE_PLAN.md`). Pools the consenting accounts through `sim_september.py`, persists a `weekly_number_snapshots` row, emails the founder the Monday report. Default OFF behind `WEEKLY_NUMBER_ENABLED`. |
| `learned_patterns.py` + `lup_aggregator.py` + `cron_lup_aggregator.py` | **Learned User Patterns (LUP) — the dismiss-learning system.** See `LUP.md`. Replaces the killed A1 sender-blocking. Allowlisted to 4 friendlies. |
| `templates/settings_learning.html` | "What DailyNest has learned" page. User-facing audit + revoke surface for LUP. |
| `templates/admin_dashboard.html` | The `/admin` page. Briefing card + Content Pipeline card at the top. |
| `templates/dashboard.html` | Customer dashboard (v2 layout). No longer rendered to anyone — kept on disk only as a rollback artifact. The `dashboard()` route in `web_server.py` hardcodes `use_v3=True` for everyone. |
| `templates/home_v4.html` | **The live customer home.** Settings-first layout. Rendered when the `HOME_V4` env flag is on (read at call time, so it can be reverted to `dashboard_v3.html` fleet-wide with no redeploy) or `?home_v4=1` forces a preview. `_home_v4_settings.html` is its settings partial. Do not assume it is on — check `/admin/flags`. |
| `templates/dashboard_v3.html` | Customer dashboard v3. **Superseded by `home_v4.html`; kept on disk as the one-flip rollback target.** The `dashboard()` route still hardcodes `use_v3=True`, so this is what renders if `HOME_V4` is off. |
| `render.yaml` | Documents all Render services (web + 3 cron). |

## Database tables (SQLite)

| Table | One-liner |
|---|---|
| `users` | Account, OAuth, Stripe IDs, digest schedule, priorities, grandfathered flag |
| `user_tokens` | Encrypted Google OAuth tokens |
| `children` | Per-user kid profiles (name, school, class, keywords) |
| `watched_senders` | Sender patterns + override types |
| `processed_emails` | Dedupe — Gmail message IDs we've already scanned |
| `pending_events` | Extracted events awaiting calendar confirmation |
| `action_items` | Tasks/RSVPs/permission slips |
| `digest_history` | Sent digests with snapshot |
| `digest_recipients` | Co-parents/nannies receiving each user's digest |
| `digest_jobs` | Every digest attempt (manual/scheduled/catch_up) + pass/fail |
| `content_categories` | Per-user category toggles |
| `scan_jobs` | Async inbox-scan job state |
| `user_drips` | Trial nurture drip sequence state |
| `referrals` | Referrer → referred user |
| `child_history` | Permanent timeline per child |
| `waitlist` | Pre-launch email signups |
| `briefing_snapshots` | Hourly Chief of Staff briefing rows |
| `draft_events` | Content pipeline event log (drafted, publish_reminder_sent, etc.) |
| `households` | Per-household billing tier, schedule, primary user (multi-account model) |
| `household_invites` | Pending pair invites with 7-day expiry, cancel-prior semantics |

### Household model

DailyNest is built around a household, not a user. Every customer belongs to a household
(`users.household_id`). A 1-person household is the default — Phase 1 migration backfilled
every existing user into one silently on the deploy that shipped multi-account.

Paired households have 2 members who share a `households` row and all kid-state (events,
action items, kids, dismissals, calendar adds). The pairing flow lives in
`web_server.py:household_invite` (POST /household/invite) + `auth.py:_handle_pair_callback`.

Billing tiers:
- `individual` — every new customer ($20/month billed annually, or $24/month). **This is now the only price.**
- `household` — **RETIRED 2026-07-29.** Pairing is free. `billing.upgrade_to_household` no longer
  touches Stripe or changes the tier (the function name is kept because four call sites reference
  it and "this household now has two members" is still meaningful). `_resolve_price_id` folds a
  stale `?plan=household` link onto the single price, mapping cadence explicitly so a monthly
  chooser is not silently billed annually. Existing rows may still carry `billing_tier='household'`.
- `grandfathered` — pre-2026-04-28 users, preserved across pairing at no upcharge

**Latent, unresolved:** existing paired customers sit on a free Stripe promo coupon, but the
subscription underneath still points at the retired $25/$28 price. If any of those coupons has a
duration other than `forever`, that customer gets billed the retired rate when it lapses. Needs a
check in the Stripe dashboard. Roadmap P2.

The co-parent ask is no longer a mid-onboarding screen. It is a one-time card on the dashboard's
first visit after payment, gated on the `first_digest=1` arrival param plus a solo household.
The homepage tier toggle was removed with the tier.

## Render services

Both live in the `DailyNest` project on dashboard.render.com.

| Service | Type | Name | What it runs | Notes |
|---|---|---|---|---|
| Web | `web` | `dailynest` (capital D in dashboard display) | `gunicorn web_server:app --timeout 240` | Has the persistent disk at `/var/data`. Runs APScheduler internally. Owns the SQLite DB. All Chief of Staff cron services hit endpoints on this service. |
| Cron | `cron` | `dailynest-briefing` (Ungrouped Services) | `python cron_briefing.py`, hourly at :05 UTC | Hits `/admin/briefing/regenerate`. No disk. |
| Cron | `cron` | `dailynest-blog-drafter` (manual create after Phase 3 push) | `python cron_blog_drafter.py`, weekly Sunday 18:00 UTC | Hits `/admin/blog/draft-next` (content engine). No disk. |
| Cron | `cron` | `dailynest-publish-reminder` (manual create after Phase 3 push) | `python cron_publish_reminder.py`, daily 12:00 UTC | Hits `/admin/blog/publish-reminders`. No disk. |
| Cron | `cron` | `dailynest-lup-aggregator` (manual create after LUP Phase B push) | `python cron_lup_aggregator.py`, daily 03:00 UTC | Polls `/admin/lup/run-aggregator` paginated until done. Phase B = Candidate-only; no rendering effects yet. No disk. |
| Cron | `cron` | `dailynest-regression-checks` (manual create after this commit) | `python cron_regression_checks.py`, daily 12:00 UTC | Hits `/admin/regression-checks/run-and-alert`. Runs every Recurrence check SQL from the Production Log Notion DB; emails `NOTIFY_EMAIL` if any fail. No alert dedup — chronic failures send one email per day, which is the intended pressure. No disk. |
| Cron | `cron` | `dailynest-sender-bindings` (manual create after Phase 1 push) | `python cron_sender_bindings.py`, daily 04:00 UTC | Hits `/admin/sender-bindings/aggregate?user_id=all&execute=1`. Aggregates `sender_kid_signals` (populated by smart_scanner during normal scans) into auto-bindings on `sender_kid_bindings`. Never overwrites user-corrections. Thresholds: ≥5 distinct emails of evidence + dominant kid claims ≥70% of resolvable signals. No disk. |
| Cron | `cron` | `dailynest-marketing-learn` | see `render.yaml` | Added after this table was first written. Read `render.yaml` for its schedule + trigger URL. |
| Cron | `cron` | `dailynest-watchdog` | see `render.yaml` | Missed-digest watchdog. Read `render.yaml` for its schedule + trigger URL. |
| Cron | `cron` | `dailynest-digest-qa` | see `render.yaml` | Nightly digest spot-check / QA grading. **This row said "moved to the 3:30 AM ET quiet window 2026-07-29" until 2026-08-07; that was false.** The 2026-07-29 move was made in `render.yaml` only, and a `render.yaml` edit ships nothing on this project, so the live cron has been on `45 23 * * *` (23:45 UTC / 19:45 ET) the whole time — inside the evening send window. The guard now lives in `/admin/qa/spot-check` itself (`QA_QUIET_WINDOW_GUARD`). Read `render.yaml` for the intended schedule; read the Render dashboard for the live one. |
| Cron | `cron` | `dailynest-weekly-number` (manual create after this commit) | `python cron_weekly_number.py`, Monday 05:30 UTC | THE WEEKLY NUMBER (convergence plan Phase 1). Hits `/admin/weekly-number/run`. Pools the consenting accounts through the September simulator and emails the founder one Monday report. Gated by `WEEKLY_NUMBER_ENABLED` on the web service (default OFF → the endpoint returns a 200 skip). No disk. |

**`render.yaml` is the source of truth for this table, not this table.** It has drifted before.
Nine cron services exist as of 2026-07-30; if you are counting, count there.

**Render cron caveat:** changes to `render.yaml` only auto-update services that already exist. New services from new yaml blocks must be created manually via the "+ New service" flow. Don't use the Blueprint flow on this project — it would try to recreate the existing web service.

## Env vars (set in Render dashboard, never in git)

> **THE CODE DEFAULT IS NOT THE PROD VALUE.** The source of truth for what is
> actually on is **`/admin/flags?key=$ADMIN_KEY`**, which reports every
> registered flag's set/on/effective state as the running process sees it,
> with chained gates resolved. Never state a flag's live state by reading its
> `os.environ.get(..., default)` line. If you cannot reach `/admin/flags` (no
> `ADMIN_KEY` in session, the normal case) you have exactly two honest moves:
> say you cannot verify it, or ask Alix.
>
> **Per-flag history — why each flag exists, what it fixed, its sunset
> condition — lives in `docs/FLAGS.md`, not here.** That file was split out of
> this one 2026-09-07 because it had grown to 24,600 words of prose that goes
> stale within days and was loaded into every AI session regardless of whether
> the task touched a single flag. Open it when you're about to touch one;
> don't duplicate its content back into this file.

Web service secrets (the ones every session needs to know exist, even without
reading their per-flag history): `ANTHROPIC_API_KEY`, `GOOGLE_CLIENT_ID` /
`GOOGLE_CLIENT_SECRET`, `OAUTH_REDIRECT_URI`, `SECRET_KEY`, `STRIPE_SECRET_KEY`
/ `STRIPE_PRICE_ID` / `STRIPE_WEBHOOK_SECRET`, `ENCRYPTION_KEY`,
`RESEND_API_KEY`, `ADMIN_KEY` (required; admin routes 404 if unset — fail
closed), `DATABASE_PATH`, `NOTION_API_KEY`, `NOTIFY_EMAIL`. Full detail,
every behavior flag, and the cron-service env var list are in `docs/FLAGS.md`.

## Key URLs

- **Site:** https://dailynest.io
- **Customer dashboard:** https://dailynest.io/dashboard (logged-in)
- **Admin dashboard:** https://dailynest.io/admin?key=$ADMIN_KEY  (value lives only in Render env vars and your password manager — never paste it into git or chat)
- **Digest 2.0 shadows:** https://dailynest.io/admin/oneshot-shadows?key=... (disk backups of founder-only copies; `&execute=1` on `/admin/oneshot-shadows/run` fires one without waiting on their real send)
- **Briefing regenerate:** https://dailynest.io/admin/briefing/regenerate?key=...
- **Blog draft trigger:** https://dailynest.io/admin/blog/draft-next?key=...
- **Publish reminder trigger:** https://dailynest.io/admin/blog/publish-reminders?key=...
- **Health check:** https://dailynest.io/health and https://dailynest.io/admin/health?key=...
- **Scheduler safety valve:** https://dailynest.io/admin/scheduler/reload?key=... (manually re-runs `_load_user_jobs()` if the interval scheduler ever wedges; see `memory/scheduler_resilience_pattern.md`)
- **Weekly number:** https://dailynest.io/admin/weekly-number/run?key=... (add `&status=1` for the newest snapshot, `&preview=1` to render the email from the last complete snapshot without spending a run)
- **Marketing-suppression audit:** https://dailynest.io/admin/marketing-audit?key=... (Phase 2 Tier 6 + Tier 6.5 suppressions over the last N days; add `&days=14` to widen; max 90)
- **Admin household unpair:** https://dailynest.io/admin/household/unpair?key=$ADMIN_KEY&household_id=...
- **Admin household merge:** https://dailynest.io/admin/household/merge?key=$ADMIN_KEY&winner_user_id=...&loser_user_id=...
- **Waitlist signup form:** https://join.dailynest.io
- **Repo:** https://github.com/alixgrosbard/dailynest

## How deploys work

**BATCHED. NOT AFTER EVERY MERGE (founder, 2026-08-14; clarified same night).**

The site has a disk, so every deploy stops the live box before the new
one starts. The site is down for ~90 seconds each time. Don't restart
after every tiny commit. Pile the work, then one deploy.

**NEVER DEPLOY INSIDE A SEND WINDOW (2026-08-26).** A restart kills every
digest being written at that moment. Digests run in daemon threads, not
requests, so gunicorn's `--graceful-timeout 600` does nothing for them —
they die with the worker, mid-letter, having recorded nothing. That day
three deploys went out at 11:05, 11:23 and 11:31 UTC; the founder's 7am
ET briefing was killed, its retry was killed too, and she got no letter.

The windows, from the 2026-08-07 census (every active user's
`digest_time` through their own timezone to UTC; same numbers as
`digest_qa.quiet_window_state`, kept in `send_window.SEND_CENSUS_UTC`):

- **11:00-12:00 UTC — 26 families. The 7am ET wave. Never deploy here.**
- **23:00-00:00 UTC — 20 families. The 7pm ET wave. Never deploy here.**
- Lighter but real: 10:00, 12:00, 13:00, 14:00, 16:00, 21:00, 00:00,
  01:00, 09:00 UTC. A letter takes minutes, so the hour AFTER any of
  these is still busy.
- Genuinely clear: **02:00-08:00 UTC**, minus 07:15-07:50 (the in-process
  SQLite backup).

Before you restart anything, `curl https://dailynest.io/deploy-safety`.
No key needed. It answers with the clock, how many briefings are being
written this second, and a plain `safe_to_restart`. A briefing in flight
outranks the clock in both directions — zero in flight in a quiet hour is
green; one in flight at any hour is red. Saving a Render env var restarts
the box too, so it is the same check.

If a letter does get killed, `DIGEST_RECOVERY_ENABLED` +
`DIGEST_RECOVERY_ACCOUNTS` send it within ten minutes and
`DIGEST_RETRY_LADDER` stops the watchdog giving up after one retry.
Recovery is scoped to named accounts and is not a substitute for not
deploying into the wave.

Overnight / nobody-on-the-site is fine to ship a coherent bundle
yourself, including the Render env flip that belongs with that bundle.
Do not wait for morning if the pile is ready.

**What is already set in Render (do not flip auto-deploy back on):**
- Web service `DailyNest` (`srv-d5m2rpn5r7bs73csaq00`): `autoDeploy: no`,
  `autoDeployTrigger: off`. Pushing to `main` does **not** deploy.
- `render.yaml` already has `autoDeploy: false` on the web service.

**What every agent must do:**
- Merge and push as you go. Call `trigger_deploy` (or Manual Deploy)
  **once per bundle**, not after every commit. Saving a Render env var
  also restarts the box — fold that into the same bundle when you can.
- Changes pile up on `main` until that one restart.

**THIS MEANS: a merged fix is NOT live until that batched deploy.**
Never call something "live" because it was pushed. `curl
https://dailynest.io/health` returns the deployed commit SHA — check it
against `git rev-parse origin/main`. Prod running hours behind `main`
is the policy working, until someone ships the pile.

**Established 2026-09-03: saving an env var DEPLOYS THE BRANCH TIP, not the
running commit.** Setting `SIGNUP_V2=1` via the Render API at 03:03 UTC
started a fresh build of `main` (`cd3ba9c`), two commits ahead of what was
live. So a flag flip is a deploy of everything merged since the last one;
treat it exactly like a manual deploy (check `/deploy-safety`, stay out of
the send windows). Prefer flipping flags in the same batched deploy as the
code that reads them, and re-check `/health` afterward.

Cron services rebuild on their next scheduled run when auto-deploy is
on for that cron. Cron rebuilds do **not** take dailynest.io down. The
web service is the one that does. There is no staging. Test locally
first.

## Notion logging protocol — after every meaningful change

**STANDING RULE (founder, 2026-07-28; Cursor Tasks added 2026-08-18 after a session shipped a fix and did not write the boards until asked). Three Notion databases, every session, without being asked:**

1. **Cursor Tasks — always update it while you work.** This is Alix's live "what is in flight" board. Add or update a row when you start, when a PR exists, when it merges, and when it is actually live (`/health` SHA). Do not wait for her to ask.
2. **Production Log — always update it after a change to the product.** Every shipped change gets a row. This is not batched to end-of-session; write the row when the change lands.
3. **Roadmap — always update it too.** Check `Done` on anything from the Roadmap you complete, and ADD a row for any to-do we name but don't get to immediately, so nothing lives only in Alix's head or in a session transcript.

None of these is optional and none waits for a prompt. If a change touches the product, Cursor Tasks + Production Log are part of shipping it. Roadmap is part of closing the loop.

Also enforced for Cursor sessions by `.cursor/rules/notion-boards.mdc` (`alwaysApply: true`) and `AGENTS.md`. The writer is `.cursor/agents/board-writer.md`. Keep those copies in sync.

### Cursor Tasks

Data source `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee` (database `3bd4f2f9-9ec5-80d9-aa98-e9b886d68761`). Title property is `Name`. Search before creating — update the existing row.

**When to write / flip:**
- Start of work → create the card *before* code if none exists. Column `In progress`, Status `In progress`, PR in `Link` once it exists. Name it in words Alix would say.
- Merged to `main`, not on the site yet (auto-deploy is off) → Column `Done`, Status `Done`, `Where it is` = `Merged — waiting to ship`. **Your job on the card ends at merge** (founder 2026-09-06: sessions get archived, so a card can never depend on its session still being alive to watch for the deploy).
- Live on dailynest.io (`curl https://dailynest.io/health` commit matches) → `Where it is` = `On the site`. **This is a sweep by whoever ships**: after any deploy, flip every `Merged — waiting to ship` card to `On the site` and the matching Production Log rows to `Verified`, in one pass.

**Other fields:** `Lane` (`Digest 2.0` / `CRM` / `Cleanup` / `Site` / `How to use`), `Link` (PR URL). `Column` options as of 2026-09-06: `Waiting on you` / `Build` / `Test` / `Review` / `Merge` / `Ship` / `In progress` / `Done` / `Parked` (the old `… please` names and the `Please do` field are gone; fetch the data source before writing). Plain-English `Name`. A short body with the why is fine.

**When you ship something to `main`, log it in the DailyNest Production Log Notion DB before ending the session.** Use the Notion MCP tools (`notion-create-pages` against `data_source_id = 1d889967-162c-40b5-9aec-e5140265dda3`). Same session: create or update the Cursor Tasks row so the board is not lying.

### Production Log

**The Production Log is a record of what is DONE. It is not a findings
list** (founder, 2026-08-28: *"production log is where we show what we
completed. those are open items that should be in Roadmap/Cursor Tasks"*).
This section previously told you to file diagnoses and discoveries here,
and on 2026-08-28 that produced ten `Insight` rows in one day, most of
them open work sitting in the one board that is supposed to answer "what
did we finish."

**The test before you write a row: is there anything left to do?** If yes,
it is a Roadmap row (and a Cursor Tasks card if someone is on it) — not a
Production Log row. If no, it belongs here.

**What warrants a Production Log entry:**
- Bug fixes (Type: `Fix shipped`)
- New features or new admin endpoints (Type: `Fix shipped`)
- Schema migrations
- Reverts (Type: `Revert`)
- Data cleanups against the prod DB (Type: `Data cleanup`)
- A finding that is CLOSED — we learned how the system behaves and there
  is no work left (Type: `Discovery`). An incident that is over and
  recovered belongs here too. If the finding names a fix somebody still
  has to make, it is a Roadmap row instead.

**What does NOT need an entry:**
- Pure docs commits (CLAUDE.md edits, README tweaks)
- Whitespace / formatting / rename-only changes
- A feature-branch draft that has **not** merged and is **not** live
- **A bug you found and did not fix.** Roadmap, with a priority. The
  temptation is real because writing it up feels like progress; it is
  not, and it buries the rows that are.
- **A plan, a plan doc, or a PR that only contains a plan.** Cursor Tasks
  while it is in flight, Roadmap for the intent.
- Memory file updates in `~/.claude/.../memory/`

WIP on a branch is not a skip once it merges or goes live. Write the row that same day. That is how PRs 42 and 43 shipped with no row.

**Required fields per row:**
- `What` — title Alix can read in the table. Words you’d say to a friend. No flag names. No file paths.
- `date:Date:start` — today (ISO `YYYY-MM-DD`)
- `Type` — per above
- `Status` — `Shipped` (deployed + working) / `Verifying` (deployed, watching) / `Verified` (confirmed in prod) / `Reverted` / `Insight`
- `Commit` — git SHA(s); concat with ` + ` if multiple
- `Theme` — JSON array, one or more of `["Discovery mechanism", "Classification", "Routing", "Data model", "Scheduler", "Onboarding", "Admin tools", "Methodology", "Dedup"]`
- `AI Summary` — 1-2 sentences, plain English: why it matters, what a parent would notice, what is still not done. Not how. No flag names.
- `Needs verification` — `__YES__` if you want to come back to this, otherwise `__NO__`

**Optional but encouraged: `Recurrence check`**
If the fix targets a DB-observable issue, fill in a SQL `SELECT count(*) FROM ... WHERE <bad state>` (or `WITH ... SELECT ...` CTE form) that returns `0` when healthy. The `/admin/regression-checks` page runs all of these automatically. Verify the query parses against the actual schema before publishing — don't reference columns from memory. Use `SELECT/WITH` only; UPDATE/DELETE/DROP are rejected.

**Notion database IDs (paste-ready):**
- **Cursor Tasks** — database `3bd4f2f9-9ec5-80d9-aa98-e9b886d68761`, data source `collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`
- **Production Log** — database `48bcff01-715c-4a9e-a511-b1b083b98561`, data source `collection://1d889967-162c-40b5-9aec-e5140265dda3`
- **Blog posts** — data source `308dc15b-bb54-4bfe-afd0-2800724e3c87`
- **Email drips** — data source `4cb17bc4-08a7-4195-9422-66e2db625b30`

## Roadmap protocol — keep the board true

**Supersedes the pre-2026-07-28 rule that said "do not auto-update the roadmap."** That rule is dead. The Roadmap is a real Notion DATABASE (not the free-text doc the old note described), and keeping it current is now part of the work.

- **Database** `4a884b33-897a-4a45-8532-1654d2658198`, data source `collection://b9c83210-b7a4-4ecb-972e-e8d127fd81ec`, titled 🗺️ Roadmap, under the DailyNest page.
- **Properties:** `Task` (title), `Status` (`Backlog` / `This Week` / `Building` / `Testing in Cowork` / `Shipped` / `Killed`), `Done` (checkbox, `__YES__` / `__NO__`), `Priority` (`P0` / `P1` / `P2`), `Phase` (`Reframe` / `Kid Timeline` / `Year-in-Review` / `Onboarding` / `Launch` / `Infrastructure`), `Effort` (`XS`–`XL`), `Type` (`Feature` / `Copy` / `Design` / `Strategy` / `Bug` / `Test`), `Notes`, `date:Date Started:start`, `date:Date Shipped:start`.

**When we COMPLETE something already on the Roadmap:** set `Done` = `__YES__`, `Status` = `Shipped`, and `date:Date Shipped:start` = today. The founder's "Active (not done)" view filters on `Done`, so leaving the checkbox unticked keeps finished work cluttering her live board. Ticking `Done` is the whole point of the rule; don't stop at `Status`.

**When we NAME a to-do and don't do it now:** create a Roadmap row before the session ends. `Status` = `Backlog` (or `This Week` if it's imminent), a `Priority`, and a `Notes` line saying what's blocking it or what the next concrete step is. Deferred work that exists only in a handoff doc or a session transcript is work Alix has to remember for us, which is the exact failure this rule exists to stop.

**Killed, not silently deleted:** work we decide against gets `Status` = `Killed` plus a `Notes` reason. The row stays so the decision is recoverable.

**Still hers, not ours:** don't restructure the board, rewrite her `Task` titles, re-prioritize existing rows, or reorganize `Phase` groupings. Add rows, tick `Done`, set the ship date, append to `Notes`. Anything beyond that, ask.

**Relationship to the other boards:** they answer different questions. A shipped change usually needs Cursor Tasks + Production Log, and the Roadmap row if one exists. Cursor Tasks = what this session is doing and whether it is live. Production Log = what happened to the system and why (the engineering record, one row per change). Roadmap = what we intend to do and what's finished (the founder's planning surface). A fix that closes a roadmap item writes a Production Log row AND ticks the Roadmap row AND flips the Cursor Task to the right `Where it is`.

**If you forget at end-of-session:** Alix's recovery move is `git log --since="N days"`, cross-reference with a Notion query for that date range, fill the gaps. Better not to make her do that.

## Conventions worth knowing

- **Grade the Resend HTML, never the text dump** (founder 2026-08-25, after
  a session judged Erin Bone’s Saturday letter from `--- Plain Text Content ---`).
  Gmail shows HTML. The text part is a different renderer and can dump the
  store (“found 98 things”) while the HTML is a real briefing. Pull Resend
  `get-email` and read HTML. If you cannot, say unmeasured. Copies:
  `AGENTS.md`, `.cursor/rules/grade-shipped-letters.mdc`.

- **NO `git stash`, `git reset`, or tree-wide `git checkout --` in this shared
  checkout, ever** (house rule 2026-07-19, after a stash-stack shift briefly
  wiped another session's uncommitted work). Save state with LOCAL COMMITS on
  the current branch; the hub owns history integration before any push.

- **Every new flag gets a sunset condition at birth** (founder directive
  2026-08-04, after an external review counted ~30 new flags shipped in one
  week against a stated moratorium — THE_PLAN itself admits ~17 added, zero
  deleted). The per-flag discipline here is already good (default OFF, OFF
  proven byte-identical, one-flip rollback) — what's missing is that nothing
  ever retires. When you add a flag, state in its CLAUDE.md/commit entry what
  makes it safe to delete: "retire once ON N days clean," "retire when X
  ships and this becomes the only path," or "permanent kill-switch, never
  retires" if that's genuinely the case. A flag with no stated sunset is a
  flag nobody will remember to revisit.
- **Migrations** live inline inside `database.py:_init_db()`. Pattern: `CREATE TABLE IF NOT EXISTS` + `try/except SELECT col` for column additions. Don't add a separate migrations framework.
- **Per-user timezones:** the digest scheduler runs each user in their own `users.timezone`. The Chief of Staff briefing is the only thing pinned to `America/New_York` (it's the founder's view).
- **Admin routes** all live in `web_server.py` and gate on `request.args.get('key') == os.environ.get('ADMIN_KEY', '')` (with an explicit empty-key check so a missing env var fails closed).
- **Render disks are 1:1 with a service.** Two services cannot share a disk. The Chief of Staff cron deliberately avoids this constraint by calling the web service over HTTP instead of touching the SQLite file directly.
- **Don't reformat unrelated code.** The web_server.py file is long but flat — keep it that way unless asked.
- **Kid Google Calendar notifications are a source.** Reminders, invitations, updates, and cancellations about these kids are direct evidence for the writer (`calendar_alert.annotate_emails` stamps next-Tuesday facts onto the email body the writer *and* the second reader see). ICS facts come from the attached invite file (`ics_prose` copied through the live Gmail fetch), not from organizer notes that copy the invite shape. A weekly series that has not started yet keeps its real first day; RRULE next-weekday is only for a missing or already-past occurrence. They do not get re-injected after the writer. A canceled event is a schedule change. On the live ledger path, a detailed parser failure keeps the trusted source title as an undated row and never guesses the date, time, location, recurrence, or child. Adult calendar (work 1:1, LIRR, spin class) stays out of 1.0 auto-capture unless it names a registered kid. 1.0 `CALENDAR_CANCEL_SKIP` still drops cancel notices at the scanner.

## Dead-but-parked allowlists

Moved to `docs/FLAGS.md` 2026-09-07 along with the rest of the per-flag
ledger. Short version: several `*_ALLOWLIST` constants still exist in the
code but gate nothing anymore (the feature is on for everyone) — kept only
as a documented one-flip rollback. Don't add users to them, don't grow them,
don't treat them as load-bearing. See `docs/FLAGS.md` for which ones and why.

## Recent work

Moved to `docs/archive/RECENT_WORK_THROUGH_2026-05-29.md` 2026-09-07. It
already carried its own warning that it stopped being maintained after May
29, 2026 — read it as archaeology, not a picture of the current system.

**For what actually happened recently, in this order:**
1. `docs/handoffs/` — the newest `SESSION_HANDOFF_*.md` is the real end-of-session record.
2. **Cursor Tasks** — what is in flight vs live (`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`).
3. The **Production Log** Notion DB (data source `1d889967-162c-40b5-9aec-e5140265dda3`) — one
   row per shipped change, and the only complete engineering record.
4. The **🗺️ Roadmap** Notion DB — what is intended and what is finished.
5. `git log --since="2 weeks ago"`.

`docs/CONVERGENCE_PLAN.md` still governs priorities and its rule moratorium is still in force.

## Where to find more depth

- **GO-FORWARD PLAN (2026-08-13) — company queue:**
  `docs/GO_FORWARD_2026-08.md` (Postgres, CRM, deploys). **Digest
  architecture (2026-08-14):** `docs/DIGEST_THAT_WORKS_2026-08-14.md` —
  one Claude briefing over the inbox, not another flag. `docs/THE_PLAN.md`
  is the historical ledger of late-July/August ships, not the backlog.

- **THE CONVERGENCE PLAN — diagnosis still right; the path is the digest
  architecture file above, not more Phase-2 filters.** `docs/CONVERGENCE_PLAN.md`.
  Rule moratorium stays IN FORCE for the old pipeline while it still ships:
  no new scanner tier. Next digest action is Hour 0 in
  `docs/DIGEST_THAT_WORKS_2026-08-14.md` (oneshot preview is live). Status reports lead with the
  weekly accuracy number from delivered mail, never "fixed, don't worry."

- **Briefing system:** `CHIEF_OF_STAFF.md` (this folder).
- **Learned User Patterns (LUP):** `LUP.md` (this folder). The dismiss-learning system, end-to-end. Read first before touching `learned_patterns.py`, `lup_aggregator.py`, or anything LUP-adjacent.
- **Strategy/positioning docs:** `growth-strategy.md`, `seo-strategy.md`, `social-strategy.md`, `launch-strategy.md`, `ads-strategy.md`. These are flat planning docs, not infrastructure.
- **Founder's roadmap:** the 🗺️ Roadmap Notion database. See "Roadmap protocol" above; it is a database with a `Done` checkbox, not the free-text page an older note here described. Credentials + status live on the user's Notion "DailyNest" page (linked in their global CLAUDE.md context).
- **Render config:** `render.yaml`.
- **User preferences (Alix):** `~/.claude/CLAUDE.md` (global; auto-loaded). Key points: speak in plain non-technical language, no placeholder data ever, prefer internal/private MCP integrations, always add proper error handling and logging before fixing.

## Known to-dos / hygiene (not urgent)

- (done Apr 2026) `ADMIN_KEY` rotated to a 64-character CSPRNG-generated secret and the hardcoded fallback removed from `web_server.py`.
- (done Jun 10, 2026) All callers migrated off `claude-sonnet-4-20250514` (retired June 15, 2026) to `claude-sonnet-4-6` — config.yaml is the source of truth; main.py fallbacks + 4 pinned constants updated in the same change.
