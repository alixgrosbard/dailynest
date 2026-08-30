"""One editorial brain plus complete two-layer Digest 2.0 contract."""

import copy
import inspect
import json
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import oneshot_digest
import digest_autofix
import digest_safety_gate
import main
from digest_qa_checks import Finding
from digest_sender import DigestSender
from digest_lint import lint_digest_html
import web_server


FOUNDER = 'alixgrosbard@gmail.com'
OUTSIDER = 'parent@example.com'
CHILDREN = [
    {'name': 'Jack', 'nicknames': ['Jackie'], 'school': 'PS 87',
     'grade': '1st', 'activities': ['soccer']},
    {'name': 'Lucie', 'nicknames': [], 'school': 'PS 87',
     'grade': 'Pre-K', 'activities': ['ballet']},
]
EMAILS = [{
    'sender': 'Coach <coach@example.com>',
    'subject': 'The whole kid week',
    'date': 'Fri, 28 Aug 2026 09:00:00 -0400',
    'body': 'Soccer moved. Bring cleats. The form and payment are due.',
}]


def _prompt(email):
    return oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': email}, CHILDREN, EMAILS,
        '2026-08-29')


def test_one_brain_flag_is_default_off_and_founder_only(monkeypatch):
    """Catches an unset or broad rollout exposing an unproved send path."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is False

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is True
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is False

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', OUTSIDER)
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is False
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is False


def test_flag_off_keeps_the_existing_writer_contract(monkeypatch):
    """Catches accidental prompt drift on normal sends."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    before = _prompt(FOUNDER)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '0')
    after = _prompt(FOUNDER)
    assert after == before
    assert 'usually under 15 rows' in after
    assert '"layer"' not in after


def test_flag_on_writer_owns_complete_kid_scope_and_layer(monkeypatch):
    """Catches a prompt that still deletes long-tail kid information."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    prompt = _prompt(FOUNDER)
    flat = ' '.join(prompt.lower().split())

    assert prompt.count('"layer": "must_know|worth_knowing"') == 2
    assert 'usually under 15 rows' not in prompt
    assert 'usually 4–5' not in prompt
    for phrase in (
        'school', 'childcare', 'after-school', 'sports and leagues',
        'ballet, music, tutoring, and clubs', 'camps',
        'medical and other appointments', 'parties and social events',
        'deadlines, forms, and payments',
        'schedule, location, or cancellation changes',
        'required gear and supplies',
    ):
        assert phrase in flat
    assert 'every important kid-related item' in flat
    assert 'must know' in flat and 'worth knowing' in flat
    assert 'nanny hiring / caregiver trials' not in flat
    assert 'caregiver schedules and trials' in flat
    assert 'future stored items that are still true' in flat
    assert 'must appear' in flat


def test_one_brain_prompt_contract_cannot_silently_miss_a_patch():
    """Catches prompt drift silently removing a required architecture rule."""
    with pytest.raises(RuntimeError, match='one-brain prompt contract drift'):
        oneshot_digest._required_one_brain_prompt_replace(
            'prompt without the required anchor', 'missing anchor',
            'replacement', 'test anchor')


def test_one_brain_prompt_cannot_be_replaced_by_legacy_slim_variant(
        monkeypatch):
    """Catches the older slim experiment silently deleting the layer schema."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    monkeypatch.setenv('ONESHOT_PROMPT_VARIANT', 'slim')
    monkeypatch.delenv('ONESHOT_PROMPT_VARIANT_ACCOUNTS', raising=False)

    prompt = _prompt(FOUNDER)

    assert prompt.count('"layer": "must_know|worth_knowing"') == 2
    assert 'Do not use a row cap.' in prompt
    assert 'caregiver schedules and trials' in prompt


def test_flag_does_not_change_prompt_for_non_allowlisted_account(monkeypatch):
    """Catches the feature flag leaking beyond the founder boundary."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    expected = _prompt(OUTSIDER)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    assert _prompt(OUTSIDER) == expected


def test_policy_gate_shadow_never_uses_customer_architecture(monkeypatch):
    """Catches the separate measurement lab rendering one-brain rows."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)

    assert oneshot_digest._one_brain_enabled_for_run(
        FOUNDER, 'digest_policy_gate', strict_shadow=True) is False
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN, EMAILS,
        '2026-08-29', one_brain_override=False)
    assert '"layer": "must_know|worth_knowing"' not in prompt
    assert 'usually under 15 rows' in prompt

    assert oneshot_digest._one_brain_enabled_for_run(
        FOUNDER, 'oneshot_digest', strict_shadow=False) is True


