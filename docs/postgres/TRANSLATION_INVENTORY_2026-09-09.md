# Translation inventory — 2026-09-09

Migration step 3: "translate the raw-SQL / SQLite-only methods so the Postgres
backend can do everything the SQLite one does." This file is the exact count
before and after this session, how the gap was ranked, what was translated,
what was verified against a real Postgres, and what is still open. Per the
charter, nothing here touches production, dual-write stays off, and the
SQLite path is byte-identical (no line of `database.py` changed).

## (a) Methods on `database.Database` with no same-named twin on `database_pg.PostgresDatabase`

Measured by parsing both class bodies with `ast` (functions only for the
"before" number; functions plus class-level constants for the "after"
number, which is stricter).

| | Count |
|---|---:|
| `Database` methods | 540 |
| `PostgresDatabase` methods, start of session | 447 |
| **Missing, start of session (function names)** | **94** — 87 public + 7 private helpers |
| Translated this session | 87 public + 2 private (`_household_user_ids`, `_trial_ending_candidates`) + 4 private helpers shared by name off the SQLite class (`_hash_connect_token`, `_parse_naive_dt`, `_orphan_scan_specs`, and the class constants they need) |
| **Missing, end of session (functions + constants)** | **8**, every one a SQLite-only internal — listed below with the reason |

The ~87 in the task brief was the public-name diff; the 94 includes the
seven leading-underscore helpers.

### Excluded on purpose (the 8 that remain, and why)

| Name | Why it has no Postgres twin |
|---|---|
| `_get_connection` | SQLite connection factory; `PostgresDatabase._connection` is the pooled equivalent. |
| `_init_db` | Inline `CREATE TABLE IF NOT EXISTS` + try/except column migrations. Schema on Postgres comes from Alembic (`migrations/versions`, head 0043), by design. |
| `_INIT_DB_LOCK`, `_initialized_dbs` | Process-wide guards for `_init_db`; meaningless without it. |
| `backfill_households` | One-shot boot migration that put every pre-household user into a 1-person household. Runs inside `_init_db`; the Postgres backfill script carries the already-backfilled rows across. |
| `backfill_household_schedules` | Same class: boot-time backfill of `households.digest_*` from the primary user. |
| `normalize_school_names` | Boot-time data normalization pass, also run from `_init_db`. Would be a one-time Postgres data script if ever needed there, not a twin. |
| `_SOURCE_LINK_TABLES` | Not actually missing: `database_pg.py` already reads it off the SQLite class inside the method that uses it (a local alias, `_SqliteDatabase`, predates this session). Listed only because the name diff is literal. |

These match the five "permanently unported" names the footer of
`database_pg.py` has carried since July, plus the two lock/registry
constants that belong to `_init_db`.

### Ranking used (most load-bearing for a letter send first)

Callers were mapped by grepping `.<method>(` across every top-level module.
Anything reached from `main.run_digest_for_user`, `scheduler.py`,
`digest_sender.py`, `oneshot_digest.py`, `overnight_hold.py`,
`first_letter_freeze.py`, `digest_recovery.py`, the watchdog sweep
(`missed_digest_watchdog.py`) or `billing.py` / `lifecycle.py` webhooks went
first; founder-only admin and reporting reads last.

**Batch A — letter send, watchdog, recovery, scan pipeline (28 methods, commit `12abf8e`):**
`has_digest_job_since`, `has_quality_event_since` (watchdog + recovery),
`get_quality_events_for_days`, `claim_quiet_start_email` (digest_sender),
`claim_signup_confirmation_email`, `update_held_digest_content`
(parked-letter edit), `_household_user_ids`, `add_ledger_evidence`,
`get_ledger_entries_for_user`, `family_uses_org`, `ledger_kid_for_org`,
`revoke_ledger_entry` (family ledger: scanner, parser, digest_sender),
`get_judge_cached_verdict`, `put_judge_cached_verdict`,
`add_judge_shadow_result`, `get_judge_shadow_rows` (judgment layer),
`census_bodies_bytes`, `log_census_bodies_batch`, `get_census_bodies`,
`get_max_fetch_truncations_since`, `get_scan_dispositions_for_window`,
`get_render_manifests_for_window` (census grader / morning report),
`record_finding_repaired`, `get_finding_repairs` (QA loop closure),
`entitlement_warning_evidence` (entitlement interlock),
`claim_code_test_send_ttl`, `release_code_test_send_if_owner` (admin sends).

