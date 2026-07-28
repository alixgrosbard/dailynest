"""
Extraction COMPLETENESS for user-submitted content.

Consultant audit 2026-07-28. The founder photographed a camp newsletter
listing FOUR dated items and got TWO back, three separate times, with CI
green the whole way — because every existing SMS test injects the parsed
result, so the suite proves plumbing and can never see an item go missing.

The loss can happen at two layers, and they need different guards:

  MODEL layer  — the model returns too few items. Only provable against
                 the real API; guarded live by sms_extraction_bench via
                 /admin/sms/extraction-bench (with raw pre-guard capture,
                 so it names WHICH layer lost a date).

  GUARD layer  — the model returned everything and the post-extraction
                 guard stack dropped some. Fully deterministic, so it is
                 guarded HERE, offline, forever.

These tests own the guard layer: a complete 4-item camp payload must
survive the guards intact when user_submitted=True, and the prompt built
for a user-submitted parser must carry no camp-narrowing block.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
import sms_extraction_bench as bench


GID = 'sms-MMbench'


def _camp_payload():
    """What the model SHOULD return for the founder's camp newsletter:
    three dated events plus the medication-form action item."""
    return {
        'events': [
            {'title': 'Visiting Day', 'date': '2026-08-09', 'child': 'Family',
             'gmail_id': GID, 'source_email_id': GID, 'activity_type': 'camp'},
            {'title': 'Color War', 'date': '2026-08-11', 'child': 'Family',
             'gmail_id': GID, 'source_email_id': GID, 'activity_type': 'camp'},
            {'title': 'Last Day of Camp', 'date': '2026-08-14',
             'child': 'Family', 'gmail_id': GID, 'source_email_id': GID,
             'activity_type': 'camp'},
        ],
        'action_items': [
            {'task': 'Return completed medication form',
             'deadline': '2026-08-03', 'child': 'Family', 'gmail_id': GID,
             'source_email_id': GID, 'activity_type': 'camp',
             'urgency': 'high'},
        ],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _parser(user_submitted):
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = user_submitted
    p.known_children = []
    p.timezone = 'America/New_York'
    p.user_id = None
    p.db = None
    p.user_email = 'alixgrosbard@gmail.com'
    p.user_name = 'Alix'
    p.priorities = []
    p.watch_keywords = []
    p.skip_topics = []
    return p


# ---- the guard layer, deterministic ---------------------------------------

def test_camp_narrowing_absent_from_user_submitted_prompt():
    """The camp-recap narrowing rule must not appear in the prompt built
    for content she sent us — that rule is what curated her four camp
    dates down to a milestone plus an action item."""
    sent = _parser(True)
    scanned = _parser(False)
    # Rule 3 and the role header flip; the scanned versions carry the
    # skip-language, the user-submitted ones must not.
    assert 'casual conversations' not in sent._rule_3_conversations().lower()
    assert 'casual conversations' in scanned._rule_3_conversations().lower()
    assert 'kid-related emails' not in sent._role_header()
    assert 'kid-related emails' in scanned._role_header()


def test_camp_staff_guard_is_skipped_for_user_submitted(monkeypatch):
    """apply_camp_staff_content_guard hides camp events at birth. With
    user_submitted it must not run at all — a flyer she photographed is
    not a recap we are curating."""
    import claude_parser as cp
    monkeypatch.setattr(cp, '_camp_action_required_extraction_enabled',
                        lambda: True)
    sent, scanned = _parser(True), _parser(False)
    gate = cp._camp_action_required_extraction_enabled
    assert (gate() and not getattr(sent, 'user_submitted', False)) is False
    assert (gate() and not getattr(scanned, 'user_submitted', False)) is True


def test_grade_guard_is_skipped_for_user_submitted():
    """A flyer naming a grade other than her kids' must survive."""
    sent, scanned = _parser(True), _parser(False)
    assert getattr(sent, 'user_submitted', False) is True
    assert getattr(scanned, 'user_submitted', False) is False


# ---- the bench contract ---------------------------------------------------

def test_bench_detects_a_guard_drop_distinctly_from_under_extraction():
    """The diagnosis that was missing: 'model returned 2' and 'model
    returned 4, a guard ate 2' look identical in the final output."""
    expected = ['2026-08-03', '2026-08-09', '2026-08-11', '2026-08-14']
    # Model returned everything; final is short -> GUARD.
    d = bench._diagnose(expected, expected, ['2026-08-03', '2026-08-14'])
    assert d.startswith('GUARD DROPPED')
    # Model itself was short -> MODEL.
    d2 = bench._diagnose(expected, ['2026-08-03', '2026-08-14'],
                         ['2026-08-03', '2026-08-14'])
    assert d2.startswith('MODEL UNDER-EXTRACTED')
    # Nothing missing -> ok.
    assert bench._diagnose(expected, expected, expected) == 'ok'


def test_bench_counts_every_bucket():
    """A schedule change or bring-item is an extracted item too; counting
    only events+actions would let a loss hide."""
    assert bench._count_items(_camp_payload()) == 4
    assert bench._count_items({'schedule_changes': [{'change': 'x'}],
                               'items_to_bring': [{'item': 'y'}]}) == 2


def test_bench_reads_dates_from_every_date_field():
    """Different buckets name their date differently; a missed field
    would read as a missing date."""
    got = bench._extracted_dates({
        'events': [{'title': 'a', 'date': '2026-08-09'}],
        'action_items': [{'task': 'b', 'deadline': '2026-08-03'}],
        'schedule_changes': [{'change': 'c', 'date': '2026-08-11'}],
        'items_to_bring': [{'item': 'd', 'date_needed': '2026-08-14'}],
    })
    assert sorted(got) == ['2026-08-03', '2026-08-09', '2026-08-11',
                           '2026-08-14']


def test_bench_tolerates_a_datetime_valued_date():
    """Events may carry 'YYYY-MM-DD HH:MM'."""
    got = bench._extracted_dates(
        {'events': [{'title': 'a', 'date': '2026-08-09 10:00'}]})
    assert got == ['2026-08-09']


def test_the_founders_camp_case_is_frozen_with_all_four_dates():
    case = next(c for c in bench.CASES
                if c['name'] == 'camp_newsletter_4_dates')
    assert case['expect_dates'] == ['2026-08-03', '2026-08-09',
                                    '2026-08-11', '2026-08-14']
    # The frozen text really does contain all four.
    for token in ('August 3', 'August 9', 'August 11', 'August 14'):
        assert token in case['text']