def test_policy_gate_isolation_reaches_chunked_first_letter(monkeypatch):
    """Catches a future May-1 lab run bypassing the isolation boundary."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    client = _writer_client({
        'summary': 'Existing lab contract.',
        'events': [{
            'title': 'Soccer season begins', 'date': '2026-09-12',
            'child': 'Jack', 'layer': 'worth_knowing',
        }],
        'action_items': [],
    })

    parsed = oneshot_digest._brief_gathered(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN, EMAILS,
        '2026-08-29', client, 'claude-sonnet-4-6', 'u1',
        caller='digest_policy_gate.may1', one_brain=False)

    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert '"layer": "must_know|worth_knowing"' not in prompt
    assert parsed.get('_one_brain_two_layer') is not True


def test_policy_gate_isolation_reaches_school_lookback(monkeypatch):
    """Catches the school retry recomputing the founder flag on its own."""
    captured = []
    monkeypatch.setattr(
        oneshot_digest, 'children_have_listed_school', lambda _kids: True)
    monkeypatch.setattr(
        oneshot_digest, 'letter_has_school_item', lambda *_args: False)
    monkeypatch.setattr(
        oneshot_digest, 'gather_school_lookback_emails',
        lambda *_args, **_kwargs: EMAILS)

    def fake_brief(*_args, **kwargs):
        captured.append(kwargs.get('one_brain'))
        return {'events': [], 'action_items': []}

    monkeypatch.setattr(oneshot_digest, '_brief_gathered', fake_brief)
    oneshot_digest.maybe_school_item_lookback(
        'u1', {'events': [], 'action_items': []}, CHILDREN, [],
        '2026-08-29', MagicMock(), 'claude-sonnet-4-6',
        user={'email': FOUNDER}, one_brain=False)
    assert captured == [False, False]


def test_one_brain_normalization_preserves_writer_layers():
    """Catches a downstream component reclassifying the writer's rows."""
    parsed = oneshot_digest._normalize_parsed({
        'summary': 'A complete letter.',
        'events': [
            {'title': 'Soccer moved', 'date': '2026-08-31',
             'child': 'Jack', 'layer': 'must_know'},
            {'title': 'Fall music calendar', 'date': None,
             'child': 'Family', 'layer': 'worth_knowing'},
        ],
        'action_items': [
            {'task': 'Pack cleats', 'deadline': '2026-08-31',
             'child': 'Jack', 'layer': 'must_know'},
        ],
    }, CHILDREN, one_brain=True)

    assert [e['_editorial_layer'] for e in parsed['events']] == [
        'must_know', 'worth_knowing']
    assert parsed['action_items'][0]['_editorial_layer'] == 'must_know'


def test_one_brain_invalid_or_missing_layer_keeps_row_as_worth_knowing():
    """Catches malformed layer data causing deletion or top-layer inflation."""
    parsed = oneshot_digest._normalize_parsed({
        'events': [
            {'title': 'Club calendar', 'child': 'Family', 'layer': 'urgent'},
            {'title': 'Ballet recital details', 'child': 'Lucie'},
        ],
        'action_items': [],
    }, CHILDREN, one_brain=True)

    assert len(parsed['events']) == 2
    assert [e['_editorial_layer'] for e in parsed['events']] == [
        'worth_knowing', 'worth_knowing']


def test_one_brain_normalization_does_not_truncate_writer_information():
    """Catches the old title and detail caps deleting approved information."""
    long_title = 'Music club packing instructions ' + ('very specific ' * 8)
    long_detail = 'Bring the violin, blue folder, signed form, and fee. ' * 4
    parsed = oneshot_digest._normalize_parsed({
        'events': [{
            'title': long_title, 'child': 'Jack', 'layer': 'worth_knowing',
            'description': long_detail,
        }],
        'action_items': [{
            'task': long_title, 'child': 'Jack', 'layer': 'must_know',
            'description': long_detail,
        }],
    }, CHILDREN, one_brain=True)
    assert parsed['events'][0]['title'] == long_title.strip()
    assert parsed['events'][0]['description'] == long_detail.strip()
    assert parsed['action_items'][0]['task'] == long_title.strip()
    assert parsed['action_items'][0]['description'] == long_detail.strip()


def test_one_brain_validator_removes_unsupported_child_and_never_picks_one():
    """Catches the old unique-grade relabeler choosing a child post-writer."""
    parsed = oneshot_digest._normalize_parsed({
        'events': [{
            'title': 'Pre-K family orientation', 'date': '2026-09-01',
            'child': 'Spencer', 'layer': 'must_know',
            'description': 'For Pre-K families.',
        }],
        'action_items': [{
            'task': 'Return the first-grade form', 'child': 'both',
            'layer': 'must_know', 'description': 'For first grade.',
        }],
    }, CHILDREN, one_brain=True)

    assert parsed['events'][0]['child'] == 'Unknown'
    assert parsed['action_items'][0]['child'] == 'Family'


@pytest.mark.parametrize('alias', ['family', 'both', 'all', 'everyone',
                                   'household'])
def test_one_brain_validator_keeps_provable_family_aliases(alias):
    """Catches harmless whole-family wording losing attribution."""
    assert oneshot_digest._normalize_child_one_brain(alias, CHILDREN) == 'Family'


def test_one_brain_validator_does_not_choose_between_shared_nicknames():
    """Catches roster order turning ambiguous evidence into a kid choice."""
    children = [
        {'name': 'Alexandra', 'nicknames': ['Alex']},
        {'name': 'Alexander', 'nicknames': ['Alex']},
    ]
    parsed = oneshot_digest._normalize_parsed({
        'events': [{
            'title': 'Alex has practice', 'child': 'Alex',
            'layer': 'must_know',
        }],
        'action_items': [],
    }, children, one_brain=True)
    assert parsed['events'][0]['child'] == 'Unknown'


def test_flag_off_normalization_is_byte_for_byte_unchanged():
    """Catches the new contract leaking into the current mutation path."""
    data = {
        'events': [{'title': 'Pre-K orientation', 'child': '',
                    'description': 'Pre-K families attend.'}],
        'action_items': [],
    }
    before = oneshot_digest._normalize_parsed(copy.deepcopy(data), CHILDREN)
    after = oneshot_digest._normalize_parsed(
        copy.deepcopy(data), CHILDREN, one_brain=False)
    assert after == before
    assert '_editorial_layer' not in after['events'][0]


