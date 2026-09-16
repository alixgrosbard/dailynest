"""Phase 3 dual-write shim (dark by default — see docs/postgres/CHARTER.md).

Wraps a primary `Database` (SQLite, stays authoritative for every read) and
mirrors WRITE_METHODS calls to a secondary `PostgresDatabase`, so Postgres
stays in sync with real production writes while SQLite still owns every
read. This is what turns any write path Phase 1's translation missed into a
visible diff — a divergence log entry — instead of a silent gap that would
only surface at cutover.

Kill switch: `DUAL_WRITE_ENABLED`, default OFF, read at call time — same
house idiom as `MEMBERSHIP_ORG_FILTER_ENABLED`/`REFERRAL_FLOW_ENABLED`
elsewhere in this codebase. With the switch off, this class is fully inert:
it never imports psycopg2 eagerly, never opens a Postgres connection, and
every call is a single pass-through to the primary with the exact same
return value. There is no meaningful overhead to having this file merged
and even instantiated with the switch off — building it now is safe
regardless of when (or whether) it gets turned on. Per the charter, it does
not get turned on before the fall capture window closes (target: after the
September class audit is green, realistically October) and never without
Checkpoint 3's explicit hub sign-off.

WHY THIS ISN'T "JUST CALL THE SAME METHOD TWICE" FOR EVERY WRITE METHOD —
the id-generation problem (a real design constraint, not a style choice):
~28 of database.py's write methods generate their own primary key inside
the method body (`str(uuid.uuid4())`, `INSERT ... RETURNING id`) with no
way for a caller to supply one — `create_user`, `add_child`, `create_entity`,
`add_recipient`, `create_scan_job`, `create_referral`, `create_digest_job`,
`upsert_discovered_kid`, `upsert_extracted_entity`, `update_kid_profile`,
`upsert_class_life_entry`, `ensure_owner_parent`, `ensure_recipient_parent`,
`add_label_parent`, `create_held_digest`, `insert_household`,
`create_household_invite`, `add_to_waitlist`, `add_watched_sender`,
`insert_briefing_snapshot`, `insert_draft_event`, `log_admin_action`,
`propagate_kid_correction`, `resolve_classification_outcomes`,
`save_history_items`, `start_aggregator_run`, `upsert_demo_funnel_lead`, and
`backfill_households` (bootstrap-only, never dual-written regardless). If
the shim called both backends' versions of, say, `create_user` independently,
each would generate its OWN random UUID — the same conceptual user would end
up with two DIFFERENT ids in the two stores, and every later write keyed on
that id (which is most of the schema) would be wrong on one side. This is
not a theoretical risk: confirmed directly by reading `create_user`'s body
(`user_id = str(uuid.uuid4())`, no override parameter) before writing a
single line of this shim.

These ~28 methods are DELIBERATELY EXCLUDED from WRITE_METHODS below —
not forgotten, not an oversight. Before any of them can be safely
dual-written, each needs an optional `id=` (or equivalent) override
parameter threaded through BOTH `database.py` and `database_pg.py`
(defaulting to today's auto-generate behavior, so every existing
single-backend call site is unaffected), and the shim needs a per-method
rule for capturing the primary's generated id and passing it into the
secondary call. That is real, additional work, tracked as its own follow-up
— not something to guess at or half-implement here. Given several of these
methods (`create_user`, `insert_household`) generate ids that OTHER tables'
foreign keys depend on, getting this wrong would corrupt referential
integrity between the two stores in a way that's hard to detect later.

HOW THE SAFE LIST WAS BUILT — not hand-guessed, mechanically cross-checked
against `database.py`'s actual source: every public method was scanned for
(a) an internal id-generation pattern (excluded per above) and (b) an actual
`INSERT`/`UPDATE`/`DELETE` statement in its body (methods with neither are
pure reads or pure computations misnamed enough to dodge the get_/list_/is_/
count_/fetch_/find_ prefix heuristic — e.g. `gate_day_stats`,
`disengaged_winback_segment`, `verify_ownership` are read-only despite not
starting with `get_`), then cross-checked against `database_pg.py`'s actual
method list to exclude anything not yet translated there (a handful of very
recently-added `database.py` methods — `add_judge_shadow_result`,
`attribute_sms_items_to_kid`, `put_judge_cached_verdict`,
`record_finding_repaired`, `undo_sms_source`,
`unhide_user_submitted_judge_drops` — don't have a `database_pg.py`
counterpart yet; calling `getattr(secondary, name)` on one of these would
raise `AttributeError`, caught by this shim's own error handling and logged
as a divergence, but excluding them upfront avoids permanent, expected-
forever log noise for methods that were never candidates in the first
place). This list should be re-derived and reviewed before Checkpoint 3,
not treated as permanently final — it reflects `database.py` as of
2026-07-30, and both files keep moving. **`scripts/dual_write_audit.py` is
that re-derivation, made runnable** (added 2026-09-01) instead of a manual
read every time.

RE-AUDITED 2026-09-01, against `database.py` and `database_pg.py` as they
stand today (Alembic head 0041). Two changes below are the direct result:

- **`mark_reauth_required` REMOVED.** It doesn't create a new
  primary-keyed row (it's an `UPDATE ... WHERE reauth_required_at IS
  NULL`), so it dodged the id-generation pattern this file's original scan
  looked for — but it DOES mint its own `episode = str(uuid.uuid4())`
  independently inside the method body, used as `reconnect_episode_id`. A
  naive dual-write would call it once per backend and get two DIFFERENT
  random episode ids for the same reauth episode, which is the exact same
  failure shape as a primary-key mismatch (SQLite and Postgres silently and
  permanently disagree on a value), just on a narrower blast radius (this
  one id, not every downstream FK). Same fix path as the documented 28:
  needs an optional `episode=` override threaded through both backends
  before it's safe to dual-write, not a guess.
- **26 methods ADDED**, each verified today to (a) exist on both `Database`
  and `PostgresDatabase`, (b) contain a real write, (c) carry no
  id-generation pattern: `auto_bind_sender_from_signals`,
  `clear_oneshot_blocked`, `clear_oneshot_live`,
  `clear_school_calendar_announcements`, `complete_aggregator_run`,
  `insert_render_manifest`, `insert_school_calendar_changes`,
  `log_engagement_event`, `log_filtered_item`, `log_scan_dispositions_batch`,
  `mark_oneshot_grade_promoted`, `mark_school_calendar_changes_reported`,
  `plan_grade_advance_for_child`, `record_coverage_ack`,
  `record_oneshot_grade`, `rekey_school_calendar`,
  `repair_orphaned_household`, `replace_school_calendar_events`,
  `revoke_pattern`, `set_oneshot_blocked`, `set_oneshot_live`,
  `touch_school_calendar`, `unhide_judge_replay_actions`,
  `update_pattern_counters`, `update_pattern_evidence`,
  `upsert_school_calendar`. These are methods that shipped in the five
  weeks since the original 2026-07-30 scan and were simply never re-added —
  routine drift, not a design gap.
- **NOT resolved this session, tracked as its own follow-up (Roadmap):** 33
  more write-capable methods exist in `database.py` today with NO
  `database_pg.py` counterpart at all yet — real translation work, not a
  mechanical add. Full list from `scripts/dual_write_audit.py`'s
  `not_in_database_pg_yet` output as of this writing: `assign_trial_card_arm`,
  `attach_google_identity`, `backfill_household_schedules`,
  `claim_code_test_send_ttl`, `claim_quiet_start_email`,
  `claim_signup_confirmation_email`, `cleanup_orphaned_user_refs`,
  `clear_payment_dunning`, `consume_connect_token`, `ensure_reconnect_episode`,
  `finish_weekly_number_snapshot`, `insert_lifecycle_send`,
  `log_census_bodies_batch`, `log_onboarding_step`, `mark_connect_stall_alerted`,
  `mark_grade_ask_sent`, `mark_grade_prompt_dismissed`,
  `mark_partner_reward_granted`, `mark_trial_ending_email_sent`,
  `mark_trial_experiment_event`, `mint_connect_token`, `normalize_school_names`,
  `release_code_test_send_if_owner`, `repair_availability_actionable`,
  `revoke_connect_tokens_for_user`, `revoke_ledger_entry`,
  `save_weekly_number_snapshot`, `set_payment_dunning`, `set_trial_card_arm`,
  `stamp_onboarding_completed`, `sync_trial_force_quota`,
  `update_held_digest_content`, `update_lifecycle_send_status`. Every one of
  these is currently invisible to dual-write entirely (not excluded on
  purpose — just not translated to Postgres yet), which is a real gap in
  what Phase 3 shadow coverage would actually prove: whatever these methods
  touch (trial-card experiment state, connect tokens, lifecycle send
  tracking, school calendars, weekly-number snapshots, payment dunning) sees
  zero divergence detection until `database_pg.py` grows these methods.
"""

