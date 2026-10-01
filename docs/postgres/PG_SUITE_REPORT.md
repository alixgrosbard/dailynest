# Postgres suite report

Generated 2026-10-01 04:28 by `scripts/pg_suite_report.py` (junit: `/var/tmp/dn_pg/suite/junit.xml`). Measurement only: no application code was changed to produce this.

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

`PG_SUITE_URL` is an admin DSN. `tests/conftest.py` (only when it is set) builds `dn_suite_template` with `alembic upgrade head`, clones one database per xdist worker (`dn_suite_gw0`, ...), exports `DATABASE_BACKEND=postgres` + `DATABASE_URL`, and empties every table before each test (re-seeding rows a migration inserts, e.g. `trial_experiment_meta`). `PG_SUITE_KEEP=1` keeps the worker databases for inspection. Unset = the normal SQLite suite, unchanged.

## Totals

| | count |
|---|---|
| tests | 18371 |
| passed | 10401 |
| failed | 336 |
| error | 7523 |
| skipped | 111 |

| Category (of 7859 failing/erroring) | tests |
|---|---|
| App breaks on Postgres | 72 |
| Test itself is SQLite-specific | 7610 |
| Foreign-key violation (test fixture inserts rows SQLite never checked) | 122 |
| Timeouts / hangs | 0 |
| Assertion or other failure, no Postgres error seen (needs triage) | 55 |

1000 of the failures are in test files that import/open `sqlite3` themselves (971 of those classified as SQLite-specific tests; the rest started inside app code and stay in the app bucket). 87 test files use sqlite3 directly in total.

How a failure is classified: the traceback is read for the innermost frame that is application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres error is raised or was swallowed by the app (it shows in the captured output) the signature is that Postgres error. A failure with no app frame whose error mentions sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.

## App breaks on Postgres: top signatures

9 distinct signatures across 72 tests.

1. **37 tests** in 6 files: `psycopg2.UndefinedColumn: column "school_calendar_key" does not exist`
   - starts at: `database_pg.py:1908` x37
   - e.g. `tests/test_native_sources.py::test_native_snapshot_requires_saved_exact_item[sqlite]`
   - e.g. `tests/test_native_sources.py::test_native_snapshot_requires_saved_exact_item[postgres]`
2. **23 tests** in 4 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_households'`
   - starts at: `(test body)` x23
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_solo_household_calls_per_user_once`
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_paired_household_calls_per_user_once_with_source_loader`
3. **3 tests** in 1 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_household_schedules'`
   - starts at: `(test body)` x3
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_repairs_existing_drift`
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_only_syncs_from_primary_not_partner`
4. **2 tests** in 2 files: `AttributeError: 'PostgresDatabase' object has no attribute '_init_db'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_scope_migration_preserves_old_rows_and_dedup_behavior`
   - e.g. `tests/test_qa_findings_persist.py::TestRealDBCrud::test_migration_idempotent`
5. **2 tests** in 2 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_email_key"`
   - starts at: `database_pg.py:235` x2
   - e.g. `tests/test_stored_clock.py::test_her_letter_showed_no_time_and_now_shows_one`
   - e.g. `tests/test_action_title_keeps_the_do.py::test_rendered_html_keeps_the_do_half`
6. **2 tests** in 2 files: `AttributeError: 'psycopg2.extensions.connection' object has no attribute 'set_trace_callback'`
   - starts at: `database_pg.py:5539` x2
   - e.g. `tests/test_parked_letter_refold.py::test_preview_is_read_only_and_returns_folded_render`
   - e.g. `tests/test_parked_letter_context_refold.py::test_preview_groups_a_parked_game_triple_without_side_effects`
7. **1 tests** in 1 files: `TypeError: '…' not supported between instances of 'datetime.datetime' and 'str'`
   - starts at: `sms_moments.py:129` x1
   - e.g. `tests/test_sms_moments.py::test_backtest_finds_past_would_have_texted_night`
8. **1 tests** in 1 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_google_id_key"`
   - starts at: `database_pg.py:235` x1
   - e.g. `tests/test_digest_worth.py::test_alix_only_narrow_hides_the_sentence_from_jordan`
9. **1 tests** in 1 files: `psycopg2.UndefinedColumn: column "school_calendar_key" does not exist  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_native_sources.py::test_real_encryption_and_restart_outside_suite_mock`

### Hotspots: app file:line where failures start

| count | location |
|---|---|
| 37 | `database_pg.py:1908` |
| 3 | `database_pg.py:235` |
| 2 | `database_pg.py:5539` |
| 1 | `sms_moments.py:129` |

