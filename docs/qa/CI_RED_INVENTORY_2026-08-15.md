# CI red inventory — 2026-08-15

**Why this file exists.** The test job had `timeout-minutes: 15` and the
suite outgrew it. A hit cap reports as **CANCELLED, not FAILED**, so every
run read as benign and nothing was actually gated by tests for an unknown
number of merges. The timeout is fixed (`-n auto`, 25-minute cap). This
file is the backlog that fix exposes.

**Measured 2026-08-15** (720 files, ~13,400 tests, 4 cores):

| Mode | Result |
|---|---|
| serial | >15m, killed at the cap |
| `-n auto` (4 workers) | **6m08s**, 31 failed / 12,829 passed |

Parallelism was verified not to change results before adoption: the same
file set returns an identical 21 failed / 268 passed serial and parallel,
and `test_database_dual` is 503 passed / 503 skipped either way.

**None of these are new.** The failing set is byte-identical on
`origin/main` and on the send-hold branch, so they predate the current
work. **Expect the job to go RED now.** That is the point — it has been
red for a while and reporting green-ish.

**Do not mass-`xfail` this list.** The quarantine process exists for
individually triaged tests (`@pytest.mark.xfail(strict=False)`); blanket
quarantining is how a safety net rots. Triage per file.

## Triage notes

- `test_sms_inbound` / `test_sms_photo_capture` (16 of 31) — the largest
  cluster and the place to start. Several assert `'past_dated' == 'added'`
  and one expects a literal `Sat Aug 15`, so at least some are
  **date-sensitive tests failing on the current date**, not product
  regressions. Confirm against a frozen clock before touching product code.
- Postgres-twin tests need `psycopg2-binary` (it IS in `requirements.txt`;
  16 extra failures appear if you install deps by hand and skip it — those
  are environment, not real).

## Failing tests

- `tests/test_admin_clue_cleanup.py::test_dry_run_proposes_and_changes_nothing`
- `tests/test_admin_clue_cleanup.py::test_execute_applies`
- `tests/test_community_news_deadline_guard.py::test_entry_point_off_is_byte_identical`
- `tests/test_connect_choice_fork.py::TestCopy::test_the_card_screen_carries_the_payment_sentence`
- `tests/test_deadline_strip_invariant.py::test_no_unsanctioned_deadline_strip_sites`
- `tests/test_digest_css_class_links.py::test_high_volume_fixture_items_are_not_dedup_collapsed`
- `tests/test_digest_css_class_links.py::test_high_volume_household_clears_clip_threshold_with_flag_on`
- `tests/test_digest_css_class_links.py::test_high_volume_household_over_clip_threshold_with_flag_off`
- `tests/test_email_logo_is_png.py::test_the_png_asset_exists_and_is_336x88_rgba`
- `tests/test_max_fetch_truncation_disposition.py::test_catch_up_window_is_distinguishable_from_a_daily_scan`
- `tests/test_max_fetch_truncation_disposition.py::test_truncation_writes_one_row_naming_the_real_total`
- `tests/test_max_fetch_truncation_disposition.py::test_write_failure_never_breaks_the_scan`
- `tests/test_pricing_monthly_frame.py::test_blog_copy_leads_with_the_monthly_frame`
- `tests/test_sms_date_reply.py::test_yes_on_an_undated_event_persists_nothing`
- `tests/test_sms_inbound.py::test_confident_dated_multi_item_reply_shape`
- `tests/test_sms_inbound.py::test_confident_dated_photo_commits_single`
- `tests/test_sms_inbound.py::test_duplicate_message_sid_is_noop`
- `tests/test_sms_inbound.py::test_her_own_errand_is_not_asked_about`
- `tests/test_sms_inbound.py::test_ignoring_the_kid_question_still_keeps_the_item`
- `tests/test_sms_inbound.py::test_mixed_payload_commits_grounded_holds_ungrounded`
- `tests/test_sms_inbound.py::test_neither_is_understood_as_an_answer`
- `tests/test_sms_inbound.py::test_partner_text_lands_under_household_owner`
- `tests/test_sms_inbound.py::test_texting_an_item_already_in_the_digest_says_so`
- `tests/test_sms_photo_capture.py::test_flyer_photo_reaches_ocr_and_commits`
- `tests/test_sms_photo_capture.py::test_ignoring_the_kid_question_costs_nothing`
- `tests/test_sms_photo_capture.py::test_replying_both_kids_attributes_to_every_registered_kid`
- `tests/test_sms_photo_capture.py::test_replying_with_a_kid_name_attributes_it`
- `tests/test_sms_photo_capture.py::test_single_kid_household_autofills_instead_of_asking`
- `tests/test_sms_photo_capture.py::test_two_kid_household_asks_after_committing`
- `tests/test_sms_photo_capture.py::test_undo_removes_the_last_batch`
- `tests/test_undated_action_reachability.py::TestFlagsOffAreByteIdentical::test_a_dated_untagged_row_renders_the_same_either_way`
