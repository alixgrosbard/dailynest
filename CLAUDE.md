# DailyNest — Project Context for Claude Code

> **Read this first.** Claude Code auto-loads this file at session start. It's the orientation map for the project. Skim, then open the file you need.
>
> **Talk to Alix ELI5, and keep it short.** Lead with the answer. Plain words. No jargon unless she used it first. Also enforced by `.cursor/rules/voice.mdc`.
>
> **Every session updates two Notion boards without being asked:** Cursor Tasks (what you are doing) and the Production Log (what landed). Write the row when it happens, not at the end. IDs and fields are under **Notion logging protocol** below. Skipping them is a shipping defect.
>
> **Must-do (2026-08-21):** New work starts as a Cursor Tasks card *before* code. When it merges or goes live, write a Production Log row the same day — “it started as WIP” is not a skip. Title and summary in words Alix would say to a friend (no flag names). Hand the writes to the **board-writer** subagent (`.cursor/agents/board-writer.md`). Cursor cloud sessions also read `AGENTS.md`; keep that file in sync with this box.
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
- **Voice, to Alix:** explain like she's 5. Short. Lead with the answer. Contractions. No jargon unless she used it first. Same bar as product copy: calm, capable friend. No corporate phrases, no AI buzzwords, no exclamation stacks, no emojis in body copy.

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

> **THE CODE DEFAULT IS NOT THE PROD VALUE.** The list below is nowhere near complete — dozens of
> behavior flags have shipped since it was written, and it will keep falling behind. **The source
> of truth for what is actually on is `/admin/flags?key=$ADMIN_KEY`**, which reports every
> registered flag's set/on/effective state as the running process sees it, with chained gates
> resolved. Never state a flag's live state by reading its `os.environ.get(..., default)` line.
> If you cannot reach `/admin/flags` (no `ADMIN_KEY` in session, the normal case) you have exactly
> two honest moves: say you cannot verify it, or ask Alix. This has been gotten wrong repeatedly.
>
> Flags built and awaiting a founder flip as of 2026-07-30: `CAMP_SERIES_FOLD`,
> `ENTITLEMENT_ENFORCEMENT_ENABLED`, `CARD_FREE_TRIAL_ENABLED` (the last
> two must both be on, and enforcement must never be off while card-free is on),
> `DEDUP_CROSS_DATE_GUARD`, `DEDUP_RESURRECT_MACHINE_HIDES`, `MISSED_DIGEST_ALERT_ENABLED`,
> `TRIAL_ENDING_EMAIL_ENABLED` (also needs `CRM_EMAILS_PAUSED=0`),
> `CRM_MONEY_PROTECTION_ENABLED` (Emails 7–9 / 14–15 / 21–24; do NOT flip until
> Stripe Customer emails are inventoried; exempt from the CRM pause),
> `ROW_TITLE_ECHO_SUPPRESS`, `KID_NAME_STOPWORDS_DERIVED`, `JUDGE_VERDICT_CACHE_ENABLED`,
> `JUDGE_HAIKU_SHADOW_ENABLED`, `TITLE_COMPLETENESS_PROMPT`,
> `INAPP_SMS_HANDOFF_ENABLED`.