def test_one_brain_deterministic_finalizer_keeps_semantic_long_tail():
    """Catches any legacy 'junk' judgment deleting writer-approved rows."""
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Nanny trial for the new school routine',
            'date': '2026-09-02', 'child': 'Family',
            'description': 'A childcare plan the writer approved.',
            '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [{
            'task': 'Pay the ballet invoice', 'deadline': '2026-09-04',
            'child': 'Lucie', '_editorial_layer': 'must_know',
        }],
    }
    out = oneshot_digest.finalize_one_brain_letter(
        copy.deepcopy(parsed), CHILDREN, '2026-08-29')
    assert [e['title'] for e in out['events']] == [
        'Nanny trial for the new school routine']
    assert [a['task'] for a in out['action_items']] == [
        'Pay the ballet invoice']


def test_one_brain_deterministic_finalizer_undates_provable_weekday_conflict():
    """Catches a provably wrong date surviving the safety validator."""
    parsed = {
        'events': [{
            'title': 'Tuesday soccer practice',
            'date': '2026-08-31',  # Monday
            'time': '4:00 PM',
            'child': 'Jack', '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, CHILDREN, '2026-08-29')
    assert out['events'][0]['date'] is None
    assert out['events'][0]['time'] == '4:00 PM'
    assert out['events'][0]['title'] == 'Tuesday soccer practice'


def test_one_brain_deterministic_finalizer_collapses_only_exact_twins():
    """Catches both duplicate spam and fuzzy deletion of distinct rows."""
    exact = {
        'title': 'Soccer practice', 'date': '2026-09-01',
        'time': '4:00 PM', 'child': 'Jack', 'description': 'Bring cleats.',
        '_editorial_layer': 'worth_knowing',
    }
    distinct = dict(exact, time='5:00 PM')
    parsed = {
        'events': [dict(exact), dict(exact), distinct],
        'action_items': [],
    }
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, CHILDREN, '2026-08-29')
    assert len(out['events']) == 2
    assert [e['time'] for e in out['events']] == ['4:00 PM', '5:00 PM']


def _writer_client(payload):
    client = MagicMock()
    block = MagicMock()
    block.type = 'text'
    block.text = json.dumps(payload)
    response = MagicMock()
    response.content = [block]
    response.usage.input_tokens = 100
    response.usage.output_tokens = 50
    client.messages.create.return_value = response
    return client


def test_flag_on_run_skips_every_acting_downstream_interpreter(monkeypatch):
    """Catches recovery, checker, cap, or attribution code editing the letter."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)

    def forbidden(*_args, **_kwargs):
        raise AssertionError('downstream interpreter ran in one-brain mode')

    for name in (
        'recover_unfinished_signups', 'recover_rsvp_asks',
        'recover_standing_class_events',
        'conserve_open_items', 'seed_coming_up_from_store',
        'apply_congregation_adult', 'apply_other_family_ceremonies',
        'apply_foreign_org_prefix_strip', '_cap_action_items', 'run_check',
        'run_pre_send_deep_review', '_fold_visible_duplicates',
        'attach_clock_from_store', '_apply_oneshot_attribution_fixes',
        '_promote_blob_titles',
    ):
        monkeypatch.setattr(oneshot_digest, name, forbidden)
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: True)
    monkeypatch.setattr(oneshot_digest, 'claude_check_for', lambda _e: False)

    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = [{
        'task': 'Stored component tries to re-inject this'}]
    db.get_week_ahead_events.return_value = [{
        'title': 'Stored component tries to re-inject this'}]
    payload = {
        'summary': 'The writer owns this letter.',
        'events': [{
            'title': 'School picture day', 'date': '2026-09-01',
            'child': 'Jack', 'layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Pay ballet tuition', 'deadline': '2026-09-03',
            'child': 'Lucie', 'layer': 'worth_knowing',
        }],
    }

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_writer_client(payload), emails=EMAILS,
        persist=False, as_of='2026-08-29', check=True,
        first_double_check=True)

    assert 'error' not in out
    assert out['_one_brain_two_layer'] is True
    assert [e['title'] for e in out['events']] == ['School picture day']
    assert [a['task'] for a in out['action_items']] == ['Pay ballet tuition']
    assert out['_check_flags'] == []


def test_one_brain_writer_receives_cross_day_store_memory(monkeypatch):
    """Catches the two-day inbox window hiding still-open family facts."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_dismissed_titles.return_value = []
    db.get_open_action_items.return_value = [{
        'task': 'Return the camp medical form',
        'deadline': '2026-09-08', 'child_name': 'Jack',
    }]
    db.get_week_ahead_events.return_value = [{
        'title': 'Soccer season begins',
        'start_time': '2026-09-12 09:00', 'child_name': 'Jack',
    }]
    db.get_digest_history.return_value = []
    client = _writer_client({
        'summary': 'The writer saw the stored facts.',
        'events': [{
            'title': 'Soccer season begins', 'date': '2026-09-12',
            'time': '9:00 AM', 'child': 'Jack', 'layer': 'worth_knowing',
        }],
        'action_items': [{
            'task': 'Return the camp medical form',
            'deadline': '2026-09-08', 'child': 'Jack',
            'layer': 'must_know',
        }],
    })

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=EMAILS, persist=False,
        as_of='2026-08-29')

    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'OPEN TO-DOS' in prompt
    assert 'Return the camp medical form' in prompt
    assert 'FUTURE STORED ITEMS' in prompt
    assert 'Soccer season begins' in prompt
    assert [row['title'] for row in out['events']] == [
        'Soccer season begins']


def test_one_brain_keeps_provable_published_school_days_as_worth_knowing(
        monkeypatch):
    """Catches the writer omitting an authoritative childcare-planning date."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = [{
        'name': 'Jack', 'school': 'Ethical Culture Fieldston School',
        'grade': '1st',
    }]
    db.get_dismissed_titles.return_value = []
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    db.get_digest_history.return_value = []
    client = _writer_client({
        'summary': 'The writer covered the inbox.',
        'events': [],
        'action_items': [],
    })

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=EMAILS, persist=False,
        as_of='2026-08-29')

    closure = next(
        row for row in out['events']
        if row['title'] == 'Yom Kippur - school closed')
    assert closure['date'] == '2026-09-21'
    assert closure['_school_calendar'] is True
    assert closure['_editorial_layer'] == 'worth_knowing'


def test_one_brain_empty_preview_does_not_reinject_stored_school_rows(
        monkeypatch):
    """Catches the no-email preview inventing a calendar row without a preset."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    out = oneshot_digest.run_oneshot(db, 'u1', emails=[])
    assert 'error' not in out
    assert out['_one_brain_two_layer'] is True
    assert out['events'] == []


def test_one_brain_persistence_never_removes_writer_rows(monkeypatch):
    """Catches store dedup, old dismissals, or write errors editing the letter."""
    db = MagicMock()
    db.add_action_item.side_effect = RuntimeError('store unavailable')
    db.add_pending_event.return_value = 'event-existing'
    db.get_pending_event.return_value = {
        'event_id': 'event-existing', 'title': 'Childcare trial',
        'start_time': '2026-09-01', 'child_name': 'Family',
    }

    def forbidden(*_args, **_kwargs):
        raise AssertionError('stored policy tried to suppress a writer row')

    db.is_action_done.side_effect = forbidden
    db.is_action_dismissed.side_effect = forbidden
    db.is_event_dismissed.side_effect = forbidden
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Childcare trial', 'date': '2026-09-01',
            'child': 'Family', '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Bring the medical form', 'deadline': '2026-09-02',
            'child': 'Jack', '_editorial_layer': 'worth_knowing',
        }],
    }

    out = oneshot_digest.persist_one_brain_letter(
        db, 'u1', copy.deepcopy(parsed), 'https://dailynest.io')

    assert [e['title'] for e in out['events']] == ['Childcare trial']
    assert out['events'][0]['event_id'] == 'event-existing'
    assert [a['task'] for a in out['action_items']] == [
        'Bring the medical form']
    assert '_action_id' not in out['action_items'][0]


