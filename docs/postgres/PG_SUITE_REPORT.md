# Postgres suite report

Generated 2026-10-01 05:09 by `scripts/pg_suite_report.py` (junit: `/var/tmp/dn_pg/suite/junit.xml`). Measurement only: no application code was changed to produce this.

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
| tests | 18401 |
| passed | 17791 |
| failed | 387 |
| error | 2 |
| skipped | 221 |

| Category (of 389 failing/erroring) | tests |
|---|---|
| App breaks on Postgres | 3 |
| Test itself is SQLite-specific | 293 |
| Foreign-key violation (test fixture inserts rows SQLite never checked) | 0 |
| Timeouts / hangs | 0 |
| Assertion or other failure, no Postgres error seen (needs triage) | 93 |

261 of the failures are in test files that import/open `sqlite3` themselves (221 of those classified as SQLite-specific tests; the rest started inside app code and stay in the app bucket). 88 test files use sqlite3 directly in total.

How a failure is classified: the traceback is read for the innermost frame that is application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres error is raised or was swallowed by the app (it shows in the captured output) the signature is that Postgres error. A failure with no app frame whose error mentions sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.

## App breaks on Postgres: top signatures

1 distinct signatures across 3 tests.

1. **3 tests** in 1 files: `TypeError: 'datetime.datetime' object is not subscriptable`
   - starts at: `web_server.py:8319` x3
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_renders_when_authed`
   - e.g. `tests/test_settings_dismissed.py::TestDismissedPageAuth::test_lists_only_own_items`

### Hotspots: app file:line where failures start

| count | location |
|---|---|
| 3 | `web_server.py:8319` |

### App files by failing tests

| count | file |
|---|---|
| 3 | `web_server.py` |

## Test itself is SQLite-specific

19 signatures across 293 tests. These are not app bugs: the test reads a SQLite file directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.

1. **164 tests** in 16 files: `AttributeError: 'PostgresDatabase' object has no attribute 'db_path'`
   - starts at: `(test body)` x164
   - e.g. `tests/test_digest_policy_gate.py::test_strict_renderer_never_starts_the_nested_digest_editor`
   - e.g. `tests/test_entitlement_gate.py::TestIsUserEntitled::test_paying_subscriber_is_entitled`
2. **55 tests** in 19 files: `psycopg2.UndefinedFunction: function datetime(unknown, unknown) does not exist`
   - starts at: `(test body)` x55
   - e.g. `tests/test_first_letter_freeze.py::TestReleaser::test_atomic_horizon_proof_never_enters_generic_stale_job_retry`
   - e.g. `tests/test_digest_safety_gate.py::test_stale_hold_triggers_one_rerun`
3. **29 tests** in 4 files: `sqlite3.OperationalError: no such table: pending_events`
   - starts at: `(test body)` x29
   - e.g. `tests/test_admin_unforge_keeps.py::test_a_row_one_second_outside_a_bucket_is_rejected`
   - e.g. `tests/test_admin_unforge_keeps.py::test_a_real_keep_on_the_same_day_survives`
4. **13 tests** in 7 files: `psycopg2.SyntaxError: syntax error at or near "PRAGMA"`
   - starts at: `(test body)` x13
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
8. **2 tests** in 2 files: `sqlite3.OperationalError: no such table: action_items`
   - starts at: `(test body)` x2
   - e.g. `tests/test_admin_unforge_keeps.py::test_clearing_a_boilerplate_keep_drops_it_from_the_next_send`
   - e.g. `tests/test_judge_replay_redteam.py::test_dry_run_writes_absolutely_nothing`
9. **2 tests** in 1 files: `AssertionError: {'bytes': 0, 'deleted_old': [], 'duration_s': 0.0, 'error': '…', ...}`
   - starts at: `(test body)` x2
   - e.g. `tests/test_backup_service.py::test_gzip_then_encrypt_then_reverse_matches_snapshot`
   - e.g. `tests/test_backup_service.py::test_run_backup_applies_retention`
10. **1 tests** in 1 files: `psycopg2.UndefinedFunction: operator does not exist: text >= date`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_events_default_as_of_matches_legacy_sql`
11. **1 tests** in 1 files: `psycopg2.UndefinedFunction: function date(unknown, unknown) does not exist`
   - starts at: `(test body)` x1
   - e.g. `tests/test_user_local_as_of.py::test_actions_default_as_of_matches_legacy_sql`
12. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: editor_actions`
   - starts at: `(test body)` x1
   - e.g. `tests/test_admin_unforge_keeps.py::test_every_clear_writes_a_reversible_editor_actions_row`
13. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: children`
   - starts at: `(test body)` x1
   - e.g. `tests/test_grade_regrade_sweep.py::test_candidate_set_is_recomputed_from_CURRENT_grades`
14. **1 tests** in 1 files: `AssertionError: assert '…' in '…'`
   - starts at: `(test body)` x1
   - e.g. `tests/test_backup_service.py::test_missing_config_short_circuits`
15. **1 tests** in 1 files: `sqlite3.OperationalError: no such table: main.briefing_checkpoints`
   - starts at: `(test body)` x1
   - e.g. `tests/test_briefing_checkpoints.py::test_failed_checkpoint_update_rolls_back_to_last_complete_payload`

Files that use sqlite3 directly (88); failures in each:

| file | opens sqlite3.connect | failing tests |
|---|---|---|
| `tests/test_entitlement_gate.py` | yes | 40 |
| `tests/test_entitlement_warn_interlock.py` | yes | 33 |
| `tests/test_digest_recovery.py` | yes | 29 |
| `tests/test_missed_digest_watchdog.py` | yes | 27 |
| `tests/test_admin_unforge_keeps.py` | yes | 16 |
| `tests/test_grade_regrade_sweep.py` | yes | 14 |
| `tests/test_first_digest_on_schedule.py` | imports only | 11 |
| `tests/test_dedup_resurrect_machine_hides.py` | imports only | 10 |
| `tests/test_business_report_data.py` | yes | 7 |
| `tests/test_dup_send_guard_slot_window.py` | yes | 7 |
| `tests/test_briefing_checkpoints.py` | yes | 6 |
| `tests/test_honoree_mismatch.py` | yes | 6 |
| `tests/test_attachment_transcripts.py` | yes | 5 |
| `tests/test_image_ocr_outcomes.py` | yes | 5 |
| `tests/test_school_calendar_lookup_safety.py` | yes | 5 |
| `tests/test_digests_stopped.py` | yes | 4 |
| `tests/test_letter_ledger_journal_renderer.py` | yes | 4 |
| `tests/test_backup_service.py` | yes | 3 |
| `tests/test_lifecycle_money_protection.py` | yes | 3 |
| `tests/test_admin_retro_replay.py` | yes | 2 |
| `tests/test_admin_unhide_reason.py` | yes | 2 |
| `tests/test_backfill_provenance.py` | imports only | 2 |
| `tests/test_briefing_source_checkpoints.py` | yes | 2 |
| `tests/test_classroom_opening_receipts.py` | imports only | 2 |
| `tests/test_date_authority.py` | yes | 2 |
| `tests/test_user_local_as_of.py` | imports only | 2 |
| `tests/test_admin_judge_replay_hidden_actions.py` | yes | 1 |
| `tests/test_db_backend_switch.py` | imports only | 1 |
| `tests/test_digest_policy_gate.py` | yes | 1 |
| `tests/test_fix_meg_spotcheck.py` | imports only | 1 |
| `tests/test_freeze_skipped_attempts.py` | yes | 1 |
| `tests/test_households.py` | imports only | 1 |
| `tests/test_judge_replay_redteam.py` | yes | 1 |
| `tests/test_letter_ledger_shadow_safety.py` | yes | 1 |
| `tests/test_letter_ledger_source_capacity.py` | yes | 1 |
| `tests/test_report_store.py` | yes | 1 |
| `tests/test_schema_drift.py` | yes | 1 |
| `tests/test_schema_parity_sqlite_postgres.py` | yes | 1 |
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
| `tests/test_assembly_contract.py` | imports only | 0 |
| `tests/test_backfill_title_parity.py` | imports only | 0 |
| `tests/test_backfill_todo_not_event.py` | imports only | 0 |
| `tests/test_briefing_changes.py` | yes | 0 |
| `tests/test_briefing_state.py` | yes | 0 |
| `tests/test_business_report_prepare.py` | yes | 0 |
| `tests/test_business_report_quality.py` | yes | 0 |
| `tests/test_classroom_sandbox_safety.py` | yes | 0 |
| `tests/test_critic_demote_reversible.py` | imports only | 0 |
| `tests/test_door_kid_restamp.py` | imports only | 0 |
| `tests/test_drip_backlog_expire.py` | yes | 0 |
| `tests/test_dual_write_parity_check.py` | yes | 0 |
| `tests/test_event_reconcile.py` | imports only | 0 |
| `tests/test_grade_confirmed_stamp.py` | imports only | 0 |
| `tests/test_judge_dryrun_gate.py` | imports only | 0 |
| `tests/test_judge_render_reconcile.py` | imports only | 0 |
| `tests/test_keep_provenance.py` | imports only | 0 |
| `tests/test_letter_ledger_legacy_backlog.py` | yes | 0 |
| `tests/test_letter_ledger_source_journal.py` | imports only | 0 |
| `tests/test_log_digest_after_first_recipient.py` | imports only | 0 |
| `tests/test_main_action_persist.py` | imports only | 0 |
| `tests/test_manifest_rerender_parity.py` | imports only | 0 |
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
| `tests/test_retro_cleanup.py` | imports only | 0 |
| `tests/test_signup_v2.py` | imports only | 0 |
| `tests/test_source_link_audit_apply.py` | yes | 0 |
| `tests/test_source_link_release_audit.py` | yes | 0 |
| `tests/test_source_link_repair.py` | imports only | 0 |
| `tests/test_todo_hygiene.py` | imports only | 0 |