import json
import copy
import os


def dual_write_enabled() -> bool:
    """Read at call time, same idiom as every other flag in this codebase —
    a Render env var flip takes effect on the next call, no redeploy
    needed."""
    return (os.environ.get('DUAL_WRITE_ENABLED', '') or '').strip().lower() in (
        '1', 'true', 'yes', 'on',
    )


def _memory_decision_material(decision):
    """Canonicalize model input like receipt fingerprints do."""
    material = dict(decision)
    for key in ('accepted_at', 'applied_at', 'acceptance_time'):
        material.pop(key, None)
    return json.dumps(material, sort_keys=True, default=str,
                      separators=(',', ':'))


def _memory_decision_key(decision):
    """Use the same stripped key/fallback identity as memory application."""
    return str(decision.get('decision_key') or
               decision.get('memory_ref') or
               decision.get('context_id') or
               decision.get('item_id') or '').strip()


# Methods safe to mirror with a direct "call both with the same args"
# strategy: verified to contain a real INSERT/UPDATE/DELETE, verified to NOT
# generate their own primary key internally, and verified to exist on both
# Database and PostgresDatabase. See the module docstring for exactly how
# this was derived and what's deliberately excluded.
WRITE_METHODS = frozenset({
    'save_submitted_source',
    'save_native_source',
    'persist_digest_control_row',
    'accumulate_entity', 'activate_marketing_sender', 'add_action_item',
    'add_obs_link', 'add_observation', 'add_pending_event',
    'add_radar_compare_result', 'add_radar_item', 'add_radar_run_snapshot',
    'add_sms_optout', 'add_sms_pending_confirm', 'advance_child_grade',
    'auto_bind_sender_from_signals',
    'backfill_child_programs_from_camp', 'block_domain', 'block_sender',
    'bulk_delete_waitlist', 'bump_pdf_retry', 'camp_unhide_sweep',
    'claim_camp_backfill_batch', 'claim_code_test_send',
    'release_code_test_send',
    'claim_first_digest', 'claim_sms_moment',
    'cleanup_expired_pending_forms', 'cleanup_old_records',
    'cleanup_scan_jobs', 'clear_marketing_sender',
    'clear_oneshot_blocked', 'clear_oneshot_live', 'clear_preview_mode',
    'clear_reauth', 'clear_school_calendar_announcements',
    'clear_user_sms_optin', 'complete_aggregator_run',
    'complete_digest_job',
    'confirm_event', 'consume_pending_form', 'deactivate_recipient',
    'hide_briefing_context', 'undo_briefing_context_hide',
    'dedupe_child_history', 'delete_child', 'delete_learned_sender',
    'delete_recipient', 'delete_reparse_targets', 'delete_user',
    'delete_user_tokens', 'delete_waitlist_entry', 'delete_watched_sender',
    'demote_action_dateless', 'demote_event_dateless', 'dequeue_pdf_retry',
    'detected_camps_cleanup', 'detected_camps_person_name_cleanup',
    'detected_camps_restore', 'dismiss_action_item',
    'dismiss_all_discovered_kids', 'dismiss_detected_camp',
    'dismiss_event', 'dismiss_grade_prompt', 'enqueue_camp_backfill',
    'enqueue_pdf_retry', 'execute_grade_advance_for_child',
    'expire_old_discovered_kids', 'expire_stale_digest_jobs',
    'forget_processed_email_ids', 'hygiene_child_history',
    'insert_render_manifest', 'insert_school_calendar_changes',
    'link_item_to_entity', 'log_attribution_correction', 'log_capture',
    'log_captures_batch', 'log_classification_outcome', 'log_digest',
    'log_dismiss_signal', 'log_editor_action', 'log_engagement_event',
    'log_filtered_item', 'log_quality_event', 'log_scan_dispositions_batch',
    'log_sms', 'mark_abandoned_billing_email_sent',
    'mark_action_critic_reviewed', 'mark_action_done',
    'mark_action_hidden', 'mark_action_judge_reviewed',
    'mark_action_undone', 'mark_activation_footer_sent',
    'mark_camp_backfill', 'mark_demo_funnel_briefing_sent',
    'mark_demo_funnel_lead_click', 'mark_demo_funnel_lead_converted',
    'mark_demo_funnel_lead_unsubscribed', 'mark_discovered_kid',
    'mark_drip_sent', 'mark_email_processed', 'mark_event_critic_reviewed',
    'mark_event_hidden', 'mark_event_judge_reviewed',
    'mark_hold_reminder_sent', 'mark_hold_rerun_attempted',
    'mark_hold_resolved_followup_sent', 'mark_household_invite_accepted',
    'mark_incomplete_onboarding_email_sent',
    'mark_oneshot_grade_promoted',
    'mark_pending_confirm_consumed', 'mark_reauth_email_sent',
    'mark_referral_converted',
    'mark_roster_confirmed', 'mark_school_calendar_changes_reported',
    'mark_stripe_event_processed',
    'mark_summer_camp_email_sent', 'mark_survey_answered',
    'mark_survey_dismissed', 'mark_user_unsubscribed',
    'mass_unhide_topic_rematch',
    'plan_grade_advance_for_child',
    'purge_old_discovery_telemetry', 'record_affordance_click',
    'record_claude_call', 'record_coverage_ack', 'record_email_event',
    'record_finding_sighting', 'record_oneshot_grade',
    'record_qa_findings', 'record_texting_beta_request',
    'rekey_school_calendar',
    'release_first_digest', 'remove_sms_optout',
    'repair_orphaned_household', 'replace_school_calendar_events',
    'reset_camp_backfill',
    'restore_action_date', 'restore_event_date', 'revoke_pattern',
    'schedule_user_drips',
    'set_content_categories', 'set_digests_stopped',
    'set_entity_block_key', 'set_item_assignment',
    'set_oneshot_blocked', 'set_oneshot_live', 'set_pause_until',
    'set_preview_mode', 'set_user_priorities', 'set_user_sms_optin',
    'stamp_sms_moment', 'stash_pending_form',
    'sync_household_schedule_from_primary', 'touch_school_calendar',
    'unblock_domain',
    'unblock_sender', 'undismiss_action_item', 'undismiss_event',
    'unhide_action', 'unhide_event', 'unhide_judge_replay_actions',
    'unmark_roster_confirmed',
    'update_child', 'update_discovered_kid_mention_count',
    'update_entity_date', 'update_held_digest_reasons',
    'update_held_digest_status', 'update_item_attribution_and_date',
    'update_pattern_counters', 'update_pattern_evidence',
    'update_pattern_state', 'update_radar_item_fields',
    'update_radar_item_status', 'update_recipient', 'update_scan_job',
    'update_user', 'update_user_billing', 'upsert_detected_camp',
    'upsert_learned_marketing_sender', 'upsert_learned_sender',
    'upsert_school_calendar', 'upsert_user_tokens',
    'apply_memory_decisions',
    'freeze_briefing_context_admission',
    'apply_briefing_context_admission',
})