Web service:
- `ANTHROPIC_API_KEY`
- `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`
- `OAUTH_REDIRECT_URI` (set to `https://dailynest.io/auth/callback`)
- `SECRET_KEY` (Flask sessions)
- `STRIPE_SECRET_KEY` / `STRIPE_PRICE_ID` / `STRIPE_WEBHOOK_SECRET`
- `ENCRYPTION_KEY` (per-user OAuth token encryption)
- `RESEND_API_KEY`
- `ADMIN_KEY` — required. Set in Render env vars to a high-entropy random string (64+ chars from `secrets.token_urlsafe(48)`). The hardcoded fallback was removed Apr 2026; if this env var is unset, every admin route returns 404 (fail-closed). Never commit this value to git.
- `DATABASE_PATH` — set in dashboard to `/var/data/dailynest.db`.
- `NOTION_API_KEY` — internal integration secret from Notion. Required for the Content Pipeline card on `/admin` and for the blog drafter cron.
- `NOTIFY_EMAIL` (optional) — recipient for Chief of Staff notifications; defaults to `alixgrosbard@gmail.com`.
- `PROMOTIONS_HARD_SUPPRESS_ENABLED` (optional, off by default) — when set to `1/true/yes/on`, the smart_scanner activates two end-of-cascade pre-AI suppression tiers for users in `LUP_DIGEST_ALLOWLIST_INTENDED`: Tier 6 drops residual `CATEGORY_PROMOTIONS` emails, and Tier 6.5 drops emails whose subject matches the high-precision promo regex (`% off`, `BOGO`, `sitewide`, `$X off`, etc.). Both tiers share this single env flag so a single rollback covers both. Tier 2.25 shadow telemetry continues regardless. Read at call time so a Render env-var flip takes effect on the next scan run, no redeploy needed. See `smart_scanner.py:_promotions_hard_suppress_enabled` and the `promotions_hard_suppress_phase2` memory file.
- `MEMBERSHIP_ORG_FILTER_ENABLED` (optional, off by default) — when set to `1/true/yes/on` AND the user is in `membership_org_filter.MEMBERSHIP_ORG_ALLOWLIST` (founder only at first), the digest pipeline ENFORCES the membership-org content filter: per-event, it hides (recoverably, reason `family_noise` → Hidden footer) the GENERAL org content (galas, council news, fundraisers, public celebrations) from affiliation-org senders (JCC, synagogue, school education foundation, Girl Scouts council) while keeping anything with a child-specific hook. Default OFF = **shadow** (logs `[membership-org] SHADOW …`, drops nothing). Born conservative after the 2026-06-07 semantic-reconcile incident; prove shadow-only on real data before flipping. Read at call time. See `membership_org_filter.py` and the `roundup_marketing_generalization` memory file.
- `ROW_TITLE_ECHO_SUPPRESS` (optional, off by default) — mistakes-ledger **M2**. When set to `1/true/yes/on`, a digest row's detail line that merely restates the row's own title does not render. The class: `event_consolidation.select_survivor` puts a merged twin's most informative text into `_folded_lines`, and `_facet_text` falls back to that twin's TITLE when it has no longer description, so two same-titled twins (kid-vs-Family, or a one-significant-word pair) rendered "Playdate" directly under "Playdate". The July guard (`0b9de31`) sat in `_v2_why_subtitle` and never fired, because on those rows the stored `description` is EMPTY — the second line was never coming from that slot. Suppression is applied at the RENDERER (`digest_sender.py:_v2_render_event_row` folded-line loop + `_v2_sublines_html`), so it covers every producer, not one. One comparator: `description_hygiene.restates_title` (equal / substring / token-subset with function words and plural-possessive folded). One-directional on purpose: a line that extends the title ("Playdate at the Kaplans, 3-5 pm") carries new information and always renders. A sub-line carrying a member action is never dropped (its Dismiss/Edit affordance would go with it) and the last sub-line is never dropped (it carries the fold marker the safety gate reads). Read at call time. OFF = byte-identical. See `digest_sender.py:_row_title_echo_suppress_enabled` and `tests/test_row_title_echo.py`.
- `KID_NAME_STOPWORDS_DERIVED` (optional, off by default) — founder directive 2026-07-30 ("do not ignore peoples' kids names"). Five render-time token-overlap comparisons in `digest_sender.py` hardcoded the FOUNDER's kids' first names (`'jack'`, `'lucie'`) as stopwords, fleet-wide: `_v2_dedup_events`, `_v2_today_event_is_stale`, `_v2_attach_rsvp_actions_to_events`, `_v2_hero_overlaps_shadowed_title`, and the completeness floor in `_generate_html_v2`. When set to `1/true/yes/on`, the same subtraction is DERIVED per user from `children.name` instead. Two measured effects: other families stop having `jack`/`lucie` deleted from their items, and they finally get the protection the literal actually bought (a shared first name is a long non-generic token, so "Charles -- Swim Group" and "Charles -- Art Show" looked like the same item — the completeness floor judged the second already-rendered and never re-added it, a silent omission the founder's household alone was immune to). For the founder the derived set IS `{'jack','lucie'}`, so her rendered bytes do not move. Read at call time; fail-open to no subtraction. OFF = byte-identical. See `digest_sender.py:_kid_stop_tokens` and `tests/test_kid_name_stopwords.py`.
- `SMS_DEDICATED_EXTRACTION_PROMPT` (set to `1` in Render 2026-07-30) — texted/forwarded content (SMS photos, notes, save@ forwards) is parsed by its OWN ~60-line extraction prompt in `claude_parser.py:_build_user_submitted_prompt` instead of sharing the ~9,500-line inbox-scanning prompt behind 14 scattered `user_submitted` exemptions. The shared prompt's job is deciding what to SKIP, which is backwards for content a parent deliberately sent; that fight is what made a camp newsletter return 2 of 4 dated items three separate times. Proven before flipping: `/admin/sms/extraction-bench?key=...&user=EMAIL` runs all four frozen founder screenshots through the REAL model and reports missing dates per case (add `&prompt=dedicated` / `&prompt=shared` to force either path for an A/B read, `&case=NAME` for one). All four PASS as of the flip. **Re-run the bench before changing this prompt** — every offline SMS test injects the parsed result, so the bench is the only thing that can catch under-extraction. Default in code is OFF, so this stays a one-flip rollback.
- `JUDGE_VERDICT_CACHE_ENABLED` (optional, off by default) — judge cost lever 1 of 2 (2026-07-30; July: caller `judgment_layer` = 28,474 calls / 199M input tokens, ~two-thirds of the AI bill). When set to `1/true/yes/on`, the judgment layer's single model-call point (`judgment_layer._judge_model_text`) reuses the stored RAW response for an exact-input repeat (same item resurfacing in tomorrow's digest / the sweep re-walking rows) instead of calling the API. Key = sha256(schema | model | prompt-version | full user message); the prompt-version salt is a hash of `JUDGE_SYSTEM_PROMPT`, so any prompt edit self-invalidates the whole cache. Hits re-run `parse_judge_response`, so safety-net improvements still apply to cached verdicts. Table `judge_verdict_cache`; fail-open to the real call; read at call time. OFF = byte-identical. See `tests/test_judge_verdict_cache.py`.
- `JUDGE_HAIKU_SHADOW_ENABLED` (optional, off by default) — judge cost lever 2 of 2, MEASUREMENT ONLY. When set to `1/true/yes/on`, after a real Sonnet judge call a sampled row (every Nth, `JUDGE_SHADOW_SAMPLE_RATE` default 10; capped per run by `JUDGE_SHADOW_MAX_PER_RUN` default 20) is ALSO sent to `JUDGE_SHADOW_MODEL` (default `claude-haiku-4-5-20251001`) with the identical prompt; both verdicts land in `judge_shadow_results`. Customer-visible behavior uses ONLY the Sonnet verdict — the shadow can never alter output (pinned in `tests/test_judge_haiku_shadow.py`). Go/no-go read: `/admin/judge-shadow/report?key=...` (agreement overall, by verdict type, and on the keep-vs-hide line). Shadow spend is sliced separately as caller `judgment_layer.shadow`.
- `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID` / `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID` — **DEAD as of 2026-07-29** when the household tier was retired. Still read by `billing.py` (`_resolve_household_price_id`, now only reachable from the retired upgrade path), so leave them set rather than deleting them, but no new checkout resolves to these prices. Existing subscriptions created against them are the open promo-coupon issue noted under "Household model".
- `REFERRAL_FLOW_ENABLED` (optional, off by default) — kill switch for the `/r/<code>` referral flow (September campaign, see `docs/september/CAMPAIGN_PACK_2026-09.md`). When unset/false: the `/r/<code>` route redirects home without dropping the `dn_ref` cookie, `auth.py` never reads that cookie for attribution, and `billing.py` never grants the reward coupon. The older session-based `?ref=` mechanism (Mother's Day referral email, count-only) is unaffected either way. Read at call time via `referral_codes.referral_flow_enabled()`, same idiom as `MEMBERSHIP_ORG_FILTER_ENABLED`. Do not flip to `1` until the campaign pack's quality gate is green and Alix says go.
- `TRIAL_ENDING_EMAIL_ENABLED` (optional, off by default) — the "your free month is ending" notice (2026-07-31), the email that lands BEFORE `ENTITLEMENT_ENFORCEMENT_ENABLED` stops a digest so the customer's first signal isn't the product going quiet. Also closes the 16-day silence between the last drip (day 14, built for the old 14-day trial) and the 30-day cutoff. Hourly processor `drip_scheduler.process_trial_ending_emails`; timing is driven off `users.trial_ends_at`, never signup + 30. **Three pieces of copy, two audiences, and sending the wrong one is the whole risk:** `no_card` (4 days out, the ask), `no_card_final` (1 day out, no-card only), and `card_on_file` (4 days out, a courtesy notice with the real date and the real amount read off her actual Stripe subscription — she is charged automatically, so telling her to add a card would be false). Card state is re-read at send time, so a card added between the two sends cancels the nudge; an amount that can't be stated truthfully (discount attached, cancelled, non-USD, API error) sends nothing. Excludes grandfathered accounts. Honors `CRM_EMAILS_PAUSED` with no exemption, so BOTH gates must be open for anything to send. One-shot per user via `users.trial_ending_email_sent_at` / `trial_ending_final_email_sent_at`. Preview both variants before flipping: `/admin/preview-trial-ending?key=...&email=you@example.com`. Read at call time; rollback = unset. See `tests/test_trial_ending_email.py`.
- `INAPP_SMS_HANDOFF_ENABLED` (optional, off by default) — the third in-app-browser escape, and the only one with a backend: on the Instagram/Facebook escape banner she types a US phone number and `POST /auth/inapp-send-link` texts her the handoff link from our own Twilio number (founder ask 2026-07-31, mirroring how Ollie AI hands off to a real text thread instead of fighting the webview with OS tricks). **Deliberately NOT chained to `INAPP_BROWSER_HANDOFF`** — the route gates on this flag alone, so chaining would make `/admin/flags` report `effective: false` for a route that still sends. This is the only endpoint in the product that can send a real SMS to a number a stranger typed, unauthenticated and on our bill, so it carries its own controls on top of `send_sms`'s (which still apply: `SMS_ENABLED`, per-phone opt-out, credentials): **1** send per destination number per hour **independent of IP** (the attack per-IP limiting does nothing about is many addresses pointed at one victim's handset; she needs exactly one text, and three was a 72-a-day harassment budget), 5 per IP per hour, 30 per process per hour as the backstop. A REFUSED request allocates nothing — every cap is checked with `.get()` before any bucket is created, so only a grant can grow the maps and grants are globally capped; the first cut leaked 170MB over 200k refusals. Numbers must pass `normalize_us_phone` **and** a `+1`/12-char check in the route: the shared helper deliberately preserves an explicit non-US country code for other callers, which let `+44`/`+86`/`+63`/`+881`/`+263` numbers reach Twilio (international premium ranges are the classic SMS-pumping target). **The texted URL carries an OPAQUE TOKEN and nothing else** — `?dnh=1&ht=<random>`, with the real attribution stashed in an in-process TTL map (`inapp_browser.mint_sms_token` / `resolve_sms_token`, 15 min, minted only AFTER the rate limiter grants so it can't become a second allocate-on-refusal leak). Two rounds of trying to sanitize the params instead both failed: first `referer_url` rode in verbatim, then the narrowed-charset version was defeated because `rehydrate()` is a SECOND writer for every carried key and assigns straight from the query string, so an attacker primes their own session with one `GET /auth/login?dnh=1&hl=<hostile>` and then POSTs a stranger's number. The rule that came out of it: **any sender-chosen value rendered into a message delivered to someone else is a publishing surface on our verified number, and the only reliable defence is to publish nothing.** On arrival a resolved token is the ONLY attribution source (so `?ht=<valid>&hl=<hostile>` can't smuggle), and a miss fails open to no attribution. The Safari/intent button is unchanged and still carries full params — nobody reads its href as prose. Side benefit: the body is a constant 153 chars against `dailynest.io`, one GSM-7 segment instead of two. Client IP is `request.remote_addr` under `ProxyFix(x_for=1)`, never the raw `X-Forwarded-For`. Nothing is persisted: no user row, no phone column, no drip list — `send_sms`'s own `sms_log` write (last 4 digits, 40-char preview) is the entire record. Quiet hours are bypassed with `force=True` because she is actively waiting on it; the Twilio timeout is shortened to 8s because one gunicorn sync worker means every second is site-wide downtime. Every failure reason collapses to one message so we never confirm a stranger's opt-out state to whoever typed the number. Read at call time; OFF = the form does not render and the route 404s. See `inapp_browser.sms_handoff_enabled` and `tests/test_inapp_sms_handoff.py`.
- `WEEKLY_NUMBER_ENABLED` / `WEEKLY_NUMBER_SEND_ENABLED` / `WEEKLY_NUMBER_MAX_EMAILS` / `WEEKLY_NUMBER_RUNS` / `WEEKLY_NUMBER_BUDGET_MIN` / `WEEKLY_NUMBER_ACCOUNTS` (all optional, master OFF by default) — **THE WEEKLY NUMBER**, the standing instrument the convergence plan has always specified for Phase 1 and which had only ever been run BY HAND. `weekly_number.py` pools several CONSENTING accounts through `sim_september.run_september_sim` and emails the founder one Monday report. `WEEKLY_NUMBER_ENABLED` is the master switch: OFF, `/admin/weekly-number/run` returns a 200 skip and nothing in the module runs. `WEEKLY_NUMBER_SEND_ENABLED` is CHAINED to it and gates only the email — with SEND off the run still happens and still persists a `weekly_number_snapshots` row, which is the proving week (read it with `?status=1`). **Consent is the hard boundary:** `weekly_number.CONSENTED_ACCOUNTS` is the entire world this may touch (founder + meg.murphy07 + francesmfontaine, granted 2026-08-03); `WEEKLY_NUMBER_ACCOUNTS` can only NARROW that frozenset, and an address outside it is REFUSED and named in the report footer, never silently included. A consented address with no user row or `is_active=0` is `skipped`, not `failed` — churn is not an ops failure. **Why multi-account:** measured by hand 2026-08-03, the founder's own inbox carried 5 gradable items in three weeks of July and ONE in five weeks of Sept 2025, so a founder-only number is statistically meaningless; below `MIN_POOLED_IDEAL_ITEMS` (20) the headline prints NOT QUOTABLE and the snapshot stores `quotable=0`. **The cap is 400, not 150:** the live fetch keeps `messages[-cap:]` (`window_selection='oldest_first'`), so a 150 cap makes every week a truncated slice of the OLDEST ~16 days, permanently, and buys almost nothing because Opus grading scales with CAPTURED emails plus a fixed 40-email capture-audit sample. `WEEKLY_NUMBER_RUNS` defaults to 1, which is a DEPARTURE from the median-of-3 rule written into `sim_september.py` itself, so every report prints "single run per account, no variance band" until the week-over-week spread is measured. Cost: about $3-5 per account-run at cap 400, roughly $9-15 a week for three accounts; the report states exact grader tokens from `claude_calls` plus a cost ESTIMATE (`claude_calls` has no cost column, and `caller='september_sim_grader'` does not distinguish a weekly run from a hand-run). Read at call time; rollback = unset `WEEKLY_NUMBER_ENABLED`. Do not hand-run a sim during the Monday 01:00-03:00 ET slot. See `tests/test_weekly_number.py`.
- `STRIPE_REFERRAL_COUPON_ID` (required for the reward to actually grant, even with the flow enabled) — Stripe coupon ID for a one-month, 100%-off, `duration=once` coupon. Applied to both the referrer's and the referred user's subscription via `stripe.Subscription.modify(sub_id, coupon=...)` when a pending referral converts. If unset, `billing.py` logs and skips the reward (referral stays `pending`, so it grants cleanly once this is set). Not yet created in Stripe as of this writing.

**Flags shipped 2026-08-04 (backfilled sunset conditions per the policy above — these predate the rule):**
- `GRADE_GUARD_NAMELIST_FULL` (default OFF, chained to `GRADE_GUARD_NAMED_FAILOPEN`) — grade-less kids visible to the named-kid fail-open, so a kid with no grade on file stops losing items to the grade-mismatch guard. **Flipped ON in prod 2026-08-04.** Sunset: once it's been on 2 clean weeks with no regression in the grade-mismatch regression check, delete the flag and make the behavior the default; the pre-fix code path has no other use.
- `HEADLINE_COMMA_FIX_ENABLED` (default OFF) — splits comma-joined kid names ("Jack,Lucie") into "Jack & Lucie" at the three hero-headline embed sites. Recovers a fix that was built 2026-07-22, never merged, and was silently leaking (~7 comma-jam alerts/week) until this session found it via a broken regression check. Sunset: once ON 2 clean weeks, delete and make default — this is a pure bug fix, not a product decision.
- `RENDER_MANIFEST_ENABLED` (default OFF, consent-scoped to `weekly_number.CONSENTED_ACCOUNTS`) — Phase 1 of the real weekly-number instrument (B1, Convergence Plan): stamps a stable-key marker on every rendered digest row and persists a manifest for conservation checking. Sunset: this is a measurement primitive, not a rollback-style flag — it retires only when the full B1 grader (Phase 2-3) ships and the manifest becomes load-bearing infrastructure rather than optional instrumentation, at which point the flag can be deleted and the write becomes unconditional.
- `SCAN_DISPOSITIONS_ENABLED` (default OFF, consent-scoped) — Phase 0 of B1: records every scan verdict including drops (not just captures) for the consented accounts, feeding a future honest capture-audit denominator. Same sunset logic as `RENDER_MANIFEST_ENABLED`.
- `JUDGE_KEEPFLOOR_PAYMENT_MEDICAL` (default OFF) — forces the judge sweep to KEEP two classes it was wrongly hiding: payments for enrolled programs and kid/family medical appointments. Corpus-verified against 315 real would-hide items (2026-08-04): floors exactly the intended 5-6, zero false re-admits. Sunset: permanent guard, does not retire — it's a correctness floor on the judge's model verdict, the same category as the existing fulfill/actionable/participant floors it was built to match.
- `AUTOFIX_TRUNCATION_HARD_ONLY` (default OFF; **set ON in Render** as of 2026-08-03) — narrows the digest autofix's truncation repair to hard evidence only (trailing dash / unresolved fragment), after the looser "dangling word" rule was found amputating complete titles ("First art class" → "First art..."). Sunset: once ON 2 clean weeks with `[autofix]` truncation-repair logs showing no regressions, delete the flag and the old looser rule together — there's no scenario where the old rule is preferable.
- `RETRO_REPLAY_ENABLED` (default OFF) — gates the read-only `/admin/retro-replay` report (shows which currently-hidden items current rules would now keep). No write path exists behind this flag by design. Sunset: this is a diagnostic tool the founder runs on demand, not a rollout flag — it doesn't need to retire, but if it goes unused for a quarter it's a candidate for deletion as dead admin surface.

**Flags shipped 2026-08-07 (nightly QA reporting path, both default OFF, read at call time, independent of each other):**
- `QA_SELFCHECK_REPORTING_FIX` (default OFF) — the nightly QA email could not tell "all checks pass" from "the check system is broken." Verified against the real 2026-08-06 send pulled from Resend: no "System self-checks" section at all, and it led with "Nothing needs you today... Everything looked right." The checks themselves run fine; all three holes are in the reporting path. **(a)** `web_server._regression_summary` returned `None` on any exception (Notion down, bad `NOTION_API_KEY`, API change), which coerced to "0 failing" and dropped the section — a total outage rendered as all-clear. It now always returns a dict carrying either the result or the reason it could not be produced, and that surfaces as its own loud line, a founder action item, and a reason to send on an otherwise clean night. **(b)** Only `c['title']` reached the summary, so a check dead since a schema rename (`no such column: x`) rendered identically to one that found 3 genuinely bad rows; per-check error + count now ride along and BROKEN reads differently from failing. **(c)** The 10-item slice had no "...and N more" line, so with 86 checks registered the 11th+ was invisible. OFF is byte-identical (`tests/test_qa_selfcheck_reporting.py` diffs the actual rendered body in both states across 8 summary shapes). **Safe to flip now, independently of the flag below.** Sunset: pure bug fix — once ON 2 clean weeks with the section rendering and matching `/admin/regression-checks`, delete the flag and both legacy branches in `digest_qa._selfcheck_section_lines`.
- `QA_QUIET_WINDOW_GUARD` (default OFF) — `/admin/qa/spot-check` refuses to grade outside **02:00–08:00 UTC** (minus 07:15–07:50, the in-process SQLite backup at `web_server.py:1098-1104`), returning a 200 skip that `cron_digest_qa.py` turns into exit 1 so the Render cron goes red. `&force=1` bypasses for on-demand runs and logs loudly. The band was **measured 2026-08-07** by converting every active user's `digest_time` through their own timezone to UTC (23:00 UTC 20 users, 11:00 UTC 26, 12:00 5, 14:00 5, 10:00 2, one each at 00/01/09/13/16/21) — the 01:00–10:00 asserted in the comment at `weekly_number.py:1133-1135` is wrong at **both** ends. Built in the endpoint, not `render.yaml`, because the 2026-07-29 move to the quiet window was written into the yaml and never took effect. **DO NOT FLIP until the Render cron schedule is hand-edited off `45 23 * * *`** — the guard would refuse every nightly run, and since `run_digest_qa` is already silent on clean nights the founder cannot tell an absent QA email from a clean one. **Flip order: hand-edit the schedule to `15 2 * * *` (02:15 UTC), watch one real run land, then set the flag.** The target is the BOTTOM of the band on purpose: it is clear of every other cron (LUP 03:00, sender-bindings + marketing-learn 04:00, weekly-number Monday 05:30–07:00, DB backup 07:30), leaves the overnight fixer ~8.5h before `morning_report`'s 10:45 UTC send instead of ~4.5h, and leaves ~6.75h of spill headroom because `quiet_window_state` is a start check with no deadline. Sunset: retire when eval moves off the web worker (convergence plan B7); the guard, the flag and `quiet_window_state` delete together.

**Flags shipped 2026-08-09 (attribution overrides, all default OFF, read at call time). FLIP ORDER IS A SAFETY PROPERTY — 1, then 2, then 3:**
- **1.** `DEDUP_SCOPE_ASYMMETRY_GUARD` (default OFF) — the one UNRECOVERABLE loss path in `add_action_item`'s kid-scope dedup, and the reason the other two cannot flip first. `database._kid_scope_set` returns the EMPTY set for a generic label (blank / Family / Unknown / Both), and every stage's cross-kid guard reads `if _new_set and _row_set and _new_set.isdisjoint(_row_set): continue` — so with an empty incoming scope that guard **cannot fire**, and an unattributed row folds into any same-task/same-date twin. The fold returns the EXISTING id, so the incoming row is never stored. When the existing row is **dismissed** that is terminal: `_maybe_resurrect_hidden_row` no-ops on `dismissed_at` and the Hidden-footer query filters `dismissed_at IS NULL`. Never stored, never hidden, never in the footer, never rendered — the cardinal-sin class (`north-star-never-filter-plausible-kid-content`). ON skips the fold when all three hold: incoming scope empty, existing scope named, existing row dismissed. Both-generic still folds (the genuine reminder-spam re-arrival), kid-named into kid-named is untouched, a visible row still absorbs the re-arrival, and stage 1 (same source email) is not involved. All three stages in **both** backends via one shared predicate `database._dedup_scope_asymmetry_blocks`, which `database_pg` imports by name rather than re-implementing (measurement-parity rule; the test asserts import identity). Trades a possible duplicate to-do for a possible disappearance. Sunset: pure correctness floor — retire (make unconditional, delete the flag) once ON two clean weeks with no rise in duplicate-to-do reports. See `tests/test_dedup_scope_asymmetry.py`.
- **2.** `SHARED_PROGRAM_CONTEXT` (default OFF, prompt-only) — the child profiles block emitted school, class, keywords, activities, allergies and (age-bound ON) grades, and **never** emitted `children.camp` or the inbox-detected programs, so the model could not fan an all-campers email out to every attending kid: it was never told who attends what. ON adds (a) a per-kid `camp/programs:` part read from the derived `children.camp` column — a HARD per-kid claim, so it comes only from what the PARENT typed; (b) a household-level roster from `detected_camps`, which is the only camp source with real coverage (measured in prod 2026-08-09: **190 active rows across 50 users**, against only **26 of 131** `children` rows with a typed camp) but is per-USER, not per-KID — it knows the family has Camp Birchwood and cannot say which child goes, so the prompt line says exactly that and forbids it from deciding a child on its own (feeding inferred data into attribution is the same failure shape as the sender-binding dry run that would have bound a mother's work correspondent to her 10-year-old); and (c) one shared-programme fan-out sentence appended to the **existing single** `lines.append` inside the `ACTIVITY_ROUTING_AGE_BOUND` ON branch, so the OFF prompt stays byte-identical and the ON diff touches nothing but ACTIVITY ROUTING lines. Flipped **before** the gate on purpose: it shrinks the abstained population the gate then acts on. Sunset: retire once ON two clean weeks with the bench's `shared_camp_all_campers_control` green and no rise in multi-kid over-attribution on `/admin/digest-audit`, then fold both rosters and the sentence into the unconditional prompt.
- **3.** `PROMOTION_RESPECTS_ABSTENTION` (default OFF) — three promotion enforcers in `claude_parser` (`_enforce_school_promotion`, `_enforce_sender_history_routing`, `_enforce_activity_routing`) promote a generic-attribution item to a specific kid on a SINGLE keyword match with no age or audience check, unconditionally for 100% of users. Bench-proven smoking gun (2026-08-08): the raw model correctly returned Unknown for a "USTA 10 & Under tournament" on an 8th-grader and the override promoted it to that kid anyway. **The pipeline could not express the fix**, because it threw away whether the model spoke about attribution at all: two `setdefault('child', 'Unknown')` sites made "no child key" and "child: Unknown" byte-identical dicts, and all three enforcers read `''`, `None` and `'Unknown'` through the same branch. `claude_parser.stamp_attribution_provenance` restores that one bit in `_child_model_raw`, stamped at exactly three sites BEFORE any defaulting (including as the first statement of the batch stitch loop, ahead of the quoted-reply containment erase, so a safety blank is never recorded as the model's word). `attribution_rules.model_abstained` is the ONE shared gate, used by all four consumers (the three enforcers plus `apply_shared_camp_fanout`). `_enforce_title_name_routing` is deliberately **NOT** gated — a registered kid's own first name in the title is the highest-confidence signal in the file. The gate **fails open** on a missing marker, so the deterministic recovery producers (camp fallback, synthesis, theme-day, first-session, SMS) are untouched and the blast radius is exactly "items the model spoke about." Policy A (`{unknown, family, both}`) vs Policy B (`{unknown}` only) is **one module constant**, `attribution_rules.MODEL_ABSTENTION_POLICY`, deliberately not a second env var; **decide it on the shadow number, not on argument** — with the flag OFF the gate still evaluates and logs `[promotion-gate] … would_withhold=… by_source={…} by_model_value={…} promoted_total=…` once per parse run plus one `promotion_gate_shadow` quality event. Sunset: retire once ON two clean weeks with the bench green AND the harm channel flat (no rise in `family_noise` + `judge_relevance` hide volume on the consented accounts, no rise in the exact-twin dedup fold rate), then delete the flag AND the `('', 'family', 'unknown')` trigger triple in all three enforcers. See `tests/test_promotion_gate.py`, `tests/test_promotion_gate_off_identical.py`.

**Flag shipped 2026-08-11 (adult civic content, default OFF, read at call time):**
- `CIVIC_CONTENT_FILTER` (default OFF) — adult civic / electoral content in a kid digest. Anchor: a town newsletter minted "If interested in running for City Council as a non-incumbent, submit candidate nomination paperwork before the extended deadline" as a dated personal to-do on `lcfreeman@gmail.com`, and the right-moment SMS layer queued it as a text due tomorrow. **Not the same question as `COMMUNITY_NEWS_DEADLINE_GUARD`** (built 2026-08-08 for this same account): that guard asks "is this deadline real" and answers by nulling the DATE and KEEPING the item, which is right for a school musical audition and wrong for candidate filing paperwork — that is not a family opportunity with a bad date, it is not family content. Different question, own module (`civic_content.py`), so neither answer has to be bent to cover the other's case. ON = the digest pipeline pass (`main.py`, B4.6, mirrors the B4 membership-org block) hides matches RECOVERABLY (reason `adult_civic` → Hidden footer, one tap back); OFF = it logs `[civic-content] SHADOW …` and hides nothing. **The second half of the test is the one that matters:** matching municipal vocabulary is easy, and a blunt matcher eats a mock election, a student-council race or a school-board item (north star: her kid's own school in the hidden list is a blocking defect, not a precision tradeoff). So a row is flagged only when it matches adult-civic vocabulary AND has no kid hook AND misses the explicit school-civics exemption. The kid-hook test is deliberately **NOT** `membership_org_filter.has_child_specific_hook`, which keeps anything containing "meeting", "register" or "sign up" — sound for a synagogue newsletter, useless here, since "register to vote" and "council meeting" ARE the civic vocabulary (pinned in `tests/test_civic_content.py`). Retroactive cleanup is separate and needs no flag: `/admin/civic-sweep?key=...` is dry-run by default and prints every row with its owner, `&execute=1` hides them, `&user=` and `&days=` narrow it. Sunset: retire (make unconditional, delete the flag) once ON two clean weeks with no civic row recovered from a Hidden footer — a parent tapping "add it back" means the class is wrong, not the flag.

**Flag shipped 2026-08-13 (clue attribution, default OFF, read at call time):**
- `CLUE_ATTRIBUTION_ENABLED` (default OFF) — last persist-time writer of a kid pill. Unique breadcrumbs only: the item's own headline names 2+ registered kids (Meg Sawyer: "Register Charlie and/or Louie" labelled Eddie → Charlie,Louie, wrong sibling replaced not kept), or a grade band in this email that fits exactly one registered kid (Google picnic: "Dear Pre-K and Kindergarten Families" → Lucie, not Jack in 1st), or a prior quote from this same full sender address (teacher memory). Shared school domain is not a unique clue. **No unique clue → blank** (promoter-guessed sibling included). A parser-asserted genuine Family stays. Decision persists as `door_kid_source` (Alembic 0031; not `kid_resolution_source`). Render and SMS honor a door-blank: no Family pill, no enrollment fill. Parser never calls it when OFF (byte-identical). Retro drawers: `/admin/clue-cleanup?key=...&user=both` (dry default, `&execute=1` reattributes / Hidden-footer catalog rows for Meg+Becky only / unlabels GYFL-on-Millie). Fencing unlabeled rows are not touched. Not a new scanner tier. Sunset: retire once ON two clean weeks on Meg + Becky with no rise in unlabeled real-kid rows, then this is the only persist-time kid writer and `TITLE_ROSTER_CONTRADICTION` is already a no-op alias while the door is on. See `clue_attribution.py`, `docs/PIPELINE_PRECEDENCE.md`, and `tests/test_clue_attribution.py`.

**Flag shipped 2026-08-13 (context bullets, default OFF, read at call time):**
- `CONTEXT_BULLETS_ENABLED` (default OFF) — the why / description line we already show, split into the facts that were already in it (when / where / who). Gold: Welcome Picnic → "Tuesday September 8 5-6:30pm", "Sheep Meadow", "Pre-K and Kindergarten families", and "Possibly for: Lucie" only when the pill is blank and the grade band uniquely names one roster kid. Not a new surface. Not a scanner tier. CAMP_LOGISTICS_BULLETS stays the camp-wall fallback. OFF = paragraph, byte-identical. Sunset: retire once ON two clean weeks with picnic-class rows showing those facts and no rise in a wrong "Possibly for", then this is the default path. See `context_bullets.py` and `tests/test_context_bullets.py`.

**Flag shipped 2026-08-13 (CRM onboarding + catch-up, default OFF, read at call time):**
- `CRM_ONBOARDING_LIFECYCLE_ENABLED` (default OFF) — founder-approved Emails 1–5 (welcome / first briefing / texting / household / checkup) and 10–12 (incomplete signup). Module `lifecycle.py`. **Exempt from `CRM_EMAILS_PAUSED`.** Email 1 fires at `/onboard/plan`; 2–5 and 10–12 are hourly. When ON, the old 24h incomplete-onboarding rescue is skipped (Email 12 replaces it) and `SIGNUP_CONFIRMATION_EMAIL` is skipped (Email 1 is the welcome). New customers get `users.onboarding_completed_at`; old customers stay NULL so they cannot fall into 2–5. **Do not unpause nurture. Do not send catch-up.** Rollback = unset. Sunset: retire once ON two clean weeks with no duplicate welcomes and a recorded catch-up decision. See `docs/handoffs/CRM_ONBOARDING_LIFECYCLE_IMPL_2026-08-13.md`.
- `CRM_CATCHUP_EMAIL_ENABLED` (default OFF, chained to `CRM_ONBOARDING_LIFECYCLE_ENABLED`) — Email 6 actually sends. Sends only **Monday–Friday 10:00–11:59 local** in `users.timezone` (hourly job; a miss waits). Signed Unsubscribe footer + `List-Unsubscribe` header. Skips `email_unsubscribed_at`. While this is off, the hourly job logs `[lifecycle-catchup] DRY_RUN n=…` and sends nothing. Sunset: delete after the one restart-day send, or keep as a permanent never-catch-up kill switch.

**Flag shipped 2026-08-13 (CRM money-protection, default OFF, read at call time):**
- `CRM_MONEY_PROTECTION_ENABLED` (default OFF) — founder-approved Emails 7–9 (3-email Gmail reconnect), 14–15 (trial conversion), 21–24 (failed card + cancel). Module `lifecycle.py`. **Exempt from `CRM_EMAILS_PAUSED`.** Billing/trial still send while Gmail is disconnected; onboarding/retention stay suppressed (those senders are not in this module). When ON, the one-email reconnect (`REAUTH_RESCUE_ENABLED`) and the old 4-day/1-day trial-ending path are skipped in favor of this sequence. Email 14 is 7 days before `users.trial_ends_at` and only if there is no `stripe_subscription_id`; amount is Stripe list price from `STRIPE_PRICE_ID`, never a hardcoded $240 — unreadable price skips the send. Email 15 is 1 day before, card-on-file only, real charge label required, stamps `trial_ending_courtesy_sent_at` so it cannot be read as entitlement-warning evidence. Payment 21/23 fire from `invoice.payment_failed` (23 when `next_payment_attempt` is null); 22 is +3 days from an hourly sweep if the episode is still open; `invoice.paid` clears the episode. Cancel 24 fires from `customer.subscription.deleted` **before** household deactivate. Unique send log `lifecycle_sends`. **Do not flip until Stripe Customer emails for failed payment / receipt / cancel are inventoried** — Emails 20–23 likely duplicate Stripe's own dunning. **Do not send catch-up. Do not unpause nurture.** Rollback = unset. Sunset: retire (make this the only path, delete the one-email reconnect send) once ON two clean weeks with no duplicate sends and a recorded Stripe-dunning ownership decision. See `docs/handoffs/CRM_MONEY_PROTECTION_IMPL_2026-08-13.md` and `tests/test_lifecycle_money_protection.py`.

**Flags shipped 2026-08-14 (Digest 2.0 cutover, both default OFF, read at call time, independent):**
- `ONESHOT_DIGEST_ENABLED` (default OFF) — the LIVE 2.0 engine in `run_digest_for_user` for `oneshot_digest.LIVE_ALLOWLIST` (founder + Jordan, Becky, Samantha, Lauren, plus Frances, Andrea, Betty, Meg as of 2026-08-16). Skips parser / promoters / B4.x. Fail-closed on the brief call. Packed briefings re-render at 30 days (`ONESHOT_WHALE_HORIZON_DAYS`); typical stays 60. `ONESHOT_DIGEST_ACCOUNTS` may only narrow the allowlist. Gather OCRs Paperless Post card jpegs when the email text has no date (`invite_card.py`). Rollback = unset. Sunset: retire when 2.0 is the only path. See `docs/DIGEST_THAT_WORKS_2026-08-14.md`.
- `ONESHOT_FIRST_LETTER_MAY1` (default OFF, 2026-08-24) — a family's **first** 2.0 letter looks at mail back to May 1 (120-day floor) and that lookback is **in the letter**, not a background job for tomorrow. Daily letters stay the short window once Remember already holds those spring rows. If they listed a school and that first letter still has no school item, look back again (Sept 1, then May 1 if still nothing). A live first letter takes the lookback lock before gathering and drops it if the letter does not save, so a failed first letter retries May 1 tomorrow and two jobs cannot both persist spring rows. Dual-trial `persist=False` never spends it. Does not flip everyone. Does not turn the daily auto-move back on. 1.0 named-kid copy-back stays. Rollback = unset. Sunset: retire once ON two clean founder weeks, then this is the only first-send path. See `tests/test_first_letter_may1.py`.
- `ONESHOT_XAI_ENABLED` (default OFF, 2026-08-22) — Digest 2.0 talks to Grok (`grok-4.6` via the Anthropic SDK at `https://api.x.ai`) instead of Claude. **2.0 only.** Parser / scanner / judge stay on Anthropic. Needs `XAI_API_KEY`. OFF = Claude path. Do not flip in Render until the founder has seen the 3× keep/junk comparisons (`scripts/compare_oneshot_xai.py`) for Alix **and** a second family. When ON, the same-vendor check is skipped (Grok does not grade Grok). Claude Check is a separate flag. Paid-quality floors run even with this flag off: unique-grade kid pill (including a wrong sibling), implied RSVP date, trailing register-if-you-have-not, other-family namings. Rollback = unset. Sunset: retire when 2.0+Grok is the only path, or Anthropic is restored and a winner is picked. See `llm_client.py`, `oneshot_xai_compare.py`, `tests/test_oneshot_paid_floors.py`.
- `ONESHOT_CLAUDE_CHECK` (default OFF, 2026-08-25) — Claude grades the Grok morning letter and may hide recoverably (Hidden footer, one tap back). Wrong kid blanks the name tag; it does not delete the row. Stored homework stays on the floor. **Every 2.0 family** when the flag is on (founder 2026-08-25: not the named morning list). `ONESHOT_CLAUDE_CHECK_ACCOUNTS`, if set, is the only list (narrow rollback). Writer stays Grok. Fail-open if Anthropic is down — the letter still sends. First two letters use this same checker. Rollback = unset. Sunset: retire when Check is the only path, or keep as a never-check kill switch. See `llm_client.make_check_client`, `tests/test_claude_check.py`.
- `CHECK_VENDOR` (three-state string, 2026-08-26; unset = ChatGPT whenever `OPENAI_API_KEY` exists, else Claude) — **who reads a letter back before it sends.** The standing rule generalised: the writer's vendor is never the checker's vendor (Grok must not grade Grok; Claude must not grade Claude). Values `openai` / `anthropic` / `off`; `off` means nobody re-reads and every letter ships unchecked. The OpenAI model is `CHECK_OPENAI_MODEL`, default **`gpt-5.6-sol`** (founder 2026-08-26: "use Sol the first couple of days"). Checker only — the writer, the 1.0 parser, the scanner and the judge are untouched. `llm_client._OpenAICheckClient` wraps the OpenAI SDK in Anthropic's `.messages.create` shape so `run_check` has no vendor branch; reasoning models get a bigger token floor (thinking is spent out of the same budget) and no `temperature`. Fail-open as before — a dead checker never blocks a send — but never silent: the outage is recorded in plain English, so no-credit reads as "the ChatGPT account has no credit," not a stack trace, and the dress rehearsal leads with "nobody double-checked these letters." **Built 2026-08-26 because the Anthropic organisation was disabled and every letter had been shipping unread.** Registered `enum` on `/admin/flags`. SUNSET: retire once one checker has been clean for two weeks and the losing branch is deleted, or keep as the vendor switch for the next time an account goes dark. See `llm_client.check_vendor`, `tests/test_openai_check.py`.
- `ONESHOT_FAILCLOSED_ALERTS` (default OFF, 2026-08-24) — founder email when a 2.0 letter cannot be written. OFF = log only (the family still gets nothing that morning). Also mutes the watchdog "retry also stuck" mail. Set to `1` to restore the alarm. The Anthropic docs link in the timeout text is the SDK, not Claude still writing the letter. SUNSET: keep as a never-send kill switch, or delete once the morning scoreboard is the only alarm. See `tests/test_oneshot_failclosed_alerts.py`.
- `ONESHOT_SHADOW_ENABLED` (default OFF, **not** chained to live) — after a friendly's real pipeline digest sends **or** when `DIGESTS_PAUSED` skips that send, spawn a 2.0 copy emailed ONLY to `NOTIFY_EMAIL` / `alixgrosbard@gmail.com`. Subject `[2.0 shadow — localpart] …`. Persist nothing to their tables. Disk backup + admin viewer `/admin/oneshot-shadows` (list / view / `&execute=1` run). Allowlist is the live friendlies (kept for live-off rollback). `ONESHOT_SHADOW_ACCOUNTS` may only narrow it. Leave live off until the founder says go. Sunset: delete after friendlies cut over, or keep as a never-shadow kill switch. See `tests/test_oneshot_cutover.py`.
- `ONESHOT_QA_REPORT_ENABLED` (default OFF) — one daily Digest 2.0 scoreboard to the founder (`oneshot_qa.py`). Who sent, who is still waiting on their time, who needs a tap. Auto-hid junk is a count, not a to-do. Does **not** dump the nightly spot-check or `docs/qa/NEEDS_FOUNDER.md`. Digest 2.0 never parks for duplicates / a slightly fat letter / the old waiting room (Betty 2026-08-17) — even with `AI_REVIEW_REPLACES_HOLD` off. A truly broken letter (empty, clipped, truncated hero) still holds and shows as NEEDS YOU with a send-it link. Preview: `/admin/oneshot-qa`. Scheduled 12:15 UTC (after the 7am ET wave). Rollback = unset. Sunset: retire when 2.0 is the only path and this is the morning email, or keep as a never-send kill switch. See `tests/test_oneshot_qa.py`.
- `ONESHOT_FLEET_ENABLED` (default OFF, chained to `ONESHOT_DIGEST_ENABLED`) — 2.0 for every active family except anyone parked (`users.oneshot_blocked_at`). Daily waves are the 2-week path; do not flip this to skip the grade. Park still wins. Rollback = unset. Sunset: delete when 2.0 is the only path. See `oneshot_cutover.py`.
- `ONESHOT_NEW_SIGNUPS_ENABLED` (kill switch, unset = ON, chained to live) — first digest dual-renders 1.0 and 2.0 on the same mail; the family starts on 2.0 unless 1.0 is clearly better (dropped a real kid item, crashed, or a junk pile). The letter that ships is the 2.0 we already graded (`parsed=` into the live send) — not a second model call on a different inbox slice. Set to `0` to leave new families on 1.0 until a daily wave picks them up. Sunset: redundant once fleet is on.
- `ONESHOT_CUTOVER_WAVES_ENABLED` (kill switch, unset = ON, chained to live) — daily 05:00 UTC grade-then-promote, sized to finish by 2 September 2026 (`ceil(remaining / days_left)`, cap 12). A hold/fail is skipped for 2 days so one stuck family cannot freeze the line. 2.0 must be at least as good as 1.0 or they stay on 1.0. Leftover 1.0 to-dos (open-the-invite, cancel-fee boilerplate, undated dump past the 7am cap of 5) are not a miss; still-true named-kid dates ride Coming Up from the store. A missing stored-window read is `inconclusive` (no move), not a pass. Halt (persisted) only if ≥40% of a wave of 3+ had a *broken* 2.0 letter (crash / empty / systemic) — leftover-todo fails do not freeze everyone. A halt from an older grader (`GRADER_VERSION`) clears itself. Quiet-window slot so it does not share the 11:00–14:00 UTC send pile. Plain-language founder email every day until the list is empty. Set to `0` to stop the overnight move. Admin: `/admin/oneshot-cutover` (`&unhalt=1&execute=1`). SQLite owns `oneshot_cutover_state` / `oneshot_cutover_grades`; Alembic 0036 mirrors both into Postgres (dual-write still dark). Sunset: delete after fleet, or keep as a never-auto-promote kill switch. See `tests/test_oneshot_fleet.py`.
- `FOUNDER_CHECKIN_ENABLED` (default OFF) — Alix's digest-1 and digest-5 notes for **new** customers (`onboarding_completed_at` set). **Exempt from `CRM_EMAILS_PAUSED`.** Does **not** send to 2.0 `LIVE_ALLOWLIST` friends (founder 2026-08-15: they've been members for months; "thanks for trying it out" is the wrong letter). +2h after digest 1 and after digest 5. From `Alix at DailyNest`, Reply-To `hi@dailynest.io`. Copy never says she read the briefing. When the check-in applies, CRM Email 2 (buttons) waits +26h after the first digest instead of +2h so they never share a morning; CRM Email 5 checkup waits 48h if digest-5 just sent. No catch-up to old customers. Preview: `/admin/preview-founder-checkin`. Rollback = unset. Sunset: retire once this is the only first-week human path, or keep as a never-send kill switch. See `tests/test_founder_checkin.py`.

**Flag shipped 2026-08-15 (check rubric, default OFF, read at call time). Found while reviewing PR 26:**
- `CHECK_RUBRIC_ENABLED` (default OFF) — `oneshot_digest.run_check` asked one subjective question ("flag any line a parent would object to") and **every finding meant HIDE**: `_title_is_flagged` filtered flagged rows out of the render and `persist_parsed` marked them hidden. So when the check correctly spotted a **wrong kid**, the system's response was to DELETE a real kid's event — the cardinal sin (`north-star-never-filter-plausible-kid-content`) firing on the most common failure class. ON: named classes each carry their own ACTION, and every action has a precedent here — wrong_kid **relabels** (blanks the pill, never guesses, row always survives; `clue_attribution` door-blank), duplicate **folds** (the twin routes to the Hidden footer and a survivor always remains — a fold that would remove the last copy is refused and logged), marketing/adult/civic/stale **hide** recoverably, date_suspect **undates** (keeps the row, drops the date; `COMMUNITY_NEWS_DEADLINE_GUARD`), systemic **holds**. The roster carries grade + school, because names alone cannot answer "wrong kid" (a grade mismatch is the B-9 anchor case). **Hides and folds resolve to a specific ROW by index**, not by title — twins share a title by definition, so a title-matched hide would remove both copies and the event would vanish; legacy flags with no `action` keep the old title match and still hide. An unrecognised class is report-only and changes nothing, but a briefing whose findings are all unclassifiable does not read as `clean`. OFF = the original prompt and shape, byte-identical. Sunset: retire once ON 2 clean weeks with no rise in Hidden-footer recoveries, then delete the pre-rubric prompt branch.

*Dropped from PR 26 after Cursor's review of `a8b52c8` (both need a respec, not a patch): `SEND_HOLD_CHECK_GATE` read `_check_flags`, which only the 2.0 engine populates — on a 1.0 digest that is empty, verdicts `clean`, and the gate would have silently disabled send-hold fleet-wide. `SEND_HOLD_ESCALATION_LADDER` keyed on `check_verdict`/`check_attempts`, columns `held_digests` does not have, so `machine_can_act` was permanently True, the founder was never emailed, and it also skipped the roster — reinstating the exact silent-park defect PR 26 exists to fix.*

**Flag shipped 2026-08-16 (AI reviews every digest, default OFF, read at call time). The respec of PR 26's dropped `SEND_HOLD_CHECK_GATE`, hardened by a Claude review of PR 39 (1 blocker + 2 majors fixed pre-merge):**
- `AI_REVIEW_REPLACES_HOLD` (default OFF) — founder 2026-08-16, restated the same day: "I don't review. Cut holds from the process." Look AND fix: numbered inventory so the helper can **hide #7** (duplicate newsletter, fake to-do); a second hide of the same title in one run is refused so the last copy stays. A calm opening over due-today money is **stripped and sent** (Betty floor). When ON, `digest_sender` skips the `SEND_HOLD_FOR_REVIEW` waiting room entirely — no marker required, no doorbell, leftover findings consumed quietly (including a leftover HOLD or a failed lede strip). A hold used to wait 45 minutes and ship the same letter. Look-and-fix still runs. Duplicate-row and slightly-fat safety-gate findings (`title_explosion` / `title_repeat` / `size_warn`) SEND instead of holding (Betty 2026-08-17). A truly broken letter (clipped, truncated hero, empty) still holds. Flag OFF = the old waiting room for 1.0. Digest 2.0 live-path accounts skip the waiting room and Betty-class holds even with this flag off. Rollback = unset. Sunset: retire with `SEND_HOLD_FOR_REVIEW` and the manual-review runbook when the 2.0 cutover makes the one-shot check the only review path. Companion env `PRESEND_REVIEW_MODEL` (default `claude-sonnet-4-6`; set `claude-opus-4-7` for Chief-of-Staff-grade review). Registered in `/admin/flags` CHAINED to `FIRST_DIGEST_AI_AUTOFIX_ENABLED`. See `tests/test_ai_review_replaces_hold.py`.

**Flags shipped 2026-08-15 (conflict heads-up + school calendar spine, both default OFF, Digest 2.0 only, founder-only frozenset `alixgrosbard@gmail.com`; env `CONFLICT_HEADSUP_ACCOUNTS` / `SCHOOL_CALENDAR_ACCOUNTS` may only narrow):**
- `CONFLICT_HEADSUP_ENABLED` (default OFF) — the model reports genuine time overlaps in a top-level `conflicts` array; the renderer shows one pullquote above Today. Code never injects a missed overlap (telemetry only via `conflict_heads_up.find_time_overlaps`). OFF = byte-identical. Rollback = unset. Sunset: ON 2 clean weeks with no false positive the founder objects to, then fold the prompt rule into the unconditional prompt and delete the flag. See `docs/SPEC_CONFLICTS_AND_CALENDAR_2026-08-15.md` and `tests/test_conflict_headsup.py`.
- `SCHOOL_CALENDAR_SPINE` (default OFF) — published school closures ride the 2.0 Remember block (60 days) so Coming Up can give **30-day notice** for childcare planning. School-scoped shared rows (`school_calendars` / `school_calendar_events`, Alembic 0032). Coverage ledger: `/admin/school-calendar/coverage`. Set ICS: `/admin/school-calendar/set`. Set published dates: `/admin/school-calendar/set-dates?preset=ecfs-2026-27`. **ECFS public `?ical=1` is the WordPress events feed, not academic closures** — seed closures via the short-calendar preset (`source='web'`), not that ICS. Discover order: email ICS/webcal + one-hop HTML "click here" (`source='email_link'`), then site-probe, then calendar PDFs / published HTML (never auto-applied). Concierge seeds live in `SCHOOL_CALENDAR_PAGES`. Gap C PDF ingest still reuses `link_fetcher`. Gap D: once-per-user-per-school assurance line, then silent unless a date was added/removed/moved; no calendar → renders nothing. OFF = byte-identical. Rollback = unset. Sunset: D retires when coverage is universal (revisit at fleet). C does not retire. Flag widens to friendlies after 2 clean founder weeks, fleet once the coverage ledger is green; flag retires when calendar setup is a real onboarding surface. See `tests/test_school_calendar.py`.
- `SCHOOL_CALENDAR_ASSURANCE` (default OFF, **not** chained to SPINE) — the Gap D intro sentence ("We've got X's calendar…"). Dates can still flow in Remember / Coming Up while this is off. The intro is skipped and **must not stamp** `school_calendar_announcements` while held — stamping spends the one-time line forever. Preview: `/admin/oneshot-preview?user=…&assurance=1` (optional `&today=YYYY-MM-DD`; never stamps). Live also waits until a stored first-day date is today or past (NOW-only; no first-day row → no live sentence). Rollback = unset. Sunset: flip ON when the founder wants the intro in mail; delete once that is the default. See `tests/test_school_calendar.py`.

**Flag shipped 2026-08-16 (adaptive Coming Up, default OFF, Digest 2.0 only, founder-first, read at call time):**
- `ADAPTIVE_COMING_UP_ENABLED` (default OFF) — Coming Up: typical stays 60, look further if quiet, tier-1 trim on a whale. Built to the REVISED plan in `docs/plans/2026-08-16-adaptive-coming-up-plan.md` (PR #41) — the originally-signed 30-day base was CUT in review: a 2.0 whale clips because of today + this week (which adaptive never drops), so a shorter horizon cannot fix the clip and only deletes Mason's Multi-Sport at day 31, the exact defect 2.0 was raised to 60 for. Founder-first: `oneshot_digest.ADAPTIVE_COMING_UP_ALLOWLIST` (founder only), env `ADAPTIVE_COMING_UP_ACCOUNTS` may only narrow; also gated on `_is_oneshot_render()`, so 1.0 customers never touch it. ON: **(1)** typical briefing = today's 2.0, horizon 60, one render pass, byte-identical; **(2)** quiet (raw HTML < `ADAPTIVE_QUIET_MAX_BYTES` 40,000 — bytes only, no row-count gate) re-renders once at 90; a walk that would exceed `HARD_FIT_CEILING` peels its own 61-90d rows farthest-first, so the 0-60 set from the first pass ALWAYS survives (superset invariant) and a still-over walk is discarded outright (ledgers restored); **(3)** whale (raw HTML > `HARD_FIT_CEILING` 71,608 — NOT 1.0's softer `FINAL_BYTE_BUDGET`, which would hide Mason on a digest that is not clipping) runs **tier 1 only** of the existing never-clip ladder (`_v2_enforce_final_byte_budget(max_tier=1)`: farthest Looking-Ahead rows beyond today+14d, camp reserve kept, honest `dn-final-trim` signpost, published school-calendar structure days exempt via `_v2_school_calendar_protected_dates`); tiers 2–5 stay skipped on 2.0 (tier 3 ate Jordan's after-school); still over = ship oversized, same as 2.0 today. Remember candidates widen to 90d ONLY when the 0-60 store is thin (< `ADAPTIVE_THIN_STORE_EVENTS` 10 stored events; `get_week_ahead_events(horizon_days=90)`, param on both DB backends, default window unchanged); conserve is NOT widened. Two hide-invariants are pinned by test: the 90-walk is a superset of the 60-render, and a deliberately trimmed pile never `unfolded_source`-holds the send (`_v2_final_trim_dates` → gate exemption (e)). **Unflagged and riding with this ship (plan PR (a)): the pre-send safety gate is told the cutoff the render actually used** — `_v2_bucket_items` stamps `_render_horizon_days` (30 for 1.0, 60 for 2.0, 90 on a taken walk) and `_v2_gate_horizon_days` feeds it to `evaluate_and_act`, closing the standing bug where 2.0 rendered 60 days while the gate was told 30 (gate metadata, not email bytes; watch the first 2.0 mornings for extra parks — a day-45 pile that failed to render for a non-horizon reason was wrongly excused before and is a real hold now). OFF = byte-identical. Rollback = unset. Sunset: retire once ON two clean founder weeks with no "where did soccer go" reports, then widen off the founder frozenset, then make this the only 2.0 path. See `tests/test_coming_up_adaptive.py`.

**Flags shipped 2026-08-21 (worth-$240 opener, both default OFF, Digest 2.0 only, Alix + Jordan + Becky + Lauren):**
- `ONE_THING_ENABLED` (default OFF) — one grounded sentence under the fixed "Your daily briefing." hero: *One thing today: Sign Lucie's field-trip form.* (founder 2026-08-21 cut the long "If you only do one thing today:" preamble — lead with the thing). A morning with nothing due still gets the one thing, pointed at the next real day (*One thing Thursday: Submit physical.* / *One thing tomorrow: …* / *One thing coming Sep 10: …*). Never "nothing needs you." Code picks from rows that will render (today action wins; a watch-for loses to a real form). Never a quiet/relax line over a today deadline (Betty floor). Newsletter wrappers are not a thing to do. A partly-confused row keeps its real half: *Confirm Camp Ramapo is in session today and tip camp staff* → *Tip camp staff* (Alix 2026-08-21: the confirm half was the letter arguing with itself; the tip is the important action — `digest_worth.salvage_confused_title`, removal-only, never invents words). An all-confused row is skipped. Founder asked to test with herself and a friendly or two: `digest_worth.TEST_ALLOWLIST` is Alix + Jordan + Becky + Lauren; env `ONE_THING_ACCOUNTS` may only narrow. 2.0 only (`_is_oneshot_render`). OFF = the empty 2.0 narrative, byte-identical. Rollback = unset. Sunset: retire once ON two clean test weeks with no wrong one-thing, then widen off the frozenset, then make this the 2.0 opener. See `tests/test_digest_worth.py`.
- `RECEIPT_LINE_ENABLED` (default OFF) — *We read 47 emails. 4 need you.* N is emails the 2.0 engine actually read; M is visible to-dos. Same allowlist / narrow-only env `RECEIPT_LINE_ACCOUNTS`. Independent of the one thing so this can go wider first. Quiet days print the count only (no stacked "nothing needs you"). Zero emails omits the line. OFF = the existing quiet-only proof line, byte-identical. Sunset: same as above, or keep as a never-show kill switch.

**Flag shipped 2026-08-24 (two-rules prompt experiment, default OFF, founder-only, read at call time):**
- `ONESHOT_PROMPT_VARIANT` (default unset = the current 2.0 writer prompt, byte-identical) — founder 2026-08-24: "we can leave blank unless we know" (deduction from a stated grade/age matching exactly one roster kid is fine, forcing is not), "that baby class should've never been in at all" (a stated band fitting NO roster kid = out of the letter entirely), and "agree on fewer rules — run some tests on variations with my account tonight." Set to `slim` (the rulebook rewritten at half size, her two rules first) or `rules_first` (current prompt + the two rules inserted on top) for accounts in `oneshot_prompt_variants.PROMPT_VARIANT_ALLOWLIST` (founder only); `ONESHOT_PROMPT_VARIANT_ACCOUNTS` may only narrow. Applies at `build_oneshot_prompt`'s tail, so all three writer call sites (daily brief, memory brief, May-1 deep-scan chunks) follow it; fail-open to the current prompt. Benched 2026-08-24 on the founder's real 2-day window (52 emails, 44 must-stay-out incl. planted baby-months + PSAT canaries, 5 must-be-in with known kids) x 2 runs per variant via `scripts/oneshot_prompt_bench.py`: junk 0/44 leaked on every run of every variant, every kid deduction right (2nd-grade→Jack, Pre-K→Lucie, all-families→Family), slim = the 60-line rulebook at half the tokens; the only wobble (a friend's forwarded camp email) flipped run-to-run on all variants equally. Rollback = unset. SUNSET: after two clean founder weeks on `slim`, widen the allowlist to the 2.0 fleet; once fleet-clean, make slim the only prompt and delete the flag, the old rule block, and the dispatch. See `oneshot_prompt_variants.py`, `tests/test_prompt_variants.py`.

**Flag flipped 2026-08-25 (partner unsubscribe, kill switch, unset = ON):**
- `RECIPIENT_UNSUBSCRIBE_ENABLED` (was default OFF; now unset = ON) — a co-parent's briefing footer gets their own stop link, not the account-holder page that said "This link didn't work." Jordan's partner (2026-08-25). Bare `/unsubscribe` also asks for the inbox and emails a working link, so already-sent letters work. Set to `0` to restore the old footer. Sunset: delete once this is the only footer, or keep as a never-rewrite kill switch.

**Flag shipped 2026-08-25 (Google Calendar guinea pig, kill switch, unset = ON, founder-only):**
- `CALENDAR_CONNECT_ENABLED` (kill switch, unset = ON) — extra Google ask so DailyNest can put events on **her** Google Calendar. Allowlisted to `alixgrosbard@gmail.com`. Connect Gmail `SCOPES` stay Gmail-only; new signups do not see Calendar. One-tap letter: `/admin/calendar-connect/send?key=…&email=alixgrosbard@gmail.com` (`&execute=1` to send). The Google screen may say the app is unverified until Calendar is approved — that screen is the test. Rollback = `0`. Sunset: delete once she picks “put it on Connect Gmail” vs keep a second tap, or if the Google screen is a no. See `calendar_connect.py` and `tests/test_calendar_connect.py`.

**Flags shipped 2026-08-26 (the eight nagging activity-coverage alerts, all default OFF, read at call time):**
- `COVERAGE_ACTIVITY_MATCH_FIX` (default OFF) — the coverage check can finally clear for an activity that is not a camp. `check_camp_coverage` filters candidate rows through `is_camp_candidate_event` first, which needs the text to say camp / sleepaway / counselor / bunk / theme day / session (nothing in prod passes it a `camp_sender_domains` list). So a typed "Milton Eagles Football", "Rockets Baseball" or "Robotics" has **no row that can ever match it** and its gap cannot close however correctly the pipeline behaves. Measured 2026-08-26: hand the check a perfect, correctly-attributed row for each of the eight flagged activities and **7 of 8 stay flagged**; only "Camp Cory" clears. ON, a non-camp activity is matched against every ingested row (distinctive-token overlap is already the guard that stops an unrelated event covering a camp it shares a word with), and its message stops asserting that no mail arrived — nothing in that module reads an inbox, so that was never something it could know, and it is the sentence that made eight alerts unactionable. **Rewording changes the finding's fingerprint, so those alerts restart at day one — run the sweep first, or set `COVERAGE_SWEEP_MIN_DAYS=0` for that run.** OFF is byte-identical. SUNSET: pure correctness fix. Once ON two clean weeks with non-camp activities clearing when their mail arrives, delete the flag and the camp-shape-only branch together. See `tests/test_coverage_sweep.py`.
- `FINDING_RESOLUTION_ENABLED` (default OFF) — a QA finding somebody has ANSWERED stops being reported. Two arms, one idea. `morning_report.split_repeat_offenders` retires a fingerprint carrying its own repair mark: `record_finding_repaired` had existed since 2026-07-29 and nothing read it, so the ONLY retirement was a positive fix signal anywhere on that CUSTOMER's account — which made "is this in the alarm section" a question about whether anyone happened to touch that customer. The 2026-08-26 report shows both halves: `mrsmaryayres`' "HPISD" and "Athletics" read `[FIXED since]` while `carissaohara`'s "Robotics" led the alarm list on its 9th day, same class of item. The other arm: `check_camp_coverage` honours a stored acknowledgement (`database.record_coverage_ack`, `digest_quality_events` kind `coverage_ack`, 120-day TTL, keyed by `digest_qa_checks.coverage_ack_key`) so a question someone answered drops out at source. A TTL, not forever — a family who signs up for a real provider next season must be able to trip it again. **`children.camp` is never touched:** the kid really does the thing. OFF: neither read happens, both surfaces byte-identical. SUNSET: retire once ON two clean weeks with the repeat-offender section showing only real unresolved work, then make both reads unconditional — a finding with no way to be answered is a defect, not a policy. See `tests/test_finding_resolution.py`.
- `COVERAGE_SWEEP_ENABLED` (default OFF) — the scheduled run of `coverage_sweep.py`, which establishes the TRUTH behind "we may be missing that provider's mail" by searching the family's OWN Gmail over a year. Four verdicts: `found_and_ingested` (we read it and got nothing out of it — EXECUTE clears those `processed_emails` rows so the next scan re-reads them), `found_and_dropped` (it arrived and the classifier said no — naming the sender is the fix, no rescan from here), `found_never_seen` (older than anything we scanned — a wide-window rescan is a separate job), `absent` (a year of that inbox has nothing — the alert is wrong). Relevance is strict because Gmail searched bodies too: EVERY distinctive word must appear, which keeps Delta Airlines out of a "Kappa Delta" answer, and the sender-domain arm needs every distinctive word too because one is exactly what makes `delta.com` look like a sorority. **Guard rails, because this shape of job took the site down on the morning of 2026-08-26** (one gunicorn worker, four threads, a per-family Gmail-and-model job during the 7am ET wave): one family at a time and never a thread fan-out, a Gmail-call cap (`COVERAGE_SWEEP_MAX_GMAIL_CALLS`, default 120) and a wall-clock bound (`COVERAGE_SWEEP_MAX_SECONDS`, default 300) both checked before EVERY call rather than once at the top, a refusal to start outside `digest_qa.quiet_window_state` (reused, not a second clock), and one sweep per day however often the 20-minute tick runs. `COVERAGE_SWEEP_RUN_NOW` is a free-text token on the `DRESS_REHEARSAL_RUN_NOW` idiom; it is PEEKED before the clock test and spent only after it passes, so a token set at noon fires overnight instead of being consumed by a run that never happened. `COVERAGE_SWEEP_ACCOUNTS` may only narrow. On-demand hatch `/admin/coverage-sweep` is NOT gated on this flag. SUNSET: this is remediation for one fortnight of alerts, not a standing job — delete it once the coverage check has run two clean weeks with no alert older than two days, because a permanent sweep would mean the check is still lying.
- `COVERAGE_SWEEP_EXECUTE` (default OFF) — the sweep may ACT. Exactly two writes: clear our read-receipts for mail we stored but got nothing out of (via the existing `forget_processed_email_ids`, scoped to that user and those message ids, never fleet-wide), and record "there is nothing in this inbox to find". Nothing is ever deleted and the parent's typed activity is never touched. OFF = it reports every verdict and every action it would take and changes nothing — that is the report to read first. **Deliberately NOT chained** to `COVERAGE_SWEEP_ENABLED`: the on-demand hatch honours this flag alone, so chaining would have `/admin/flags` report `effective: false` for a switch that still acts. SUNSET: dies with `COVERAGE_SWEEP_ENABLED`.

**Flags shipped 2026-08-26 (a letter killed by a restart, both default OFF, read at call time):**
- `DIGEST_RECOVERY_ENABLED` (default OFF) — a family who is past their send time with no briefing today gets one written and sent anyway (`digest_recovery.py`). Born 2026-08-26: three deploys landed at 11:05, 11:23 and 11:31 UTC, inside the 7am ET wave; each restart killed whatever letter was mid-flight; the founder's 11:00 job was orphaned, the watchdog took 29 minutes to notice, and the retry it spawned was killed 2.5 minutes later by the third deploy. **Nothing was left in a state anything watches** — the stale-job sweep only ever looks at rows still marked `running`, and both of hers were `failed`. She got no letter and nobody was told. The pass runs inside the EXISTING watchdog sweep (`web_server.run_watchdog_sweep`: the `dailynest-watchdog` cron every 10 min plus the in-process APScheduler backup every 5) and asks one question per NAMED family. `DIGEST_RECOVERY_ACCOUNTS` is a comma-separated list and is the entire blast radius — **empty recovers nobody and there is no fleet-wide setting**, because a recovery send is a real customer email. Safe to run over and over: before anything is dispatched it checks the flag, the named list, an intentional silence (account off, `DIGESTS_PAUSED`, vacation pause, stopped digests, dead Gmail token), a `digest_history` row today in their OWN timezone, a success/`duplicate_blocked` job today, a job still `running`, and the per-day cap of 3 attempts. **Every one of those reads fails CLOSED** — an unreadable answer counts as "already sent", because Resend will NOT save us here (the idempotency key folds in `trigger_source`, so a `recovery` send is a different key from the `scheduled` one it replaces). `DIGEST_RECOVERY_RUN_NOW` is a free-text token on the `DRESS_REHEARSAL_RUN_NOW` idiom (honoured value remembered on the persistent disk, so the same value never fires twice and a restart cannot spend a second run); it relaxes the has-their-send-time-passed test **only** — every other guard still applies, so it can never produce a second letter. A family who spends all 3 attempts and still has nothing gets ONE founder email that day, and it deliberately does NOT ride on `ONESHOT_FAILCLOSED_ALERTS` — that flag is OFF on purpose because it fires per failed attempt and storms; this fires per family per day, after every retry is spent, which is the thing worth waking up for. Default OFF = shadow: the sweep names who WOULD be recovered and sends nothing. Rollback = unset. SUNSET: retire when digest work moves off the web worker (convergence plan B7) and a restart can no longer kill a letter, or keep as the never-recover kill switch. See `tests/test_digest_recovery.py`.
- `DIGEST_RETRY_LADDER` (default OFF) — an orphaned digest job that is ITSELF interrupted gets retried again instead of being abandoned. `database.expire_stale_digest_jobs` step 3 gave up the moment `retry_count >= 1`, which is exactly the state the founder's letter died in. Both database backends ask the one shared predicate `digest_recovery.should_retry_orphan`, so SQLite and the dark Postgres twin cannot drift on how many second chances a killed letter gets. Capped by `DIGEST_MAX_ORPHAN_RETRIES` (default 2, clamped 1-4). OFF = the old give-up-after-one behaviour, byte for byte. SUNSET: correctness floor, not a rollout — make the ladder unconditional and delete this flag plus the give-up-after-one branch in both backends once it has been ON two clean weeks with no rise in duplicate-send reports.

**Flag shipped 2026-08-26 (the second reader sees the evidence, default OFF, read at call time):**
- `CHECK_ROW_EVIDENCE` (default OFF) — the pre-send check (`oneshot_digest.run_check`, rubric mode) judged every row from `{title, child, date}` alone, so "is this really this kid's / really kid content / really that date" was unanswerable from the payload — the Ashley class: a cleaned title reads kid-adjacent while the sender's subject says "Adult volunteers needed." ON, each payload row also carries its own `description` (≤200 chars) and the sender's verbatim `source_subject` (≤140 chars, both already in the writer schema — no new model output), plus one prompt sentence saying the sender's words outrank the cleaned title. Legacy non-rubric branch untouched. OFF = byte-identical payload and prompt (pinned). Read at call time; rollback = unset. SUNSET: retire (make the evidence unconditional, delete the flag) once ON two clean weeks with no rise in wrong hides on `/admin/oneshot-qa`. See `tests/test_check_row_evidence.py`.

**Flags shipped 2026-08-27 (the checker's opinion becomes a checkable claim, both default OFF, read at call time):**
- `CHECK_QUOTE_VERIFY` (default OFF, CHAINED to `CHECK_ROW_EVIDENCE`) — every acting check finding (relabel / undate / hide / fold) must carry a verbatim `quote` from that row's own evidence, and CODE verifies the quote actually appears there before the action runs. **The haystack is exactly the payload row we showed the checker** — its title/task, its `description`, its `source_subject`, and its `source_excerpt` — and nothing else. Not the raw source email: that let a `>`-quoted reply tail the writer was never shown, and (before the renumbering below) a *different email entirely*, bless a finding. `run_check` takes `emails=` and each payload row gains a bounded `source_excerpt` of its own source email, resolved via `source_email_num` and put through the same `trim_body` hygiene the writer's bodies get (quoted tail cut, base64/tracking blobs dropped), with a total excerpt-chars ceiling so a first letter with no row cap cannot grow the call without bound. **On every path, including the chunked ones.** `source_email_num` is now renumbered to a GLOBAL index where the chunk results are merged (`_brief_gathered`'s union and the school-lookback merge, the same offset trick as the 1.0 parser's split-retry merge), because a chunk-local number pointed at the wrong email and once handed a real "First day of 2nd grade" row the body of an unrelated adults-only wine auction — which then verified a bogus quote and executed the hide. Belt and braces on top: if the numbered email's subject disagrees with the row's own `source_subject` (which is stamped from the row's own chunk and is therefore right either way), the row gets no excerpt at all rather than the wrong one. Quote floor is 5 normalized chars (4 with a digit) plus a word-or-number test, so `Pre-K` / `Grade 5` / `Sep 11` / `Monday` verify — an 8-char floor disarmed exactly the short evidence `wrong_kid` and `date_suspect` depend on. No quote or an unfound quote = the finding downgrades to report-only and the row stays exactly as written; the `[check-quote]` line names WHICH (`reason=no_quote` vs `reason=not_in_evidence`) and a per-run counter lands on the quality ledger, because a model that just stops emitting `quote` disarms every acting finding and otherwise looks like a clean day. The conservative direction is deliberate: when in doubt, don't touch the row (north star). SUNSET: retire with `CHECK_ROW_EVIDENCE` (make both unconditional) once ON two clean weeks with the ledger showing only junk findings withheld (`acted` vs `downgraded_no_quote` / `downgraded_not_in_evidence`). See `tests/test_check_quote_verify.py`, `tests/test_check_evidence_alignment.py`, `tests/test_check_quote_floor.py`, `tests/test_check_quote_telemetry.py`.
- `CHECK_UNCERTAIN_CLASS` (default OFF) — the rubric gains `uncertain`: a real-looking row the evidence cannot place — not provably junk, not provably this family's. New action `demote` marks the row (`_check_uncertain`) and every picker that could put a row at the top of the letter skips marked rows: both subject pickers (`digest_sender._v2_subject_voice_candidates` + `_v2_subject_lead`, rendered path AND bucket fallback, via `_subject_demoted`) **and the one-thing opener** (`digest_worth.pick_one_thing`), which is the most prominent line in the body and the reason the subject guard alone was not enough. The row stays in the letter, it just never leads it. Two deliberate non-filters: a demote needs an exact `idx`/`kind` to land (title matching would mark a same-title sibling), and the "is there a to-do due today" honesty check in `_v2_subject_lead` reads the UNFILTERED action list — that branch never names a to-do, and filtering it made the subject say "Your day's clear" over a demoted to-do the parent can see under Today, which is the Allison 2026-08-25 lie. `demote` severity is `report` (never trips the hold gate), is in `CHECK_SAFE_ACTIONS` (Grok may demote its own letter — it keeps the row), and books as `applied` on the quality ledger, which is what the sunset condition reads. OFF = the class is never offered and nothing is marked, byte-identical; a model volunteering `uncertain` while OFF keeps the class name (so OFF matches the pre-flag output exactly and the ledger still shows it reached for it) but its action is forced to report-only, so no marker can appear. SUNSET: retire (fold the class into the standing rubric) once ON two clean weeks with no real kid item demoted out of a headline it deserved. See `tests/test_check_quote_verify.py` and `tests/test_check_demote_pickers.py`.

**Flags shipped 2026-08-22 (card-before-trial test):**
- `TRIAL_CARD_EXPERIMENT_ENABLED` (default OFF; **ON in prod**) — 50/50 after Gmail connect: `card` (today's flow) vs `no_card` (trial starts, card asked on day 30). Kill switch: unset/0 forces everyone back to card-first, including stored `no_card` arms. Measurement keeps filling in. `/admin/trial-experiment` is the scoreboard (signups + stay-rate after the free month). SUNSET: retire when the founder picks a winner.
- `TRIAL_NO_CARD_NEXT` (int, default 0, cap 20) — next N *new* subjects skip the card, then the hash resumes. Remaining count is SQLite so a restart does not refill. Same env string = no refill; unset/0 cancels leftover slots. Founder 2026-08-22: set to `5`. SUNSET: delete after this burst, or keep as the "next N" knob.

**Flag shipped 2026-08-19 (weekly content engine, kill switch, unset = ON):**
- `CONTENT_ENGINE_ENABLED` (kill switch, unset = ON) — Sunday cron thinks like a growth lead: pick the one parent moment worth saying this week, write it fresh (Luckie voice), and email Alix the blog plus a cream-tile Instagram carousel. **Her Blog board is the decision** (same drag as Cursor Tasks): Draft this writes that row; Publish this commits it to main via `blog_publisher` (still not on the site until the next batched ship). The daily job also drops new timely cards into Ideas (seasonal window or a fresh Competitor/Press signal) without writing them. Ideas only get screenshot-worthy lines (`ig_share >= 8`), at most four sitting at once; quieter logistics can still win a dead Sunday. Dedups against live `blog_posts.py` titles, not the unpublished Ready pile. Growth Decisions is a 14-day Competitor/Press signal, never a scout body to paste. Daily reminder always runs the board processor (seed ideas, one publish, one draft). Midweek nudge never drafts. Never auto-publishes unless she dragged Publish this. Set to `0` to fall back to the old next-Queued-row drafter (board processor still runs). Preview: `/admin/blog/draft-next`. Board: Blog posts → **Blog board**. See `content_engine.py` and `tests/test_content_engine.py`. Sunset: delete the legacy draft-next Sunday path once this has run two clean weeks, or keep as a never-send kill switch.

**Flag shipped 2026-08-25 (drag Publish this, it goes live, default OFF):**
- `BLOG_PUBLISH_NOW_ENABLED` (default OFF) — a 5-minute tick publishes the first **Publish this** card: GitHub commit plus a disk overlay so the running site serves it without waiting for a batched deploy. Live URL is written on the Notion row only after the overlay succeeds. Confirmation email to the founder. Weekly timer stays a nudge (`Publish on schedule`); the daily board processor is the safety net if a tick is missed. Preview/status: `/admin/blog/publish-now`. Rollback = unset. Sunset: ON 2 clean weeks of drag-to-live, then this is the only publish path, or keep as a never-on kill switch.

Cron services (each is a separate service in Render and gets its own env-var scope):
- `dailynest-briefing`: `BRIEFING_TRIGGER_URL`, `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-blog-drafter`: `BLOG_DRAFTER_TRIGGER_URL`, `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-publish-reminder`: `PUBLISH_REMINDER_TRIGGER_URL`, `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-lup-aggregator`: `LUP_AGGREGATOR_TRIGGER_URL`, `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-regression-checks`: `REGRESSION_CHECKS_TRIGGER_URL` (set to `https://dailynest.io/admin/regression-checks/run-and-alert`), `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-sender-bindings`: `SENDER_BINDINGS_TRIGGER_URL` (set to `https://dailynest.io/admin/sender-bindings/aggregate`), `ADMIN_KEY`, `PYTHON_VERSION`.
- `dailynest-weekly-number`: `WEEKLY_NUMBER_TRIGGER_URL` (set to `https://dailynest.io/admin/weekly-number/run`), `ADMIN_KEY`, `PYTHON_VERSION`.

If the admin key is rotated, update it in **every** service (the web service plus all nine crons).
Count the cron services in `render.yaml` at the time you rotate rather than trusting a number
written here — the count has grown three times without this line being updated.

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

One thing not yet established: whether saving an env var in the Render
dashboard (which restarts the service) redeploys the running commit or
picks up the branch tip. If you flip a flag, re-check `/health`
afterward rather than assuming. Prefer flipping flags in the same
batched deploy as the code that reads them.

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
- Merged to `main`, not on the site yet (auto-deploy is off) → `Where it is` = `Merged — waiting to ship`, Column `Ship`.
- Live on dailynest.io (`curl https://dailynest.io/health` commit matches) → `Where it is` = `On the site`, Column `Done`, Status `Done`.

**Other fields:** `Lane` (`Digest 2.0` / `CRM` / `Cleanup` / `Site` / `How to use`). Plain-English `Name`. A short body with the why is fine.

**There is no `Please do` property.** The ask-verb lives in `Column`, whose options are `Waiting on you`, `Review`, `Merge`, `Ship`, `Build`, `Test`, `In progress`, `Done`, `Parked`. `Where it is` options are `On the site`, `Merged — waiting to ship`, `Not merged — tested`, `Not merged — not tested`, `On hold`, `Practice / how-to`. Both lists verified against the data source 2026-08-27 — this file had described a `Please do` field and `Ship please`-style column names that no longer exist, so sessions were writing to a field Notion would reject. Fetch the data source when a name is in doubt instead of trusting this list.

**When you ship something to `main`, log it in the DailyNest Production Log Notion DB before ending the session.** Use the Notion MCP tools (`notion-create-pages` against `data_source_id = 1d889967-162c-40b5-9aec-e5140265dda3`). Same session: create or update the Cursor Tasks row so the board is not lying.

### Production Log

**What warrants a Production Log entry:**
- Bug fixes (Type: `Fix shipped`)
- New features or new admin endpoints (Type: `Fix shipped`)
- Schema migrations
- Reverts (Type: `Revert`)
- Data cleanups against the prod DB (Type: `Data cleanup`)
- Diagnoses of recurring patterns without a single fix (Type: `Diagnosis`, Status: `Insight`)
- Discoveries about how the system actually behaves (Type: `Discovery`)

**What does NOT need an entry:**
- Pure docs commits (CLAUDE.md edits, README tweaks)
- Whitespace / formatting / rename-only changes
- A feature-branch draft that has **not** merged and is **not** live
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

## Dead-but-parked allowlists

Several `*_ALLOWLIST` constants and email lists still live in the code but are no longer consulted at runtime. The features they used to gate are now on for every user. The constants are kept only so we can flip back fast if a feature has to be rolled back. Don't add new users to them, don't grow them, and don't treat them as load-bearing.

**Retired 2026-07-06 — constants deleted, gates simplified (demolition Phase 1 §6).** Ten dead-but-parked allowlist constants were removed. The features they gated are on for every user; each gate function keeps its name and signature (now returning its hardcoded value). To restore any of them, see git history for the frozenset + membership check. Retired: `DIGEST_V3_ALLOWLIST`, `EXPERIMENTAL_DIGEST_EMAILS`, `DASHBOARD_V3_ALLOWLIST`, `FIX_IT_ALLOWLIST`, `ON_DECK_ALLOWLIST`, `SMART_DISMISS_ALLOWLIST`, `EXPERIMENTAL_VERIFIER_EMAILS`, `EVENT_CONSOLIDATION_ALLOWLIST`, `CAMP_DETECTION_ALLOWLIST` (its `CAMP_DETECTION_ENABLED` env kill switch stays), `SUBJECT_LEAD_ALLOWLIST` (its `SUBJECT_LEAD_ENABLED` env kill switch stays).

Still parked (NOT retired) — the gate function returns `True` for all users but the constant is kept as a documented one-flip rollback:

- **`SmartScanner._user_in_promotions_allowlist`** — `smart_scanner.py:~1058`. NOT dead-but-parked, NOT fleet-wide. Corrected 2026-06-28: the method actually checks membership in the 14-email `LUP_DIGEST_ALLOWLIST_INTENDED` frozenset (it does NOT `return True` for everyone — the prior note here was wrong). So the Phase 2 marketing hard-suppress (Tier 6 + Tier 6.5) is gated by BOTH this 14-email allowlist AND the env var `PROMOTIONS_HARD_SUPPRESS_ENABLED` — scoped to at most those 14 users, and only when the env flag is set; it never ramped to the fleet. **Do NOT "reconcile" by flipping the method to `return True`:** Tier 6 drops every Gmail `CATEGORY_PROMOTIONS` email pre-AI, and school newsletters sent via Mailchimp/Constant Contact carry that label, so a fleet flip re-opens the B-13 / 945-incident silent-drop class with no per-user validation. The new domain-based `MARKETING_LEAK_FIX` (Tier 6.7, fleet-wide) is the safe fleet marketing answer; leave this gate conservative.
- **`LUP_DIGEST_ALLOWLIST_INTENDED`** — `digest_sender.py`. Gate function `_lup_user_in_allowlist` returns `True` for everyone. LUP applies to all users as of 2026-05-24. The frozenset of 14 emails (5 hand-picked friendlies + 9 active dismissers from 2026-05-23) remains for rollback of the B-13/945 silent-drop class. To revert: replace the function body with `return (email or '').lower().strip() in LUP_DIGEST_ALLOWLIST_INTENDED`.

If you actually want to retire one, delete both the constant and the gate function in the same change. Don't half-retire.

## Recent work

> **This section stops at May 29, 2026 and is NOT maintained.** Two months of work sit below its
> newest entry: the convergence plan, the judgment layer, the SMS/texting channel, entity
> resolution, the Postgres migration, the card-free trial, the conversion and onboarding rebuild.
> Do not read it as a picture of the current system; read it as archaeology on the parts it covers.
>
> **For what actually happened recently, in this order:**
> 1. `docs/handoffs/` — the newest `SESSION_HANDOFF_*.md` is the real end-of-session record.
> 2. **Cursor Tasks** — what is in flight vs live (`collection://3bd4f2f9-9ec5-805c-8f8f-000b583153ee`).
> 3. The **Production Log** Notion DB (data source `1d889967-162c-40b5-9aec-e5140265dda3`) — one
>    row per shipped change, and the only complete engineering record.
> 4. The **🗺️ Roadmap** Notion DB — what is intended and what is finished.
> 5. `git log --since="2 weeks ago"`.
>
> `docs/CONVERGENCE_PLAN.md` still governs priorities and its rule moratorium is still in force.

**May 29, 2026 — Digest-quality session (B-1 through B-23, ~25 commits).** Multi-hour push triggered by Alix's 2026-05-28 digest punch list + Neha Ruch's 11:1 Bodie:Lyla attribution audit.

- **Parser prompt overhaul.** Rules renumbered cleanly (`1, 2, 2a..2j, 3..9`). Added: 2g (cancellation/postponement), 2h (multi-day ranges with end_date), 2i (invitation-service emails with STEP 1 date-in-body check leading), 2j (Reminder/Confirmation/Update follow-up emails — same date-first structure as 2i). Plus ACTION ITEM TITLE QUALITY rules, URGENCY RUBRIC, ACTION-EVENT LINKING (new `related_event_title` schema field).
- **B-9 grade-mismatch filter (`grade_utils.py`).** When title names a grade ≠ registered kids' grades AND user has grades registered, filter the item out. Anchor: "5th Grade Celebration" tagged on 1st-grader Jack. 30 tests.
- **B-10 hidden-items footer + Add UX (`/digest/unhide/<kind>/<id>` + `signed_unhide_url`).** Filtered items persist with `hidden_at` + `hidden_reason` and surface in a "We hid the following items..." footer with signed Add buttons. New `hidden_at` + `hidden_reason` columns on `pending_events` + `action_items` + composite indexes. CRUD: `mark_event_hidden` / `mark_action_hidden` / `unhide_event` / `unhide_action` / `get_hidden_items_for_user_since` — all refuse dismissed rows; the get-query excludes `hidden_reason='marketing_sender'` so marketing never surfaces (B-19).
- **B-13 smart_scanner boilerplate split.** `STRONG_NEGATIVE_KEYWORDS` (commerce + auto-reply) still vetoes Tier 4. `BOILERPLATE_PHRASES` (Mailchimp footer like "view in browser") does NOT veto. Fixes Mailchimp-delivered school newsletters silently dropped before.
- **B-18 + B-19 attribution_rules module (`attribution_rules.py`).** `is_all_school_title(title)` — 13 regex patterns for "All School", "school-wide", "all grades", "P+T", "PTA", "Tech Working Group", "community conversation", "town hall", "Pride march", "Fall Registration", "field day", "closing assembly", "Family Friday" (anchored start-of-title only), "last day of school", "library books", etc. `is_marketing_sender(sender)` — bulk-mail subdomain prefix match (`mg.` / `marketing.` / `promo.` / `news.` / `transactional.` / `campaigns.` etc.) + known commercial domain list (Chuck E. Cheese, Eventbrite marketing, Ticketmaster, DoorDash, LEGO, Hasbro, etc.). School `.org`/`.edu` exemption so legit newsletters pass. Tier 2.1 in smart_scanner blocks marketing senders BEFORE Claude tokens spent. Wired into parser post-extraction validator step 6c.
- **B-14 + B-17 + B-20 + B-21 admin diagnostic + repair endpoints.**
  - `/admin/inspect-emails?key=...&user=...&sender=...&days=N` — per-email state for sender-scoped audit ("why is X missing").
  - `/admin/digest-audit?key=...&user=...&days=N` — kid-distribution summary + items grouped by kid for at-a-glance attribution check.
  - `/admin/reattribute?key=...&user=...&dry=1|execute=1` — per-user retroactive backfill applying all-school routing + marketing hide.
  - `/admin/reattribute-all?key=...&execute=1&days=N&verbose=1` — same for ALL active users. Ran 2026-05-29: 47 users, 91 events rerouted, 102 actions rerouted, 51 marketing hidden across 42 users.
  - `/admin/forget-emails?key=...&user=...&sender=...&days=N&execute=1` (or `all_users=1`) — deletes `processed_emails` rows so next scan re-parses those Gmail messages with current rules. Use case: parser bug shipped after emails processed → forget + next scan picks them up.
- **B-12 Paperless Post / invitation services fix.** Rule 2i leads with "STEP 1: ALWAYS check body for date" and enumerates 5 signals (`** When` block, `schema.org` JSON-LD `startDate`, abbreviated date `Sat. May. 30`, prose mentions, conventional date formulation). STEP 2 fallback (action-item only) runs only when STEP 1 finds nothing.
- **B-15 Reminder/Confirmation/Update rule (2j).** Same structure as 2i for follow-up subjects ("Reminder to RSVP to X", "You are confirmed for X", "Update: X", "Clarification: X"). Distinguishes RSVP-request follow-ups (emit event + action) from confirmations (emit event only).
- **B-16 infrastructure hardening.** Parser rule numbering deduplicated. Composite indexes on `(user_id, hidden_at)` for both events + actions tables. `add_action_item` Stage 1 dedup + Stage 2 fuzzy + INSERT now in a single transaction (eliminates SQLite lock contention + race window).
- **B-11 render cleanups.** Event-row titles now go through `_v2_strip_trailing_date` (was only on action rows). `_v2_bucket_items` cross-dedups `parsed_data['events']` against `schedule_changes` so "Early dismissal" stops appearing in BOTH the schedule-change block AND Coming Up.
- **Dismiss bug — action-item fuzzy dedup.** Stage 2 in `add_action_item` matches on (user, deadline date, item_type) + 40% word overlap when source_email_id differs. Follow-up emails about the same task ("Complete Selby bus contract" vs "Selby bus contract by Jun 1") no longer resurrect prior dismissals.

**Test count:** ~660 passing in touched areas (was ~510 before the session). 100+ new regression tests across 12 new test files.

**Open items deferred:**
- Reparse on Gmail-API-level (vs the `forget-emails` approach which relies on next scheduled scan)
- Calendar (`.ics`) attachment parsing — parser doesn't currently look inside attachments
- Multi-day camp ranges spanning months ("Camp Walden June 25 - August 14") — rule 2h may miss when end-of-range lacks explicit month
- Test coverage audit (B-25) — what's not regression-guarded

**May 24, 2026 — Multi-account household model shipped end-to-end.** Multi-day session,
~25 commits. Full plan in `docs/superpowers/plans/2026-05-24-multi-account-household.md`,
spec in `docs/superpowers/specs/2026-05-23-multi-account-household-design.md`.

- **Phase 1 — Schema + backfill.** New `households` and `household_invites` tables. `users`
  gains `household_id`, `role`, `invited_by_user_id`, `invite_accepted_at`. 14 state tables
  gain `household_id` + index. Auto-running `backfill_households()` in `_init_db()` puts
  every existing user into a 1-person household on first boot. Idempotent + logged.
- **Phase 2 — Per-household digest pipeline.** `run_digest_for_household(hh_id)` thin wrapper
  delegates to per-user runs for now (1-person households = byte-identical behavior).
  `update_household_schedule(hh_id)` scheduler façade does the same. Proper merge-then-extract
  refactor (where `dedup_raw_emails` actually wires in) deferred until pairing UX ships.
- **Phase 3 — Pairing flow backend.** `POST /household/invite` (with already-customer +
  already-paired guards), branded invite email via `email_service.send_household_invite`,
  `GET /pair/<token>` trust page + expired/invalid variants, `POST /pair/<token>/accept`,
  `auth._handle_pair_callback` (5-line branch in `handle_oauth_callback`), "You're in"
  landing.
- **Phase 4 — Billing wiring.** New Stripe prices created manually ($300/yr +
  $28/mo, both attached to the household product). `billing.upgrade_to_household` with
  grandfathered short-circuit + cadence-aware proration. Stripe cancel webhook deactivates
  the WHOLE household (not just the primary).
- **Phase 5 — Dashboard UX.** "Add another inbox" pill (conditional on solo primary),
  disambiguation tooltips on both pills, modal with 4-branch tier-aware pricing line,
  dismissable post-deploy banner, "Manage subscription" hidden for `role='partner'`.
- **Phase 6 — Homepage tier toggle.** "Scan one inbox / Scan both parents' inboxes" toggle
  on `templates/landing.html` above the existing Annual/Monthly toggle. JS refactored
  to a state={tier,cadence} model. `?plan=household&cadence=monthly` query params wire
  through to checkout. `/billing/success` flips the new household to `billing_tier='household'`.
  Mother's Day variant stays single-tier.
- **Phase 7 — Admin endpoints.** `POST /admin/household/unpair` (revert to individual) and
  `POST /admin/household/merge` (collapse two single accounts into one household with
  audit-trail-preserving soft-delete of the loser household).
- **Phase 8 — Docs + announcement.** This entry. Plus
  `scripts/send_household_announcement.py` for the one-shot existing-customer outreach.

**Test count:** 358 passing on the feature branch (was ~349 on main), 39 new tests
across 4 new files (`test_households.py`, `test_pairing_flow.py`, `test_household_billing.py`,
`test_landing.py`, plus `test_parser_dedup.py`). All pre-existing failures/errors unchanged.

**May 16–18, 2026 — Learned User Patterns (LUP) shipped end-to-end to a 5-friendly allowlist + four hardening follow-ups.** Multi-day session, ~15 commits. Full architecture in **`LUP.md`** at repo root (now auto-loaded via this file). Memory files in `memory/lup_*` cover decision rationale.

- **Phase D complete, allowlist live.** D.1 math protections + filter pass, D.2 `/settings/learning` audit page, D.3 revoke endpoint, D.4 one-time activation footer (`activation_footer_sent_at` column + `mark_activation_footer_sent` CRUD). `LUP_DIGEST_ALLOWLIST` activated for `alixgrosbard`, `beckykatzdavis`, `jpkafenbaum`, `rachel.senio`, `allisonrothbart` (5 emails). Aliased to `LUP_DIGEST_ALLOWLIST_INTENDED` — adding to one activates immediately. `LUP_FILTERING_ENABLED` env var is the global kill switch.
- **Branded heads-up email + admin send endpoint.** `_build_lup_announcement_v2_html` in `email_service.py` mirrors the rescue/referral shell. `/admin/lup/send-heads-up?key=&email=&name=&execute=1` sends to one address. Sent to Becky, Jordan, Rachel, Allison; Allison's send pending the next live ops window. Copy locked at "It's just a small testing group right now" so it scales with the allowlist.
- **`dailynest-lup-aggregator` Render cron provisioned.** Daily at 03:00 UTC, drives `/admin/lup/run-aggregator` paginated. First run 2026-05-17 found 564 Observed patterns, 0 Candidate. 2026-05-18 run found 616 Observed (+52 from backfill).
- **Taxonomy backfill for friendlies.** New `/admin/lup/backfill-taxonomy` admin endpoint (paginated, dry-run with 20-row spot-check, `&execute=1&limit=80` to run). Hard-bound scope = `LUP_DIGEST_ALLOWLIST_INTENDED`. Processed 519 historical NULL `activity_type` rows on 2026-05-16. Cost ~$0.07 (sonnet-4 in batches of 10). `taxonomy_health` stayed OK post-backfill (3.4% / 6.1% other).
- **Cooldowns shortened 7d/14d → 3d/6d (commit `821bf69`).** Observed→Candidate cool-down 7→3, Observed→Active 14→6. Original values were set when the math wasn't trusted; since then we've added math protections, activation footer, Settings revoke, hysteresis demotion, and a tiny allowlist. Time-based safety is now redundant with those. First-Active eligibility moved from ~5/31 to ~5/23.
- **Four follow-ups shipped 2026-05-17/18:** (a) **LUP.md architecture doc** (`f7ba691`) — 281 lines, single source of truth for state machine, math, safety stack, ops; (b) **Cross-cron resumability** (`307ddc5`) — cron emits `resume_after = now - 22h`, endpoint widens skip-gate so a crashed run resumes the next night; `&force=1` bypass for manual mid-day re-triggers; (c) **Calendar-add positive signal** (`2bc0c8b`) — after `db.confirm_event()` succeeds in `/add/<event_id>`, also `log_engagement_event(... 'calendar_added' ...)`. Closes the gap where a feature you mostly add-to-calendar but occasionally dismiss could still be promoted to filter; (d) **Aggregator monitoring + alert email** (`f262605`) — new `/admin/notify` POST endpoint relays cron alerts through the web service (where `RESEND_API_KEY` lives). Cron alerts founder email on HTTP non-200, total_failed > 0, or uncaught exception. Hardened: JSON-only Content-Type, CRLF stripped from subject (header injection block), bounded length, no recipient override.
- **Deferred follow-ups (documented in `LUP.md` "What's deferred"):** rate-limit on `/admin/notify`, alert dedup so 1 persistently failing user doesn't email 365×/year, heartbeat alert for "aggregator didn't run at all," `activity_type_source` audit column, Active-state exposure hysteresis, 60-day re-promote cooldown after revoke.

**May 9, 2026 — Phase 1 classification overhaul, scheduler double-send fix, signup-stalled revert, subject empty-state fix, Phase 1 backfill.** Six commits shipped today, plus a memory-hygiene pass on the dead-but-parked allowlists above.

- `bd40750` — `smart_scanner.py` Phase 1 classification overhaul. Broader keyword set, reordered tier checks, 90-day skip TTL on negatives, new school-token tier, and per-user AI prompt context. Big precision/recall improvement, especially on Lyla's coverage.
- `97fc666` — `scripts/seed_school_bindings.py`. One-shot script that seeds 19 manual `school:` bindings for 6 users (the 7 AM cohort) to backfill correct kid-to-school links.
- `86f9e35` — Scheduler double-send fix. Catch-up logic now skips the user when today's regular cron hasn't fired yet, so a missed-window catch-up plus the on-time send no longer collide.
- `80cb69b` — Revert of `c8ea5a7`. Signup-stalled users no longer get scheduled digests; the 24-hr rescue email funnel handles them instead.
- `f009b17` — Subject line empty-state fix. Forward-looking subjects now name the next upcoming item instead of falling back to the flat "DailyNest" string.
- `6691edb` — `scripts/backfill_phase1_scans.py`. 30-user, 30-day backfill script for the Phase 1 classifier with `--start-from` resumability.

**May 2–3, 2026 — Launch night cleanup batch.** Long session covering five interconnected workstreams. Full backstory + design rationale in the per-topic memory files; one-paragraph each below.

- **24-hr rescue email funnel.** Two parallel auto-emails 24h after signup that catch users who bail at different stages. Case 1 (Dani): completed `/onboard/schedule` but never paid → `send_abandoned_billing_email`, gated on `users.abandoned_billing_email_sent_at`. Case 2 (Julie): Google-signed-in but never submitted the schedule form → `send_incomplete_onboarding_email`, gated on `users.incomplete_onboarding_email_sent_at` (NEW column). Both use the v2 brand template `_build_rescue_v2_html` in `email_service.py` with the headline "You started signing up yesterday but didn't finish. *Your first digest is waiting.*" Hourly processors in `drip_scheduler.py`. Eligibility queries in `database.py`. **`memory/rescue_email_funnel.md`**.
- **APScheduler resilience.** A wedge incident on launch night (hung Anthropic/Gmail call inside `_catch_up_missed_digests` locked APScheduler's `max_instances=1` slot, freezing all four interval jobs for hours). Fix: every interval job in `web_server.py:_start_scheduler` is now wrapped with `_threaded(func, label)` which dispatches the work into a daemon thread so the slot returns immediately. Adjacent fixes: `/billing/success` now calls `app._scheduler.update_user_schedule(user_id)` immediately so paid signups don't depend on the 30-min reload, and a manual safety valve `GET /admin/scheduler/reload?key=$ADMIN_KEY` runs `_load_user_jobs()` on demand. **`memory/scheduler_resilience_pattern.md`**.
- **Dashboard v3 allowlisted rollout (now fully ramped).** New `templates/dashboard_v3.html` initially shipped to `alixgrosbard@gmail.com`, `beckykatzdavis@gmail.com`, `jpkafenbaum@gmail.com` only. Heavy de-carding (7 cards → 2), action pills row at top (Upload schedule PDF, Add a recipient, Send a test digest, Settings), new "On Deck this week" section pulling real data from `pending_events`/`action_items` joined to `item_assignments`+`digest_parents` via `_build_on_deck_items()`, "Recent digests" → "Recent days" rename, "Recently completed" cut entirely. Smart `{kid}'s week.` headline preserved with `Welcome` fallbacks. **As of May 9, 2026 the allowlist is dead-but-parked and v3 ships to all users — see "Dead-but-parked allowlists" above. The `memory/dashboard_v3_allowlist.md` memory file is obsolete.**
- **Drip 2 retired + em-dash sweep.** Drip 2 was rebuilt to be state-aware mid-day, then retired entirely; its bullets (kids' names, time-change nudge) folded into drip 8. Drip 4 lost its alt variant — now returns `None` for users with recipients, scheduler short-circuits. Helpers `_is_pm_only`/`_is_am_only`/`_format_time_label` kept in `drip_emails.py` for drip 8. Em-dashes (— and `&mdash;`) stripped from all customer-facing email copy across `digest_sender.py`, `email_service.py`, `drip_emails.py` — they read as AI-generated to the suburban-mom audience. **`memory/drip_campaign_restructure.md`**.
- **Onboarding default time 7 PM → 7 AM.** Form was pre-selecting `7:00 PM (recommended)` since launch; founder noticed customer list was 7-PM-heavy and the path of least resistance was driving it. Edits in `templates/onboard/schedule.html`, `web_server.py` form fallbacks, and `database.py` column DEFAULT. Existing 7-PM users not migrated — drip 8's state-aware bullet nudges them toward morning. **`memory/onboarding_default_time_7am.md`**.
- **Container width pattern.** Dashboard, kid timeline, and settings pages now use `{% block container_class %}container-wide{% endblock %}` (1100px); marketing/blog/onboarding pages keep the default 720px reading column. CSS rule `.container.container-wide` in `templates/base.html`.
- **OAuth re-consent investigation (no fix yet).** Founder reports the full Google consent screen re-appears regularly despite verification being live and ticking the "ongoing access" checkbox. Top hypothesis: `dn_authed` cookie is host-only on `dailynest.io` (no `domain=` kwarg at `web_server.py:753`), not visible to `join.dailynest.io`. Fix options + diagnostic steps documented but not shipped — pending verification of which hypothesis is real. **`memory/oauth_reconsent_findings.md`**.

**Apr 24, 2026 — Chief of Staff briefing system shipped (Week 1 of 4).** Hourly briefing card at the top of `/admin`. Powered by `briefing_snapshots` + `briefing_generator.py` + the `dailynest-briefing` Render cron at :05 UTC.

**Apr 25, 2026 — Chief of Staff content production system shipped (Week 2 of 4).** Drafts blog posts on a weekly schedule, surfaces them in Notion for review, emails Alix on key events. New files: `notion_api.py`, `blog_drafter.py`, `notifications.py`, `cron_blog_drafter.py`, `cron_publish_reminder.py`. New `draft_events` table, new Content Pipeline card on `/admin`, two new Render cron services. Full workflow + manual trigger commands in **`CHIEF_OF_STAFF.md`** under "Content Production".

**Apr 26, 2026 — Blog pipeline migrated from plain pages to a Notion database + Email drips database created.** The 11 blog topics now live as rows in the `Blog posts` data source (`308dc15b-bb54-4bfe-afd0-2800724e3c87`) inside the existing DailyNest Blog Pipeline page, with proper typed properties (Status dropdown, dates, etc.) instead of `**Status:**` lines parsed from page bodies. Status dropdown gained a `Draft Next` option that lets Alix jump the line — drafter picks any `Draft Next` row before falling back to the lowest-numbered Queued. New `Email drips` database (data source `4cb17bc4-08a7-4195-9422-66e2db625b30`) under the top-level DailyNest workspace page mirrors all 6 automated emails (4 drips + 2 conditional nudges) for editing in Notion; sync back to code is manual via Claude. Touched files: `notion_api.py` (added `query_database_pages`, `set_db_property`), `blog_drafter.py` (now reads from the DB, sorts by numeric title prefix, honors Draft Next), `web_server.py` (debug endpoint shows DB rows + legacy plain-page count). The 11 legacy plain pages still exist and will be trashed once the new path is verified end-to-end.

**Apr 25–26, 2026 — Brand v2 shipped sitewide + drip emails rebranded.** Two-commit rollout (`fc8410a` + `5f2f577`). Cream-bg page (`#FDF8F3` replaces old `#FAFBFF`), warm `#E4DCD0` borders (replaces `#EDF2F7`), full v2 token set in `templates/base.html` with legacy aliases (`--bg`, `--white`, `--coral-light`, `--text-secondary`, `--border`) kept for one release cycle. Fraunces (display serif) + Nunito (sans) loaded sitewide via `base.html` for the first time — was previously only on `landing.html` and `join.html`. Headlines now use the signature pattern: **coral upright `<h1>` + blue italic `<em>`** for hero, **ink upright `<h2>` + blue italic `<em>`** for section heads. The `/brand` page (served by `web_server.py:3056` from `static/brand/index.html`) was replaced wholesale with the new visual brand kit. All 4 trial drip emails in `drip_emails.py` rebuilt with a branded HTML shell matching the existing co-parent reminder + customization nudge style (blue brand bar, two-tone wordmark, white card with coral top-rule, manage-prefs + unsubscribe footer); body copy preserved character-for-character. Audit follow-ups (em markup on 10 marketing h1/h2, `logo-black.svg` ink `#1A202C`→`#1A1A1F`, `join.html` `<span class>`→`<em>`) shipped in the second commit. **`/admin/preview-drips?key=...&email=...`** sends all 4 branded drips to any address for QA. **Source of truth: `static/brand/BRAND.md`** + the rendered guide at `dailynest.io/brand`. Brand quick-reference also lives in the **`## Brand`** section near the top of this file.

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