## Foreign-key violations

0 signatures across 0 tests. SQLite never enforced the foreign keys the Postgres schema has, so a test (or a fixture) that writes a child row for a user that does not exist, or deletes a parent first, passes on SQLite and fails here. Mostly fixtures; check the app-side ones (delete order) before dismissing.



## Needs triage (no Postgres error visible)

53 signatures across 93 tests. Usually a behaviour difference (ordering, case, timestamp type, boolean vs int) that does not raise.

1. **8 tests** in 1 files: `AssertionError: assert 'missing_source_baseline' == 'unproven_sel...ned_amendment'`
   - starts at: `(test body)` x8
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM. Riverdale varsity soccer game amended kickoff to 5pm - instead of 6pm. Tuesday September 22. Activities start at 4:30pm.]`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_other_event_amendment_cannot_project_or_write_target_schedule[Springfield varsity football game remains at 6 PM / Riverdale varsity soccer game amended kickoff to 5 PM - instead of 6 PM on September 22.]`
2. **7 tests** in 3 files: `AssertionError: assert '…' == '…'`
   - starts at: `(test body)` x7
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[mps-2026-27-Keewaydin Elementary-https://resources.finalsite.net/images/v1773169079/mplsk12mnus/ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf]`
   - e.g. `tests/test_school_calendar_lookup_safety.py::test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href[fwisd-waverly-park-2026-27-Waverly Park-https://resources.finalsite.net/images/v1789593116/fwisdorg/jucfh8l7efkl4n1nio8g/Calendar-2026-2027_Traditional-English.pdf]`
3. **5 tests** in 3 files: `IndexError: list index out of range`
   - starts at: `(test body)` x5
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_live_accepts_self_contained_amendment_without_legacy_baseline`
   - e.g. `tests/test_source_backed_schedule_amendments.py::test_bound_alias_context_survives_multi_row_projection_and_durable_replay`
4. **5 tests** in 1 files: `KeyError: 'event_id'`
   - starts at: `(test body)` x5
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[False]`
   - e.g. `tests/test_school_calendar_first_letter_lookup.py::test_school_calendar_controls_keep_distinct_durable_school_identity[True]`
5. **4 tests** in 3 files: `TypeError: 'NoneType' object is not subscriptable`
   - starts at: `(test body)` x4
   - e.g. `tests/test_portable_modules_dual.py::test_shadow_reader_is_read_only_on_either_engine[sqlite]`
   - e.g. `tests/test_lifecycle_money_protection.py::TestStaleReclaimIsAtomic::test_two_concurrent_stale_reclaims_only_one_wins`
6. **4 tests** in 1 files: `AssertionError: assert '…' == 4`
   - starts at: `(test body)` x4
   - e.g. `tests/test_database_dual.py::test_advance_child_grade_increments_and_stamps_confirmed[sqlite]`
   - e.g. `tests/test_database_dual.py::test_advance_child_grade_increments_and_stamps_confirmed[postgres]`
7. **3 tests** in 3 files: `AssertionError: assert False is True`
   - starts at: `(test body)` x3
   - e.g. `tests/test_admin_judge_replay_hidden_actions.py::test_row_dismissed_mid_job_is_not_unhidden`
   - e.g. `tests/test_letter_ledger_journal_renderer.py::test_application_report_has_explicit_claim_contract`
8. **3 tests** in 2 files: `AssertionError: assert '…' in '<!DOCTYPE html>\n<html lang="en">\n<head>\n <meta charset="UTF-8">\n <meta name="viewport" content="width=devic...8,0.5); margin-top: 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_recipient_removed_notice.py::TestSettingsSurface::test_shows_removed_themselves_with_the_date`
   - e.g. `tests/test_digests_archive.py::test_archive_renders_rows_newest_first`
9. **3 tests** in 1 files: `AssertionError: assert datetime.datetime(N, 10, 1, 5, 4, 4, N) is None`
   - starts at: `(test body)` x3
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestJudgeHideResurrects::test_hidden_judge_event_resurrects_on_rearrival`
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestJudgeHideResurrects::test_topic_rematch_child_reason_resurrects`
10. **3 tests** in 2 files: `AssertionError: assert 0 == 1`
   - starts at: `(test body)` x3
   - e.g. `tests/test_digests_stopped.py::TestMigration::test_migration_is_idempotent`
   - e.g. `tests/test_business_report_data.py::test_delivery_requires_exact_id_and_expected_recipient_and_ignores_opened_at`
11. **2 tests** in 1 files: `AssertionError: assert '…' != '…'`
   - starts at: `(test body)` x2
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[sqlite]`
   - e.g. `tests/test_database_dual.py::test_add_action_item_stage1_dedup_same_email[postgres]`
12. **2 tests** in 2 files: `AssertionError: assert N == N`
   - starts at: `(test body)` x2
   - e.g. `tests/test_item_email_links.py::test_retained_forward_is_escaped_and_never_looked_up_in_gmail`
   - e.g. `tests/test_hand_send.py::test_send_letter_delivered_but_unrecorded_is_a_500`
13. **2 tests** in 2 files: `AssertionError: {'claim_consumed': False, 'day': '…', 'email': '…', 'error': '…', ...}`
   - starts at: `(test body)` x2
   - e.g. `tests/test_report_store.py::test_a_full_shadow_run_survives_a_wiped_temp_folder`
   - e.g. `tests/test_letter_ledger_journal_renderer.py::test_end_to_end_shadow_writes_only_shadow_artifacts`
14. **2 tests** in 1 files: `AssertionError: assert datetime.datetime(N, 10, 1, 5, 4, 5, N) is None`
   - starts at: `(test body)` x2
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestActionStagesResurrect::test_stage1_same_email_reparse`
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestActionStagesResurrect::test_stage2b_exact_twin_across_emails`
15. **2 tests** in 1 files: `AssertionError: assert datetime.datetime(N, 10, 1, 5, 4, 6, N) is None`
   - starts at: `(test body)` x2
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestActionStagesResurrect::test_stage2c_amount_signature`
   - e.g. `tests/test_dedup_resurrect_machine_hides.py::TestActionStagesResurrect::test_stage2_fuzzy_followup`
16. **1 tests** in 1 files: `AssertionError: assert [] == [('…', '…')]`
   - starts at: `(test body)` x1
   - e.g. `tests/test_item_email_links.py::test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable`
17. **1 tests** in 1 files: `AssertionError: assert <class 'database_pg.PostgresDatabase'> is Database`
   - starts at: `(test body)` x1
   - e.g. `tests/test_db_backend_switch.py::test_backend_is_read_at_construction_time`
18. **1 tests** in 1 files: `AssertionError: assert True is False`
   - starts at: `(test body)` x1
   - e.g. `tests/test_portable_modules_dual.py::test_business_report_quality_cache_roundtrip[sqlite]`
19. **1 tests** in 1 files: `AssertionError: assert {'active': 0,...'new': 0, ...} == {'status': 'unavailable'}`
   - starts at: `(test body)` x1
   - e.g. `tests/test_portable_modules_dual.py::test_business_report_repairs_worklist[sqlite]`
20. **1 tests** in 1 files: `AssertionError: assert 1 == 2`
   - starts at: `(test body)` x1
   - e.g. `tests/test_image_ocr_outcomes.py::test_reservation_is_on_disk_before_the_provider_is_called`

## Full failure list

Per-test classification is in `/var/tmp/dn_pg/suite/failures.json`.