### App files by failing tests

| count | file |
|---|---|
| 42 | `database_pg.py` |
| 1 | `sms_moments.py` |

## Test itself is SQLite-specific

12 signatures across 7610 tests. These are not app bugs: the test reads a SQLite file directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.

1. **7490 tests** in 464 files: `psycopg2.UndefinedTable: relation "business_repair_classes" does not exist`
   - starts at: `(test body)` x7490
   - e.g. `tests/test_portable_modules_dual.py::test_shim_timestamp_helpers_order_both_text_and_timestamp_columns[sqlite]`
   - e.g. `tests/test_portable_modules_dual.py::test_shim_timestamp_helpers_order_both_text_and_timestamp_columns[postgres]`
2. **78 tests** in 6 files: `AttributeError: 'PostgresDatabase' object has no attribute 'db_path'`
   - starts at: `(test body)` x78
   - e.g. `tests/test_digest_policy_gate.py::test_strict_renderer_never_starts_the_nested_digest_editor`
   - e.g. `tests/test_entitlement_gate.py::TestIsUserEntitled::test_paying_subscriber_is_entitled`
3. **19 tests** in 3 files: `psycopg2.UndefinedFunction: function datetime(unknown, unknown) does not exist`
   - starts at: `(test body)` x19
   - e.g. `tests/test_first_letter_freeze.py::TestReleaser::test_atomic_horizon_proof_never_enters_generic_stale_job_retry`
   - e.g. `tests/test_digest_safety_gate.py::test_stale_hold_triggers_one_rerun`
4. **5 tests** in 4 files: `psycopg2.UndefinedFunction: function datetime(unknown) does not exist`
   - starts at: `(test body)` x5
   - e.g. `tests/test_spend_telemetry.py::test_count_letters_sent_by_day`
   - e.g. `tests/test_on_deck_hidden_filter.py::test_dismissed_events_stay_off_the_dashboard`
5. **4 tests** in 3 files: `psycopg2.SyntaxError: syntax error at or near "PRAGMA"`
   - starts at: `(test body)` x4
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_source_url_migration_preserves_existing_calendar_events`
   - e.g. `tests/test_households.py::TestStateTableHouseholdColumn::test_all_state_tables_have_household_id_column`
6. **4 tests** in 1 files: `sqlite3.OperationalError: no such table: briefing_checkpoints`
   - starts at: `(test body)` x4
   - e.g. `tests/test_image_ocr_outcomes.py::test_deliberate_recovery_after_cooldown_gets_a_fresh_budget`
   - e.g. `tests/test_image_ocr_outcomes.py::test_provider_rejected_part_is_terminal_and_not_no_text`
7. **4 tests** in 2 files: `sqlite3.OperationalError: no such table: pending_events`
   - starts at: `(test body)` x4
   - e.g. `tests/test_admin_retro_replay.py::test_execute_is_refused_and_writes_nothing`
   - e.g. `tests/test_admin_retro_replay.py::test_no_execute_code_path_exists_in_the_route`
8. **2 tests** in 1 files: `AssertionError: {'bytes': 0, 'deleted_old': [], 'duration_s': 0.0, 'error': '…', ...}`
   - starts at: `(test body)` x2
   - e.g. `tests/test_backup_service.py::test_gzip_then_encrypt_then_reverse_matches_snapshot`
   - e.g. `tests/test_backup_service.py::test_run_backup_applies_retention`
9. **1 tests** in 1 files: `psycopg2.UndefinedFunction: operator does not exist: text >= date`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_events_default_as_of_matches_legacy_sql`
10. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function date(unknown, unknown) does not exist`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_actions_default_as_of_matches_legacy_sql`
11. **1 tests** in 1 files: `AssertionError: assert '…' in '…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_backup_service.py::test_missing_config_short_circuits`
12. **1 tests** in 1 files: `AssertionError: table(s) created at runtime that this parity test never builds: {'submitted_sources': ['submitted_sources.py'], 'business_report_quality_leases': ['bu`
   - starts at: `(test body)` x1
   - e.g. `tests/test_schema_parity_sqlite_postgres.py::test_every_runtime_created_table_is_covered`

Files that use sqlite3 directly (87); failures in each:

