# Switch inventory — 28 Aug 2026

Measured first. Nothing in this file is a delete.

## The number

**283** switches are on the admin page.

- **210** can change a letter or a parent email.
- **73** are admin / ops / measurement.
- **106** have a written retirement condition. **177** do not.
- Kind split: {'bool': 227, 'killsw': 41, 'enum': 6, 'int': 9}

Production on/off is from a live `/admin/flags` read on 28 Aug 2026, after health matched `5e4d1f46` (the then-live commit).

## What to do next

1. Merge PR 214 (the dead promotions switch + the honesty test).
2. Look at the 57 never-on switches. The 19 that cannot change a letter are the cheapest to take out. The 38 that could change a letter still need a yes, even though they have never been on.
3. Do not mass-delete the 153 that are already on (65 with a retirement note, 88 without). Making those permanent is a real change.
4. Write retirement notes for the 88 that are on with none, before anyone proposes deleting them.

## What the first scan got wrong

A scan that looked only for `os.environ.get` claimed 71 dead switches. Almost all were false. The code reads them several ways. This inventory counts a switch as read when its **name appears as a quoted string** anywhere outside the admin-page list itself — the same floor as the new honesty test (PR 214).

## Proposed order (cheapest and safest first)

Ask Alix before removing anything a parent could notice. A switch that is already ON cannot just be deleted — making it permanent is a real change and needs its own test.

The "parent could notice" column is a file-based guess (letter and email modules vs the rest). Double-check the actual switch before taking one out — a few admin-looking names still change a letter.

| Wave | What | Count | Parent could notice? |
|---|---|---|---|
| 0 | On the admin page, nothing in the code reads it. Flipping it in Render does nothing. **(dead_row)** | 1 | 0 of 1 |
| 1 | Default off, and production has never turned it on. Deleting removes a path that has never run. **(dark_never_on)** | 57 | 38 of 57 |
| 1 | Someone set it off on purpose. Do not make the on-path permanent. **(explicitly_off)** | 9 | 5 of 9 |
| 2 | Marked on, but a parent switch is off, so it currently does nothing. **(on_but_parent_off)** | 2 | 0 of 2 |
| 2 | A default-on switch that was turned off. Leave it — that off is a decision. **(killswitch_parked_off)** | 1 | 0 of 1 |
| 3 | Already the normal behavior (default on). Making it permanent only removes the emergency off. **(killswitch_already_the_default)** | 40 | 35 of 40 |
| 4 | On in production, and someone wrote when it may be retired. Still a real change to make permanent. **(on_in_prod_has_sunset)** | 65 | 50 of 65 |
| 5 | On in production, no written retirement. Leave until we write one. **(on_in_prod_no_sunset)** | 88 | 69 of 88 |
| 6 | A number or a three-way choice, not a simple on/off. **(not_an_on_off)** | 14 | 11 of 14 |
| 6 | Only a one-shot script reads it (backfills). Keep — that is the job switch. **(ops_script_only)** | 3 | 0 of 3 |
| 8 | Dark, but it is on the ordered flip list. Do not delete — it is next to turn on. **(waiting_in_flip_plan)** | 2 | 2 of 2 |
| 9 | Registered so the admin page shows the intent; the code itself says it is not wired. **(inert_on_purpose)** | 1 | 0 of 1 |

## Wave 0 — do these first (a parent cannot notice)

PR 214 already removes the promotions switch that had been doing nothing for weeks, and adds a test so the class cannot come back quietly. Anything else in this list is the same class.

- `PROMOTIONS_HARD_SUPPRESS_ENABLED` (bool, dead_row)

## Wave 1 — dark in production (never turned on)

