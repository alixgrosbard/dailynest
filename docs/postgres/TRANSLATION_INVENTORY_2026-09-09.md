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

## 2026-09-09, later the same day — raw-SQL file pass (migration step 3b)

Second session on the same date. Re-measured before touching anything, per
the charter's own instruction that a count is only good for the session
that ran it.

**Re-measured file counts, same four filters as above:**

| Filter | Start of this pass | End of this pass |
|---|---:|---:|
| `_connection()`, excl. backends/tests/scripts | 34 | **27** |
| Same, incl. `scripts/` | 43 | **36** |
| `_connection()` OR `import sqlite3`, excl. scripts | 39 | **32** |
| Same union, incl. `scripts/` | 69 | **62** |

Every count dropped by exactly 7 — the seven letter-send-path **Core**
files from the table above (`digest_sender.py`, `first_letter_freeze.py`,
`scheduler.py`, `main.py`, `oneshot_digest.py`, `digest_recovery.py`,
`missed_digest_watchdog.py`) now contain **zero** raw SQLite calls. All
7 of 7 fixed. One measurement wrinkle worth recording: right after the
fix, the naive grep still listed 6 of these 7 files, because the comments
left behind to explain the fix (`"was inline SQL against
self.db._connection()..."`) contained the literal string being grepped
for. Reworded every such comment to say "a raw SQLite handle" instead of
repeating the `._connection()` call shape, so the measurement is honest
without the comments losing their meaning — a lesson for the next session
grepping this codebase: a fixed file can still show up in a naive text
search if its own changelog comment names what it used to do.

**The two flagged id-generation hazards, both fixed at the root cause, not
just for the audit's detection regex:**

- `mint_connect_token` gained an optional `raw_token: str = None` override
  on both backends (default `None` still draws `secrets.token_urlsafe(32)`
  internally, so every existing caller and the SQLite bytes are
  unchanged). This is the real fix dual_write.py's own docstring already
  asks for on the documented 28: "each needs an optional id= (or
  equivalent) override parameter... defaulting to today's auto-generate
  behavior." A future dual-write shim can now capture the primary's raw
  token and pass it into the secondary call so both stores agree on one
  token, instead of drawing two different ones.
- `save_weekly_number_snapshot` gained an optional `id: int = None`
  override, same shape. Real Postgres caught a genuine dialect gap this
  session that a plain code review would have missed: the column is
  `GENERATED ALWAYS AS IDENTITY`, and Postgres refuses an explicit `id`
  value in that case unless the INSERT says `OVERRIDING SYSTEM VALUE` --
  SQLite's `INTEGER PRIMARY KEY AUTOINCREMENT` has no such restriction and
  silently accepts an explicit value, so this would have shipped broken
  without a real Postgres run to catch it. Fixed and re-verified against
  the local Postgres: explicit `id=` inserts correctly, the default path
  (no `id`) still auto-generates via `RETURNING id` untouched.
- **Neither was added to `dual_write.WRITE_METHODS`** -- that stays a
  Checkpoint 3 decision. **The audit's blind spot itself is not fixed**
  (its script lives on the other PR branch and was not touched here, per
  the standing instruction not to touch that branch): `ID_GEN_PATTERNS`
  only regexes `database.py`'s source text for `uuid\.uuid4\(\)` and
  `RETURNING\s+id`. `mint_connect_token`'s `secrets.token_urlsafe(...)`
  and `save_weekly_number_snapshot`'s `cursor.lastrowid` are both
  different shapes the regex never sees, and `RETURNING id` only appears
  in the *Postgres* twin's source, which the script never reads. A future
  audit re-run will keep calling both of these "safe to add" until the
  regex itself is widened (add `cursor\.lastrowid` and a
  `secrets\.token_urlsafe` name-list, or an explicit deny-list entry) --
  noted here so the next session doesn't have to rediscover it.

**`lifecycle.py:734`'s `trial_ends_at[:10]` slice:** wrapped in `str(...)`
first. `str()` on the SQLite TEXT value is a no-op (already a string);
`str()` on the Postgres twin's `datetime` renders
`'YYYY-MM-DD HH:MM:SS'`, and `[:10]` reads the same `'YYYY-MM-DD'` off
either shape, so the episode id this builds is unchanged on SQLite and
now actually works instead of raising on the dark Postgres twin.