def test_one_brain_persistence_does_not_bind_fuzzy_unrelated_ids():
    """Catches Done or Hide controls mutating a different stored row."""
    db = MagicMock()
    db.add_action_item.return_value = 'action-existing'
    db.get_action_item.return_value = {
        'item_id': 'action-existing', 'task': 'Pay a different invoice',
        'deadline': '2026-09-02', 'child_name': 'Jack',
    }
    db.add_pending_event.return_value = 'event-existing'
    db.get_pending_event.return_value = {
        'event_id': 'event-existing', 'title': 'A different trial',
        'start_time': '2026-09-01', 'child_name': 'Family',
    }
    parsed = {
        'events': [{
            'title': 'Childcare trial', 'date': '2026-09-01',
            'child': 'Family', '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Bring the medical form', 'deadline': '2026-09-02',
            'child': 'Jack', '_editorial_layer': 'worth_knowing',
        }],
    }

    out = oneshot_digest.persist_one_brain_letter(
        db, 'u1', copy.deepcopy(parsed), 'https://dailynest.io')

    assert out['events'][0]['title'] == 'Childcare trial'
    assert 'event_id' not in out['events'][0]
    assert out['action_items'][0]['task'] == 'Bring the medical form'
    assert '_action_id' not in out['action_items'][0]


def test_one_brain_honors_parent_done_and_dismiss_only_on_exact_store_match():
    """Catches a parent's own taps reappearing while machine hides stay inert."""
    db = MagicMock()
    db.add_action_item.side_effect = ['done-action', 'dismissed-action',
                                      'visible-action']
    stored_actions = {
        'done-action': {
            'item_id': 'done-action', 'task': 'Return medical form',
            'deadline': '2026-09-02', 'child_name': 'Jack',
            'done': 1, 'done_at': '2026-08-28 08:00:00',
            'dismissed_at': None,
        },
        'dismissed-action': {
            'item_id': 'dismissed-action', 'task': 'Pay ballet tuition',
            'deadline': '2026-09-03', 'child_name': 'Lucie',
            'done': 0, 'dismissed_at': '2026-08-28 09:00:00',
        },
        'visible-action': {
            'item_id': 'visible-action', 'task': 'Pack soccer cleats',
            'deadline': '2026-09-04', 'child_name': 'Jack',
            'done': 0, 'dismissed_at': None,
            'hidden_at': '2026-08-28 10:00:00',
            'hidden_reason': 'judge_relevance',
        },
    }
    db.get_action_item.side_effect = stored_actions.get
    db.add_pending_event.return_value = 'dismissed-event'
    db.get_pending_event.return_value = {
        'event_id': 'dismissed-event', 'title': 'Class party',
        'start_time': '2026-09-05', 'child_name': 'Family',
        'dismissed_at': '2026-08-28 11:00:00',
    }
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Class party', 'date': '2026-09-05',
            'child': 'Family', '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Return medical form', 'deadline': '2026-09-02',
            'child': 'Jack', '_editorial_layer': 'must_know',
        }, {
            'task': 'Pay ballet tuition', 'deadline': '2026-09-03',
            'child': 'Lucie', '_editorial_layer': 'worth_knowing',
        }, {
            'task': 'Pack soccer cleats', 'deadline': '2026-09-04',
            'child': 'Jack', '_editorial_layer': 'worth_knowing',
        }],
    }

    out = oneshot_digest.persist_one_brain_letter(
        db, 'u1', copy.deepcopy(parsed), 'https://dailynest.io')

    assert len(out['events']) == 1
    assert len(out['action_items']) == 3
    assert out['events'][0]['dismissed_at']
    assert out['action_items'][0]['done'] == 1
    assert out['action_items'][1]['dismissed_at']
    assert 'hidden_at' not in out['action_items'][2]

    html = _one_brain_sender()._generate_html_v2(out, 4)
    assert 'Return medical form' not in html
    assert 'Pay ballet tuition' not in html
    assert 'Class party' not in html
    assert 'Pack soccer cleats' in html


