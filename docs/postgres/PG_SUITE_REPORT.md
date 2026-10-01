# Postgres suite report

Generated 2026-10-01 04:00 by `scripts/pg_suite_report.py` (junit: `/var/tmp/dn_pg/suite/junit.xml`). Measurement only: no application code was changed to produce this.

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
| tests | 18226 |
| passed | 17142 |
| failed | 911 |
| error | 61 |
| skipped | 112 |

| Category (of 972 failing/erroring) | tests |
|---|---|
| App breaks on Postgres | 496 |
| Test itself is SQLite-specific | 311 |
| Timeouts / hangs | 4 |
| Assertion or other failure, no Postgres error seen (needs triage) | 161 |

347 of the failures are in test files that import/open `sqlite3` themselves (217 of those classified as SQLite-specific tests; the rest started inside app code and stay in the app bucket). 86 test files use sqlite3 directly in total.

How a failure is classified: the traceback is read for the innermost frame that is application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres error is raised or was swallowed by the app (it shows in the captured output) the signature is that Postgres error. A failure with no app frame whose error mentions sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.

## App breaks on Postgres: top signatures

29 distinct signatures across 496 tests.

1. **88 tests** in 7 files: `psycopg2.ForeignKeyViolation: insert or update on table "pending_events" violates foreign key constraint "pending_events_user_id_fkey"`
   - starts at: `database_pg.py:1973` x88
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_event_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_neither_path_surfaces_marketing`
2. **84 tests** in 14 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2192' in position N: ordinal not in range(N)`
   - starts at: `database_pg.py:4308` x79, `database_pg.py:13228` x3, `digest_sender.py:5618` x2
   - e.g. `tests/test_digest_safety_gate.py::test_preview_allowlist_account_is_never_held`
   - e.g. `tests/test_digest_safety_gate.py::test_kill_switch_bypasses_gate`
3. **78 tests** in 15 files: `psycopg2.ForeignKeyViolation: insert or update on table "action_items" violates foreign key constraint "action_items_user_id_fkey"`
   - starts at: `database_pg.py:2943` x78
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_off_marketing_action_stays_out_of_footer`
   - e.g. `tests/test_marketing_events_hidden_footer.py::test_on_marketing_action_still_excluded`
4. **70 tests** in 17 files: `psycopg2.UndefinedColumn: column "school_calendar_key" does not exist`
   - starts at: `database_pg.py:1908` x70
   - e.g. `tests/test_floor_goldens.py::test_named_kid_floor_refuses_floored_hide[judge_0071_lost_and_found_jack_show-event]`
   - e.g. `tests/test_floor_goldens.py::test_named_kid_floor_refuses_floored_hide[judge_0076_reusable_bag_kindergarten_celebration_oliver_show-event]`
5. **61 tests** in 10 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_households'`
   - starts at: `(test body)` x61
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_solo_household_calls_per_user_once`
   - e.g. `tests/test_digest.py::TestRunDigestForHousehold::test_paired_household_calls_per_user_once_with_source_loader`
6. **34 tests** in 2 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "1st"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x34
   - e.g. `tests/test_unsure_kid_blank_everywhere.py::TestThePrinterNeverInventsFamily::test_non_answer_prints_nothing[]`
   - e.g. `tests/test_unsure_kid_blank_everywhere.py::TestThePrinterNeverInventsFamily::test_non_answer_prints_nothing[   ]`
7. **19 tests** in 1 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "3rd"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x19
   - e.g. `tests/test_school_calendar_fleet.py::test_fleet_on_puts_stored_days_off_in_a_real_familys_letter`
   - e.g. `tests/test_school_calendar_fleet.py::test_fleet_off_the_same_family_gets_no_closure_at_all`
8. **10 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "user_tokens" violates foreign key constraint "user_tokens_user_id_fkey"`
   - starts at: `database_pg.py:1026` x10
   - e.g. `tests/test_token_refresh_reliability.py::test_conditional_token_mutations_require_exact_snapshot`
   - e.g. `tests/test_token_refresh_reliability.py::test_invalid_grant_does_not_delete_concurrent_reconnect`
