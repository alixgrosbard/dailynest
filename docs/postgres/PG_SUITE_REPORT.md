# Postgres suite report

Generated 2026-10-01 04:14 by `scripts/pg_suite_report.py` (junit: `/var/tmp/dn_pg/suite/junit.xml`). Measurement only: no application code was changed to produce this.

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
| tests | 18350 |
| passed | 17396 |
| failed | 796 |
| error | 47 |
| skipped | 111 |

| Category (of 843 failing/erroring) | tests |
|---|---|
| App breaks on Postgres | 252 |
| Test itself is SQLite-specific | 275 |
| Foreign-key violation (test fixture inserts rows SQLite never checked) | 212 |
| Timeouts / hangs | 0 |
| Assertion or other failure, no Postgres error seen (needs triage) | 104 |

363 of the failures are in test files that import/open `sqlite3` themselves (203 of those classified as SQLite-specific tests; the rest started inside app code and stay in the app bucket). 87 test files use sqlite3 directly in total.

How a failure is classified: the traceback is read for the innermost frame that is application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres error is raised or was swallowed by the app (it shows in the captured output) the signature is that Postgres error. A failure with no app frame whose error mentions sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.

## App breaks on Postgres: top signatures

19 distinct signatures across 252 tests.

1. **76 tests** in 15 files: `psycopg2.UndefinedColumn: column "school_calendar_key" does not exist`
   - starts at: `database_pg.py:1908` x76
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestFlagOffPinned::test_hidden_event_still_swallows_rearrival`
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestJudgeHideResurrects::test_hidden_judge_event_resurrects_on_rearrival`
2. **61 tests** in 10 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_households'`
   - starts at: `(test body)` x61
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_solo_household_calls_per_user_once`
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_paired_household_calls_per_user_once_with_source_loader`
3. **34 tests** in 2 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "1st"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x34
   - e.g. `tests/test_unsure_kid_blank_everywhere.py::TestThePrinterNeverInventsFamily::test_non_answer_prints_nothing[]`
   - e.g. `tests/test_unsure_kid_blank_everywhere.py::TestThePrinterNeverInventsFamily::test_non_answer_prints_nothing[   ]`
4. **24 tests** in 1 files: `psycopg2.Error: function replace(timestamp without time zone, unknown, unknown) does not exist  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x24
   - e.g. `tests/test_admin_unforge_keeps.py::test_only_the_three_buckets_are_candidates`
   - e.g. `tests/test_admin_unforge_keeps.py::test_a_row_one_second_outside_a_bucket_is_rejected`
5. **19 tests** in 1 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "3rd"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x19
   - e.g. `tests/test_school_calendar_fleet.py::test_fleet_on_puts_stored_days_off_in_a_real_familys_letter`
   - e.g. `tests/test_school_calendar_fleet.py::test_fleet_off_the_same_family_gets_no_closure_at_all`
6. **11 tests** in 1 files: `ValueError: this repair is already approved or in progress`
   - starts at: `business_report_repairs.py:492` x11
   - e.g. `tests/test_business_report_repairs.py::test_new_family_during_proposal_email_requires_fresh_proposal`
   - e.g. `tests/test_business_report_repairs.py::test_new_family_before_approval_requires_fresh_proposal`
7. **7 tests** in 7 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_email_key"`
   - starts at: `database_pg.py:235` x7
   - e.g. `tests/test_coming_up_adaptive.py::test_whale_runs_tier_one_only_and_protects_the_never_drop_set`
   - e.g. `tests/test_stored_clock.py::test_her_letter_showed_no_time_and_now_shows_one`