| file | opens sqlite3.connect | failing tests |
|---|---|---|
| `tests/test_digest_recovery.py` | yes | 41 |
| `tests/test_letter_ledger_source_journal.py` | imports only | 41 |
| `tests/test_entitlement_gate.py` | yes | 40 |
| `tests/test_source_link_audit_apply.py` | yes | 37 |
| `tests/test_missed_digest_watchdog.py` | yes | 36 |
| `tests/test_lifecycle_money_protection.py` | yes | 35 |
| `tests/test_entitlement_warn_interlock.py` | yes | 33 |
| `tests/test_admin_unforge_keeps.py` | yes | 32 |
| `tests/test_attachment_transcripts.py` | yes | 32 |
| `tests/test_admin_unhide_judge_participant.py` | imports only | 31 |
| `tests/test_report_store.py` | yes | 31 |
| `tests/test_judge_dryrun_gate.py` | imports only | 30 |
| `tests/test_letter_ledger_journal_renderer.py` | yes | 30 |
| `tests/test_pairing_flow.py` | imports only | 28 |
| `tests/test_dedup_resurrect_machine_hides.py` | imports only | 27 |
| `tests/test_digests_stopped.py` | yes | 26 |
| `tests/test_grade_regrade_sweep.py` | yes | 26 |
| `tests/test_signup_v2.py` | imports only | 25 |
| `tests/test_briefing_state.py` | yes | 23 |
| `tests/test_render_manifest.py` | imports only | 22 |
| `tests/test_briefing_source_checkpoints.py` | yes | 20 |
| `tests/test_admin_attribution_retro_sweep.py` | imports only | 19 |
| `tests/test_business_report_quality.py` | yes | 19 |
| `tests/test_briefing_checkpoints.py` | yes | 18 |
| `tests/test_judge_replay_redteam.py` | yes | 17 |
| `tests/test_assembly_contract.py` | imports only | 16 |
| `tests/test_honoree_mismatch.py` | yes | 16 |
| `tests/test_households.py` | imports only | 16 |
| `tests/test_backfill_provenance.py` | imports only | 15 |
| `tests/test_door_kid_restamp.py` | imports only | 15 |
| `tests/test_business_report_data.py` | yes | 14 |
| `tests/test_backfill_title_parity.py` | imports only | 13 |
| `tests/test_keep_provenance.py` | imports only | 12 |
| `tests/test_named_kid_hide_floor.py` | imports only | 12 |
| `tests/test_event_reconcile.py` | imports only | 11 |
| `tests/test_first_digest_on_schedule.py` | imports only | 11 |
| `tests/test_classroom_sandbox_safety.py` | yes | 10 |
| `tests/test_grade_confirmed_stamp.py` | imports only | 10 |
| `tests/test_admin_hide_item.py` | imports only | 9 |
| `tests/test_admin_unhide_critic_falsepos.py` | imports only | 8 |
| `tests/test_dup_send_guard_slot_window.py` | yes | 8 |
| `tests/test_admin_reattribute_named_kid.py` | imports only | 7 |
| `tests/test_admin_clue_cleanup.py` | imports only | 6 |
| `tests/test_admin_unhide_judge_fulfill.py` | imports only | 6 |
| `tests/test_apply_discovered_kids_cleanup.py` | yes | 6 |
| `tests/test_apply_phase2_consolidation.py` | yes | 6 |
| `tests/test_classroom_opening_receipts.py` | imports only | 6 |
| `tests/test_reattribute_camp_corrections.py` | imports only | 6 |
| `tests/test_schema_drift.py` | yes | 6 |
| `tests/test_admin_grade_attr_sweep.py` | imports only | 5 |
| `tests/test_image_ocr_outcomes.py` | yes | 5 |
| `tests/test_school_calendar_lookup_safety.py` | yes | 5 |
| `tests/test_backup_service.py` | yes | 3 |
| `tests/test_critic_demote_reversible.py` | imports only | 3 |
| `tests/test_admin_retro_replay.py` | yes | 2 |
| `tests/test_admin_unhide_reason.py` | yes | 2 |
| `tests/test_date_authority.py` | yes | 2 |
| `tests/test_user_local_as_of.py` | imports only | 2 |
| `tests/test_admin_judge_replay_hidden_actions.py` | yes | 1 |
| `tests/test_digest_policy_gate.py` | yes | 1 |
| `tests/test_fix_meg_spotcheck.py` | imports only | 1 |
| `tests/test_freeze_skipped_attempts.py` | yes | 1 |
| `tests/test_letter_ledger_shadow_safety.py` | yes | 1 |
| `tests/test_letter_ledger_source_capacity.py` | yes | 1 |
| `tests/test_schema_parity_sqlite_postgres.py` | yes | 1 |
| `tests/test_admin_review_wrong_date_orphans.py` | imports only | 0 |
| `tests/test_admin_unhide_named_kid_floor.py` | imports only | 0 |
| `tests/test_backfill_todo_not_event.py` | imports only | 0 |
| `tests/test_briefing_changes.py` | yes | 0 |
| `tests/test_business_report_prepare.py` | yes | 0 |
| `tests/test_db_backend_switch.py` | imports only | 0 |
| `tests/test_drip_backlog_expire.py` | yes | 0 |
| `tests/test_dual_write_parity_check.py` | yes | 0 |
| `tests/test_judge_render_reconcile.py` | imports only | 0 |
| `tests/test_letter_ledger_legacy_backlog.py` | yes | 0 |
| `tests/test_log_digest_after_first_recipient.py` | imports only | 0 |
| `tests/test_main_action_persist.py` | imports only | 0 |
| `tests/test_manifest_rerender_parity.py` | imports only | 0 |
| `tests/test_postgres_backfill_email_dates.py` | yes | 0 |
| `tests/test_postgres_backfill_hardening.py` | yes | 0 |
| `tests/test_postgres_backfill_preflight.py` | yes | 0 |
| `tests/test_postgres_backfill_verify.py` | yes | 0 |
| `tests/test_postgres_portable_sql.py` | yes | 0 |
| `tests/test_retro_cleanup.py` | imports only | 0 |
| `tests/test_source_link_release_audit.py` | yes | 0 |
| `tests/test_source_link_repair.py` | imports only | 0 |
| `tests/test_todo_hygiene.py` | imports only | 0 |