9. **9 tests** in 4 files: `UnicodeEncodeError: 'ascii' codec can'…'\xb7' in position N: ordinal not in range(N)`
   - starts at: `parked_letter_edit.py:533` x6, `database_pg.py:4308` x3
   - e.g. `tests/test_parked_letter_refold.py::test_execute_preserves_hold_metadata_and_saves_recoverable_rows`
   - e.g. `tests/test_parked_letter_refold.py::test_hold_changed_during_render_cannot_be_overwritten`
10. **7 tests** in 7 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_email_key"`
   - starts at: `database_pg.py:235` x7
   - e.g. `tests/test_coming_up_adaptive.py::test_whale_runs_tier_one_only_and_protects_the_never_drop_set`
   - e.g. `tests/test_stored_clock.py::test_her_letter_showed_no_time_and_now_shows_one`
11. **5 tests** in 2 files: `psycopg2.ForeignKeyViolation: update or delete on table "households" violates foreign key constraint "household_invites_household_id_fkey" on table "household_invites"`
   - starts at: `database_pg.py:473` x5
   - e.g. `tests/test_orphaned_household_repair.py::TestAdminDeleteUser::test_cancels_open_household_invite_sent_by_deleted_user`
   - e.g. `tests/test_database_dual.py::test_delete_user_cancels_own_open_household_invite[sqlite]`
12. **4 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "digest_history" violates foreign key constraint "digest_history_user_id_fkey"`
   - starts at: `database_pg.py:4308` x4
   - e.g. `tests/test_classroom_opening_receipts.py::test_log_digest_records_only_requested_receipts_for_same_user`
   - e.g. `tests/test_classroom_opening_receipts.py::test_duplicate_delivery_receipts_are_idempotent`
13. **3 tests** in 1 files: `AttributeError: 'PostgresDatabase' object has no attribute 'backfill_household_schedules'`
   - starts at: `(test body)` x3
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_repairs_existing_drift`
   - e.g. `tests/test_households.py::TestHouseholdScheduleSync::test_backfill_only_syncs_from_primary_not_partner`
14. **3 tests** in 1 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2014' in position 10: ordinal not in range(N)`
   - starts at: `database_pg.py:4308` x3
   - e.g. `tests/test_hand_send.py::test_record_external_letter_backdates_and_resolves_the_stuck_build`
   - e.g. `tests/test_hand_send.py::test_record_external_without_a_time_means_now`
15. **3 tests** in 1 files: `TypeError: 'datetime.datetime' object is not subscriptable`
   - starts at: `web_server.py:8281` x3
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_renders_when_authed`
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_lists_only_own_items`
16. **2 tests** in 2 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2019' in position N: ordinal not in range(N)`
   - starts at: `database_pg.py:13228` x1, `database_pg.py:4308` x1
   - e.g. `tests/test_parked_letter_edit.py::test_rerender_makes_no_model_call_and_no_gmail`
   - e.g. `tests/test_log_digest_after_first_recipient.py::test_classroom_opening_is_frozen_for_coparent_and_consumed_on_success`
17. **2 tests** in 1 files: `source_delivery_contract.SourceControlViolation: source controls invalid: raw_gmail_destination(1)`
   - starts at: `digest_sender.py:5076` x2
   - e.g. `tests/test_source_delivery_contract.py::test_generate_cached_second_recipient_failure_creates_reviewable_hold`
   - e.g. `tests/test_source_delivery_contract.py::test_generate_bad_uncached_personalized_second_recipient_never_replays_first`