8. **3 tests** in 1 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_household_schedules'`
   - starts at: `(test body)` x3
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_repairs_existing_drift`
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_only_syncs_from_primary_not_partner`
9. **3 tests** in 1 files: `TypeError: 'datetime.datetime' object is not subscriptable`
   - starts at: `web_server.py:8281` x3
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_renders_when_authed`
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_lists_only_own_items`
10. **3 tests** in 1 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "idx_pending_events_dedup"`
   - starts at: `digest_control_rows.py:164` x3
   - e.g. `tests/test_source_calendar_merge.py::test_email_siblings_and_clocks_survive_separate_school_index[sqlite]`
   - e.g. `tests/test_source_calendar_merge.py::test_email_siblings_and_clocks_survive_separate_school_index[postgres]`
11. **2 tests** in 2 files: `AttributeError: 'PostgresDatabase' object has no attribute '_init_db'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_scope_migration_preserves_old_rows_and_dedup_behavior`
   - e.g. `tests/test_qa_findings_persist.py::TestRealDBCrud::test_migration_idempotent`
12. **2 tests** in 2 files: `AttributeError: 'psycopg2.extensions.connection' object has no attribute 'set_trace_callback'`
   - starts at: `database_pg.py:5537` x2
   - e.g. `tests/test_parked_letter_refold.py::test_preview_is_read_only_and_returns_folded_render`
   - e.g. `tests/test_parked_letter_context_refold.py::test_preview_groups_a_parked_game_triple_without_side_effects`
13. **1 tests** in 1 files: `TypeError: '…' not supported between instances of 'datetime.datetime' and 'str'`
   - starts at: `sms_moments.py:129` x1
   - e.g. `tests/test_sms_moments.py::test_backtest_finds_past_would_have_texted_night`
14. **1 tests** in 1 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_google_id_key"`
   - starts at: `database_pg.py:235` x1
   - e.g. `tests/test_digest_worth.py::test_alix_only_narrow_hides_the_sentence_from_jordan`
15. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function substr(timestamp without time zone, integer, integer) does not exist`
   - starts at: `web_server.py:33546` x1
   - e.g. `tests/test_web.py::TestScheduleDriftAudit::test_lists_drifted_household_only`
16. **1 tests** in 1 files: `ValueError: a linked Cursor task link is required`
   - starts at: `business_report_repairs.py:575` x1
   - e.g. `tests/test_business_report_repairs.py::test_repair_cannot_start_before_explicit_ok`
17. **1 tests** in 1 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "Pre-K"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x1
   - e.g. `tests/test_school_calendar_fleet.py::test_a_division_scoped_day_reaches_the_letter_in_its_own_words`
18. **1 tests** in 1 files: `psycopg2.InvalidDatetimeFormat: invalid input syntax for type timestamp: "whenever"  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_connect_tokens.py::TestVerification::test_unparseable_expiry_grants_nothing`
19. **1 tests** in 1 files: `psycopg2.InvalidDatetimeFormat: invalid input syntax for type timestamp: "not-a-timestamp"  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_catch_up_account_age.py::test_unreadable_created_at_fails_open`

### Hotspots: app file:line where failures start

| count | location |
|---|---|
| 76 | `database_pg.py:1908` |
| 54 | `database_pg.py:1314` |
| 11 | `business_report_repairs.py:492` |
| 8 | `database_pg.py:235` |
| 3 | `web_server.py:8281` |
| 3 | `digest_control_rows.py:164` |
| 2 | `database_pg.py:5537` |
| 1 | `sms_moments.py:129` |
| 1 | `web_server.py:33546` |
| 1 | `business_report_repairs.py:575` |

### App files by failing tests

| count | file |
|---|---|
| 140 | `database_pg.py` |
| 12 | `business_report_repairs.py` |
| 4 | `web_server.py` |
| 3 | `digest_control_rows.py` |
| 1 | `sms_moments.py` |

## Test itself is SQLite-specific

19 signatures across 275 tests. These are not app bugs: the test reads a SQLite file directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.

1. **157 tests** in 14 files: `AttributeError: 'PostgresDatabase' object has no attribute 'db_path'`
   - starts at: `(test body)` x157
   - e.g. `tests/test_digest_policy_gate.py::test_strict_renderer_never_starts_the_nested_digest_editor`
   - e.g. `tests/test_entitlement_gate.py::TestIsUserEntitled::test_paying_subscriber_is_entitled`
2. **53 tests** in 17 files: `psycopg2.UndefinedFunction: function datetime(unknown, unknown) does not exist`
   - starts at: `(test body)` x53
   - e.g. `tests/test_first_letter_freeze.py::TestReleaser::test_atomic_horizon_proof_never_enters_generic_stale_job_retry`
   - e.g. `tests/test_digest_safety_gate.py::test_stale_hold_triggers_one_rerun`
3. **22 tests** in 4 files: `sqlite3.OperationalError: no such table: pending_events`
   - starts at: `(test body)` x22
   - e.g. `tests/test_admin_unforge_keeps.py::test_dry_run_writes_nothing`
   - e.g. `tests/test_admin_unforge_keeps.py::test_execute_clears_only_user_unhidden_at`
4. **11 tests** in 7 files: `psycopg2.SyntaxError: syntax error at or near "PRAGMA"`
   - starts at: `(test body)` x11
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_source_url_migration_preserves_existing_calendar_events`
   - e.g. `tests/test_grade_advance_batch.py::test_grade_advanced_at_column_exists`