def _one_brain_sender():
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = FOUNDER
    return sender


def test_one_brain_renderer_uses_writer_layers_and_renders_each_row_once():
    """Catches renderer bucketing, rerouting, or duplicating approved rows."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'One short briefing and a complete long tail.',
        'events': [{
            'title': 'Picture day tomorrow', 'date': '2026-09-01',
            'time': '9:00 AM', 'child': 'Jack',
            'location': 'PS 87 auditorium',
            'description': 'Wear the blue shirt.',
            '_editorial_layer': 'must_know',
        }, {
            'title': 'Fall soccer calendar', 'date': '2026-09-20',
            'child': 'Jack', 'description': 'League dates through October.',
            '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [{
            'task': 'Pay ballet tuition', 'deadline': '2026-09-03',
            'child': 'Lucie', 'description': 'The invoice is in the email.',
            '_editorial_layer': 'must_know',
        }, {
            'task': 'Save the pediatrician paperwork', 'deadline': None,
            'child': 'Lucie', 'description': 'Bring it to the appointment.',
            '_editorial_layer': 'worth_knowing',
        }],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
    }

    html = sender._generate_html_v2(parsed, 4)
    assert 'The short essential briefing.' not in html
    assert 'Worth knowing' not in html
    assert html.index('Picture day tomorrow') < html.index('Pay ballet tuition')
    assert html.index('Pay ballet tuition') < html.index('Fall soccer calendar')
    assert html.index('Fall soccer calendar') < html.index(
        'Save the pediatrician paperwork')
    assert 'Tuesday, September 1' in html
    assert 'Thursday, September 3' in html
    assert 'Sunday, September 20' in html
    assert 'Still to do' in html
    assert html.count('Must know') == 2
    for text in (
        'Picture day tomorrow', 'Pay ballet tuition', 'Fall soccer calendar',
        'Save the pediatrician paperwork', 'Wear the blue shirt.',
        'PS 87 auditorium',
        'League dates through October.', 'The invoice is in the email.',
        'Bring it to the appointment.',
    ):
        assert html.count(text) == 1


def test_one_brain_letter_keeps_recipient_personalization():
    """Catches the new shell addressing a co-parent as the account holder."""
    sender = _one_brain_sender()
    sender._recipient_first_name_override = 'Aaron'
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'Hi Alix! Soccer moved to the east field.',
        'events': [{
            'title': 'Soccer moved', 'date': '2026-09-01',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }

    html = sender._generate_html_v2(parsed, 1)
    assert 'Good morning, Aaron' in html
    assert 'Hi Alix' not in html
    assert 'Soccer moved to the east field.' in html


def test_one_brain_renderer_bypasses_legacy_interpreters(monkeypatch):
    """Catches a future caller feeding one-brain rows back through old policy."""
    sender = _one_brain_sender()

    def forbidden(*_args, **_kwargs):
        raise AssertionError('legacy renderer interpreter ran')

    for name in (
        '_v2_bucket_items', '_v2_hide_authority_screen',
        '_lup_filter_for_render', '_v2_render_sanity_filter',
        '_v2_event_render_sanity_filter',
        '_v2_oneshot_leftover_fit_if_needed',
        '_v2_oneshot_whale_cut_to_30',
    ):
        monkeypatch.setattr(sender, name, forbidden)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'The writer decided.',
        'events': [{
            'title': 'A row old policy dislikes', 'date': '2026-09-02',
            'child': 'Family', '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }
    html = sender._generate_html_v2(parsed, 1)
    assert 'A row old policy dislikes' in html


def test_one_brain_renderer_keeps_render_manifest_conservation(monkeypatch):
    """Catches the new pure renderer becoming invisible to row auditing."""
    sender = _one_brain_sender()
    monkeypatch.setattr(sender, '_manifest_write_allowed', lambda: True)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Soccer moved', 'date': '2026-09-02',
            'child': 'Jack', '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Bring ballet shoes', 'deadline': '2026-09-03',
            'child': 'Lucie', '_editorial_layer': 'worth_knowing',
        }],
    }

    html = sender._generate_html_v2(parsed, 2)
    manifest = sender._build_render_manifest(html)

    assert manifest['conservation_ok'] is True
    assert manifest['manifest_row_count'] == 2
    assert manifest['html_row_count'] == 2
    assert {row['kind'] for row in manifest['rows']} == {'event', 'action'}


def test_one_brain_skips_post_render_contract_subtraction(monkeypatch):
    """Catches a later contract deleting a writer-approved rendered row."""
    sender = _one_brain_sender()

    def forbidden(*_args, **_kwargs):
        raise AssertionError('assembly contract ran in one-brain mode')

    monkeypatch.setattr(sender, '_assembly_contract_check', forbidden)
    parsed = {'_one_brain_two_layer': True}
    assert sender._post_render_contract_check(
        '<div>writer row</div>', 'Writer subject', 'writer text', parsed
    ) == ('<div>writer row</div>', 'Writer subject')


def test_one_brain_skips_post_render_model_and_autofix_policy(monkeypatch):
    """Catches later surface readers or HTML duplicate policy editing output."""
    sender = _one_brain_sender()

    def forbidden(*_args, **_kwargs):
        raise AssertionError('post-writer policy ran in one-brain mode')

    monkeypatch.setattr(sender, '_apply_editor_surface_verdicts', forbidden)
    monkeypatch.setattr(sender, '_review_subject_headline', forbidden)
    monkeypatch.setattr(digest_autofix, 'enabled', forbidden)
    parsed = {'_one_brain_two_layer': True}

    assert sender._post_render_editor_surfaces(
        'Writer subject', '<div>writer row</div>', parsed
    ) == ('Writer subject', '<div>writer row</div>')
    assert sender._post_render_subject_review(
        'Writer subject', '<div>writer row</div>', parsed
    ) == 'Writer subject'
    assert sender._post_render_autofix(
        '<div>writer row</div>', parsed
    ) == '<div>writer row</div>'


def test_one_brain_text_part_has_the_same_two_complete_layers():
    """Catches plain-text clients receiving a split or reordered letter."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'One letter in date order.',
        'events': [{
            'title': 'Must event', 'date': '2026-09-01', 'child': 'Jack',
            'description': 'Must detail.', '_editorial_layer': 'must_know',
        }, {
            'title': 'Worth event', 'date': '2026-09-20', 'child': 'Lucie',
            'description': 'Worth detail.',
            '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [{
            'task': 'Must action', 'deadline': '2026-09-02', 'child': 'Jack',
            'description': 'Action detail.', '_editorial_layer': 'must_know',
        }],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
    }
    text = sender._generate_text(parsed, 3)
    assert 'MUST KNOW' not in text
    assert 'WORTH KNOWING' not in text
    assert text.index('Must event') < text.index('Must action') < text.index(
        'Worth event')
    assert 'TUESDAY, SEPTEMBER 1' in text
    assert 'WEDNESDAY, SEPTEMBER 2' in text
    assert 'SUNDAY, SEPTEMBER 20' in text
    for value in ('Must event', 'Must detail.', 'Must action',
                  'Action detail.', 'Worth event', 'Worth detail.'):
        assert text.count(value) == 1