18. **2 tests** in 2 files: `AttributeError: 'PostgresDatabase' object has no attribute '_init_db'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_scope_migration_preserves_old_rows_and_dedup_behavior`
   - e.g. `tests/test_qa_findings_persist.py::TestRealDBCrud::test_migration_idempotent`
19. **2 tests** in 2 files: `AttributeError: 'psycopg2.extensions.connection' object has no attribute 'set_trace_callback'`
   - starts at: `database_pg.py:5537` x2
   - e.g. `tests/test_parked_letter_refold.py::test_preview_is_read_only_and_returns_folded_render`
   - e.g. `tests/test_parked_letter_context_refold.py::test_preview_groups_a_parked_game_triple_without_side_effects`
20. **1 tests** in 1 files: `TypeError: '…' not supported between instances of 'datetime.datetime' and 'str'`
   - starts at: `sms_moments.py:129` x1
   - e.g. `tests/test_sms_moments.py::test_backtest_finds_past_would_have_texted_night`
21. **1 tests** in 1 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2013' in position 23: ordinal not in range(N)`
   - starts at: `database_pg.py:1973` x1
   - e.g. `tests/test_first_digest_ai_review.py::test_hide_of_measles_and_first_day_of_art_is_skipped`
22. **1 tests** in 1 files: `psycopg2.UniqueViolation: duplicate key value violates unique constraint "users_google_id_key"`
   - starts at: `database_pg.py:235` x1
   - e.g. `tests/test_digest_worth.py::test_alix_only_narrow_hides_the_sentence_from_jordan`
23. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function substr(timestamp without time zone, integer, integer) does not exist`
   - starts at: `web_server.py:33530` x1
   - e.g. `tests/test_web.py::TestScheduleDriftAudit::test_lists_drifted_household_only`
24. **1 tests** in 1 files: `psycopg2.InvalidTextRepresentation: invalid input syntax for type integer: "Pre-K"  [swallowed by app; test failed on the fallout]`
   - starts at: `database_pg.py:1314` x1
   - e.g. `tests/test_school_calendar_fleet.py::test_a_division_scoped_day_reaches_the_letter_in_its_own_words`
25. **1 tests** in 1 files: `psycopg2.InvalidDatetimeFormat: invalid input syntax for type timestamp: "whenever"  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_connect_tokens.py::TestVerification::test_unparseable_expiry_grants_nothing`
26. **1 tests** in 1 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2014' in position 21: ordinal not in range(N)`
   - starts at: `database_pg.py:9070` x1
   - e.g. `tests/test_recall_review.py::TestReviewDrops::test_registered_camp_token_match`
27. **1 tests** in 1 files: `psycopg2.UndefinedTable: relation "sqlite_master" does not exist`
   - starts at: `business_report_trends.py:293` x1
   - e.g. `tests/test_business_report_trends.py::TestMistakesPage::test_lists_every_wrong_date_and_nothing_else`
28. **1 tests** in 1 files: `UnicodeEncodeError: 'ascii' codec can'…'\u2026' in position N: ordinal not in range(N)`
   - starts at: `database_pg.py:4308` x1
   - e.g. `tests/test_final_byte_budget.py::test_per_recipient_rerender_stays_capped_and_snapshot_equals_sent`
29. **1 tests** in 1 files: `psycopg2.InvalidDatetimeFormat: invalid input syntax for type timestamp: "not-a-timestamp"  [swallowed by app; test failed on the fallout]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_catch_up_account_age.py::test_unreadable_created_at_fails_open`

### Hotspots: app file:line where failures start

| count | location |
|---|---|
| 91 | `database_pg.py:4308` |
| 89 | `database_pg.py:1973` |
| 78 | `database_pg.py:2943` |
| 70 | `database_pg.py:1908` |
| 54 | `database_pg.py:1314` |
| 10 | `database_pg.py:1026` |
| 8 | `database_pg.py:235` |
| 6 | `parked_letter_edit.py:533` |
| 5 | `database_pg.py:473` |
| 4 | `database_pg.py:13228` |
| 3 | `web_server.py:8281` |
| 2 | `digest_sender.py:5618` |
| 2 | `digest_sender.py:5076` |
| 2 | `database_pg.py:5537` |
| 1 | `sms_moments.py:129` |
| 1 | `web_server.py:33530` |
| 1 | `database_pg.py:9070` |
| 1 | `business_report_trends.py:293` |