5. **8 tests** in 3 files: `sqlite3.OperationalError: no such table: briefing_checkpoints`
   - starts at: `(test body)` x8
   - e.g. `tests/test_image_ocr_outcomes.py::test_deliberate_recovery_after_cooldown_gets_a_fresh_budget`
   - e.g. `tests/test_image_ocr_outcomes.py::test_provider_rejected_part_is_terminal_and_not_no_text`
6. **6 tests** in 5 files: `psycopg2.UndefinedFunction: function datetime(unknown) does not exist`
   - starts at: `(test body)` x6
   - e.g. `tests/test_spend_telemetry.py::test_count_letters_sent_by_day`
   - e.g. `tests/test_marketing_shadow_activate.py::test_dismiss_count_is_distinct_users_not_rows`
7. **4 tests** in 1 files: `sqlite3.OperationalError: no such table: attachment_transcripts`
   - starts at: `(test body)` x4
   - e.g. `tests/test_attachment_transcripts.py::test_miss_then_complete_then_hit_counts_uses`
   - e.g. `tests/test_attachment_transcripts.py::test_stored_text_is_not_plaintext_on_disk`
8. **2 tests** in 1 files: `AssertionError: {'bytes': 0, 'deleted_old': [], 'duration_s': 0.0, 'error': '…', ...}`
   - starts at: `(test body)` x2
   - e.g. `tests/test_backup_service.py::test_gzip_then_encrypt_then_reverse_matches_snapshot`
   - e.g. `tests/test_backup_service.py::test_run_backup_applies_retention`
9. **2 tests** in 1 files: `psycopg2.UndefinedTable: relation "sqlite_master" does not exist`
   - starts at: `(test body)` x2
   - e.g. `tests/test_delete_user_orphan_cleanup.py::test_every_user_id_table_is_covered_or_explicitly_special`
   - e.g. `tests/test_delete_user_orphan_cleanup.py::test_cleanup_tables_list_has_no_stale_entries`
10. **1 tests** in 1 files: `psycopg2.UndefinedFunction: operator does not exist: text >= date`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_events_default_as_of_matches_legacy_sql`
11. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function date(unknown, unknown) does not exist`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_actions_default_as_of_matches_legacy_sql`
12. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: children`
   - starts at: `(test body)` x1
   - e.g. `tests/test_grade_regrade_sweep.py::test_candidate_set_is_recomputed_from_CURRENT_grades`
13. **1 tests** in 1 files: `AssertionError: assert '…' in '…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_backup_service.py::test_missing_config_short_circuits`
14. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: main.briefing_checkpoints`
   - starts at: `(test body)` x1
   - e.g. `tests/test_briefing_checkpoints.py::test_failed_checkpoint_update_rolls_back_to_last_complete_payload`
15. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: briefing_builds`
   - starts at: `(test body)` x1
   - e.g. `tests/test_briefing_checkpoints.py::test_build_identity_includes_manifest_and_pipeline_version`

Files that use sqlite3 directly (87); failures in each:

| file | opens sqlite3.connect | failing tests |
|---|---|---|
| `tests/test_entitlement_gate.py` | yes | 40 |
| `tests/test_entitlement_warn_interlock.py` | yes | 33 |
| `tests/test_admin_unforge_keeps.py` | yes | 30 |
| `tests/test_digest_recovery.py` | yes | 29 |
| `tests/test_missed_digest_watchdog.py` | yes | 27 |
| `tests/test_dedup_resurrect_machine_hides.py` | imports only | 26 |
| `tests/test_households.py` | imports only | 16 |
| `tests/test_grade_regrade_sweep.py` | yes | 14 |
| `tests/test_pairing_flow.py` | imports only | 14 |
| `tests/test_keep_provenance.py` | imports only | 12 |
| `tests/test_assembly_contract.py` | imports only | 11 |
| `tests/test_backfill_title_parity.py` | imports only | 11 |
| `tests/test_first_digest_on_schedule.py` | imports only | 11 |
| `tests/test_backfill_provenance.py` | imports only | 9 |
| `tests/test_business_report_data.py` | yes | 7 |
| `tests/test_dup_send_guard_slot_window.py` | yes | 7 |
| `tests/test_briefing_checkpoints.py` | yes | 6 |
| `tests/test_honoree_mismatch.py` | yes | 6 |
| `tests/test_attachment_transcripts.py` | yes | 5 |
| `tests/test_classroom_opening_receipts.py` | imports only | 5 |
| `tests/test_image_ocr_outcomes.py` | yes | 5 |
| `tests/test_school_calendar_lookup_safety.py` | yes | 5 |
| `tests/test_digests_stopped.py` | yes | 4 |
| `tests/test_letter_ledger_journal_renderer.py` | yes | 4 |
| `tests/test_backup_service.py` | yes | 3 |
| `tests/test_lifecycle_money_protection.py` | yes | 3 |
| `tests/test_admin_retro_replay.py` | yes | 2 |
| `tests/test_admin_unhide_reason.py` | yes | 2 |
| `tests/test_briefing_source_checkpoints.py` | yes | 2 |
| `tests/test_date_authority.py` | yes | 2 |
| `tests/test_user_local_as_of.py` | imports only | 2 |
| `tests/test_admin_judge_replay_hidden_actions.py` | yes | 1 |
| `tests/test_digest_policy_gate.py` | yes | 1 |
| `tests/test_fix_meg_spotcheck.py` | imports only | 1 |
| `tests/test_freeze_skipped_attempts.py` | yes | 1 |
| `tests/test_judge_replay_redteam.py` | yes | 1 |
| `tests/test_letter_ledger_shadow_safety.py` | yes | 1 |
| `tests/test_letter_ledger_source_capacity.py` | yes | 1 |
| `tests/test_postgres_portable_sql.py` | yes | 1 |
| `tests/test_report_store.py` | yes | 1 |
| `tests/test_schema_drift.py` | yes | 1 |
| `tests/test_admin_attribution_retro_sweep.py` | imports only | 0 |
| `tests/test_admin_clue_cleanup.py` | imports only | 0 |
| `tests/test_admin_grade_attr_sweep.py` | imports only | 0 |
| `tests/test_admin_hide_item.py` | imports only | 0 |
| `tests/test_admin_reattribute_named_kid.py` | imports only | 0 |
| `tests/test_admin_review_wrong_date_orphans.py` | imports only | 0 |
| `tests/test_admin_unhide_critic_falsepos.py` | imports only | 0 |
| `tests/test_admin_unhide_judge_fulfill.py` | imports only | 0 |
| `tests/test_admin_unhide_judge_participant.py` | imports only | 0 |
| `tests/test_admin_unhide_named_kid_floor.py` | imports only | 0 |
| `tests/test_apply_discovered_kids_cleanup.py` | yes | 0 |
| `tests/test_apply_phase2_consolidation.py` | yes | 0 |
| `tests/test_backfill_todo_not_event.py` | imports only | 0 |
| `tests/test_briefing_changes.py` | yes | 0 |
| `tests/test_briefing_state.py` | yes | 0 |
| `tests/test_business_report_prepare.py` | yes | 0 |
| `tests/test_business_report_quality.py` | yes | 0 |
| `tests/test_classroom_sandbox_safety.py` | yes | 0 |
| `tests/test_critic_demote_reversible.py` | imports only | 0 |
| `tests/test_db_backend_switch.py` | imports only | 0 |
| `tests/test_door_kid_restamp.py` | imports only | 0 |
| `tests/test_drip_backlog_expire.py` | yes | 0 |
| `tests/test_dual_write_parity_check.py` | yes | 0 |
| `tests/test_event_reconcile.py` | imports only | 0 |
| `tests/test_grade_confirmed_stamp.py` | imports only | 0 |
| `tests/test_judge_dryrun_gate.py` | imports only | 0 |
| `tests/test_judge_render_reconcile.py` | imports only | 0 |
| `tests/test_letter_ledger_legacy_backlog.py` | yes | 0 |
| `tests/test_letter_ledger_source_journal.py` | imports only | 0 |
| `tests/test_log_digest_after_first_recipient.py` | imports only | 0 |
| `tests/test_main_action_persist.py` | imports only | 0 |
| `tests/test_manifest_rerender_parity.py` | imports only | 0 |
| `tests/test_named_kid_hide_floor.py` | imports only | 0 |
| `tests/test_postgres_backfill_email_dates.py` | yes | 0 |
| `tests/test_postgres_backfill_hardening.py` | yes | 0 |
| `tests/test_postgres_backfill_preflight.py` | yes | 0 |
| `tests/test_postgres_backfill_verify.py` | yes | 0 |
| `tests/test_reattribute_camp_corrections.py` | imports only | 0 |
| `tests/test_render_manifest.py` | imports only | 0 |
| `tests/test_retro_cleanup.py` | imports only | 0 |
| `tests/test_schema_parity_sqlite_postgres.py` | yes | 0 |
| `tests/test_signup_v2.py` | imports only | 0 |
| `tests/test_source_link_audit_apply.py` | yes | 0 |
| `tests/test_source_link_release_audit.py` | yes | 0 |
| `tests/test_source_link_repair.py` | imports only | 0 |
| `tests/test_todo_hygiene.py` | imports only | 0 |