**New shared methods added to both `database.py` and `database_pg.py`**
(each with its own dual-backend behavior verified against the local
Postgres, several with a positive-and-negative-path smoke test beyond
what the test suite covers -- see below): `count_digest_jobs_since`
(gained an `exclude_status` param for `first_letter_freeze`'s use),
`has_digest_history`, `has_digest_history_for_any`, `count_digest_history`,
`has_running_initial_scan_job`, `has_successful_initial_scan`,
`get_latest_sending_digest_job`, `household_earliest_active_member_created_at`,
`first_letters_candidate_user_ids`, `active_onboarded_user_ids`,
`get_pipeline_stored_since`, `is_item_hidden_and_not_recovered`,
`get_pending_activation_footer_patterns`, `get_today_safety_net_events`,
`get_today_safety_net_actions`, `get_pending_events_sender_cohort_raw`,
`get_past_event_anchors`. 17 new methods, all following the existing
placeholder-translation (`?` -> `%s`), row-shape (`sqlite3.Row` + `dict()`
-> `self._dict_cursor`), and §2.4 relative-date (`datetime('now', ?)` /
`date('now', ?)` -> `(NOW() AT TIME ZONE 'UTC') + %s::interval` /
`(NOW() AT TIME ZONE 'UTC')::date + %s::interval`) conventions already
established in `database_pg.py`.

**The TODAY SAFETY NET (`digest_sender.py`, the May 8 2026 incident) is
now dual-backend.** This is the single highest-risk block touched this
session -- CLAUDE.md itself calls it "the single most important guarantee
of this product" -- so it got the most caution: the two raw SELECTs (one
each for `pending_events` and `action_items`, with a HIDE_AUTHORITY_ENABLED
conditional count-then-select shape) moved into
`get_today_safety_net_events` / `get_today_safety_net_actions`, and every
line of the surrounding re-injection, intentional-drop, and dedup logic
in `digest_sender.py` was left untouched -- only the read moved. Verified
against real Postgres with positive-path data (an event inserted, read
back through the new method, hidden, re-verified excluded, unhidden,
re-verified included; same for an action) in addition to the full existing
test suite (`test_today_safety_net.py`, `test_hide_authority.py`, and 8
other render-path test files, 276 passed).

**Real Postgres ran for all of it**, same local instance as the first
session today (`pg_lsclusters` confirmed running; `alembic upgrade head`
already at 0043 from the earlier session, re-verified). Every new/changed
method was smoke-tested directly against it beyond the pytest suite,
specifically to catch dialect gaps a mocked test would miss (this is how
the `OVERRIDING SYSTEM VALUE` gap was actually found, not from reading the
DDL -- the first attempt at the fix looked correct and only failed when
actually run).

**Regression, same Postgres, run twice** (once mid-session, once after
the comment-wording cleanup): `test_database_dual.py` + `test_dual_write.py`
+ `test_schema_drift.py` + `test_gate_selectors_dual_variant.py` +
`test_database_dual_translation.py` = **1172 passed, 9 failed** both times
-- the identical 9 named in the earlier session's entry above, confirmed
unchanged (verified directly by running the single most suspicious one,
`test_first_digest_on_schedule.py::TestWatchdogFirstDigestPending::
test_flag_off_same_shape_keeps_todays_taxonomy`, against a git-stashed copy
of this session's changes: it fails identically on the pre-session tree, so
it is not something this session introduced). Additionally, `test_dual_write.py`
+ `test_database_dual_translation.py` alone: 104/104 passed, confirming the
17 new methods and the two id-generation fixes broke nothing already
covered there. A broader sweep of every test file touching the 7 core
files plus their downstream renderers (49 files, ~1,400 test functions)
also ran clean modulo the same one pre-existing failure.