### App files by failing tests

| count | file |
|---|---|
| 412 | `database_pg.py` |
| 6 | `parked_letter_edit.py` |
| 4 | `digest_sender.py` |
| 4 | `web_server.py` |
| 1 | `sms_moments.py` |
| 1 | `business_report_trends.py` |

## Test itself is SQLite-specific

21 signatures across 311 tests. These are not app bugs: the test reads a SQLite file directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.

1. **162 tests** in 15 files: `AttributeError: 'PostgresDatabase' object has no attribute 'db_path'`
   - starts at: `(test body)` x162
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
4. **14 tests** in 2 files: `psycopg2.ForeignKeyViolation: update or delete on table "users" violates foreign key constraint "households_primary_user_id_fkey" on table "households"`
   - starts at: `(test body)` x14
   - e.g. `tests/test_orphaned_household_repair.py::TestRepairOrphanedHouseholdsEndpoint::test_dry_run_reports_solo_orphan_zero_writes`
   - e.g. `tests/test_orphaned_household_repair.py::TestRepairOrphanedHouseholdsEndpoint::test_dry_run_reports_paired_orphan_plans_promote`
5. **11 tests** in 7 files: `psycopg2.SyntaxError: syntax error at or near "PRAGMA"`
   - starts at: `(test body)` x11
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_source_url_migration_preserves_existing_calendar_events`
   - e.g. `tests/test_grade_advance_batch.py::test_grade_advanced_at_column_exists`
6. **11 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "pending_events" violates foreign key constraint "pending_events_user_id_fkey"`
   - starts at: `(test body)` x11
   - e.g. `tests/test_keep_provenance.py::test_parent_unhide_records_user_provenance`
   - e.g. `tests/test_keep_provenance.py::test_machine_unhide_records_machine_provenance`
7. **8 tests** in 3 files: `sqlite3.OperationalError: no such table: briefing_checkpoints`
   - starts at: `(test body)` x8
   - e.g. `tests/test_image_ocr_outcomes.py::test_deliberate_recovery_after_cooldown_gets_a_fresh_budget`
   - e.g. `tests/test_image_ocr_outcomes.py::test_provider_rejected_part_is_terminal_and_not_no_text`
8. **7 tests** in 1 files: `psycopg2.ForeignKeyViolation: insert or update on table "households" violates foreign key constraint "households_primary_user_id_fkey"`
   - starts at: `(test body)` x7
   - e.g. `tests/test_admin_delivery_audit.py::test_404_without_key`
   - e.g. `tests/test_admin_delivery_audit.py::test_404_wrong_key`
9. **5 tests** in 4 files: `psycopg2.UndefinedFunction: function datetime(unknown) does not exist`
   - starts at: `(test body)` x5
   - e.g. `tests/test_spend_telemetry.py::test_count_letters_sent_by_day`
   - e.g. `tests/test_marketing_shadow_activate.py::test_dismiss_count_is_distinct_users_not_rows`
10. **4 tests** in 1 files: `sqlite3.OperationalError: no such table: attachment_transcripts`
   - starts at: `(test body)` x4
   - e.g. `tests/test_attachment_transcripts.py::test_miss_then_complete_then_hit_counts_uses`
   - e.g. `tests/test_attachment_transcripts.py::test_stored_text_is_not_plaintext_on_disk`