## Foreign-key violations

8 signatures across 212 tests. SQLite never enforced the foreign keys the Postgres schema has, so a test (or a fixture) that writes a child row for a user that does not exist, or deletes a parent first, passes on SQLite and fails here. Mostly fixtures; check the app-side ones (delete order) before dismissing.

1. **91 tests** in 9 files: `psycopg2.ForeignKeyViolation: insert or update on table "pending_events" violates foreign key constraint "pending_events_user_id_fkey"`
   - starts at: `database_pg.py:1973` x80, `(test body)` x11
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_event_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_neither_path_surfaces_marketing`
2. **78 tests** in 15 files: `psycopg2.ForeignKeyViolation: insert or update on table "action_items" violates foreign key constraint "action_items_user_id_fkey"`
   - starts at: `database_pg.py:2943` x78
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_action_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_on_marketing_action_still_excluded`
3. **14 tests** in 2 files: `psycopg2.ForeignKeyViolation: update or delete on table "users" violates foreign key constraint "households_primary_user_id_fkey" on table "households"`
   - starts at: `(test body)` x14
   - e.g. `tests/test_orphaned_household_repair.py::TestRepairOrphanedHouseholdsEndpoint::test_dry_run_reports_solo_orphan_zero_writes`
   - e.g. `tests/test_orphaned_household_repair.py::TestRepairOrphanedHouseholdsEndpoint::test_dry_run_reports_paired_orphan_plans_promote`
4. **10 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "user_tokens" violates foreign key constraint "user_tokens_user_id_fkey"`
   - starts at: `database_pg.py:1026` x10
   - e.g. `tests/test_token_refresh_reliability.py::test_conditional_token_mutations_require_exact_snapshot`
   - e.g. `tests/test_token_refresh_reliability.py::test_invalid_grant_does_not_delete_concurrent_reconnect`
5. **7 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "households" violates foreign key constraint "households_primary_user_id_fkey"`
   - starts at: `(test body)` x7
   - e.g. `tests/test_admin_delivery_audit.py::test_404_without_key`
   - e.g. `tests/test_admin_delivery_audit.py::test_404_wrong_key`