def test_one_brain_subject_leads_from_writer_must_know_layer():
    """Catches subject policy selecting a Worth knowing row over the writer."""
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'The writer decided what leads.',
        'events': [{
            'title': 'Writer-selected essential', 'date': '2026-09-20',
            '_editorial_layer': 'must_know',
        }, {
            'title': 'Sooner but long-tail', 'date': '2026-09-01',
            '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [],
    }
    subject = _one_brain_sender()._generate_subject(parsed)
    assert 'Writer-selected essential' in subject
    assert 'Sooner but long-tail' not in subject


def test_one_brain_subject_uses_the_same_visible_rows_as_body():
    """Catches a parent-hidden row surviving only in the subject line."""
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Hidden essential', 'date': '2026-09-01',
            '_editorial_layer': 'must_know', 'hidden_at': '2026-08-29',
        }, {
            'title': 'Visible essential', 'date': '2026-09-02',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    subject = _one_brain_sender()._generate_subject(parsed)
    assert 'Visible essential' in subject
    assert 'Hidden essential' not in subject


def test_one_brain_render_error_never_falls_back_to_legacy(monkeypatch):
    """Catches a one-brain crash silently sending through old policy."""
    sender = _one_brain_sender()

    def broken(*_args, **_kwargs):
        raise RuntimeError('one-brain renderer failed')

    monkeypatch.setattr(sender, '_generate_html_v2', broken)
    with pytest.raises(RuntimeError, match='one-brain renderer failed'):
        sender._generate_html({'_one_brain_two_layer': True}, 1)


def test_one_brain_dual_trial_error_never_falls_into_legacy(monkeypatch):
    """Catches the new-user send wrapper swallowing a render failure."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    assert main._one_brain_dual_trial_must_fail_closed(FOUNDER) is True
    assert main._one_brain_dual_trial_must_fail_closed(OUTSIDER) is False
    source = inspect.getsource(main.run_digest_for_user)
    assert '_one_brain_dual_trial_must_fail_closed(user_email)' in source
    assert 'raise\n            print(f"[Digest] dual trial skipped' in source


def test_flag_off_keeps_existing_html_text_and_subject(monkeypatch):
    """Catches any payload drift for normal sends when the new flag is off."""
    parsed = {
        'summary': 'Existing letter.',
        'events': [{
            'title': 'Existing event', 'date': '2026-09-01',
            'child': 'Jack', 'description': 'Existing detail.',
        }],
        'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }

    def render(flag_value):
        if flag_value is None:
            monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
        else:
            monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', flag_value)
        sender = _one_brain_sender()
        sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
        return (sender._generate_html_v2(copy.deepcopy(parsed), 1),
                sender._generate_text(copy.deepcopy(parsed), 1),
                sender._generate_subject(copy.deepcopy(parsed)))

    assert render(None) == render('0')


def test_one_brain_flag_is_visible_in_admin_registry():
    """Catches an enabled behavior that production cannot report honestly."""
    names = {name for name, _kind, _chain in web_server._KNOWN_FLAGS}
    assert 'ONESHOT_ONE_BRAIN_TWO_LAYER' in names


def test_one_brain_adds_no_manual_review_hold():
    """Catches the architecture accidentally re-entering a waiting room."""
    sender = _one_brain_sender()
    sender._oneshot_path = True
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'A real kid row'}],
        'action_items': [],
    }
    assert sender._oneshot_live_skips_manual_park(parsed) is True


def test_one_brain_safety_checks_can_never_create_a_hold(monkeypatch):
    """Catches the deterministic safety gate becoming a waiting room."""
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '1')
    monkeypatch.setenv('DIGEST_GATE_STRICT', '1')
    finding = Finding(
        check_id='test_catastrophic', layer='render',
        severity='catastrophic', message='Test-only broken render.')
    monkeypatch.setattr(
        digest_safety_gate, 'run_checks',
        lambda *_args, **_kwargs: [finding])
    monkeypatch.setattr(
        digest_safety_gate, 'process_stale_holds', lambda _db: None)
    db = MagicMock()
    db.get_user.return_value = {'email': OUTSIDER}
    db.get_open_hold_for_user.return_value = None

    result = digest_safety_gate.evaluate_and_act(
        db=db, user_id='u1', html='<div>letter</div>', text_body='letter',
        subject='DailyNest', parsed_data={'_one_brain_two_layer': True},
        recipients=[OUTSIDER], never_hold=True)

    assert result['action'] == 'send'
    db.create_held_digest.assert_not_called()


def test_one_brain_sender_marks_safety_gate_send_only():
    """Catches the live sender forgetting the no-hold architecture marker."""
    sender = _one_brain_sender()
    assert sender._one_brain_safety_gate_never_holds({
        '_one_brain_two_layer': True}) is True
    assert sender._one_brain_safety_gate_never_holds({}) is False


def test_one_brain_59_row_letter_keeps_every_title_without_gmail_clip():
    """Catches brevity being achieved by deletion instead of dense rendering."""
    events = []
    for idx in range(59):
        events.append({
            'title': f'Kid information row {idx + 1:02d}',
            'date': f'2026-09-{(idx % 28) + 1:02d}',
            'time': '4:00 PM',
            'child': 'Jack' if idx % 2 == 0 else 'Lucie',
            'description': f'Complete source-backed detail {idx + 1:02d}.',
            '_editorial_layer': ('must_know' if idx < 4
                                 else 'worth_knowing'),
            'gmail_id': f'msg-{idx + 1}',
        })
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'Four essentials, plus everything else worth keeping.',
        'events': events, 'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }

    html = _one_brain_sender()._generate_html_v2(parsed, 59)
    for idx in range(59):
        assert html.count(f'Kid information row {idx + 1:02d}') == 1
        assert html.count(f'Complete source-backed detail {idx + 1:02d}.') == 1
    # Stay under DailyNest's own conservative pre-send ceiling, not merely
    # Gmail's larger clipping boundary.
    assert len(html.encode('utf-8')) < 61_608
    assert lint_digest_html(html, {'oneshot': True}) == []


def test_one_brain_renderer_sorts_the_same_day_by_clock_time():
    """Catches a same-day list that ignores time and dumps rows in writer order."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'Afternoon soccer is after morning assembly.',
        'events': [{
            'title': 'Soccer practice', 'date': '2026-09-01',
            'time': '3:30 PM', 'child': 'Jack',
            '_editorial_layer': 'worth_knowing',
        }, {
            'title': 'Morning assembly', 'date': '2026-09-01',
            'time': '8:15 AM', 'child': 'Jack',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    html = sender._generate_html_v2(parsed, 2)
    assert html.index('Morning assembly') < html.index('Soccer practice')


HOMECOMING_EMAIL = {
    'gmail_id': 'homecoming-invite-60',
    'sender': 'PS 87 PTA <pta@ps87.org>',
    'subject': "You're invited to Homecoming 2026!",
    'date': 'Fri, 28 Aug 2026 09:12:00 -0400',
    'body': 'Join us for Homecoming 2026 on Saturday, October 3 at the school.',
}
SOCCER_EMAIL = {
    'gmail_id': 'soccer-practice-note',
    'sender': 'Coach <coach@example.com>',
    'subject': 'Soccer moved to the east field',
    'date': 'Fri, 28 Aug 2026 08:00:00 -0400',
    'body': 'Practice is on the east field Tuesday at 4pm.',
}


def _homecoming_window():
    from test_roundup_source import ROUNDUP_EMAIL
    day_ahead = dict(
        ROUNDUP_EMAIL,
        gmail_id='day-ahead-0828',
        subject='\U0001f48c Your Day Ahead 08/28/2026',
    )
    return [day_ahead, HOMECOMING_EMAIL, SOCCER_EMAIL]


def test_one_brain_writer_does_not_see_machine_roundups(monkeypatch):
    """Catches a Google CC brief remaining in the numbered writer window."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    window = _homecoming_window()
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': FOUNDER}, CHILDREN, window,
        '2026-08-29')
    assert "You're invited to Homecoming 2026!" in prompt
    assert '--- EMAIL 1 ---' in prompt
    assert '--- EMAIL 2 ---' in prompt
    assert '--- EMAIL 3 ---' not in prompt
    assert prompt.index("You're invited to Homecoming 2026!") < prompt.index(
        'Soccer moved to the east field')
    assert 'Your Day Ahead' not in prompt
    assert 'day-ahead-0828' not in prompt


def test_flag_off_writer_still_sees_roundups(monkeypatch):
    """Catches the roundup drop leaking onto ordinary Digest 2.0 letters."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    window = _homecoming_window()
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': FOUNDER}, CHILDREN, window,
        '2026-08-29')
    assert 'Your Day Ahead 08/28/2026' in prompt
    assert "You're invited to Homecoming 2026!" in prompt
    assert '--- EMAIL 3 ---' in prompt


def test_one_brain_source_links_use_the_original_mail_not_the_roundup(
        monkeypatch):
    """Catches See email buttons collapsing onto the Google CC brief."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    window = _homecoming_window()
    parsed = oneshot_digest._normalize_parsed({
        'summary': 'Homecoming is on the calendar.',
        'events': [{
            'title': "You're invited to Homecoming 2026!",
            'date': '2026-10-03', 'child': 'Family',
            'layer': 'must_know',
            'source_subject': 'Your Day Ahead 08/28/2026',
            'source_email_num': 1,
        }, {
            'title': 'Soccer moved to the east field',
            'date': '2026-09-01', 'child': 'Jack',
            'layer': 'worth_knowing',
            'source_subject': 'Soccer moved to the east field',
            'source_email_num': 2,
        }],
        'action_items': [],
    }, CHILDREN, one_brain=True)
    out = oneshot_digest.attach_source_from_emails(
        parsed, window, self_email=FOUNDER)

    homecoming = out['events'][0]
    soccer = out['events'][1]
    assert homecoming['gmail_id'] == 'homecoming-invite-60'
    assert soccer['gmail_id'] == 'soccer-practice-note'
    assert 'Day Ahead' not in (homecoming.get('source_subject') or '')
    assert homecoming['source_subject'] == "You're invited to Homecoming 2026!"

    sender = _one_brain_sender()
    sender.user_id = 'user-alix'
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    html = sender._generate_html_v2(out, 2)
    assert '/email/homecoming-invite-60?' in html
    assert '/email/soccer-practice-note?' in html
    assert 'day-ahead-0828' not in html
    assert 'Your Day Ahead' not in html


def test_one_brain_source_links_skip_a_self_sent_roundup_without_a_brief_title(
        monkeypatch):
    """Catches attach keeping a self-alias roundup the writer already dropped."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    self_roundup = {
        'gmail_id': 'self-roundup-1',
        'sender': 'alixgrosbard@gmail.com',
        'subject': 'School Digest — Tuesday Aug 25',
        'date': 'Tue, 25 Aug 2026 07:00:00 -0400',
        'body': (
            'ECFS: Picture day Friday.\n'
            'Soccer: Practice moved.\n'
            'Ballet: Tuition due.\n'
            'Camp: Last day Friday.\n'
            'Dentist: Lucie Thursday.\n'
            'Chess: Club starts Monday.\n'
            '[View email](https://mail.google.com/mail/u/0/#inbox/aaa)\n'
            '[View email](https://mail.google.com/mail/u/0/#inbox/bbb)\n'
            '[Source email](https://gmail.app.goo.gl/xxx)\n'
        ),
    }
    import roundup_source as rs
    assert rs.is_roundup(self_roundup, FOUNDER) is True
    assert rs.is_roundup(self_roundup, '') is False
    window = [self_roundup, HOMECOMING_EMAIL, SOCCER_EMAIL]
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': FOUNDER}, CHILDREN, window,
        '2026-08-29')
    assert "You're invited to Homecoming 2026!" in prompt
    assert 'School Digest' not in prompt
    parsed = oneshot_digest._normalize_parsed({
        'summary': 'Homecoming is on the calendar.',
        'events': [{
            'title': "You're invited to Homecoming 2026!",
            'date': '2026-10-03', 'child': 'Family',
            'layer': 'must_know',
            'source_subject': 'School Digest — Tuesday Aug 25',
            'source_email_num': 1,
        }],
        'action_items': [],
    }, CHILDREN, one_brain=True)
    out = oneshot_digest.attach_source_from_emails(
        parsed, window, self_email=FOUNDER)
    row = out['events'][0]
    assert row['gmail_id'] == 'homecoming-invite-60'
    assert row['source_subject'] == "You're invited to Homecoming 2026!"
    sender = _one_brain_sender()
    sender.user_id = 'user-alix'
    html = sender._generate_html_v2(out, 1)
    assert '/email/homecoming-invite-60?' in html
    assert 'self-roundup-1' not in html
    assert 'School Digest' not in html