Default off, and production has not turned it on. Deleting the switch means deleting the on-path that has never run. A parent would not notice *today*. We still check before removing one that is waiting to be turned on.

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `ACTIVITY_ROUTING_AGE_BOUND` | bool | bool_dark | yes | yes |  |
| `ADULT_GUESS_UNLABEL` | bool | bool_dark | no | yes |  |
| `CAMP_MARKETING_GUARD` | bool | bool_dark | no | yes |  |
| `CAMP_MILESTONE_MULTIMINT` | bool | bool_dark | no | yes |  |
| `CENSUS_BODY_CAPTURE_ENABLED` | bool | bool_dark | yes | yes |  |
| `CHECK_RUBRIC_ENABLED` | bool | bool_dark | yes | yes |  |
| `COMMUNITY_SCHOOL_DEMOTE` | bool | bool_dark | no | yes |  |
| `CONDITIONAL_POLICY_DEMOTION` | bool | bool_dark | no | yes |  |
| `DEADLINE_VS_OCCURRENCE_RULE` | bool | bool_dark | no | yes |  |
| `DESC_SENTENCE_FIDELITY` | bool | bool_dark | no | yes |  |
| `DIGEST_GATE_STRICT` | bool | bool_dark | no | yes |  |
| `FAMILY_NOISE_SUBJECT_RULE` | bool | bool_dark | no | yes |  |
| `GRADER_HIDDEN_NOT_COVERED` | bool | bool_dark | yes | yes |  |
| `GRADE_AGE_QUALIFIER_VETO` | bool | bool_dark | no | yes |  |
| `GRADE_SIBLING_RESCUE_SCHOOL_TEXT` | bool | bool_dark | no | yes |  |
| `GRADE_STALENESS_ABSTAIN` | bool | bool_dark | no | yes |  |
| `HIDDEN_ORG_PILL_ENABLED` | bool | bool_dark | no | yes |  |
| `INAPP_SMS_HANDOFF_ENABLED` | bool | bool_dark | no | yes |  |
| `LEDGER_BEATS_MARKETING` | bool | bool_dark | no | yes |  |
| `LEDGER_JUDGE_ORGS` | bool | bool_dark | no | yes |  |
| `LEDGER_KID_ATTRIBUTION` | bool | bool_dark | no | yes |  |
| `LOGISTICS_FOLD_DISABLED` | bool | bool_dark | no | yes |  |
| `NOISE_GUARD_EVENTS_EXEMPT` | bool | bool_dark | no | yes |  |
| `ONESHOT_FAILCLOSED_ALERTS` | bool | bool_dark | yes | yes |  |
| `ONESHOT_FLEET_ENABLED` | bool | bool_dark | yes | yes |  |
| `ONESHOT_QA_REPORT_ENABLED` | bool | bool_dark | yes | yes |  |
| `PORTAL_POST_POINTER_ENABLED` | bool | bool_dark | no | yes |  |
| `REFERRAL_FLOW_ENABLED` | bool | bool_dark | yes | yes |  |
| `SCHOOL_CALENDAR_ASSURANCE` | bool | bool_dark | yes | yes |  |
| `SC_MARKETING_HIDE` | bool | bool_dark | no | yes |  |
| `SKIP_AMNESTY_ENABLED` | bool | bool_dark | no | yes |  |
| `SOLICITATION_GATE_ENABLED` | bool | bool_dark | no | yes |  |
| `SUBJECT_STAMP_ALWAYS` | bool | bool_dark | no | yes |  |
| `TITLE_ROSTER_CONTRADICTION` | bool | bool_dark | yes | yes |  |
| `TODO_LIST_ENABLED` | bool | bool_dark | no | yes |  |
| `TRIAL_ENDING_EMAIL_ENABLED` | bool | bool_dark | no | yes |  |
| `UNDATED_ACTION_MINT_INVARIANT` | bool | bool_dark | no | yes |  |
| `UNKNOWN_LABEL_BLANK_ENABLED` | bool | bool_dark | no | yes |  |
| `BACK_TO_SCHOOL_ENABLED` | bool | bool_dark | no | no |  |
| `BLOG_PUBLISH_NOW_ENABLED` | bool | bool_dark | yes | no |  |
| `CLASS_AUDIT_PHASE_IN_FLOOR` | bool | bool_dark | no | no |  |
| `COVERAGE_SWEEP_EXECUTE` | bool | bool_dark | yes | no |  |
| `DUAL_WRITE_ENABLED` | bool | bool_dark | no | no |  |
| `GMAIL_INLINE_IMAGE_OCR_ENABLED` | bool | bool_dark | no | no |  |
| `GRADE_PROMPT_CARD_ENABLED` | bool | bool_dark | no | no |  |
| `KEEP_PROVENANCE_VETO_ENABLED` | bool | bool_dark | no | no |  |
| `MARKETING_EVENTS_IN_HIDDEN_FOOTER` | bool | bool_dark | no | no |  |
| `ONESHOT_CAMP_MILESTONE_EVIDENCE` | bool | bool_dark | yes | no |  |
| `PASTE_DEMO_ENABLED` | bool | bool_dark | no | no |  |
| `PASTE_DEMO_LIVE_ENABLED` | bool | bool_dark | no | no |  |
| `PRODUCTION_LOG_AUDIT_ENABLED` | bool | bool_dark | no | no |  |
| `PROVENANCE_FLOOR_ENABLED` | bool | bool_dark | yes | no |  |
| `QA_QUIET_WINDOW_GUARD` | bool | bool_dark | no | no |  |
| `SMS_FREETEXT_CORRECTION_ENABLED` | bool | bool_dark | no | no |  |
| `USER_LOCAL_AS_OF` | bool | bool_dark | no | no |  |
| `WEEKLY_NUMBER_SEND_ENABLED` | bool | bool_dark | no | no |  |
| `WRONG_HIDE_AUDIT_ENABLED` | bool | bool_dark | yes | no |  |