6. **5 tests** in 2 files: `psycopg2.ForeignKeyViolation: update or delete on table "households" violates foreign key constraint "household_invites_household_id_fkey" on table "household_invites"`
   - starts at: `database_pg.py:473` x5
   - e.g. `tests/test_orphaned_household_repair.py::TestAdminDeleteUser::test_cancels_open_household_invite_sent_by_deleted_user`
   - e.g. `tests/test_database_dual.py::test_delete_user_cancels_own_open_household_invite[sqlite]`
7. **4 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "digest_history" violates foreign key constraint "digest_history_user_id_fkey"`
   - starts at: `database_pg.py:4308` x4
   - e.g. `tests/test_classroom_opening_receipts.py::test_log_digest_records_only_requested_receipts_for_same_user`
   - e.g. `tests/test_classroom_opening_receipts.py::test_duplicate_delivery_receipts_are_idempotent`
8. **3 tests** in 1 files: `psycopg2.ForeignKeyViolation: update or delete on table "users" violates foreign key constraint "blocked_senders_user_id_fkey" on table "blocked_senders"`
   - starts at: `(test body)` x3
   - e.g. `tests/test_delete_user_orphan_cleanup.py::TestCleanupOrphanedUserRefsEndpoint::test_dry_run_reports_without_deleting`
   - e.g. `tests/test_delete_user_orphan_cleanup.py::TestCleanupOrphanedUserRefsEndpoint::test_execute_removes_only_the_orphans`

## Needs triage (no Postgres error visible)

59 signatures across 104 tests. Usually a behaviour difference (ordering, case, timestamp type, boolean vs int) that does not raise.

1. **9 tests** in 3 files: `AssertionError: assert 0 == 1`
   - starts at: `(test body)` x9
   - e.g. `tests/test_digests_stopped.py::TestMigration::test_migration_is_idempotent`
   - e.g. `tests/test_backfill_provenance.py::TestCarryForward::test_carry_on_inherits_sender_and_subject`
2. **8 tests** in 1 files: `AssertionError: assert 'missing_source_baseline' == 'unproven_sel...ned_amendment'`
   - starts at: `(test body)` x8
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM. Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22. Activities start at 4:30pm.]`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM / Riverdale varsity soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.]`
3. **6 tests** in 2 files: `AssertionError: assert '…' == '…'`
   - starts at: `(test body)` x6
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[mps-2026-27-Keewaydin Elementary-https://resources.finalsite.net/images/v1773169079/mplsk12mnus/ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf]`
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[fwisd-waverly-park-2026-27-Waverly Park-https://resources.finalsite.net/images/v1789593116/fwisdorg/jucfh8l7efkl4n1nio8g/Calendar-2026-2027_Traditional-English.pdf]`
4. **5 tests** in 3 files: `IndexError: list index out of range`
   - starts at: `(test body)` x5
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_live_accepts_self_contained_amendment_without_legacy_baseline`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_bound_alias_context_survives_multi_row_projection_and_durable_replay`
5. **5 tests** in 2 files: `KeyError: 'event_id'`
   - starts at: `(test body)` x5
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_reloaded_calendar_scope_cannot_borrow_a_newsletter_source`
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_two_school_readback_keeps_exactly_two_scoped_rows[False]`
6. **4 tests** in 4 files: `AssertionError: assert False is True`
   - starts at: `(test body)` x4
   - e.g. `tests/test_admin_judge_replay_hidden_actions.py::test_row_dismissed_mid_job_is_not_unhidden`
   - e.g. `tests/test_letter_ledger_journal_renderer.py::test_application_report_has_explicit_claim_contract`
7. **4 tests** in 1 files: `AssertionError: assert 'skipped' == 'ticked'`
   - starts at: `(test body)` x4
   - e.g. `tests/test_founder_checkin.py::test_the_note_waits_for_seven_briefings`
   - e.g. `tests/test_founder_checkin.py::test_it_is_one_note_not_two`
8. **3 tests** in 3 files: `AssertionError: assert N == N`
   - starts at: `(test body)` x3
   - e.g. `tests/test_item_email_links.py::test_retained_forward_is_escaped_and_never_looked_up_in_gmail`
   - e.g. `tests/test_business_report_repairs.py::test_admin_proposal_requires_key_and_returns_email_receipt`
9. **3 tests** in 2 files: `AssertionError: assert '…' in '<!DOCTYPE html>\n<html lang="en">\n<head>\n <meta charset="UTF-8">\n <meta name="viewport" content="width=devic...8,0.5); margin-top: 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_recipient_removed_notice.py::TestSettingsSurface::test_shows_removed_themselves_with_the_date`
   - e.g. `tests/test_digests_archive.py::test_archive_renders_rows_newest_first`
10. **3 tests** in 2 files: `AssertionError: assert 2 == 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_business_report_repairs.py::test_business_group_appears_in_existing_repair_queue`
   - e.g. `tests/test_qa_repair_queue.py::test_same_finding_across_nights_is_one_open_entry`
11. **3 tests** in 2 files: `TypeError: fromisoformat: argument must be str`
   - starts at: `(test body)` x3
   - e.g. `tests/test_deletion_flow.py::test_retention_stale_sub_falls_through_to_trial_extension`
   - e.g. `tests/test_deletion_flow.py::test_retention_trial_user_extends_trial_365d`
12. **2 tests** in 2 files: `AssertionError: {'claim_consumed': False, 'day': '…', 'email': '…', 'error': '…', ...}`
   - starts at: `(test body)` x2
   - e.g. `tests/test_report_store.py::test_a_full_shadow_run_survives_a_wiped_temp_folder`
   - e.g. `tests/test_letter_ledger_journal_renderer.py::test_end_to_end_shadow_writes_only_shadow_artifacts`
13. **2 tests** in 2 files: `AssertionError: assert False`
   - starts at: `(test body)` x2
   - e.g. `tests/test_letter_ledger_journal_renderer.py::test_journals_are_keyed_by_household_not_email_local_part`
   - e.g. `tests/test_briefing_checkpoint_lifecycle.py::test_digest_job_can_renew_its_attached_lease`
14. **2 tests** in 1 files: `Failure: StopIteration`
   - starts at: `(test body)` x2
   - e.g. `tests/test_business_report_repairs.py::test_later_finding_follows_combined_group`
   - e.g. `tests/test_business_report_repairs.py::test_combining_classes_cannot_discard_a_parent_correction_draft`
15. **1 tests** in 1 files: `AssertionError: assert '…' != '…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[sqlite]`
16. **1 tests** in 1 files: `AssertionError: assert 'fb251ab6cf6840fa888cc99a2f027314' != 'fb251ab6cf6840fa888cc99a2f027314'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[postgres]`
17. **1 tests** in 1 files: `AssertionError: assert [] == [('…', '…')]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_item_email_links.py::test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable`
18. **1 tests** in 1 files: `AssertionError: assert 1 == 2`
   - starts at: `(test body)` x1
   - e.g. `tests/test_image_ocr_outcomes.py::test_reservation_is_on_disk_before_the_provider_is_called`
19. **1 tests** in 1 files: `TypeError: 'NoneType' object is not subscriptable`
   - starts at: `(test body)` x1
   - e.g. `tests/test_lifecycle_money_protection.py::TestStaleReclaimIsAtomic::test_two_concurrent_stale_reclaims_only_one_wins`
20. **1 tests** in 1 files: `AssertionError: assert [False, False] == [False, True]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_lifecycle_money_protection.py::TestStaleReclaimIsAtomic::test_two_concurrent_failed_retries_only_one_wins`

## Full failure list

Per-test classification is in `/var/tmp/dn_pg/suite/failures.json`.