def test_one_brain_second_attach_does_not_clobber_a_slice_stamped_subject(
        monkeypatch):
    """Catches the merged-window attach rewriting a lookback row's source."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    parsed = oneshot_digest._normalize_parsed({
        'summary': 'First grade welcome is on the calendar.',
        'events': [{
            'title': 'Welcome to PS 87 first grade',
            'date': '2026-09-08', 'child': 'Jack',
            'layer': 'worth_knowing',
            'source_subject': 'Welcome to PS 87 first grade',
            'source_email_num': 1,
            'gmail_id': 'lb-1',
        }],
        'action_items': [],
    }, CHILDREN, one_brain=True)
    merged_window = [{
        'gmail_id': 'bake-sale-1',
        'sender': 'pta@ps87.org',
        'subject': 'Bake sale Friday',
        'body': 'Cupcakes in the cafeteria.',
    }, {
        'gmail_id': 'lb-1',
        'sender': 'teacher@ps87.org',
        'subject': 'Welcome to PS 87 first grade',
        'body': 'First grade starts September 8.',
    }]
    out = oneshot_digest.attach_source_from_emails(
        parsed, merged_window, self_email=FOUNDER)
    row = out['events'][0]
    assert row['gmail_id'] == 'lb-1'
    assert row['source_subject'] == 'Welcome to PS 87 first grade'