## Also wave 1 — set off on purpose. Do not delete.

Someone turned these off in production. That is a decision. `DIGESTS_PAUSED` is the "stop every letter" switch; it belongs here.

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `CARD_FREE_TRIAL_ENABLED` | bool | bool_set_off | no | yes |  |
| `DIGESTS_PAUSED` | bool | bool_set_off | yes | yes |  |
| `DRESS_REHEARSAL_ENABLED` | bool | bool_set_off | yes | no |  |
| `DUPLICATE_COLLAPSE_ENABLED` | bool | bool_set_off | yes | no |  |
| `ENTITLEMENT_ENFORCEMENT_ENABLED` | bool | bool_set_off | no | no |  |
| `GRADE_AGE_VETO_ENABLED` | bool | bool_set_off | no | yes |  |
| `JUDGE_RENDER_ENABLED` | bool | bool_set_off | no | yes |  |
| `RETRO_CLEANUP_ON_BOOT` | bool | bool_set_off | yes | no |  |
| `TRUTH_LIST_TEXT_ENABLED` | bool | bool_set_off | yes | yes |  |

## Wave 3 — already the normal behavior (default-on kill switches)

These are on because that is the default, or because they were forced on. Making them permanent does not change what a parent sees *if* we keep the on-path. It only removes the ability to turn them off without a deploy. Ask before that. Ones a parent could notice are listed first.

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `AUDIENCE_FIT_V2` | killsw | killsw_forced_on | yes | yes |  |
| `CALENDAR_CANCEL_SKIP` | killsw | killsw_default_on | no | yes |  |
| `CALENDAR_CONNECT_ENABLED` | killsw | killsw_default_on | yes | yes |  |
| `CAMP_DETECTION_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `CAMP_END_DATE_GROUNDING` | killsw | killsw_default_on | no | yes |  |
| `CAMP_MILESTONE_PROMPT` | killsw | killsw_forced_on | no | yes |  |
| `CRM_EMAILS_PAUSED` | killsw | killsw_default_on | no | yes |  |
| `DEEP_REVIEW_ALL_DIGESTS` | killsw | killsw_default_on | yes | yes |  |
| `DIGEST_NEW_LAYOUT` | killsw | killsw_default_on | no | yes |  |
| `DIGEST_SAFETY_GATE_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `DURABLE_JUDGMENT_ENABLED` | killsw | killsw_forced_on | no | yes |  |
| `FAMILY_CATCH_ALL_DEMOTION` | killsw | killsw_default_on | no | yes |  |
| `GRADE_GUARD_NAMED_FAILOPEN` | killsw | killsw_default_on | yes | yes |  |
| `GRADE_SIBLING_RESCUE_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `HERO_HORIZON_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `JUDGE_RENDER_SHADOW` | killsw | killsw_forced_on | no | yes |  |
| `LUP_FILTERING_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `MARKETING_CONTENT_GUARD` | killsw | killsw_default_on | no | yes |  |
| `MONEY_LEAD_GUARD` | killsw | killsw_default_on | no | yes |  |
| `ONESHOT_ADULT_ERRANDS_FLOOR` | killsw | killsw_default_on | yes | yes |  |
| `ONESHOT_CHECK_SAFE_ACT` | killsw | killsw_forced_on | yes | yes |  |
| `ONESHOT_CUTOVER_WAVES_ENABLED` | killsw | killsw_forced_on | yes | yes |  |
| `ONESHOT_JUNK_NEEDLES_FLOOR` | killsw | killsw_default_on | yes | yes |  |
| `ONESHOT_LEAN_FALLBACK` | killsw | killsw_default_on | yes | yes |  |
| `ONESHOT_NEW_SIGNUPS_ENABLED` | killsw | killsw_default_on | yes | yes |  |
| `PROMO_HONORS_SIGNUP_DATE` | killsw | killsw_default_on | yes | yes |  |
| `QUIET_COPY_DEDUPE` | killsw | killsw_default_on | no | yes |  |
| `QUIET_START_EMAIL` | killsw | killsw_default_on | no | yes |  |
| `RECIPIENT_UNSUBSCRIBE_ENABLED` | killsw | killsw_default_on | yes | yes |  |
| `RESCUE_EMAIL_TIME_GATE_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `SUBJECT_LEAD_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `SUBJECT_VOICE_ENABLED` | killsw | killsw_default_on | no | yes |  |
| `TEXT_DATE_AUTHORITY` | killsw | killsw_default_on | no | yes |  |
| `TODO_SURFACE` | killsw | killsw_default_on | no | yes |  |
| `UNFOLDED_SOURCE_HOLD` | killsw | killsw_default_on | no | yes |  |
| `CONTENT_ENGINE_ENABLED` | killsw | killsw_default_on | yes | no |  |
| `CRITIC_SUBJECT_REVIEW_ENABLED` | killsw | killsw_default_on | no | no |  |
| `DELETION_FLOW_ENABLED` | killsw | killsw_default_on | no | no |  |
| `HOME_V4` | killsw | killsw_default_on | no | no |  |
| `SEMANTIC_RECONCILE_ENABLED` | killsw | killsw_forced_on | no | no |  |

## Wave 4 — on in production, retirement written

Making any of these permanent is a real product change: we lose the off switch. Each one needs its own test that the on-path is the only path, and a yes from Alix. Do not mass-delete.

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `ADAPTIVE_COMING_UP_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ADULT_CONTENT_VETO_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `AI_REVIEW_ALL_DIGESTS_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `AI_REVIEW_REPLACES_HOLD` | bool | bool_flipped_on | yes | yes |  |
| `CHECK_ROW_EVIDENCE` | bool | bool_flipped_on | yes | yes | yes |
| `CLUE_ATTRIBUTION_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `COHERENCE_FINDINGS_PERSISTED` | bool | bool_flipped_on | yes | yes |  |
| `COMMUNITY_NEWS_DEADLINE_GUARD` | bool | bool_flipped_on | yes | yes |  |
| `COMPLETENESS_PASS_ATTRIBUTION_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CONFLICT_HEADSUP_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CONTEXT_BULLETS_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CRM_CATCHUP_EMAIL_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CRM_MONEY_PROTECTION_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CRM_ONBOARDING_LIFECYCLE_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `CUTOVER_REPAIR_VISIBLE_COVERAGE` | bool | bool_flipped_on | yes | yes |  |
| `DIGEST_RECOVERY_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `DIGEST_RETRY_LADDER` | bool | bool_flipped_on | yes | yes |  |
| `FAR_FUTURE_YEAR_GUARD` | bool | bool_flipped_on | yes | yes |  |
| `FIRST_DAY_CONSERVE` | bool | bool_flipped_on | yes | yes |  |
| `FIRST_DIGEST_AI_AUTOFIX_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `FOUNDER_CHECKIN_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `GRADE_GUARD_NAMELIST_FULL` | bool | bool_flipped_on | yes | yes |  |
| `HEADLINE_COMMA_FIX_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `JUDGE_KEEPFLOOR_PAYMENT_MEDICAL` | bool | bool_flipped_on | yes | yes |  |
| `JUNK_FLOOR_BEATS_STORE` | bool | bool_flipped_on | yes | yes |  |
| `LETTER_LEDGER_SHADOW_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `MISSING_DATES_W0` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_ADULT_ONLY_FLOOR` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_CHECK_REPORT_ONLY` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_CLAUDE_CHECK` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_DIGEST_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_FIRST_LETTER_MAY1` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_SHADOW_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ONESHOT_XAI_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ONE_THING_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `PROGRAM_SETUP_FOLD_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `PROMOTION_RESPECTS_ABSTENTION` | bool | bool_flipped_on | yes | yes |  |
| `RECEIPT_LINE_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `RERENDER_COUNT_RESTORE_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ROUNDUP_NEVER_EVIDENCE` | bool | bool_flipped_on | yes | yes |  |
| `ROUNDUP_NOT_A_SOURCE` | bool | bool_flipped_on | yes | yes |  |
| `SCAN_DISPOSITIONS_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `SCHOOL_CALENDAR_SPINE` | bool | bool_flipped_on | yes | yes |  |
| `SEND_HOLD_FOR_REVIEW_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `SENSITIVE_ID_REDACTION_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `SHARED_PROGRAM_CONTEXT` | bool | bool_flipped_on | yes | yes |  |
| `SHARED_SCHOOL_FAMILY_FLOOR` | bool | bool_flipped_on | yes | yes |  |
| `SIGNUP_CONFIRMATION_EMAIL` | bool | bool_flipped_on | yes | yes |  |
| `STATIC_DIGEST_BODY_ENABLED` | bool | bool_flipped_on | yes | yes |  |
| `ADOPTED_ACCOUNT_FIRST_DIGEST_FIRE` | bool | bool_flipped_on | yes | no |  |
| `AI_OUTAGE_GUARD_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `AUTOFIX_TRUNCATION_HARD_ONLY` | bool | bool_flipped_on | yes | no |  |
| `COVERAGE_ACTIVITY_MATCH_FIX` | bool | bool_flipped_on | yes | no |  |
| `COVERAGE_SWEEP_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `DEDUP_SCOPE_ASYMMETRY_GUARD` | bool | bool_flipped_on | yes | no |  |
| `FINDING_RESOLUTION_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `MORNING_REPORT_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `QA_SELFCHECK_REPORTING_FIX` | bool | bool_flipped_on | yes | no |  |
| `RENDER_MANIFEST_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `RETRO_REPLAY_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `STORED_CLOCK_RESTORE` | bool | bool_flipped_on | yes | no |  |
| `TRIAL_CARD_EXPERIMENT_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `UNFORGE_KEEPS_ENABLED` | bool | bool_flipped_on | yes | no |  |
| `WEEKLY_NUMBER_RESEND_GRADER_ENABLED` | bool | bool_flipped_on | yes | no |  |

