# Postgres suite report

Generated 2026-10-01 07:14 by `scripts/pg_suite_report.py` (junit: `/var/tmp/dn_pg/suite/junit.xml`). The script only runs and reads the suite; it changes no code.

## How to run

```
# 1. local Postgres 16 on :55432 (restart if down)
runuser -u postgres -- /usr/lib/postgresql/16/bin/pg_ctl -D /var/tmp/dn_pg/data \
  -o "-p 55432 -k /var/tmp/dn_pg -c listen_addresses=localhost" -l /var/tmp/dn_pg/pg.log start
# 2. whole suite on Postgres + this report (about the same wall time as the SQLite suite)
PG_SUITE_URL=postgresql://postgres@localhost:55432/postgres python scripts/pg_suite_report.py
# re-group the last run without re-running it
python scripts/pg_suite_report.py --parse-only
# one file / one test, by hand
PG_SUITE_URL=postgresql://postgres@localhost:55432/postgres python -m pytest tests/test_foo.py -x
```

### How a test that touches SQLite is handled

* A test whose only SQLite use is seeding or reading back a row (`sqlite3.connect(db.db_path)`, `datetime('now', ..)`, `PRAGMA table_info`, reopening the file) goes through `tests/neutral_db.py` and runs on both engines.
* A test whose whole point is a SQLite internal (the `_init_db` boot migrations, `sqlite_master` / `PRAGMA` schema checks, the SQLite file backup, patching `sqlite3.connect`, `BEGIN IMMEDIATE` locks, a standalone SQLite customer file) carries `@pytest.mark.sqlite_only("reason")` and is skipped when `PG_SUITE_URL` is set. The reason is on the marker, and the skip count is in the totals below.
* The `_init_db()` / `backfill_households()` boot-migration tests are skipped automatically (`tests/conftest.py` detects the call in the test, its class or its fixtures).

`PG_SUITE_URL` is an admin DSN. `tests/conftest.py` (only when it is set) builds `dn_suite_template` with `alembic upgrade head`, clones one database per xdist worker (`dn_suite_gw0`, ...), exports `DATABASE_BACKEND=postgres` + `DATABASE_URL`, and empties every table before each test (re-seeding rows a migration inserts, e.g. `trial_experiment_meta`). `PG_SUITE_KEEP=1` keeps the worker databases for inspection. Unset = the normal SQLite suite, unchanged.

## Totals

| | count |
|---|---|
| tests | 18417 |
| passed | 18144 |
| failed | 0 |
| error | 0 |
| skipped | 273 |
| of the skipped: SQLite-only by design (`@pytest.mark.sqlite_only`) | 52 |
| of the skipped: SQLite boot migration (`_init_db` / `backfill_*`, auto-detected) | 87 |

Tests skipped as SQLite-only by design, by file (the reason is on the marker in the test; a test that merely seeds a row through SQLite uses `tests/neutral_db.py` and runs on both engines instead):

| tests | file |
|---|---|
| 21 | `tests/test_portable_modules_dual.py` |
| 4 | `tests/test_letter_ledger_journal_renderer.py` |
| 3 | `tests/test_admin_unforge_keeps.py` |
| 3 | `tests/test_backup_service.py` |
| 3 | `tests/test_briefing_checkpoints.py` |
| 2 | `tests/test_user_local_as_of.py` |
| 2 | `tests/test_lifecycle_money_protection.py.TestStaleReclaimIsAtomic` |
| 1 | `tests/test_digest_policy_gate.py` |
| 1 | `tests/test_school_calendar_lookup_safety.py` |
| 1 | `tests/test_digest_control_rows.py` |
| 1 | `tests/test_db_backend_switch.py` |
| 1 | `tests/test_entitlement_warn_interlock.py.TestAStampIsNotAutomaticallyEvidence` |
| 1 | `tests/test_report_store.py` |
| 1 | `tests/test_send_hold_review.py` |
| 1 | `tests/test_admin_retro_replay.py` |
| 1 | `tests/test_letter_ledger_source_capacity.py` |
| 1 | `tests/test_weather_zip_seed.py` |
| 1 | `tests/test_source_calendar_merge.py` |
| 1 | `tests/test_schema_drift.py` |
| 1 | `tests/test_schema_parity_sqlite_postgres.py` |
| 1 | `tests/test_letter_ledger_shadow_safety.py` |

| Category (of 0 failing/erroring) | tests |
|---|---|
| App breaks on Postgres | 0 |
| Test itself is SQLite-specific | 0 |
| Foreign-key violation (test fixture inserts rows SQLite never checked) | 0 |
| Timeouts / hangs | 0 |
| Assertion or other failure, no Postgres error seen (needs triage) | 0 |

0 of the failures are in test files that import/open `sqlite3` themselves (0 of those classified as SQLite-specific tests; the rest started inside app code and stay in the app bucket). 88 test files use sqlite3 directly in total.