11. **3 tests** in 1 files: `psycopg2.ForeignKeyViolation: update or delete on table "users" violates foreign key constraint "blocked_senders_user_id_fkey" on table "blocked_senders"`
   - starts at: `(test body)` x3
   - e.g. `tests/test_delete_user_orphan_cleanup.py::TestCleanupOrphanedUserRefsEndpoint::test_dry_run_reports_without_deleting`
   - e.g. `tests/test_delete_user_orphan_cleanup.py::TestCleanupOrphanedUserRefsEndpoint::test_execute_removes_only_the_orphans`
12. **2 tests** in 1 files: `psycopg2.UndefinedTable: relation "sqlite_master" does not exist`
   - starts at: `(test body)` x2
   - e.g. `tests/test_delete_user_orphan_cleanup.py::test_every_user_id_table_is_covered_or_explicitly_special`
   - e.g. `tests/test_delete_user_orphan_cleanup.py::test_cleanup_tables_list_has_no_stale_entries`
13. **1 tests** in 1 files: `psycopg2.UndefinedFunction: operator does not exist: text >= date`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_events_default_as_of_matches_legacy_sql`
14. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function date(unknown, unknown) does not exist`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_actions_default_as_of_matches_legacy_sql`
15. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: children`
   - starts at: `(test body)` x1
   - e.g. `tests/test_grade_regrade_sweep.py::test_candidate_set_is_recomputed_from_CURRENT_grades`

Files that use sqlite3 directly (86); failures in each:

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
| `tests/test_first_digest_on_schedule.py` | imports only | 11 |
| `tests/test_backfill_provenance.py` | imports only | 9 |
| `tests/test_dup_send_guard_slot_window.py` | yes | 7 |
| `tests/test_briefing_checkpoints.py` | yes | 6 |
| `tests/test_honoree_mismatch.py` | yes | 6 |
| `tests/test_attachment_transcripts.py` | yes | 5 |
| `tests/test_classroom_opening_receipts.py` | imports only | 5 |
| `tests/test_image_ocr_outcomes.py` | yes | 5 |
| `tests/test_school_calendar_lookup_safety.py` | yes | 5 |
| `tests/test_digests_stopped.py` | yes | 4 |
| `tests/test_render_manifest.py` | imports only | 4 |
| `tests/test_lifecycle_money_protection.py` | yes | 3 |
| `tests/test_log_digest_after_first_recipient.py` | imports only | 3 |
| `tests/test_manifest_rerender_parity.py` | imports only | 3 |
| `tests/test_admin_retro_replay.py` | yes | 2 |
| `tests/test_admin_unhide_reason.py` | yes | 2 |
| `tests/test_briefing_source_checkpoints.py` | yes | 2 |
| `tests/test_date_authority.py` | yes | 2 |
| `tests/test_postgres_portable_sql.py` | yes | 2 |
| `tests/test_user_local_as_of.py` | imports only | 2 |
| `tests/test_admin_judge_replay_hidden_actions.py` | yes | 1 |
| `tests/test_digest_policy_gate.py` | yes | 1 |
| `tests/test_fix_meg_spotcheck.py` | imports only | 1 |
| `tests/test_freeze_skipped_attempts.py` | yes | 1 |
| `tests/test_judge_render_reconcile.py` | imports only | 1 |
| `tests/test_judge_replay_redteam.py` | yes | 1 |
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
| `tests/test_backfill_title_parity.py` | imports only | 0 |
| `tests/test_backfill_todo_not_event.py` | imports only | 0 |
| `tests/test_backup_service.py` | yes | 0 |
| `tests/test_briefing_changes.py` | yes | 0 |
| `tests/test_briefing_state.py` | yes | 0 |
| `tests/test_business_report_data.py` | yes | 0 |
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
| `tests/test_letter_ledger_journal_renderer.py` | yes | 0 |
| `tests/test_letter_ledger_legacy_backlog.py` | yes | 0 |
| `tests/test_letter_ledger_shadow_safety.py` | yes | 0 |
| `tests/test_letter_ledger_source_capacity.py` | yes | 0 |
| `tests/test_letter_ledger_source_journal.py` | imports only | 0 |
| `tests/test_main_action_persist.py` | imports only | 0 |
| `tests/test_named_kid_hide_floor.py` | imports only | 0 |
| `tests/test_postgres_backfill_email_dates.py` | yes | 0 |
| `tests/test_postgres_backfill_hardening.py` | yes | 0 |
| `tests/test_postgres_backfill_preflight.py` | yes | 0 |
| `tests/test_postgres_backfill_verify.py` | yes | 0 |
| `tests/test_reattribute_camp_corrections.py` | imports only | 0 |
| `tests/test_report_store.py` | yes | 0 |
| `tests/test_retro_cleanup.py` | imports only | 0 |
| `tests/test_signup_v2.py` | imports only | 0 |
| `tests/test_source_link_audit_apply.py` | yes | 0 |
| `tests/test_source_link_release_audit.py` | yes | 0 |
| `tests/test_source_link_repair.py` | imports only | 0 |
| `tests/test_todo_hygiene.py` | imports only | 0 |