class DualWriteDatabase:
    """Drop-in wrapper around a primary `Database` instance. Every attribute
    access falls through to the primary unchanged UNLESS the name is in
    WRITE_METHODS, in which case (only when `dual_write_enabled()`) the same
    call is also fired at a secondary `PostgresDatabase` instance, built
    lazily via `secondary_factory` on first actual use — so with the switch
    off, `secondary_factory` is NEVER called and no Postgres connection is
    ever opened.

    The primary's return value is ALWAYS what the caller gets back — the
    secondary call's result, or any exception it raises, never reaches the
    caller. A secondary failure is caught, recorded as a divergence, and
    printed; it can never break the caller's actual (SQLite-backed) request.
    """

    def __init__(self, primary, secondary_factory=None):
        self._primary = primary
        self._secondary_factory = secondary_factory
        self._secondary = None
        # In-memory only, this instance's lifetime — the real log is the
        # printed [dual-write] lines (captured by Render's own log
        # aggregation, same as every other component in this codebase).
        # Kept here too so tests can assert on it directly without
        # scraping stdout.
        self.divergences = []

    def _get_secondary(self):
        if self._secondary is None and self._secondary_factory is not None:
            self._secondary = self._secondary_factory()
        return self._secondary

    def __getattr__(self, name):
        # __getattr__ only fires when normal lookup (instance dict, class
        # dict, including the methods defined above) fails — so self._primary,
        # self._secondary_factory, etc. never reach this path.
        primary_attr = getattr(self._primary, name)
        if not callable(primary_attr) or name not in WRITE_METHODS:
            return primary_attr

        def wrapper(*args, **kwargs):
            if dual_write_enabled() and name == 'apply_memory_decisions':
                self._reject_ambiguous_memory_batch(args, kwargs)
            result = primary_attr(*args, **kwargs)
            if dual_write_enabled():
                if name == 'apply_memory_decisions':
                    self._mirror_memory_decisions(args, kwargs, result)
                elif name == 'freeze_briefing_context_admission':
                    self._mirror_context_admission_freeze(args, kwargs, result)
                elif name == 'apply_briefing_context_admission':
                    self._mirror_context_admission_apply(args, kwargs, result)
                elif name in ('hide_briefing_context',
                              'undo_briefing_context_hide'):
                    self._mirror_context_parent(name, args, kwargs, result)
                else:
                    self._mirror_to_secondary(name, args, kwargs)
            return result

        return wrapper

    def _mirror_context_parent(self, name, args, kwargs, result):
        """Mirror only a primary-applied/reused exact parent operation.

        The primary result is the authority for both the server decision ID
        and its normalized application timestamp. A retry with a different
        request clock must therefore replay those recorded values, not the
        caller's new timestamp. Logging is intentionally identity-free so a
        divergence cannot expose context text.
        """
        if not isinstance(result, dict):
            return
        bucket = 'applied' if result.get('applied') else 'reused'
        records = result.get(bucket) or []
        if not records:
            return
        record = records[0] if isinstance(records[0], dict) else {}
        decision_id = str(record.get('decision_id') or '').strip()
        context_id = str(record.get('context_id') or '').strip()
        stamp = str(record.get('applied_at') or '').strip()
        if not decision_id or not context_id or not stamp:
            self._log_divergence(name, (), {},
                                 RuntimeError('primary context receipt missing identity'),
                                 safe=True)
            return
        if len(args) >= 2:
            mirror_args = list(args)
            mirror_args[1] = context_id
            mirror_args = tuple(mirror_args)
            mirror_kwargs = dict(kwargs)
            if len(mirror_args) >= 3:
                mirror_args = list(mirror_args)
                mirror_args[2] = decision_id
                mirror_args = tuple(mirror_args)
                mirror_kwargs.pop('decision_id', None)
            else:
                mirror_kwargs['decision_id'] = decision_id
            mirror_kwargs['applied_at'] = stamp
        else:
            mirror_args = args
            mirror_kwargs = dict(kwargs, context_id=context_id,
                                 decision_id=decision_id, applied_at=stamp)
        try:
            secondary = self._get_secondary()
            if secondary is None:
                return
            mirrored = getattr(secondary, name)(*mirror_args, **mirror_kwargs)
            if isinstance(mirrored, dict) and mirrored.get('rejected'):
                self._log_divergence(name, (), {},
                                     RuntimeError('secondary rejected applied context operation'),
                                     safe=True)
        except Exception as exc:
            self._log_divergence(name, (), {}, exc, safe=True)

    @staticmethod
    def _reject_ambiguous_memory_batch(args, kwargs):
        """Reject conflicting same-key inputs before either backend writes."""
        from briefing_memory import MemoryReceiptConflict, _decision_list

        accepted = kwargs.get('accepted')
        if accepted is None and len(args) >= 3:
            accepted = args[2]
        seen = {}
        for decision in _decision_list(accepted):
            if not isinstance(decision, dict):
                continue
            key = _memory_decision_key(decision)
            if not key:
                continue
            material = _memory_decision_material(decision)
            if key in seen and seen[key] != material:
                raise MemoryReceiptConflict(
                    f"same-batch decision key has conflicting input: {key}")
            seen[key] = material

    def _mirror_to_secondary(self, name, args, kwargs):
        try:
            secondary = self._get_secondary()
            if secondary is None:
                return
            secondary_method = getattr(secondary, name)
        except Exception as e:
            self._log_divergence(name, args, kwargs, e)
            return
        try:
            secondary_method(*args, **kwargs)
        except Exception as e:
            self._log_divergence(name, args, kwargs, e)

    def _mirror_memory_decisions(self, args, kwargs, result):
        """Mirror only decisions the primary actually applied or reused."""
        from briefing_memory import _decision_list

        if not isinstance(result, dict):
            return
        accepted = kwargs.get('accepted')
        if accepted is None and len(args) >= 3:
            accepted = args[2]
        decisions = _decision_list(accepted)
        keys = {_memory_decision_key(item)
                for bucket in ('applied', 'reused')
                for item in (result.get(bucket) or []) if isinstance(item, dict)}
        decisions = [item for item in decisions if isinstance(item, dict) and
                     _memory_decision_key(item) in keys]
        if not decisions:
            return
        if len(args) >= 3:
            mirror_args = list(args)
            mirror_args[2] = decisions
            mirror_args = tuple(mirror_args)
        else:
            mirror_args = args
            kwargs = dict(kwargs, accepted=decisions)
        try:
            secondary = self._get_secondary()
            if secondary is None:
                return
            mirrored = secondary.apply_memory_decisions(*mirror_args, **kwargs)
            if isinstance(mirrored, dict) and mirrored.get('rejected'):
                self._log_divergence(
                    'apply_memory_decisions', (), {},
                    RuntimeError('secondary rejected applied decision'), safe=True)
        except Exception as e:
            self._log_divergence('apply_memory_decisions', (), {}, e, safe=True)

    def _mirror_context_admission_freeze(self, args, kwargs, result):
        """Mirror the primary's canonical manifest, never the losing candidate."""
        if not isinstance(result, dict) or not isinstance(result.get('record'), dict):
            return
        record = result['record']
        user_id = args[0] if args else kwargs.get('user_id')
        current_sources = (kwargs.get('current_sources') if 'current_sources' in kwargs
                           else (args[3] if len(args) >= 4 else ()))
        try:
            secondary = self._get_secondary()
            if secondary is None:
                return
            mirrored = secondary._import_briefing_context_admission(
                user_id, record, current_sources)
            if mirrored != record:
                self._log_divergence(
                    'freeze_briefing_context_admission', (), {},
                    RuntimeError('secondary admission does not match primary canonical record'),
                    safe=True)
        except Exception as exc:
            self._log_divergence('freeze_briefing_context_admission', (), {}, exc, safe=True)

    def _mirror_context_admission_apply(self, args, kwargs, result):
        if not isinstance(result, dict):
            return
        if not (result.get('applied') or result.get('reused')):
            return
        user_id = args[0] if args else kwargs.get('user_id')
        source = args[1] if len(args) >= 2 else kwargs.get('source')
        current_sources = args[2] if len(args) >= 3 else kwargs.get('current_sources')
        decision_key = kwargs.get('decision_key')
        if decision_key is None and len(args) >= 4:
            decision_key = args[3]
        try:
            secondary = self._get_secondary()
            if secondary is None:
                return
            mirrored = secondary.apply_briefing_context_admission(
                user_id, source, current_sources, decision_key=decision_key)
            expected = next(iter(result.get('applied') or result.get('reused') or ()), {})
            mirrored_records = (mirrored.get('applied') or []) + (mirrored.get('reused') or []) \
                if isinstance(mirrored, dict) else []
            identity_ok = any(
                str(item.get('decision_key') or '') == str(expected.get('decision_key') or '') and
                str(item.get('context_id') or '') == str(expected.get('context_id') or '')
                for item in mirrored_records if isinstance(item, dict))
            if (not identity_ok or (isinstance(mirrored, dict) and mirrored.get('rejected')) or
                    not isinstance(mirrored, dict) or
                    mirrored.get('source_complete') != result.get('source_complete') or
                    mirrored.get('remaining_decision_keys') != result.get('remaining_decision_keys')):
                self._log_divergence(
                    'apply_briefing_context_admission', (), {},
                    RuntimeError('secondary admission result diverges from primary'), safe=True)
        except Exception as exc:
            self._log_divergence('apply_briefing_context_admission', (), {}, exc, safe=True)

    def _log_divergence(self, name, args, kwargs, exc, *, safe=False):
        entry = {
            'method': name,
            'args_repr': repr(args)[:500],
            'kwargs_repr': repr(kwargs)[:500],
            'error': (f'{type(exc).__name__}: secondary memory write failed'
                      if safe else f'{type(exc).__name__}: {exc}'),
        }
        self.divergences.append(entry)
        print(f"[dual-write] DIVERGENCE method={name} error={entry['error']}")