**Batch B — billing webhooks, CRM lifecycle, trial, identity (39 methods, commit `5f356df`):**
`attach_google_identity`; connect tokens `mint_connect_token`,
`fetch_connect_token`, `verify_connect_token`, `consume_connect_token`,
`revoke_connect_tokens_for_user`; card-before-trial `set_trial_card_arm`,
`sync_trial_force_quota`, `get_trial_force_remaining`,
`get_trial_force_state`, `assign_trial_card_arm`,
`mark_trial_experiment_event`, `get_trial_experiment_log`,
`get_trial_experiment_funnel`, `list_trial_experiment_open_trials`,
`get_trial_experiment_retention`; onboarding `log_onboarding_step`,
`get_onboarding_funnel_by_step`; partner `claim_partner_reward`,
`mark_partner_reward_granted`, `count_partner_rewards`,
`list_promo_price_exposure`, `list_partner_signups`; trial-ending notice
`_trial_ending_candidates`, `get_trial_ending_eligible_users`,
`get_trial_courtesy_eligible_users`, `get_trial_ending_final_eligible_users`,
`mark_trial_ending_email_sent`, `mark_connect_stall_alerted`; lifecycle
`get_reauth_paused_users`, `ensure_reconnect_episode`,
`stamp_onboarding_completed`, `count_active_household_members`,
`insert_lifecycle_send`, `update_lifecycle_send_status`,
`get_lifecycle_send`, `lifecycle_send_exists`, `list_lifecycle_sends`;
dunning `set_payment_dunning`, `clear_payment_dunning`,
`list_open_payment_dunning`.

**Batch C — texting corrections, weekly number, admin (20 methods, commit `2e141db`):**
`attribute_sms_items_to_kid`, `undo_sms_source`, `rename_sms_source_title`,
`get_sms_source_items`; `save_weekly_number_snapshot`,
`finish_weekly_number_snapshot`, `get_previous_weekly_number_snapshot`,
`get_latest_weekly_number_snapshot`; `mark_grade_ask_sent`,
`mark_grade_prompt_dismissed`, `has_texting_beta_request`;
`get_gmail_broken_users_audit`, `get_account_status_for_emails`;
`find_orphaned_user_refs`, `cleanup_orphaned_user_refs`;
`unhide_judge_relevance_rows`, `unhide_user_submitted_judge_drops`,
`repair_availability_actionable`.

### Translation notes worth knowing before cutover

- **Timestamps come back as `datetime`, not text.** Same convention the
  rest of `database_pg.py` already follows for every timestamp column. Where
  a method's own Python compared the stored text (`entitlement_warning_evidence`,
  `get_finding_repairs`), the Postgres twin renders the datetime to the same
  text shape (`isoformat()` / `'%Y-%m-%d %H:%M:%S'`) so the compare is the
  same on both sides. `lifecycle_sends.created_at` is TEXT on both backends
  (the writer supplies an isoformat string), so the 15-minute claim compare
  in `insert_lifecycle_send` is lexical on both, unchanged.
- **One caller does not tolerate a datetime yet:** `lifecycle.py:734`
  slices `user.get('trial_ends_at')[:10]` to build an episode id; on the
  Postgres twin that value is a `datetime` and slicing raises. Every other
  consumer checked (`lifecycle._parse_dt`, `trial_experiment._parse_trial_end`,
  `database._parse_naive_dt`, `drip_scheduler`) already accepts either. Not
  changed here (it is a caller, and the SQLite path must stay byte-identical);
  a `str(...)` wrap is the one-line fix when that path is wired to Postgres.
