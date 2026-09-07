# DailyNest — Recent Work Archive (through May 29, 2026)

> Moved out of `CLAUDE.md` 2026-09-07 (item 1.6 of the Codebase Cleanup
> project). This section already carried its own warning that it stopped
> being maintained after May 29, 2026 and should be read as archaeology,
> not a picture of the current system — so it was pure dead weight sitting
> in every AI session's context. Preserved verbatim below for history.
>
> For what actually happened recently, in this order: `docs/handoffs/`
> (newest `SESSION_HANDOFF_*.md`), the Cursor Tasks Notion board, the
> Production Log Notion DB, the Roadmap Notion DB, then `git log`.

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