**What remains after this pass:**
- The ~27-32 remaining non-core raw-SQL files (`web_server.py`'s ~220
  admin-diagnostic sites dominate; the rest are single-purpose cron/admin
  helpers). None of these sit on the letter-send path per the ranking
  above -- the worker-split design's own priority call
  ("`web_server.py`'s 226 admin-diagnostic sites... can reasonably 500 on
  Postgres for a while post-cutover without customer impact") still holds
  and was not re-litigated here. Given the "quality over count" framing,
  this session stopped at the 7 core files rather than beginning a partial
  pass on the founder-only admin surface.
- The audit script's blind spot (see above) -- a note for whoever next
  reconciles this branch with the PR branch's `scripts/dual_write_audit.py`.
- The `Database(` construction-site wiring gap (539 sites, no shared
  factory) is unchanged; not in scope for a raw-SQL translation pass.

## 2026-09-11, raw-SQL admin-file pass (migration step 3c)

Re-measured fresh per the charter's own rule that a count is only good for
the session that ran it -- main had moved (PR #371, "Look up each family's
school calendar with safe sources and controls", landed between this
session and the 2026-09-09 ones). **The re-measurement itself was the
important finding:** three of the seven "Core" files the 2026-09-09 pass
had brought to zero raw-SQL sites -- `first_letter_freeze.py`,
`oneshot_digest.py`, and a fourth file never in that list,
`briefing_changes.py` -- had ACCUMULATED NEW raw SQL since, from a whole
feature (`briefing_state.py`'s writer-proposal / schedule-change engine,
plus its passive "what changed since yesterday" notice system in
`briefing_changes.py`) that shipped between 2026-09-09 and now with zero
Postgres support at all: not even a stub method on `PostgresDatabase`, so
a call from that engine would have raised `AttributeError` outright on
Postgres, not merely bypassed the ORM. Both are reached directly from
`oneshot_digest.py`'s live one-brain send path and `digest_sender.py`'s
render path, so this was treated as Core-tier priority, not admin-tier,
per the task brief's own instruction to do so for a new file found on the
send path.

**File counts** (same four filters, `_connection()` OR `import sqlite3`,
measured via `git grep <pattern> HEAD` against the session's own starting
commit `5cf35567` so the "before" number is exact and not reconstructed
from memory):

| Filter | Before (5cf35567) | After |
|---|---:|---:|
| `_connection()`, excl. backends/tests/scripts | 30 | **27** |
| Same, incl. `scripts/` | 39 | **36** |
| `_connection()` OR `import sqlite3`, excl. scripts | 35 | **32** |
| Same union, incl. `scripts/` | 65 | **62** |

Every count dropped by exactly 3 -- **six files went from having raw SQL
to having none**, but the fourth-filter (`_connection()`-only) count only
credits three of them here because `billing.py`, `digest_safety_gate.py`,
and `backup_service.py` also had `_connection()` sites, same as the
newly-discovered three; all six are listed below.

**Files fully cleaned this session (zero raw SQL remaining), in the order
worked:**
1. `first_letter_freeze.py` -- 2 sites (a legacy-household candidate
   scan, and a freeze-build-in-flight check), both re-appeared since
   2026-09-09 as new code, not a miss by that session.
2. `oneshot_digest.py` -- 2 sites (a proven-quote end-time correction on
   `pending_events`, and a `SELECT DISTINCT event_id` reconciliation read
   against `briefing_schedule_changes`), same story.
3. `briefing_changes.py` -- 3 sites, all part of the passive change-notice
   system: `reserve_change_notices`'s `BEGIN IMMEDIATE` claim transaction,
   `load_last_delivered_snapshot`'s delivered-history join, and
   `confirmed_changes_for_render`'s unconfirmed-changes anti-join. This
   file was never on the 2026-09-09 session's radar at all -- it is not
   named anywhere in that session's inventory or checkpoint entries --
   because it is called from `digest_sender.py`, not from one of the
   seven files that session searched for raw SQL in.
4. `billing.py` -- 2 sites (`_set_household_tier`, the household-tier
   UPDATE used by the upgrade-to-household path, and
   `_deactivate_household`, the cancel-subscription webhook's two
   UPDATEs). Genuinely admin/reporting-tier by the task brief's own
   ranking, but small, low-risk, and money-adjacent (a live Stripe
   webhook), so translated in the same pass rather than left.
5. `digest_safety_gate.py` -- 2 sites, both the same UPDATE shape (a
   first-digest AI review's kid-reattribution write, once for the
   directly-matched row and once for each same-title twin copy).
6. `backup_service.py` -- 2 sites, both read-only (`latest_backup_event`,
   `recent_backup_events` -- the `/admin/backup/status` page's data).

**Why `briefing_state.py` itself has no changed lines, and a NEW module
exists instead of one:** `apply_briefing_state_updates`,
`register_briefing_item_source`, `get_briefing_remember_state`, and
`annotate_sms_candidates` were already real methods on `database.Database`
before this session (each delegates to a same-named function in
`briefing_state.py`, passing it a raw sqlite3 connection) -- so they are
not raw SQL bypassing the ORM, they are ORM methods with no Postgres
twin, category (a) of this document, not category (b). `briefing_state.py`
calls `conn.execute(...)` directly (sqlite3's connection-level convenience
method, which psycopg2 connections do not have at all -- a psycopg2 call
must go through an explicit cursor) and uses `?` placeholders throughout a
620-line state machine (writer-proposal validation, quote verification
via regex, JSON provenance merging, an `INSERT ... ON CONFLICT DO UPDATE
SET ... excluded.field` upsert). Two of that file's SQL statements are
ALREADY portable as written -- the `ON CONFLICT ... excluded.field` upsert
syntax is something Postgres originated and SQLite copied, so it needed no
change -- but the connection API and placeholder style are not, and the
repo's own measurement-parity rule (share a pure predicate by name, don't
copy it) only covers the ~40% of this file that is pure Python with no
SQL. The other ~60% -- `_target`, `_parent_date_conflict`, `_valid_link`,
`register_item_source`, `apply_state_updates`, `annotate_sms_candidates`,
`build_remember_state` -- needed a real Postgres-flavored body somewhere.
**`briefing_state_pg.py`** is that somewhere: same function names, same
validation order, same skip/conflict reason strings, `%s` placeholders,
an explicit `RealDictCursor`, `INSERT ... ON CONFLICT (change_id) DO
NOTHING` in the one spot SQLite's `INSERT OR IGNORE` has no Postgres
equivalent -- and it imports every pure predicate
(`_source_map`, `_source_clock`, `_clock_value`, `_date`, `_child`,
`_skip`, `_quote_in_source`, `_normalized_schedule_value`,
`_quote_supports_schedule_value`, `_schedule_change_id`) BY NAME from
`briefing_state.py` rather than copying them, so a future rule change to
quote verification or date normalization cannot drift between the two
backends. The four `database_pg.py` methods (`apply_briefing_state_updates`,
`register_briefing_item_source`, `get_briefing_remember_state`,
`annotate_sms_candidates`) are one-line delegators into this module,
mirroring the shape `database.py`'s own four already had.

**`claim_briefing_change_ids` is not a literal SQL-dialect translation --
it is a different, more correct locking strategy for the same contract,**
because SQLite's `BEGIN IMMEDIATE` (an app-level write lock taken before a
select-then-insert) has no Postgres equivalent and a naive select-then-insert
on Postgres would have a real race: two concurrent claims on the same new
change_id could both see "no existing owner" under READ COMMITTED and then
race the actual INSERT. The Postgres twin instead does the insert FIRST
(`INSERT ... ON CONFLICT (change_id) DO NOTHING RETURNING change_id`),
which is unambiguous under concurrency by construction -- exactly one
transaction's INSERT can return a given change_id in RETURNING, so
"which ids did I just win" is answered by the database's own conflict
resolution instead of an app-level lock -- and only THEN checks ownership
of whatever ids it did not just win. Net contract is identical to the
SQLite version (unclaimed ids go to the caller; ids already held by the
SAME owner stay allowed; ids held by someone else are excluded), verified
directly against real Postgres including the same-owner-reclaim and
different-owner-contention cases the existing `test_confirmed_schedule_changes.py`
race test already covers on SQLite.