- `has_digest_job_since` with an EMPTY `statuses` tuple returns `False` on
  SQLite (it accepts `IN ()`) and `None` (fail-soft) on Postgres (syntax
  error). No caller passes an empty tuple; noted because the dual test for
  it was dropped rather than bent.
- Both Postgres "now" idioms already in the file are kept as-is: column
  defaults use `CURRENT_TIMESTAMP`, comparisons use
  `(NOW() AT TIME ZONE 'UTC') - interval`. These agree only when the server
  timezone is UTC, which the local test server (`SHOW timezone` = `Etc/UTC`)
  and Render's Postgres both are. Not a new assumption; it is the one the
  earlier translation batches already made.
- `INSERT OR REPLACE` on `judge_verdict_cache` deletes and re-inserts on
  SQLite, so `created_at` resets; the Postgres `ON CONFLICT DO UPDATE` sets
  `created_at = DEFAULT` to keep exactly that.
- `family_ledger`'s dedup index is an EXPRESSION index
  (`COALESCE(evidence_email_id, '')`, `COALESCE(kid_name, '')`); the twin uses a
  target-less `ON CONFLICT DO NOTHING`, which covers it.
- `get_gmail_broken_users_audit` returns `has_access_token` as a real boolean
  (SQLite renders the same expression as 0/1); the only reader tests
  truthiness.
- psycopg2 %-interpolates the SQL even when the parameter list is empty, so
  every literal `%` in a LIKE pattern is doubled in the twin
  (`unhide_user_submitted_judge_drops`, `attach_google_identity`,
  `get_gmail_broken_users_audit`). Verified directly: `cursor.execute(sql, [])`
  raises on a bare `%`.

### Needs a migration (none)

Every table and column these 87 methods touch already exists at Alembic
head 0043 (checked against `information_schema.columns` on a fresh
`alembic upgrade head` database, 89 tables, 949 columns). No method was
skipped for a missing migration.

## (b) Files outside `database.py` / `database_pg.py` / `tests/` / `scripts/` that open SQLite or run raw SQL

Four honest numbers, because the design doc's count depends on the filter:

| Method | Count |
|---|---:|
| `grep -rln "_connection()"`, excluding backends + tests + scripts | **34** |
| Same, but including `scripts/` (the design doc's own filter, which found 40 on 2026-09-01) | **43** |
| `_connection()` OR `import sqlite3` / `sqlite3.connect`, excluding backends + tests + scripts | **39** |
| Same union, including `scripts/` | **69** |

The 39 (union, no scripts), with `_connection()` site counts where they apply:

| File | Sites | Domain |
|---|---:|---|
| `web_server.py` | 227 | Overwhelmingly `/admin/*` diagnostics |
| `sms_inbound.py` | 8 | Inbound texting channel |
| `school_items_gap.py` | 6 | School-items coverage |
| `digest_sender.py` | 6 | **Core: digest HTML build + send** (also imports sqlite3) |
| `retro_cleanup.py` | 5 | One-off outage remediation |
| `lup_aggregator.py` | 5 | LUP nightly aggregation |
| `first_letter_freeze.py` | 3 | **Core: first-letter park + overnight hold transport** |
| `briefing_generator.py` | 3 | Chief of Staff briefing |
| `scheduler.py` | 2 | **Core: the digest scheduler itself** |
| `main.py` | 2 | **Core: per-user digest pipeline** |
| `billing.py` | 2 | Stripe webhooks |
| `digest_safety_gate.py` | 2 | Pre-send safety gate |
| `backup_service.py`, `drip_scheduler.py`, `resend_grader.py`, `rollout_announcement.py` | 2 each | Backup / CRM / QA / one-off |
| `oneshot_digest.py`, `digest_recovery.py`, `missed_digest_watchdog.py` | 1 each | **Core: 2.0 engine, recovery, watchdog** |
| `account_diagnostics.py`, `blog_publisher.py`, `cron_lup_aggregator.py`, `deletion_flow.py`, `digest_qa.py`, `event_reconcile.py`, `forward_in.py`, `letter_repair.py`, `marketing_learner.py`, `recall_review.py`, `school_calendar.py`, `send_window.py`, `source_link_cleanup.py`, `todo_hygiene.py`, `weekly_number.py` | 1 each | Single-purpose cron / admin helpers |
| `letter_ledger_journal.py`, `letter_ledger_shadow.py`, `letter_ledger_shadow_reader.py`, `letter_ledger_writer.py`, `sim_september.py` | 0 (`sqlite3` directly) | The ledger journal opens its OWN separate SQLite file by design (spec 2026-09-07); `sim_september` reads a snapshot. These are not `Database` bypasses and need a separate decision, not a translation. |

Nothing in this list was changed this session. It is the standing map for
the file-by-file "fail closed on Postgres by design" pass the worker-split
design already calls for; the seven **Core** files are the order to do it in.

## (c) Direct `Database(` construction sites

| Filter | Count |
|---|---:|
| Excluding `tests/` and `scripts/` | **539** |
| Excluding `tests/` only | **557** |
| Distinct files (excluding tests) | **52** |
| Top files | `web_server.py` 448, `drip_scheduler.py` 11, `billing.py` 10, `main.py` 9, `auth.py` 8, `oneshot_digest.py` 6, `lifecycle.py` 5 |

Up from the 467 across 33 files the dual-write enable plan counted on
2026-09-01. Same conclusion as that plan: there is still no shared factory,
so `DUAL_WRITE_ENABLED` would still do nothing if flipped today.

## Dual-write list: what the audit says now

`dual_write.WRITE_METHODS` on `main` was NOT edited (the PR branch carries
its own re-audited list; editing it here would only manufacture a merge
conflict). Running the PR branch's `scripts/dual_write_audit.py` against
this tree says:

- WRITE_METHODS entries missing from either backend: none.
- Write-capable methods with no Postgres twin at all: only
  `backfill_household_schedules` and `normalize_school_names` (bootstrap,
  excluded above). Down from 33 on 2026-09-01.
- Id-generators it correctly refuses: `ensure_reconnect_episode` (mints the
  episode uuid), `claim_partner_reward` (mints the row id),
  `mark_reauth_required` (already known).
- **Two methods it lists as "safe to add today" are NOT safe and must stay
  out** — the audit's id-generation regex does not see either shape:
  - `mint_connect_token` generates the token itself
    (`secrets.token_urlsafe(32)`); mirrored blindly, SQLite and Postgres
    would hold two different tokens for one link and only one would work.
  - `save_weekly_number_snapshot` returns a database-generated id
    (`lastrowid` on SQLite, `RETURNING id` here); the caller then passes
    that id to `finish_weekly_number_snapshot`, so a mirrored finish would
    update the wrong (or no) Postgres row. Same class as the documented 28.
- Everything else it now calls "safe to add" (63 names, most of them
  translated this session or in July) is a candidate list for the
  Checkpoint 3 review, not something to add mechanically.

## Verification

A real Postgres 16.13 ran in this sandbox (`pg_ctlcluster 16 main start`,
`alembic upgrade head` to 0043, 89 tables). Every translated method has a
dual-backend test in `tests/test_database_dual_translation.py` that runs the
same assertions against SQLite and against that Postgres:

- 47 test functions × 2 backends = 94 test runs, all passing.
- The tests caught two real mistakes before commit: a `%`-formatted `IN`
  list that ate the `user_id` placeholder in `get_census_bodies`, and (on
  the test side) two wrong expectations that both backends rejected the
  same way — which is the point of running both.

Baseline on `main` before this session, same Postgres: `test_database_dual`
+ `test_dual_write` + `test_schema_drift` + `test_gate_selectors_dual_variant`
= 1078 passed, 9 failed, all 9 pre-existing and unrelated to these methods
(`add_action_item` stage-1 dedup, `has_running_digest_job`, `delete_user`
invite handling, the orphaned-household repair set). They are listed in
`CHECKPOINT_2.md` and were re-run unchanged after the last commit.