How a failure is classified: the traceback is read for the innermost frame that is application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres error is raised or was swallowed by the app (it shows in the captured output) the signature is that Postgres error. A failure with no app frame whose error mentions sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.

## App bugs this suite found, fixed in the 2026-10-01 triage pass

Each was an app difference between the engines, not a test problem; each now has a test that runs on Postgres.

* `web_server.py`: pair-invite expiry compared `datetime.strptime(invite["expires_at"], ...)`; a Postgres datetime raised, the except swallowed it, and an EXPIRED invite was treated as never expiring (`/pair/<token>`, `/pair/<token>/accept`, and `auth._handle_pair_callback`). One reader now: `time_utils.as_naive_datetime`.
* `web_server.py`: `/settings/dismissed` and the "Removed themselves" recipients section sliced/stripped datetimes as text; `/admin/unforge-keeps` returned RFC-822 timestamps and printed undo SQL that Postgres rejects (text into a TIMESTAMP column); the kid timeline month grouping/sort, the ICS DTSTAMP, the demo-funnel conversion-hours stat, the admin welcome-age check and the open-to-do age all assumed text timestamps.
* `briefing_state_pg.py`: was a hand-translated copy that had fallen behind (no self-contained source-backed amendments). It is now a 40-line adapter running `briefing_state.py` itself.
* `database_pg.py`: `add_pending_event` lacked the parent-decision reparse guard and the kid-scoped same-date fold (a sibling's event could fold into another kid's); `get_school_calendar_events_for_user` ignored the verified `source_url`; `clear_reauth` did not clear `reconnect_episode_id`; `get_reauth_paused_users` / `list_open_payment_dunning` omitted `timezone` (the reconnect and dunning mail windows are customer-local); `get_users_with_dead_tokens` counted unfinished `pending:` signups as dead Gmail; `get_latest_sending_digest_job` did not exclude `horizon_empty` proofs; `expire_stale_digest_jobs` ignored a live durable briefing lease; the detected-camps cleanup sweeps lacked the "an unmistakable camp is never dismissed" protection.
* `recall_review._events_for_coverage`: a probe query that fails aborts the whole Postgres transaction, which silently emptied the event list; the probe now has its own connection.
* `digest_qa.build_repair_queue`: compared a second-precision repair stamp with a microsecond Postgres timestamp, so a finding repaired in the same second stayed open.

## App breaks on Postgres: top signatures

0 distinct signatures across 0 tests.



### Hotspots: app file:line where failures start

| count | location |
|---|---|

### App files by failing tests

| count | file |
|---|---|

## Test itself is SQLite-specific

0 signatures across 0 tests. These are not app bugs: the test reads a SQLite file directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.



Files that use sqlite3 directly (88); failures in each:

| file | opens sqlite3.connect | failing tests |
|---|---|---|
| `tests/neutral_db.py` | yes | 0 |
| `tests/test_admin_attribution_retro_sweep.py` | imports only | 0 |
| `tests/test_admin_clue_cleanup.py` | imports only | 0 |
| `tests/test_admin_grade_attr_sweep.py` | imports only | 0 |
| `tests/test_admin_hide_item.py` | imports only | 0 |
| `tests/test_admin_judge_replay_hidden_actions.py` | imports only | 0 |
| `tests/test_admin_reattribute_named_kid.py` | imports only | 0 |
| `tests/test_admin_retro_replay.py` | yes | 0 |
| `tests/test_admin_review_wrong_date_orphans.py` | imports only | 0 |
| `tests/test_admin_unforge_keeps.py` | yes | 0 |
| `tests/test_admin_unhide_critic_falsepos.py` | imports only | 0 |
| `tests/test_admin_unhide_judge_fulfill.py` | imports only | 0 |
| `tests/test_admin_unhide_judge_participant.py` | imports only | 0 |
| `tests/test_admin_unhide_named_kid_floor.py` | imports only | 0 |
| `tests/test_admin_unhide_reason.py` | imports only | 0 |
| `tests/test_apply_discovered_kids_cleanup.py` | yes | 0 |
| `tests/test_apply_phase2_consolidation.py` | yes | 0 |
| `tests/test_assembly_contract.py` | imports only | 0 |
| `tests/test_attachment_transcripts.py` | imports only | 0 |
| `tests/test_backfill_provenance.py` | imports only | 0 |
| `tests/test_backfill_title_parity.py` | imports only | 0 |
| `tests/test_backfill_todo_not_event.py` | imports only | 0 |
| `tests/test_backup_service.py` | yes | 0 |
| `tests/test_briefing_changes.py` | yes | 0 |
| `tests/test_briefing_checkpoints.py` | yes | 0 |
| `tests/test_briefing_source_checkpoints.py` | imports only | 0 |
| `tests/test_briefing_state.py` | yes | 0 |
| `tests/test_business_report_data.py` | yes | 0 |
| `tests/test_business_report_prepare.py` | yes | 0 |
| `tests/test_business_report_quality.py` | yes | 0 |
| `tests/test_classroom_opening_receipts.py` | imports only | 0 |
| `tests/test_classroom_sandbox_safety.py` | yes | 0 |
| `tests/test_critic_demote_reversible.py` | imports only | 0 |
| `tests/test_date_authority.py` | imports only | 0 |
| `tests/test_db_backend_switch.py` | imports only | 0 |
| `tests/test_dedup_resurrect_machine_hides.py` | imports only | 0 |
| `tests/test_digest_policy_gate.py` | imports only | 0 |
| `tests/test_digest_recovery.py` | imports only | 0 |
| `tests/test_digests_stopped.py` | imports only | 0 |
| `tests/test_door_kid_restamp.py` | imports only | 0 |
| `tests/test_drip_backlog_expire.py` | yes | 0 |
| `tests/test_dual_write_parity_check.py` | yes | 0 |
| `tests/test_dup_send_guard_slot_window.py` | imports only | 0 |
| `tests/test_entitlement_gate.py` | imports only | 0 |
| `tests/test_entitlement_warn_interlock.py` | imports only | 0 |
| `tests/test_event_reconcile.py` | imports only | 0 |
| `tests/test_first_digest_on_schedule.py` | imports only | 0 |
| `tests/test_fix_meg_spotcheck.py` | imports only | 0 |
| `tests/test_freeze_skipped_attempts.py` | imports only | 0 |
| `tests/test_grade_confirmed_stamp.py` | imports only | 0 |
| `tests/test_grade_regrade_sweep.py` | imports only | 0 |
| `tests/test_honoree_mismatch.py` | imports only | 0 |
| `tests/test_households.py` | imports only | 0 |
| `tests/test_judge_dryrun_gate.py` | imports only | 0 |
| `tests/test_judge_render_reconcile.py` | imports only | 0 |
| `tests/test_judge_replay_redteam.py` | imports only | 0 |
| `tests/test_keep_provenance.py` | imports only | 0 |
| `tests/test_letter_ledger_journal_renderer.py` | yes | 0 |
| `tests/test_letter_ledger_legacy_backlog.py` | yes | 0 |
| `tests/test_letter_ledger_shadow_safety.py` | yes | 0 |
| `tests/test_letter_ledger_source_capacity.py` | yes | 0 |
| `tests/test_letter_ledger_source_journal.py` | imports only | 0 |
| `tests/test_lifecycle_money_protection.py` | yes | 0 |
| `tests/test_log_digest_after_first_recipient.py` | imports only | 0 |
| `tests/test_main_action_persist.py` | imports only | 0 |
| `tests/test_manifest_rerender_parity.py` | imports only | 0 |
| `tests/test_missed_digest_watchdog.py` | imports only | 0 |
| `tests/test_named_kid_hide_floor.py` | imports only | 0 |
| `tests/test_pairing_flow.py` | imports only | 0 |
| `tests/test_pg_app_breakages_dual.py` | yes | 0 |
| `tests/test_postgres_backfill_email_dates.py` | yes | 0 |
| `tests/test_postgres_backfill_hardening.py` | yes | 0 |
| `tests/test_postgres_backfill_preflight.py` | yes | 0 |
| `tests/test_postgres_backfill_verify.py` | yes | 0 |
| `tests/test_postgres_portable_sql.py` | yes | 0 |
| `tests/test_reattribute_camp_corrections.py` | imports only | 0 |
| `tests/test_render_manifest.py` | imports only | 0 |
| `tests/test_report_store.py` | yes | 0 |
| `tests/test_retro_cleanup.py` | imports only | 0 |
| `tests/test_schema_drift.py` | yes | 0 |
| `tests/test_schema_parity_sqlite_postgres.py` | yes | 0 |
| `tests/test_school_calendar_lookup_safety.py` | yes | 0 |
| `tests/test_signup_v2.py` | imports only | 0 |
| `tests/test_source_link_audit_apply.py` | yes | 0 |
| `tests/test_source_link_release_audit.py` | yes | 0 |
| `tests/test_source_link_repair.py` | imports only | 0 |
| `tests/test_todo_hygiene.py` | imports only | 0 |
| `tests/test_user_local_as_of.py` | imports only | 0 |

## Foreign-key violations

0 signatures across 0 tests. SQLite never enforced the foreign keys the Postgres schema has, so a test (or a fixture) that writes a child row for a user that does not exist, or deletes a parent first, passes on SQLite and fails here. Mostly fixtures; check the app-side ones (delete order) before dismissing.



## Needs triage (no Postgres error visible)

0 signatures across 0 tests. Usually a behaviour difference (ordering, case, timestamp type, boolean vs int) that does not raise.



## Full failure list

Per-test classification is in `/var/tmp/dn_pg/suite/failures.json`.