## Foreign-key violations

5 signatures across 122 tests. SQLite never enforced the foreign keys the Postgres schema has, so a test (or a fixture) that writes a child row for a user that does not exist, or deletes a parent first, passes on SQLite and fails here. Mostly fixtures; check the app-side ones (delete order) before dismissing.

1. **78 tests** in 8 files: `psycopg2.ForeignKeyViolation: insert or update on table "pending_events" violates foreign key constraint "pending_events_user_id_fkey"`
   - starts at: `database_pg.py:1973` x78
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_event_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_neither_path_surfaces_marketing`
2. **23 tests** in 8 files: `psycopg2.ForeignKeyViolation: insert or update on table "action_items" violates foreign key constraint "action_items_user_id_fkey"`
   - starts at: `database_pg.py:2943` x23
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_action_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_on_marketing_action_still_excluded`
3. **10 tests** in 1 files: `psycopg2.ForeignKeyViolation: update or delete on table "users" violates foreign key constraint "households_primary_user_id_fkey" on table "households"`
   - starts at: `(test body)` x10
   - e.g. `tests/test_database_dual.py::test_find_orphaned_households_no_other_member_plans_deactivate[sqlite]`
   - e.g. `tests/test_database_dual.py::test_find_orphaned_households_no_other_member_plans_deactivate[postgres]`