## Wave 5 — on in production, no retirement written

Write the retirement condition before anyone proposes deleting these.

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `AVAILABILITY_DATE_SEMANTICS` | bool | bool_flipped_on | no | yes |  |
| `BLANK_ATTRIBUTION_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `CAMP_ACTION_REQUIRED_EXTRACTION` | bool | bool_flipped_on | no | yes |  |
| `CAMP_EXTRACTION_FALLBACK` | bool | bool_flipped_on | no | yes |  |
| `CAMP_PREP_FOLD` | bool | bool_flipped_on | no | yes |  |
| `CAMP_SERIES_FOLD` | bool | bool_flipped_on | no | yes |  |
| `CAMP_THEME_DAY_COLLAPSE` | bool | bool_flipped_on | no | yes |  |
| `CAMP_WIDE_KIDS` | bool | bool_flipped_on | no | yes |  |
| `CLOSURE_DAY_MERGE_ABSTAIN` | bool | bool_flipped_on | no | yes |  |
| `CLOSURE_SCHEDULE_CHANGE_ROUTING` | bool | bool_flipped_on | no | yes |  |
| `COLLECTIVE_KIDS_EXPANSION` | bool | bool_flipped_on | no | yes |  |
| `CONSOLIDATION_OVERMERGE_GUARD` | bool | bool_flipped_on | no | yes |  |
| `CONTENT_QUALITY_FIXES` | bool | bool_flipped_on | no | yes |  |
| `CROSS_BIN_RESTATEMENT_DRIFT` | bool | bool_flipped_on | no | yes |  |
| `DATE_SPAN_ADMISSION_SHADOW` | bool | bool_flipped_on | no | yes |  |
| `DATE_SPAN_EXTRACTION_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `DEDUP_CROSS_DATE_GUARD` | bool | bool_flipped_on | no | yes |  |
| `DIGEST_CSS_CLASS_LINKS_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `DIGEST_LAYOUT_REFRESH` | bool | bool_flipped_on | no | yes |  |
| `DISTINCT_DAY_MERGE_ABSTAIN` | bool | bool_flipped_on | no | yes |  |
| `ENROLLMENT_PILL_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `EXPLICIT_NAME_ATTRIBUTION` | bool | bool_flipped_on | no | yes |  |
| `FACT_PRESERVING_TRUNCATION` | bool | bool_flipped_on | no | yes |  |
| `FIRST_DIGEST_AI_REVIEW_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `FIRST_DIGEST_COVERAGE_GATE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `FIRST_DIGEST_ON_SCHEDULE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `GRADE_LEVEL_ATTRIBUTION_VETO` | bool | bool_flipped_on | no | yes |  |
| `HERO_LABEL_CUT_ELLIPSIS` | bool | bool_flipped_on | no | yes |  |
| `HIDE_AUTHORITY_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `HOLDER_UNSUBSCRIBE_FIX` | bool | bool_flipped_on | no | yes |  |
| `INAPP_BROWSER_HANDOFF` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_ACTIONABLE_FLOOR` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_FULFILL_FLOOR` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_HAIKU_SHADOW_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_PARTICIPANT_FLOOR` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_RELEVANCE_RAILS_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_RENDER_RECONCILE` | bool | bool_flipped_on | no | yes |  |
| `JUDGE_VERDICT_CACHE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `KID_NAME_STOPWORDS_DERIVED` | bool | bool_flipped_on | no | yes |  |
| `LEARNED_MARKETING_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `LEDGER_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `LEDGER_WRITE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `MARKETING_LEAK_FIX_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `MEMBERSHIP_ORG_FILTER_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `MULTI_DATE_LIST_EXTRACTION` | bool | bool_flipped_on | no | yes |  |
| `NARRATIVE_POST_FILTER_GROUNDING` | bool | bool_flipped_on | no | yes |  |
| `NICKNAME_RESOLVER` | bool | bool_flipped_on | no | yes |  |
| `PHASE_IN_DAY_COLLAPSE` | bool | bool_flipped_on | no | yes |  |
| `PILL_EVIDENCE_BAR` | bool | bool_flipped_on | no | yes |  |
| `PROFILE_SIGNAL_GRADE_SCOPE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `PROFILE_SIGNAL_KID_RESOLUTION_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `PROGRAM_PREFIX_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `QUIET_START_REQUIRES_BACKFILL` | bool | bool_flipped_on | no | yes |  |
| `QUIET_SUMMARY_COHERENCE` | bool | bool_flipped_on | no | yes |  |
| `RELATIVE_DAY_NORMALIZATION` | bool | bool_flipped_on | no | yes |  |
| `ROW_TITLE_ECHO_SUPPRESS` | bool | bool_flipped_on | no | yes |  |
| `SCHEDULE_CHANGE_TRUNCATION_GUARD` | bool | bool_flipped_on | no | yes |  |
| `SCHOOL_MATCH_NAME_AWARE` | bool | bool_flipped_on | no | yes |  |
| `SEASON_START_EXTRACTION` | bool | bool_flipped_on | no | yes |  |
| `SELF_FORWARD_REQUIRES_SELF_RECIPIENT` | bool | bool_flipped_on | no | yes |  |
| `SESSION_START_WEEKEND_ABSTAIN` | bool | bool_flipped_on | no | yes |  |
| `SHARED_CAMP_FANOUT` | bool | bool_flipped_on | no | yes |  |
| `SMS_DEDICATED_EXTRACTION_PROMPT` | bool | bool_flipped_on | no | yes |  |
| `SOURCE_ATTRIBUTION_COHERENCE` | bool | bool_flipped_on | no | yes |  |
| `SUMMER_CAMP_BLAST_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `TITLE_COMPLETENESS_PROMPT` | bool | bool_flipped_on | no | yes |  |
| `TITLE_KID_OVERRIDE_ENABLED` | bool | bool_flipped_on | no | yes |  |
| `UNKNOWN_PILLLESS_ENFORCED` | bool | bool_flipped_on | no | yes |  |
| `YOUTH_SPORT_CLASSIFIER_FIX` | bool | bool_flipped_on | no | yes |  |
| `CLASS_AUDIT_EXONERATE_DROPPED` | bool | bool_flipped_on | no | no |  |
| `DATE_RESOLVER_SHADOW` | bool | bool_flipped_on | no | no |  |
| `DEDUP_RESURRECT_MACHINE_HIDES` | bool | bool_flipped_on | no | no |  |
| `ENTITLEMENT_SILENCE_VISIBILITY` | bool | bool_flipped_on | no | no |  |
| `FIRST_SEND_BUTTON_AWAITS_BACKFILL` | bool | bool_flipped_on | no | no |  |
| `FIRST_SESSION_MARKING` | bool | bool_flipped_on | no | no |  |
| `FORWARD_IN_ENABLED` | bool | bool_flipped_on | no | no |  |
| `HOSTNOTE_DESC_GUARD` | bool | bool_flipped_on | no | no |  |
| `MISSED_DIGEST_ALERT_ENABLED` | bool | bool_flipped_on | no | no |  |
| `NAMED_KID_HIDE_FLOOR` | bool | bool_flipped_on | no | no |  |
| `PHASE_IN_GROUP_SCOPE` | bool | bool_flipped_on | no | no |  |
| `PRESEND_AUTOFIX_ENABLED` | bool | bool_flipped_on | no | no |  |
| `PRESERVE_UNREACHABLE_ACTIONS` | bool | bool_flipped_on | no | no |  |
| `SIGNUP_LINK_CONNECT` | bool | bool_flipped_on | no | no |  |
| `SMS_ENABLED` | bool | bool_flipped_on | no | no |  |
| `SMS_INBOUND_ENABLED` | bool | bool_flipped_on | no | no |  |
| `SMS_MOMENTS_ENABLED` | bool | bool_flipped_on | no | no |  |
| `UNDATED_EVENT_PERSIST` | bool | bool_flipped_on | no | no |  |
| `WEEKLY_NUMBER_ENABLED` | bool | bool_flipped_on | no | no |  |

