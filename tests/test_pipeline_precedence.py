"""Grep test: every writer named in PIPELINE_PRECEDENCE.md still exists.

Completeness of the table is a review item. This test only fails when a
named function is renamed or deleted without updating the table.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / 'docs' / 'PIPELINE_PRECEDENCE.md').read_text()

# (function name, file relative to repo root)
WRITERS = [
    ('apply_school_routing', 'attribution_rules.py'),
    ('_enforce_school_routing', 'claude_parser.py'),
    ('_enforce_title_name_routing', 'claude_parser.py'),
    ('_enforce_school_promotion', 'claude_parser.py'),
    ('_enforce_sender_history_routing', 'claude_parser.py'),
    ('_enforce_activity_routing', 'claude_parser.py'),
    ('apply_shared_camp_fanout', 'attribution_rules.py'),
    ('family_label_is_really_unsure', 'attribution_rules.py'),
    ('apply_title_kid_override', 'attribution_rules.py'),
    ('apply_to_parsed', 'clue_attribution.py'),
    ('apply_to_item', 'clue_attribution.py'),
    ('blank_unsure_family', 'attribution_rules.py'),
    ('apply_unsure_family_blank', 'oneshot_digest.py'),
    ('_child_proved', 'letter_ledger_engine.py'),
    ('seed_from_parsed', 'letter_ledger_engine.py'),
    ('scrub_unsure_kids', 'letter_ledger_engine.py'),
    ('stamp_attribution_provenance', 'submitted_email_extractor.py'),
    ('stamp_attribution_evidence', 'attribution_rules.py'),
    ('add_pending_event', 'database.py'),
    ('add_action_item', 'database.py'),
    ('add_pending_event', 'database_pg.py'),
    ('add_action_item', 'database_pg.py'),
    ('_dedup_scope_asymmetry_blocks', 'database.py'),
    ('apply_grade_mismatch_guard', 'grade_utils.py'),
    ('matches_hidden_topic_strict', 'canonical_assembly.py'),
    ('apply_family_noise_guard', 'family_filters.py'),
    ('evaluate', 'membership_org_filter.py'),
    ('evaluate', 'civic_content.py'),
    ('should_hide', 'civic_content.py'),
    ('should_hide_item', 'learned_patterns.py'),
    ('_lup_filter_for_render', 'digest_sender.py'),
    ('_v2_resolve_pill', 'digest_sender.py'),
    ('resolve_enrolled_kids', 'enrollment_attribution.py'),
    ('_v2_enrollment_pill', 'digest_sender.py'),
    ('_v2_blank_child_value', 'digest_sender.py'),
    ('_v2_render_one_gs_block', 'digest_sender.py'),
    ('_v2_subject_lead', 'digest_sender.py'),
    ('_v2_hero_horizon', 'digest_sender.py'),
    ('qualify_items', 'sms_moments.py'),
]


@pytest.mark.parametrize('name,rel', WRITERS)
def test_named_writer_still_exists(name, rel):
    text = (ROOT / rel).read_text()
    assert f'def {name}(' in text, f'{name} missing from {rel}'
    assert f'`{name}`' in DOC, f'{name} missing from PIPELINE_PRECEDENCE.md'


def test_doc_forbids_reused_column_names():
    assert 'door_kid_source' in DOC
    assert 'kid_resolution_source' in DOC
    assert 'attribution_evidence' in DOC
    assert 'bucket` is never stored' in DOC or 'bucket is never stored' in DOC.lower()