## Timeouts / hangs

1. **4 tests** in 4 files: `Timeout (test exceeded the per-test limit)`
   - starts at: `(test body)` x3, `scripts/dual_write_audit.py:99` x1
   - e.g. `tests/test_dual_write.py::test_dual_write_audit_is_clean`
   - e.g. `tests/test_scheduler_boot_nonblocking.py::test_scheduler_boot_returns_while_initial_reload_is_still_running`

## Needs triage (no Postgres error visible)

57 signatures across 161 tests. Usually a behaviour difference (ordering, case, timestamp type, boolean vs int) that does not raise.

1. **30 tests** in 2 files: `AssertionError: assert False`
   - starts at: `(test body)` x30
   - e.g. `tests/test_business_report_repairs.py::test_sync_copies_proven_finding_once_without_private_quotes`
   - e.g. `tests/test_business_report_repairs.py::test_matching_symptoms_share_provisional_class_but_category_stays_separate`
2. **24 tests** in 1 files: `AssertionError: b'{"error":"candidate scan failed: function replace(timestamp without time zone, unknown, unknown) does not exist\`
   - starts at: `(test body)` x24
   - e.g. `tests/test_admin_unforge_keeps.py::test_only_the_three_buckets_are_candidates`
   - e.g. `tests/test_admin_unforge_keeps.py::test_a_row_one_second_outside_a_bucket_is_rejected`
3. **15 tests** in 2 files: `IndexError: list index out of range`
   - starts at: `(test body)` x15
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_live_accepts_self_contained_amendment_without_legacy_baseline`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_bound_alias_context_survives_multi_row_projection_and_durable_replay`
4. **8 tests** in 1 files: `AssertionError: assert 'missing_source_baseline' == 'unproven_sel...ned_amendment'`
   - starts at: `(test body)` x8
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM. Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22. Activities start at 4:30pm.]`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM / Riverdale varsity soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.]`
5. **7 tests** in 2 files: `AssertionError: assert 0 == 1`
   - starts at: `(test body)` x7
   - e.g. `tests/test_digests_stopped.py::TestMigration::test_migration_is_idempotent`
   - e.g. `tests/test_backfill_provenance.py::TestCarryForward::test_carry_on_inherits_sender_and_subject`
6. **6 tests** in 2 files: `AssertionError: assert '…' == '…'`
   - starts at: `(test body)` x6
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[mps-2026-27-Keewaydin Elementary-https://resources.finalsite.net/images/v1773169079/mplsk12mnus/ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf]`
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[fwisd-waverly-park-2026-27-Waverly Park-https://resources.finalsite.net/images/v1789593116/fwisdorg/jucfh8l7efkl4n1nio8g/Calendar-2026-2027_Traditional-English.pdf]`
7. **6 tests** in 1 files: `KeyError: 'event_id'`
   - starts at: `(test body)` x6
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[False]`
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[True]`
8. **5 tests** in 1 files: `AssertionError: assert 'sent_unrecorded' == 'sent'`
   - starts at: `(test body)` x5
   - e.g. `tests/test_hand_send.py::test_hand_send_writes_the_row_every_guard_reads`
   - e.g. `tests/test_hand_send.py::test_second_hand_send_same_slot_is_refused_unless_repeat`
9. **4 tests** in 1 files: `AssertionError: assert 'skipped' == 'ticked'`
   - starts at: `(test body)` x4
   - e.g. `tests/test_founder_checkin.py::test_the_note_waits_for_seven_briefings`
   - e.g. `tests/test_founder_checkin.py::test_it_is_one_note_not_two`
10. **3 tests** in 3 files: `AssertionError: assert False is True`
   - starts at: `(test body)` x3
   - e.g. `tests/test_admin_judge_replay_hidden_actions.py::test_row_dismissed_mid_job_is_not_unhidden`
   - e.g. `tests/test_send_hold_review.py::test_terminal_hold_compares_delivery_offsets_in_utc`
11. **3 tests** in 2 files: `AssertionError: assert '…' in '<!DOCTYPE html>\n<html lang="en">\n<head>\n <meta charset="UTF-8">\n <meta name="viewport" content="width=devic...8,0.5); margin-top: 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_recipient_removed_notice.py::TestSettingsSurface::test_shows_removed_themselves_with_the_date`
   - e.g. `tests/test_digests_archive.py::test_archive_renders_rows_newest_first`
12. **3 tests** in 2 files: `TypeError: fromisoformat: argument must be str`
   - starts at: `(test body)` x3
   - e.g. `tests/test_deletion_flow.py::test_retention_stale_sub_falls_through_to_trial_extension`
   - e.g. `tests/test_deletion_flow.py::test_retention_trial_user_extends_trial_365d`
13. **2 tests** in 2 files: `AssertionError: assert N == N`
   - starts at: `(test body)` x2
   - e.g. `tests/test_item_email_links.py::test_retained_forward_is_escaped_and_never_looked_up_in_gmail`
   - e.g. `tests/test_business_report_trends.py::TestMistakesPage::test_page_needs_the_admin_key`
14. **2 tests** in 1 files: `KeyError: 'checked'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_business_report_trends.py::TestReadsBothGraders::test_a_7pm_letter_counts_on_its_own_eastern_day`
   - e.g. `tests/test_business_report_trends.py::TestReadsBothGraders::test_an_unreviewed_letter_is_not_a_clean_letter`
15. **1 tests** in 1 files: `AssertionError: assert 'e22e634ae45c4233a3f5b7bdad3aae67' != 'e22e634ae45c4233a3f5b7bdad3aae67'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[sqlite]`
16. **1 tests** in 1 files: `AssertionError: assert 'c5669ff152754805ad555235110ae7bc' != 'c5669ff152754805ad555235110ae7bc'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[postgres]`
17. **1 tests** in 1 files: `AssertionError: assert [] == [('…', '…')]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_item_email_links.py::test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable`
18. **1 tests** in 1 files: `AssertionError: assert 'nothing_found' == 'kid_declined'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_sms_inbound.py::test_neither_is_understood_as_an_answer`
19. **1 tests** in 1 files: `AssertionError: assert 'sweep_active_incidents' in '…'other\'…'name\'…'type\'…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_letter_outage_pager.py::test_watchdog_sweep_calls_letter_outage_sweep`
20. **1 tests** in 1 files: `AssertionError: assert 1 == 2`
   - starts at: `(test body)` x1
   - e.g. `tests/test_image_ocr_outcomes.py::test_reservation_is_on_disk_before_the_provider_is_called`

## Full failure list

Per-test classification is in `/var/tmp/dn_pg/suite/failures.json`.