## The rest

| Switch | Kind | Production | Sunset? | Parent could notice | Flip plan |
|---|---|---|---|---|---|
| `DATE_PROVENANCE_ENABLED` | enum | enum | no | yes |  |
| `FAMILY_NOISE_FILTER` | enum | enum | no | yes |  |
| `FAMILY_NOISE_LLM` | enum | enum | no | yes |  |
| `JUDGE_SWEEP_SCOPE` | enum | enum | no | yes |  |
| `TRIAL_NO_CARD_NEXT` | int | int | yes | no |  |
| `CRITIC_SWEEP_ENABLED` | killsw | killsw_turned_off | no | no |  |
| `JUDGE_MAX_PER_LIST` | int | int | no | yes |  |
| `JUDGE_SHADOW_SAMPLE_RATE` | int | int | no | yes |  |
| `JUDGE_SHADOW_MAX_PER_RUN` | int | int | no | yes |  |
| `LEDGER_MAX_CLASSIFY_PER_RUN` | int | int | no | yes |  |
| `WEEKLY_NUMBER_MAX_EMAILS` | int | int | no | no |  |
| `WEEKLY_NUMBER_RUNS` | int | int | no | no |  |
| `SCAN_MAX_FETCH` | int | int | no | yes |  |
| `CHECK_VENDOR` | enum | enum | yes | yes |  |
| `FIRST_LETTERS_DEEP_COUNT` | enum | enum | yes | yes |  |
| `LETTER_REPAIR_ENABLED` | bool | chained_ineffective | yes | no |  |
| `CHECK_QUOTE_VERIFY` | bool | bool_dark | yes | yes | yes |
| `CHECK_UNCERTAIN_CLASS` | bool | bool_dark | yes | yes | yes |
| `WEEKLY_NUMBER_BUDGET_MIN` | int | int | no | no |  |
| `ENTITLEMENT_WARN_INTERLOCK` | bool | chained_ineffective | yes | no |  |

## How to re-run

```
python3 scripts/flag_inventory.py \
  --prod /path/to/admin_flags.json \
  --out docs/FLAG_INVENTORY_2026-08-28.md
```

`--prod` is the JSON from `GET /admin/flags`. Without it, production on/off is marked unmeasured and we do not guess.