4. **7 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "households" violates foreign key constraint "households_primary_user_id_fkey"`
   - starts at: `(test body)` x7
   - e.g. `tests/test_admin_delivery_audit.py::test_404_without_key`
   - e.g. `tests/test_admin_delivery_audit.py::test_404_wrong_key`
5. **4 tests** in 1 files: `psycopg2.ForeignKeyViolation: update or delete on table "households" violates foreign key constraint "household_invites_household_id_fkey" on table "household_invites"`
   - starts at: `database_pg.py:473` x4
   - e.g. `tests/test_database_dual.py::test_delete_user_cancels_own_open_household_invite[sqlite]`
   - e.g. `tests/test_database_dual.py::test_delete_user_cancels_own_open_household_invite[postgres]`

## Needs triage (no Postgres error visible)

19 signatures across 55 tests. Usually a behaviour difference (ordering, case, timestamp type, boolean vs int) that does not raise.

1. **16 tests** in 3 files: `IndexError: list index out of range`
   - starts at: `(test body)` x16
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_live_accepts_self_contained_amendment_without_legacy_baseline`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_bound_alias_context_survives_multi_row_projection_and_durable_replay`
2. **8 tests** in 1 files: `AssertionError: assert 'missing_source_baseline' == 'unproven_sel...ned_amendment'`
   - starts at: `(test body)` x8
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM. Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22. Activities start at 4:30pm.]`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM / Riverdale varsity soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.]`
3. **6 tests** in 2 files: `AssertionError: assert '…' == '…'`
   - starts at: `(test body)` x6
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[mps-2026-27-Keewaydin Elementary-https://resources.finalsite.net/images/v1773169079/mplsk12mnus/ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf]`
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[fwisd-waverly-park-2026-27-Waverly Park-https://resources.finalsite.net/images/v1789593116/fwisdorg/jucfh8l7efkl4n1nio8g/Calendar-2026-2027_Traditional-English.pdf]`
4. **6 tests** in 1 files: `KeyError: 'event_id'`
   - starts at: `(test body)` x6
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[False]`
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[True]`
5. **3 tests** in 2 files: `AssertionError: assert '…' in '<!DOCTYPE html>\n<html lang="en">\n<head>\n <meta charset="UTF-8">\n <meta name="viewport" content="width=devic...8,0.5); margin-top: 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_recipient_removed_notice.py::TestSettingsSurface::test_shows_removed_themselves_with_the_date`
   - e.g. `tests/test_digests_archive.py::test_archive_renders_rows_newest_first`
6. **2 tests** in 1 files: `AssertionError: assert '…' != '…'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[sqlite]`
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[postgres]`
7. **2 tests** in 1 files: `AssertionError: assert (0, 1) == (1, 1)`
   - starts at: `(test body)` x2
   - e.g. `tests/test_submitted_sources.py::test_save_precedes_parser_and_canonical_forward_id_overrides_writer`
   - e.g. `tests/test_submitted_sources.py::test_sms_cannot_be_relabelled_as_gmail_by_parser`
8. **1 tests** in 1 files: `AssertionError: assert N == N`
   - starts at: `(test body)` x1
   - e.g. `tests/test_item_email_links.py::test_retained_forward_is_escaped_and_never_looked_up_in_gmail`
9. **1 tests** in 1 files: `AssertionError: assert [] == [('…', '…')]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_item_email_links.py::test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable`
10. **1 tests** in 1 files: `AssertionError: assert False is True`
   - starts at: `(test body)` x1
   - e.g. `tests/test_admin_judge_replay_hidden_actions.py::test_row_dismissed_mid_job_is_not_unhidden`
11. **1 tests** in 1 files: `AssertionError: assert 1 == 2`
   - starts at: `(test body)` x1
   - e.g. `tests/test_image_ocr_outcomes.py::test_reservation_is_on_disk_before_the_provider_is_called`
12. **1 tests** in 1 files: `TypeError: '…' not supported between instances of 'datetime.datetime' and 'str'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_school_calendar_always_looks.py::test_a_missed_refresh_waits_before_trying_the_page_again`
13. **1 tests** in 1 files: `AssertionError: assert '…' not in {'…', '…'}`
   - starts at: `(test body)` x1
   - e.g. `tests/test_founder_account_alerts.py::test_pending_signup_is_excluded_from_reauth_rescue_but_real_google_user_is_detected`
14. **1 tests** in 1 files: `AssertionError: assert ({'created_at'...</html>'…'created_at'…', ...}`
   - starts at: `(test body)` x1
   - e.g. `tests/test_parked_letter_refold.py::test_execute_preserves_hold_metadata_and_saves_recoverable_rows`
15. **1 tests** in 1 files: `AssertionError: assert datetime.datetime(N, 6, 30, 11, 4, 53) == '…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_fix_meg_spotcheck.py::test_execute_leaves_other_rows_untouched`
16. **1 tests** in 1 files: `AssertionError: assert '…' in '<!doctype html>\n<html lang=en>\n<title>Redirecting...</title>\n<h1>Redirecting...</h1>\n<p>You should be redirected automatically to t`
   - starts at: `(test body)` x1
   - e.g. `tests/test_digests_archive.py::test_partner_prepairing_digests_still_reachable`
17. **1 tests** in 1 files: `AssertionError: assert [{'original_j...67ea682c9d8'}] == []`
   - starts at: `(test body)` x1
   - e.g. `tests/test_briefing_checkpoint_lifecycle.py::test_live_checkpoint_lease_blocks_elapsed_time_watchdog`
18. **1 tests** in 1 files: `KeyError: 'timezone'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_customer_reminder_send_boundary.py::test_real_selectors_preserve_customer_timezone_and_processor_uses_it`
19. **1 tests** in 1 files: `AssertionError: assert [] == [{'email': '…'id'…'u1'}]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_letter_ledger_shadow_safety.py::test_customer_reader_is_query_only`

## Full failure list

Per-test classification is in `/var/tmp/dn_pg/suite/failures.json`.