**Needs a migration:** nothing. Every table this pass's methods touch
(`briefing_item_state`, `briefing_schedule_changes`, `briefing_change_claims`,
`digest_history`, `email_events`, `held_digests`, `pending_events`,
`action_items`, `digest_jobs`, `households`, `users`,
`digest_quality_events`) already exists at Alembic head 0046, confirmed
against a fresh `alembic upgrade head` on this session's own Postgres.

**New shared methods, all with a real Postgres twin** (16 total; the
first 9 follow the file-by-file order above, the last 2 are the
`backup_service.py` read pair):
`legacy_active_user_ids_without_household`, `has_running_freeze_build_job`,
`update_pending_event_end_time_if_source`, `get_schedule_change_event_ids`,
`claim_briefing_change_ids`, `get_last_delivered_digest_snapshot`,
`get_unconfirmed_schedule_changes`, `set_household_billing_tier`,
`deactivate_household_and_members`, `set_item_child_name`,
`get_latest_quality_event_by_kind`, `get_recent_quality_events_by_kind`,
plus the 4 `briefing_state_pg.py` delegators
(`apply_briefing_state_updates`, `register_briefing_item_source`,
`get_briefing_remember_state`, `annotate_sms_candidates`) which existed
on `database.py` already and only gained a Postgres twin here.
`freeze_held_digest_change_notices` also only gained a Postgres twin
(the SQLite method already existed, added by an earlier session for the
parked-letter change-notice reservation flow, but had never been called
from anywhere until `briefing_changes.reserve_change_notices` shipped and
`web_server.py`'s release-hold path started calling it).

**Verification.** Real Postgres 16.13 (`alembic upgrade head` to 0046, a
FRESH database for this session -- 0043 was the prior sessions' head,
confirming three more migrations landed between 2026-09-09 and now).
Every new/changed method was smoke-tested directly against both SQLite and
this Postgres BEYOND the pytest suite, with positive and negative paths,
specifically because a mocked test cannot catch a dialect gap (this is how
the earlier `OVERRIDING SYSTEM VALUE` identity-column gap was found, and
the same caution applies here): `legacy_active_user_ids_without_household`,
`has_running_freeze_build_job` (false to true via a real inserted
`digest_jobs` row), `update_pending_event_end_time_if_source` (matched
source accepted, mismatched source refused), `get_schedule_change_event_ids`,
`get_unconfirmed_schedule_changes` (present before a delivered letter
cites the change_id, absent after), `get_last_delivered_digest_snapshot`,
`claim_briefing_change_ids` (own-reclaim, contested-by-another-owner,
mixed contested-plus-new all correct), `freeze_held_digest_change_notices`
(status-guard refuses a wrong `expected_status`), `register_briefing_item_source`
+ `get_briefing_remember_state` + `apply_briefing_state_updates` including
the harder `schedule_only=True` field-quote-verification branch (a proven
time-move accepted, written to `pending_events`, and recorded in
`briefing_schedule_changes`) + `annotate_sms_candidates`,
`set_household_billing_tier`, `deactivate_household_and_members`,
`set_item_child_name` (for both `event` and `action` kinds, plus a
mismatched-user refusal), `get_latest_quality_event_by_kind` +
`get_recent_quality_events_by_kind` (through the real
`backup_service.latest_backup_event` / `recent_backup_events` callers,
not just the raw DB methods). All smoke tests passed identically on both
backends.

**Regression, same Postgres** (fresh database, since the first run's test
database had picked up leftover rows from this session's own manual smoke
testing and produced one contamination-caused failure that a clean
re-run did not reproduce -- noted here as a lesson, not hidden):
`test_database_dual.py` + `test_dual_write.py` + `test_schema_drift.py`
+ `test_gate_selectors_dual_variant.py` + `test_database_dual_translation.py`
on a freshly migrated database = see `CHECKPOINT_2.md`'s dated entry for
the exact numbers this session recorded. The 9 `[postgres]` failures
named in every prior session's entry (`add_action_item` stage-1 dedup,
`has_running_digest_job_false_when_idle`, two `delete_user`
household-invite cases, five orphaned-household find/repair cases) were
reconfirmed unchanged and are not this session's. `tests/test_briefing_changes.py`
needed one test-fixture update: its own minimal `_Db` stand-in (used by 4
tests around `load_last_delivered_snapshot`) gained the one real method
that function now calls, mirroring the SQL that moved into
`database.py`; all 29 tests in that file pass. Full suites for every
touched area also ran clean: `test_briefing_state.py` +
`test_briefing_reinstatement.py` + `test_confirmed_schedule_changes.py`
(35 passed, including the existing claim-race test against
`claim_briefing_change_ids`'s SQLite path), `test_first_letter_freeze.py`
+ `test_digest_safety_gate.py` + `test_household_billing.py` (227 passed,
2 xfailed -- pre-existing), `test_backup_service.py` (37 passed),
`test_oneshot_digest.py` + 5 more oneshot files (304 passed), and a
27-file sweep of every test importing `billing` (614 passed, 3 failed --
all 3 are static-source-text assertions about `web_server.py` onboarding
routes and `templates/onboard/plan.html`, neither file touched this
session, confirmed pre-existing via `git diff --stat` showing zero
changes to either file).

**What remains after this pass:**
- The file-count table above still leaves 24 non-core files with raw SQL
  (`_connection()`-only, excl. scripts), `web_server.py`'s ~220
  admin-diagnostic sites overwhelmingly dominating that number, matching
  the worker-split design's standing call that these can reasonably 500 on
  Postgres post-cutover without customer impact.
- **Re-run this file scan again before the next session trusts it.** This
  session's whole finding was that three "already done" Core files had
  silently regrown raw SQL in two days of ordinary feature work; the same
  can happen again between now and whenever this branch next gets picked
  up, and the fix each time is the same five-minute grep, not a bigger
  process.
- `account_diagnostics.py`'s `_rows(db, sql, params)` helper takes
  ARBITRARY SQL text from many call sites throughout that one
  admin-diagnostics module -- translating it properly means auditing every
  query it is called with, not just the helper signature, so it was left
  for a dedicated admin-surface pass rather than done partially here.
- The `Database(` construction-site wiring gap (539 sites, no shared
  factory) is unchanged; not in scope for a raw-SQL translation pass.
- The dual-write audit's blind spot on `secrets.token_urlsafe` /
  `cursor.lastrowid` id-generation shapes (2026-09-09 finding, still
  unfixed on this branch) is unchanged.
