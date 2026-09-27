"""One editorial brain plus complete two-layer Digest 2.0 contract."""

import copy
import inspect
import json
import os
import re
import sys
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import oneshot_source_binding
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

ROUNDUP_EMAIL = {
    'gmail_id': 'cc-summary',
    'sender': 'alixgrosbard+cc@gmail.com',
    'subject': '💌 Your Day Ahead 08/28/2026',
    'date': 'Fri, 28 Aug 2026 07:00:00 -0400',
    'body': (
        'School: picture day is next week.\n'
        'Sports: baseball practice is Sunday.\n'
        'Medical: book the annual physical.\n'
        'Forms: return the permission slip.\n'
        'Payments: ballet tuition is due.\n'
        'Social: a birthday party is coming up.\n'
        'CC is an experimental AI productivity agent and can make mistakes, '
        'so double-check it.'
    ),
}

HOMECOMING_EMAIL = {
    'gmail_id': 'homecoming-direct',
    'sender': 'ECFS <events@ecfs.org>',
    'subject': 'You’re invited to Homecoming 2026!',
    'date': 'Fri, 28 Aug 2026 09:00:00 -0400',
    'body': (
        'Homecoming is Saturday, September 26 at the Fieldston campus. '
        'Athletics begin at 11:30 AM. RSVP by Tuesday, September 22.'
    ),
}

CALENDAR_NOTICE_EMAILS = [{
    'gmail_id': 'calendar-invite',
    'sender': 'Google Calendar <calendar-notification@google.com>',
    'subject': 'Invitation: Ellie Soccer Practice @ Tue Sep 8 5:05pm',
    'date': 'Mon, 31 Aug 2026 09:00:00 -0400',
    'body': ('Ellie Soccer Practice\nWhen: Tuesday, September 8, 2026, '
             '5:05 PM - 6:05 PM\nRecurring: weekly'),
}, {
    'gmail_id': 'calendar-cancel',
    'sender': 'Google Calendar <calendar-notification@google.com>',
    'subject': 'Canceled event: Ellie Soccer Practice @ Tue Sep 15 5:05pm',
    'date': 'Mon, 31 Aug 2026 10:00:00 -0400',
    'body': 'Ellie Soccer Practice on September 15 has been canceled.',
}]


def _prompt(email):
    return oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': email}, CHILDREN, EMAILS,
        '2026-08-29')


def test_one_brain_flag_is_default_off_and_fleet_wide_when_on(monkeypatch):
    """Flag off = nobody. Flag on = every 2.0 family (widened 2026-09-03
    after the Sept 2 letters were graded off delivered mail). The env
    list is the narrowing rollback: name the founder alone and this is
    the founder-only ship again."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is False
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is False

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is True
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is True
    assert oneshot_digest.one_brain_two_layer_enabled_for('') is False
    assert oneshot_digest.one_brain_two_layer_enabled_for(None) is False

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', FOUNDER)
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is True
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is False

    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', OUTSIDER)
    assert oneshot_digest.one_brain_two_layer_enabled_for(FOUNDER) is False
    assert oneshot_digest.one_brain_two_layer_enabled_for(OUTSIDER) is True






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
    assert 'calendar invitation, update, cancellation, or reminder' in flat
    assert 'direct fact source' in flat
    assert 'never infer a child' in flat


def test_one_brain_reads_kid_calendar_notices_as_direct_sources():
    """The one-brain gather bypasses the legacy scanner. Invitations and
    cancellations must reach the writer with their stated facts intact."""
    source = oneshot_digest._writer_source_emails(
        CALENDAR_NOTICE_EMAILS, FOUNDER, one_brain=True)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN, source,
        '2026-08-31', one_brain_override=True)

    assert source == CALENDAR_NOTICE_EMAILS
    assert 'Invitation: Ellie Soccer Practice' in prompt
    assert 'Canceled event: Ellie Soccer Practice' in prompt
    assert 'Recurring: weekly' in prompt
    assert 'calendar invitation, update, cancellation, or reminder' in prompt


def test_calendar_source_contract_cannot_collide_with_customer_email_copy():
    """Prompt guards must inspect architecture text, not natural phrases that
    can also appear in a camp or team gear-list email."""
    email = dict(EMAILS[0])
    email['body'] = 'Please pack all required gear and supplies.'

    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN, [email],
        '2026-08-31', one_brain_override=True)

    assert 'required gear and supplies' in prompt
    assert 'calendar invitation, update, cancellation, or reminder' in prompt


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


def test_env_list_narrows_the_prompt_back_to_the_founder(monkeypatch):
    """The rollback: naming the founder alone leaves every other family
    on the pre-widening prompt, byte for byte."""
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    expected = _prompt(OUTSIDER)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', FOUNDER)
    assert _prompt(OUTSIDER) == expected
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    assert '"layer"' in _prompt(OUTSIDER)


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


def test_one_brain_writer_must_account_for_each_published_source_fact():
    direct = {
        'gmail_id': 'direct-source:field-day',
        'sender': 'School published calendar',
        'subject': 'School published calendar',
        'date': '2026-09-01',
        'body': 'PUBLISHED SOURCE FACT\nTitle: Field Day\nDate: 2026-09-25',
        '_ledger_direct_source': {
            'title': 'Field Day', 'date': '2026-09-25',
            'source_kind': 'school_calendar',
        },
    }

    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN,
        [direct], '2026-09-01', one_brain_override=True)

    assert '"ignored_source_email_nums": [int]' in prompt
    assert 'Every PUBLISHED SOURCE FACT' in prompt
    assert re.search(
        r'Field\s+days, picture days and retakes', prompt)


def test_ledger_writer_must_account_for_each_primary_email():
    evidence = [{
        'gmail_id': 'homecoming',
        'sender': 'School',
        'subject': 'Homecoming',
        'date': '2026-09-01',
        'body': 'Homecoming is September 26.',
        '_ledger_requires_decision': True,
    }]

    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN,
        evidence, '2026-09-01', one_brain_override=True)

    assert '"ignored_email_nums": [int]' in prompt
    assert 'Every EMAIL above must receive your explicit decision' in prompt


def test_one_brain_normalization_preserves_explicit_source_decisions():
    parsed = oneshot_digest._normalize_parsed({
        'summary': 'One source item matters.',
        'events': [], 'action_items': [],
        'ignored_source_email_nums': [2, '3', 0, 'bad'],
    }, CHILDREN, one_brain=True)

    assert parsed['_ignored_source_email_nums'] == [2, 3]


def test_chunked_one_brain_keeps_source_decisions_by_stable_id(monkeypatch):
    source_one = {
        'gmail_id': 'direct-source:one',
        'sender': 'Published school calendar',
        'subject': 'Published school calendar',
        'body': 'PUBLISHED SOURCE FACT\nTitle: Adult district meeting',
        '_ledger_direct_source': {
            'title': 'Adult district meeting', 'date': '2026-09-10',
        },
    }
    source_two = {
        'gmail_id': 'direct-source:two',
        'sender': 'Published school calendar',
        'subject': 'Published school calendar',
        'body': 'PUBLISHED SOURCE FACT\nTitle: Prospective family tour',
        '_ledger_direct_source': {
            'title': 'Prospective family tour', 'date': '2026-09-11',
        },
    }
    seen = []

    def fake_chunk(_user, _children, chunk, *_args, **_kwargs):
        seen.append(chunk[0]['gmail_id'])
        return {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
            '_ignored_source_ids': [chunk[0]['gmail_id']],
        }

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)

    parsed = oneshot_digest._brief_gathered(
        {'display_name': 'Pat Parent', 'email': FOUNDER}, CHILDREN,
        [source_one, source_two], '2026-09-01', MagicMock(), 'model', 'u1',
        one_brain=True, chunk_size=1, require_all=True)

    assert seen == ['direct-source:one', 'direct-source:two']
    assert parsed['_ignored_source_ids'] == [
        'direct-source:one', 'direct-source:two']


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


def test_one_brain_finalizer_merges_provable_same_source_twins():
    """Catches one source becoming repeated cards after chunk union."""
    first = {
        'task': 'Return Outdoor Ed forms', 'deadline': '2026-09-01',
        'time': '', 'child': 'Jack', 'location': '',
        'description': 'Return the forms.',
        '_editorial_layer': 'worth_knowing',
        'gmail_id': 'outdoor-ed-1', 'source_subject': 'Outdoor Ed forms',
    }
    richer = dict(
        first,
        description='Sign and return both Outdoor Ed forms by Tuesday.',
        _editorial_layer='must_know',
    )
    distinct_source = dict(richer, gmail_id='outdoor-ed-2')
    parsed = {
        'events': [],
        'action_items': [first, richer, distinct_source],
    }

    out = oneshot_digest.finalize_one_brain_letter(
        parsed, CHILDREN, '2026-08-29')

    # Founder 2026-09-02 (her own letter had twins of nearly everything):
    # the same words, day and kid are ONE fact however many emails said it,
    # so the copy from the second email folds too.
    assert len(out['action_items']) == 1
    merged = out['action_items'][0]
    assert merged['description'] == richer['description']
    assert merged['_editorial_layer'] == 'must_know'


def test_a_recurring_subject_alone_does_not_merge_two_rows():
    """A recurring subject carries different rows every week, so it never
    merges on its own: these two differ on the date."""
    first = {
        'task': 'Return the picture day form', 'deadline': '2026-09-01',
        'time': '', 'child': 'Jack', 'location': '',
        'description': 'Return the forms.',
        '_editorial_layer': 'worth_knowing',
        'source_subject': 'Weekly school update',
    }
    second = dict(first, deadline='2026-09-08')

    out = oneshot_digest.finalize_one_brain_letter({
        'events': [], 'action_items': [first, second],
    }, CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 2


def test_two_real_todos_from_one_newsletter_stay_two_rows():
    """The safety case for subject-grouped merging: same subject, same
    (empty) date, same audience, different task."""
    base = {
        'deadline': '', 'time': '', 'child': 'Family', 'location': '',
        'description': '', '_editorial_layer': 'worth_knowing',
        'source_subject': 'Back to school information',
    }
    out = oneshot_digest.finalize_one_brain_letter({
        'events': [],
        'action_items': [
            dict(base, task='Submit a signed permission slip'),
            dict(base, task='Get fingerprinted before volunteering'),
        ],
    }, CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 2


def test_undated_todo_restated_across_chunks_collapses():
    """The delivered allisonmgrant4 shadow (2026-08-30) carried the same
    standing to-do THREE times -- twice unlabelled, once tagged Family,
    each with different wording. Those rows cite a subject, not a Gmail
    id, so gmail-keyed dedup alone cannot reach them."""
    base = {
        'deadline': '', 'time': '', 'location': '',
        '_editorial_layer': 'worth_knowing',
        'source_subject': 'Complete and submit a signed permission slip '
                          'before each field trip',
    }
    out = oneshot_digest.finalize_one_brain_letter({
        'events': [],
        'action_items': [
            dict(base, task='Submit a signed permission slip before each '
                            'field trip', child='',
                 description='Standing requirement.'),
            dict(base, task='Submit a signed permission slip before each '
                            'field trip', child='',
                 description='Required before each scheduled field trip.'),
            dict(base, task='Submit a signed permission slip before each '
                            'field trip', child='Family',
                 description='Required before each scheduled field trip.'),
        ],
    }, CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 1


def test_a_named_kid_never_folds_into_a_generic_row():
    """Blank and Family are one audience. Jack is not."""
    base = {
        'task': 'Submit a signed permission slip', 'deadline': '',
        'time': '', 'location': '', 'description': '',
        '_editorial_layer': 'worth_knowing',
        'source_subject': 'Permission slips',
    }
    out = oneshot_digest.finalize_one_brain_letter({
        'events': [],
        'action_items': [dict(base, child='Jack'),
                         dict(base, child='Family')],
    }, CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 2


def test_one_brain_does_not_merge_placeholder_source_ids():
    """EMAIL 1 is a writer placeholder, never proof of one source message.
    The rows still fold, because the same words on the same day for the
    same kid are one fact (founder 2026-09-02); the fold keeps the fuller
    description."""
    first = {
        'task': 'Return Outdoor Ed forms', 'deadline': '2026-09-01',
        'time': '', 'child': 'Jack', 'location': '',
        'description': 'Return the forms.',
        '_editorial_layer': 'worth_knowing', 'gmail_id': 'EMAIL 1',
    }
    second = dict(
        first, description='Sign both forms and include the medical page.')

    out = oneshot_digest.finalize_one_brain_letter({
        'events': [], 'action_items': [first, second],
    }, CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 1
    assert out['action_items'][0]['description'] == second['description']


def _patch_augmenters(monkeypatch, calls, delay=0.0):
    import time as _t
    import invite_card
    import link_fetcher

    def newsletter(body, **kwargs):
        calls.append('newsletter')
        if delay:
            _t.sleep(delay)
        return body + '\n[NEWSLETTER]'

    monkeypatch.setattr(
        link_fetcher, 'augment_body_with_newsletter_link', newsletter)
    monkeypatch.setattr(
        link_fetcher, 'augment_body_with_camp_links',
        lambda body, **kwargs: calls.append('camp') or body)
    monkeypatch.setattr(
        invite_card, 'augment_body_with_invite_card',
        lambda body, **kwargs: calls.append('invite') or body)


def test_one_brain_gather_still_reads_school_newsletters(monkeypatch):
    """One-brain must not see LESS school mail than 1.0.

    Switching the newsletter follow off bounds latency by making the
    letter thinner, and these letters are graded on completeness."""
    monkeypatch.setenv('ONESHOT_LINK_AUGMENT_BUDGET_S', '30')
    calls = []
    _patch_augmenters(monkeypatch, calls)

    email = {'body': 'Direct message', 'sender': 'news@ps198.org',
             'subject': 'Weekly newsletter'}
    out = oneshot_digest._augment_gathered_emails(
        [email], children=CHILDREN, one_brain=True)

    assert '[NEWSLETTER]' in out[0]['body']
    assert calls == ['newsletter', 'camp', 'invite']


def test_one_brain_gather_stops_following_links_when_budget_is_spent(
        monkeypatch):
    """Catches broad newsletter crawling stalling a one-brain letter.

    The follow is bounded by total wall clock, not switched off: early
    emails are still enriched, and every email is still delivered."""
    monkeypatch.setenv('ONESHOT_LINK_AUGMENT_BUDGET_S', '0.25')
    calls = []
    _patch_augmenters(monkeypatch, calls, delay=0.3)

    emails = [{'body': f'mail {i}', 'sender': f's{i}@ps198.org',
               'subject': 'Weekly newsletter'} for i in range(10)]
    out = oneshot_digest._augment_gathered_emails(
        emails, children=CHILDREN, one_brain=True)

    assert len(out) == 10, 'no email may be dropped by the budget'
    followed = calls.count('newsletter')
    assert followed >= 1, 'the budget must not disable the follow'
    assert followed < 10, 'the budget must stop the walk'
    assert calls.count('invite') == 10, 'invite cards are never budgeted'


def test_link_augment_budget_is_only_applied_to_one_brain(monkeypatch):
    """Flag-off gather keeps its existing unbounded behaviour."""
    monkeypatch.setenv('ONESHOT_LINK_AUGMENT_BUDGET_S', '0.01')
    calls = []
    _patch_augmenters(monkeypatch, calls, delay=0.02)

    emails = [{'body': f'mail {i}', 'sender': f's{i}@ps198.org',
               'subject': 'News'} for i in range(5)]
    oneshot_digest._augment_gathered_emails(
        emails, children=CHILDREN, one_brain=False)

    assert calls.count('newsletter') == 5


def test_one_brain_collapses_a_reworded_twin_from_one_source_email():
    """THE duplicate-card shape: one message, two chunk passes, the
    writer worded the title slightly differently the second time.

    Hash identity cannot see this because the title is part of the
    hash, which is why exact-twin dedup alone left both cards in."""
    base = {
        'task': 'Return Outdoor Ed forms', 'deadline': '2026-09-01',
        'time': '', 'child': 'Jack', 'location': '',
        'description': 'Return the forms.',
        '_editorial_layer': 'worth_knowing', 'gmail_id': 'ed-1',
    }
    reworded = dict(
        base, task='Return the Outdoor Ed forms',
        description='Sign and return both Outdoor Ed forms by Tuesday.',
        _editorial_layer='must_know')

    out = oneshot_digest.finalize_one_brain_letter(
        {'events': [], 'action_items': [base, reworded]},
        CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 1
    kept = out['action_items'][0]
    assert kept['description'] == reworded['description']
    assert kept['_editorial_layer'] == 'must_know'


@pytest.mark.parametrize('a,b', [
    ('Bring soccer cleats', 'Bring soccer shirt'),
    ('Return picture day form', 'Return field trip form'),
    ('Picture day', 'Field day'),
    ('Return Outdoor Ed medical form',
     'Return Outdoor Ed permission form'),
])
def test_one_brain_never_collapses_two_distinct_facts(a, b):
    """One email listing two real things stays two rows. Dropping a real
    item is the cardinal sin; a duplicate is only a nuisance."""
    base = {
        'deadline': '2026-09-01', 'time': '', 'child': 'Jack',
        'location': '', 'description': '', 'gmail_id': 'ed-1',
        '_editorial_layer': 'worth_knowing',
    }
    out = oneshot_digest.finalize_one_brain_letter(
        {'events': [],
         'action_items': [dict(base, task=a), dict(base, task=b)]},
        CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 2


@pytest.mark.parametrize('field,value', [
    ('child', 'Lucie'),
    ('deadline', '2026-09-08'),
])
def test_one_brain_twin_merge_needs_one_provable_source(field, value):
    """A different kid or date is a different fact. (A different source
    email alone is not: founder 2026-09-02, same words + day + kid is one
    row however many emails said it.)"""
    base = {
        'task': 'Return Outdoor Ed forms', 'deadline': '2026-09-01',
        'time': '', 'child': 'Jack', 'location': '', 'description': '',
        '_editorial_layer': 'worth_knowing', 'gmail_id': 'ed-1',
    }
    other = dict(base, task='Return the Outdoor Ed forms')
    other[field] = value

    out = oneshot_digest.finalize_one_brain_letter(
        {'events': [], 'action_items': [base, other]},
        CHILDREN, '2026-08-29')

    assert len(out['action_items']) == 2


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


def _writer_response(payload):
    block = MagicMock()
    block.type = 'text'
    block.text = json.dumps(payload)
    response = MagicMock()
    response.content = [block]
    response.usage.input_tokens = 100
    response.usage.output_tokens = 50
    return response


def _source_group(email, events=None, actions=None):
    ref = oneshot_source_binding.build_registry([email], FOUNDER).entries[0].source_ref
    return {'source_ref': ref, 'events': events or [],
            'action_items': actions or []}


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
    source_email = dict(
        EMAILS[0], gmail_id='week-source',
        body=('School picture day is September 1. '
              'Pay ballet tuition by September 3.'))
    payload = {
        'summary': 'The writer owns this letter.',
        'events': [], 'action_items': [], 'source_groups': [_source_group(
            source_email, events=[{
            'title': 'School picture day', 'date': '2026-09-01',
            'child': 'Jack', 'layer': 'must_know',
            'source_evidence': {'identity': 'School picture day',
                                'date': 'September 1'},
        }], actions=[{
            'task': 'Pay ballet tuition', 'deadline': '2026-09-03',
            'child': 'Lucie', 'layer': 'worth_knowing',
            'source_evidence': {'identity': 'Pay ballet tuition',
                                'date': 'September 3'},
        }])],
    }

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_writer_client(payload), emails=[source_email],
        persist=False, as_of='2026-08-29', check=True,
        first_double_check=True)

    assert 'error' not in out
    assert out['_one_brain_two_layer'] is True
    assert [e['title'] for e in out['events']] == ['School picture day']
    assert [a['task'] for a in out['action_items']] == ['Pay ballet tuition']
    assert out['_check_flags'] == []


def test_one_brain_writer_excludes_machine_roundups_but_keeps_direct_mail(
        monkeypatch):
    """The writer sees the real Homecoming invitation, never CC's recap."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    client = _writer_client({
        'summary': 'Homecoming is on the calendar.',
        'events': [], 'action_items': [],
        'source_groups': [_source_group(HOMECOMING_EMAIL, events=[{
            'title': 'ECFS Homecoming', 'date': '2026-09-26',
            'time': '11:30 AM', 'child': 'Family',
            'description': 'Fieldston campus. RSVP by September 22.',
            'layer': 'must_know',
            'source_evidence': {'identity': 'Homecoming is Saturday',
                                'date': 'September 26', 'time': '11:30 AM'},
        }])],
    })

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client,
        emails=[ROUNDUP_EMAIL, HOMECOMING_EMAIL], persist=False,
        as_of='2026-08-29', check=False)

    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'You’re invited to Homecoming 2026!' in prompt
    assert 'Fieldston campus' in prompt
    assert 'Your Day Ahead' not in prompt
    assert 'experimental AI productivity agent' not in prompt
    assert out['_email_count'] == 1
    assert [event['title'] for event in out['events']] == ['ECFS Homecoming']
    assert out['events'][0]['gmail_id'] == 'homecoming-direct'
    html = _one_brain_sender()._generate_html_v2(out, 1)
    assert html.count('See email') == 1
    assert 'Your Day Ahead' not in html


@pytest.mark.parametrize(('range_text', 'expected_end'), [
    ('3:30–5 PM', '5 PM'),
    (r'3:30pm\u20135:00pm', '5:00pm'),
])
def test_bound_clock_evidence_survives_on_visible_event_and_action_rows(
        monkeypatch, range_text, expected_end):
    """A writer may omit a proven range/cutoff; the rendered parent row may not."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    source = {
        'gmail_id': 'clock-source', 'sender': 'School <school@example.com>',
        'subject': 'Friday plans',
        'body': (
            f'Friday Play Club is May 15 from {range_text}. '
            'If you have not already,\nplease fill out this form:\n'
            'Field Day Plans\nby 4:00 PM today.'),
    }
    payload = {
        'summary': 'The summary has facts that the rows need.',
        'events': [], 'action_items': [],
        'source_groups': [_source_group(source, events=[{
            'title': 'Friday Play Club', 'date': '2026-05-15',
            'time': '3:30 PM', 'child': 'Jack', 'description': '',
            'layer': 'worth_knowing',
            'source_evidence': {'identity': 'Friday Play Club',
                                'date': 'May 15',
                                'time': range_text},
        }], actions=[{
            'task': 'Complete Field Day dismissal form',
            'deadline': '2026-05-20', 'child': 'Jack', 'urgency': 'high',
            'description': '', 'layer': 'must_know',
            'source_evidence': {'identity': 'Field Day Plans',
                                'date': 'by 4:00 PM today', 'time': ''},
        }])],
    }
    db = MagicMock()
    db.get_user.return_value = {'id': 'u1', 'email': FOUNDER,
                                'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=_writer_client(payload), emails=[source],
        persist=False, as_of='2026-05-14', check=False)

    assert out['events'][0]['time'] == '3:30 PM'
    assert expected_end in out['events'][0]['description']
    assert '4:00 PM' in out['action_items'][0]['description']
    assert 'Field Day Plans by 4:00 PM today.' in out['action_items'][0]['description']
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 5, 14, 7, 0)
    html = _body_only(sender._generate_html_v2(out, 2))
    assert expected_end in html
    assert '4:00 PM' in html


def test_bound_secondary_clock_never_becomes_an_event_start():
    """A source-bound noon detail is not a license to invent a Field Day start."""
    source = {'gmail_id': 'field-day-source', 'sender': 'School',
              'subject': 'Field Day',
              'body': 'Field Day is Friday May 22. Picnic is around noon.'}
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    row = {
        'title': 'Field Day', 'date': '2026-05-22', 'time': '',
        'source_evidence': {'identity': 'Field Day', 'date': 'Friday May 22',
                            'time': 'around noon'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }
    parsed = {'events': [row], 'action_items': []}

    oneshot_digest._conserve_bound_visible_clocks(parsed, registry)

    assert row['time'] == ''
    assert row.get('description', '') == ''


def test_bound_range_never_replaces_a_nonempty_unparseable_event_time():
    """Only a blank time may take the source range verbatim."""
    source = {'gmail_id': 'club-source', 'sender': 'School',
              'subject': 'Club',
              'body': 'Play Club runs 3:30–5 PM after dismissal.'}
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    row = {
        'title': 'Play Club', 'date': '2026-05-15',
        'time': 'after dismissal', 'description': '',
        'source_evidence': {'identity': 'Play Club', 'date': 'May 15',
                            'time': '3:30–5 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [row], 'action_items': []}, registry)

    assert row['time'] == 'after dismissal'
    assert row['description'] == ''


def test_bound_range_with_blank_time_is_visible_in_final_html():
    """A date-only row cannot hide either endpoint of a bound range."""
    source = {'gmail_id': 'blank-range-source', 'sender': 'School',
              'subject': 'Club', 'body': 'Play Club runs 3:30–5 PM.'}
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    event = {
        'title': 'Play Club', 'date': '2026-05-15', 'time': '',
        'child': 'Jack', 'description': '', 'all_day': False,
        'source_evidence': {'identity': 'Play Club', 'date': 'May 15',
                            'time': '3:30–5 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }
    parsed = {'events': [event], 'action_items': []}

    oneshot_digest._conserve_bound_visible_clocks(parsed, registry)
    assert event['time'] == ''

    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 5, 14, 7, 0)
    html = _body_only(sender._generate_html_v2(parsed, 1))

    assert '3:30' in html
    assert '5 pm' in html.lower()


def test_bound_action_clock_without_an_action_deadline_clause_stays_hidden():
    """An event start in an action's source is not that action's cutoff."""
    source = {
        'gmail_id': 'mixed-clock-source', 'sender': 'School',
        'subject': 'Field Day',
        'body': ('The dismissal form is due May 20. '
                 'Field Day begins at 9:00 AM.'),
    }
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    action = {
        'task': 'Complete Field Day dismissal form', 'deadline': '2026-05-20',
        'description': '',
        'source_evidence': {'identity': 'dismissal form',
                            'date': 'dismissal form is due May 20',
                            'time': '9:00 AM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [], 'action_items': [action]}, registry)

    assert action['description'] == ''


def test_bound_action_cutoff_uses_its_exact_later_source_clause():
    source = {
        'gmail_id': 'two-deadlines-source', 'sender': 'School',
        'subject': 'Field Day forms',
        'body': ('Complete the Field Day dismissal form by 3:00 PM Friday. '
                 'Complete the Field Day dismissal form by 4:00 PM Monday.'),
    }
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    action = {
        'task': 'Complete Field Day dismissal form', 'description': '',
        'source_evidence': {'identity': 'Field Day dismissal form',
                            'date': 'by 4:00 PM Monday',
                            'time': '4:00 PM Monday'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [], 'action_items': [action]}, registry)

    assert action['description'] == (
        'Complete the Field Day dismissal form by 4:00 PM Monday.')


def test_bound_action_cutoff_does_not_duplicate_a_visible_paraphrase():
    source = {
        'gmail_id': 'visible-deadline-source', 'sender': 'School',
        'subject': 'Field Day forms',
        'body': 'Complete the Field Day dismissal form by 4:00 PM today.',
    }
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    action = {
        'task': 'Complete Field Day dismissal form',
        'description': 'Please RSVP by 4:00 PM today.',
        'source_evidence': {'identity': 'Field Day dismissal form',
                            'date': 'by 4:00 PM today', 'time': '4:00 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [], 'action_items': [action]}, registry)

    assert action['description'] == 'Please RSVP by 4:00 PM today.'


def test_bound_action_cutoff_ignores_a_distinct_visible_event_clock():
    source = {
        'gmail_id': 'event-and-deadline-source', 'sender': 'School',
        'subject': 'Field Day forms',
        'body': ('Field Day begins at 9:00 AM. '
                 'Complete the Field Day dismissal form by 4:00 PM today.'),
    }
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    action = {
        'task': 'Complete Field Day dismissal form',
        'description': 'Field Day begins at 9:00 AM.',
        'source_evidence': {'identity': 'Field Day dismissal form',
                            'date': 'by 4:00 PM today', 'time': '4:00 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [], 'action_items': [action]}, registry)

    assert action['description'] == (
        'Field Day begins at 9:00 AM. '
        'Complete the Field Day dismissal form by 4:00 PM today.')


def test_ambiguous_bound_action_cutoff_is_not_conserved():
    source = {
        'gmail_id': 'ambiguous-deadlines-source', 'sender': 'School',
        'subject': 'Field Day forms',
        'body': ('Complete the Field Day dismissal form by 4:00 PM today. '
                 'Submit the Field Day dismissal form by 4:00 PM tomorrow.'),
    }
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    action = {
        'task': 'Complete Field Day dismissal form', 'description': '',
        'source_evidence': {'identity': 'Field Day dismissal form',
                            'date': 'by 4:00 PM', 'time': '4:00 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [], 'action_items': [action]}, registry)

    assert action['description'] == ''


def test_bound_range_does_not_duplicate_an_existing_rendered_end_time():
    source = {'gmail_id': 'range-source', 'sender': 'School',
              'subject': 'Club', 'body': 'Play Club runs 3:30–5 PM.'}
    registry = oneshot_source_binding.build_registry([source], FOUNDER)
    event = {
        'title': 'Play Club', 'date': '2026-05-15', 'time': '3:30 PM',
        'end_time': '2026-05-15 17:00:00', 'description': '',
        'source_evidence': {'identity': 'Play Club', 'date': 'May 15',
                            'time': '3:30–5 PM'},
        '_source_binding_ref': registry.entries[0].source_ref,
    }

    oneshot_digest._conserve_bound_visible_clocks(
        {'events': [event], 'action_items': []}, registry)

    assert event['description'] == ''


def test_one_brain_daily_writer_chunks_a_busy_inbox_without_losing_late_mail(
        monkeypatch):
    """A complete letter must not ask one overloaded call to cover 78 emails."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []

    ordinary = [dict(EMAILS[0], gmail_id=f'mail-{i}',
                     subject=f'Ordinary message {i}') for i in range(40)]
    homecoming = dict(HOMECOMING_EMAIL)
    client = MagicMock()
    client.messages.create.side_effect = [
        _writer_response({'summary': '', 'events': [], 'action_items': [],
                          'source_groups': []}),
        _writer_response({
            'summary': 'Homecoming is coming up.',
            'events': [], 'action_items': [],
            'source_groups': [_source_group(homecoming, events=[{
                'title': 'ECFS Homecoming', 'date': '2026-09-26',
                'time': '11:30 AM', 'child': 'Family',
                'description': 'Fieldston campus.',
                'layer': 'worth_knowing',
                'source_evidence': {'identity': 'Homecoming is Saturday',
                                    'date': 'September 26',
                                    'time': '11:30 AM'},
            }])],
        }),
    ]

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=ordinary + [homecoming],
        persist=False, as_of='2026-08-29', check=False)

    assert client.messages.create.call_count == 2
    assert [event['title'] for event in out['events']] == ['ECFS Homecoming']
    assert out['events'][0]['gmail_id'] == 'homecoming-direct'
    assert out['_usage'] == {'input_tokens': 200, 'output_tokens': 100}


def test_one_brain_busy_inbox_fails_closed_if_any_writer_chunk_fails(
        monkeypatch):
    """A partial long tail is not a complete briefing and must not send."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    # Chunks run in parallel, so a shared side_effect list is not ordered.
    # One worker keeps the second call on chunk 2.
    monkeypatch.setenv('BRIEF_CHUNK_WORKERS', '1')
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    emails = [dict(EMAILS[0], gmail_id=f'mail-{i}',
                   subject=f'Ordinary message {i}') for i in range(41)]
    client = MagicMock()
    client.messages.create.side_effect = [
        _writer_response({'summary': '', 'events': [], 'action_items': []}),
        RuntimeError('writer unavailable'),
    ]

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=emails, persist=False,
        as_of='2026-08-29', check=False)

    assert 'chunk 2 failed' in out['error']


def test_one_brain_source_number_needs_matching_subject_proof():
    """A remembered row cannot borrow an unrelated current email's link."""
    parsed = {
        'events': [{
            'title': 'ECFS Homecoming', 'date': '2026-09-26',
            'source_email_num': 1,
            'source_subject': HOMECOMING_EMAIL['subject'],
        }],
        'action_items': [],
    }
    unrelated = dict(EMAILS[0], gmail_id='baseball-email',
                     subject='Baseball practice begins')

    out = oneshot_digest.attach_source_from_emails(
        parsed, [unrelated], require_subject_proof=True)

    assert not out['events'][0].get('gmail_id')


def test_one_brain_restores_provenance_from_exact_stored_row(monkeypatch):
    """Memory may supply continuity, but See email must point to its real source."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = [{
        'event_id': 'stored-event-1',
        'title': 'ECFS Homecoming', 'start_time': '2026-09-26',
        'child_name': 'Family', 'source_email_id': 'stored-homecoming',
        'source_subject': HOMECOMING_EMAIL['subject'],
    }]
    unrelated = dict(EMAILS[0], gmail_id='baseball-email',
                     subject='Baseball practice begins')
    client = _writer_client({
        'summary': 'Homecoming is coming up.',
        'events': [{
                'title': 'ECFS Homecoming', 'date': '2026-09-26',
                'child': 'Family', 'layer': 'worth_knowing',
                'source_kind': 'memory', 'item_id': 'stored-event-1',
                'source_email_id': 'stored-homecoming',
                'source_subject': HOMECOMING_EMAIL['subject'],
        }],
        'action_items': [],
    })

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client, emails=[unrelated], persist=False,
        as_of='2026-08-29', check=False)

    assert out['events'][0]['gmail_id'] == 'stored-homecoming'


def test_one_brain_does_not_borrow_source_from_fuzzy_stored_title():
    parsed = {
        'events': [{
            'title': 'ECFS Homecoming picnic', 'date': '2026-09-26',
        }],
        'action_items': [],
    }
    stored = [{
        'title': 'ECFS Homecoming athletics',
        'start_time': '2026-09-26',
        'source_email_id': 'different-email',
        'source_subject': 'Different Homecoming message',
    }]

    out = oneshot_digest.attach_source_from_store(
        parsed, open_events=stored, require_exact=True)

    assert not out['events'][0].get('gmail_id')


def test_roundup_exclusion_is_a_one_brain_only_boundary():
    """Flag-off accounts retain the exact existing writer input."""
    emails = [ROUNDUP_EMAIL, HOMECOMING_EMAIL]
    assert oneshot_digest._writer_source_emails(
        emails, FOUNDER, one_brain=False) is emails
    assert oneshot_digest._writer_source_emails(
        emails, FOUNDER, one_brain=True) == [HOMECOMING_EMAIL]


def test_roundups_cannot_spend_the_writer_email_cap(monkeypatch):
    """A direct email after 120 machine summaries still reaches the writer."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': FOUNDER, 'display_name': 'Alix'}
    db.get_user_children.return_value = CHILDREN
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    client = _writer_client({
        'summary': 'Homecoming is on the calendar.',
        'events': [], 'action_items': [],
        'source_groups': [_source_group(HOMECOMING_EMAIL, events=[{
            'title': 'ECFS Homecoming', 'date': '2026-09-26',
            'time': '11:30 AM', 'child': 'Family',
            'layer': 'must_know',
            'source_evidence': {'identity': 'Homecoming is Saturday',
                                'date': 'September 26', 'time': '11:30 AM'},
        }])],
    })
    roundups = [dict(ROUNDUP_EMAIL, gmail_id=f'roundup-{i}')
                for i in range(oneshot_digest.MAX_EMAILS)]

    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', client=client,
        emails=roundups + [HOMECOMING_EMAIL], persist=False,
        as_of='2026-08-29', check=False)

    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'You’re invited to Homecoming 2026!' in prompt
    assert 'Your Day Ahead' not in prompt
    assert out['events'][0]['gmail_id'] == 'homecoming-direct'


def test_one_brain_fetch_pages_until_the_primary_evidence_cap(monkeypatch):
    """Live Gmail gathering keeps paging when summaries fill a page."""
    import auth
    import gmail_client

    gmail = MagicMock()
    first = MagicMock()
    first.execute.return_value = {
        'messages': [{'id': 'cc-summary'}], 'nextPageToken': 'page-2'}
    second = MagicMock()
    second.execute.return_value = {
        'messages': [{'id': 'homecoming-direct'}]}
    gmail.service.users().messages().list.side_effect = [first, second]
    by_id = {
        'cc-summary': ROUNDUP_EMAIL,
        'homecoming-direct': HOMECOMING_EMAIL,
    }
    gmail._get_email_details.side_effect = lambda mid, **_kwargs: by_id[mid]
    monkeypatch.setattr(auth, 'get_user_credentials', lambda _user_id: object())
    monkeypatch.setattr(gmail_client, 'GmailClient', lambda credentials: gmail)

    emails = oneshot_digest._fetch_window_emails(
        'u1', 2, cap=1,
        exclude_email=lambda email: oneshot_digest._is_roundup_email(
            email, FOUNDER))

    assert [email['gmail_id'] for email in emails] == ['homecoming-direct']
    assert gmail.service.users().messages().list.call_count == 2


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
        'item_id': 'stored-action-1',
        'task': 'Return the camp medical form',
        'deadline': '2026-09-08', 'child_name': 'Jack',
        'source_email_id': 'sms-action-source',
        'source_subject': 'Text message',
    }]
    db.get_week_ahead_events.return_value = [{
        'event_id': 'stored-event-1',
        'title': 'Soccer season begins',
        'start_time': '2026-09-12 09:00', 'child_name': 'Jack',
        'source_email_id': 'direct-source:event-1',
        'source_subject': 'Calendar',
    }]
    db.get_digest_history.return_value = []
    client = _writer_client({
        'summary': 'The writer saw the stored facts.',
        'events': [{
                'title': 'Soccer season begins', 'date': '2026-09-12',
                'time': '9:00 AM', 'child': 'Jack', 'layer': 'worth_knowing',
                'source_kind': 'memory', 'item_id': 'stored-event-1',
                'source_email_id': 'direct-source:event-1',
            }],
        'action_items': [{
                'task': 'Return the camp medical form',
                'deadline': '2026-09-08', 'child': 'Jack',
                'layer': 'must_know',
                'source_kind': 'memory', 'item_id': 'stored-action-1',
                'source_email_id': 'sms-action-source',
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


_PREHEADER_SPAN = re.compile(r'<div style="display:none.*?</div>', re.S)


def _body_only(html):
    """The letter with the hidden inbox-preview span removed.

    BODY_TRUTH_SURFACES puts the first rendered row in that span, so an
    unfiltered find()/count() hits the preview at the top of the document
    instead of the row. Same helper as tests/test_oneshot_layout.py.
    """
    return _PREHEADER_SPAN.sub('', html or '')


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


@pytest.mark.parametrize(('prior_dates', 'boundary_date', 'included', 'excluded'), [
    (['2026-09-19'] * 9,
     '2026-10-18', 'day 30 boundary', 'day 31 outside'),
    (['2026-09-19'] * 9,
     '2026-11-17', 'day 60 boundary', 'day 61 outside'),
    (['2026-09-19'] * 8 + ['2026-11-17'],
     '2026-12-17', 'day 90 boundary', 'day 91 outside'),
])
@pytest.mark.parametrize('kind', ['event', 'action'])
def test_one_brain_horizon_expands_only_while_fewer_than_ten_rows_are_visible(
        prior_dates, boundary_date, included, excluded, kind):
    """Catches threshold or inclusive-boundary drift in the 30/60/90 rule."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    title_key = 'title' if kind == 'event' else 'task'
    date_key = 'date' if kind == 'event' else 'deadline'
    rows = [
        {title_key: f'prior {index}', date_key: date}
        for index, date in enumerate(prior_dates)
    ]
    rows.extend([
        {title_key: included, date_key: boundary_date},
        {title_key: excluded, date_key: {
            '2026-10-18': '2026-10-19',
            '2026-11-17': '2026-11-18',
            '2026-12-17': '2026-12-18',
        }[boundary_date]},
    ])

    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': rows if kind == 'event' else [],
        'action_items': rows if kind == 'action' else [],
    })
    titles = [
        item[title_key] for _heading, section_rows in sections
        for row_kind, item in section_rows if row_kind == kind
    ]

    assert included in titles
    assert excluded not in titles


def test_one_brain_horizon_hidden_and_done_rows_do_not_prevent_expansion():
    """Catches non-rendered rows incorrectly satisfying the ten-row threshold."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [
            *[{'title': f'near {index}', 'date': '2026-09-19'}
              for index in range(8)],
            {'title': 'hidden near', 'date': '2026-09-19',
             'hidden_at': '2026-09-18'},
            {'title': 'done near', 'date': '2026-09-19', 'done': True},
            {'title': 'sixty day event', 'date': '2026-11-17'},
            {'title': 'next summer', 'date': '2027-06-28'},
        ],
        'action_items': [],
    }

    sections = sender._one_brain_chronological_sections(parsed)
    rendered = [
        str(item.get('title') or item.get('task'))
        for _heading, rows in sections for _kind, item in rows
    ]

    assert 'sixty day event' in rendered
    assert 'hidden near' not in rendered
    assert 'done near' not in rendered
    assert 'next summer' not in rendered


def test_one_brain_horizon_keeps_undated_invalid_and_overdue_rows():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [{'title': 'invalid date event', 'date': 'not-a-date'}],
        'action_items': [
            {'task': 'overdue task', 'deadline': '2026-09-01'},
            {'task': 'undated task', 'deadline': None},
        ],
    })
    rendered = [str(item.get('title') or item.get('task'))
                for _heading, rows in sections for _kind, item in rows]

    assert rendered == ['overdue task', 'invalid date event', 'undated task']


def test_one_brain_horizon_is_shared_by_html_text_subject_and_manifest():
    """Catches a deferred row leaking through a companion surface or count."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [
            *[{'title': f'near {index}', 'date': '2026-09-19',
               '_ledger_id': f'n{index}'} for index in range(10)],
            {'title': 'deferred essential event', 'date': '2027-06-28',
             '_editorial_layer': 'must_know', '_ledger_id': 'far-event'},
        ],
        'action_items': [{
            'task': 'near deadline for deferred event',
            'deadline': '2026-09-20', '_ledger_id': 'near-action',
        }],
    }
    original = copy.deepcopy(parsed)

    html = sender._generate_html_v2(parsed, 12)
    text = sender._generate_text(parsed, 12)
    subject = sender._generate_subject(parsed)

    assert 'near deadline for deferred event' in html
    assert 'near deadline for deferred event' in text
    assert 'deferred essential event' not in html
    assert 'deferred essential event' not in text
    assert 'deferred essential event' not in subject
    assert sender._v2_rendered_op_row_count == 11
    assert sender._render_horizon_days == 30
    assert [item.get('_ledger_id') for _kind, item
            in sender._v2_rendered_op_items][-1] == 'near-action'
    assert parsed == original


def test_one_brain_horizon_recomputes_when_the_same_sender_advances_in_time():
    """Catches a cached render projection permanently hiding future rows."""
    sender = _one_brain_sender()
    parsed = {
        '_one_brain_two_layer': True,
        'events': [
            *[{'title': f'near {index}', 'date': '2026-09-19'}
              for index in range(10)],
            {'title': 'winter concert', 'date': '2026-12-17'},
        ],
        'action_items': [],
    }
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    first = sender._generate_html_v2(parsed, 11)
    sender._v2_local_now_cache = datetime(2026, 11, 18, 7, 0)
    later = sender._generate_html_v2(parsed, 11)

    assert 'winter concert' not in first
    assert 'winter concert' in later


def test_parked_one_brain_uses_delivery_day_for_day_ninety_boundary():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u1'
    sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '07:00'}
    sender._v2_local_now_cache = datetime(2026, 9, 18, 20, 0)
    sender._freeze_park = {
        'slot_at': '2026-09-19T11:00:00+00:00',
        'release_at': '2026-09-19T11:01:00+00:00',
    }
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Day ninety event', 'date': '2026-12-18'}],
        'action_items': [],
    }

    rendered = sender.generate_and_send('parent@example.com', parsed, 1,
                                        dry_run=True)

    assert 'Day ninety event' in rendered['html']
    assert sender._render_horizon_days == 90
    assert sender._v2_local_now_cache.date().isoformat() == '2026-09-19'


def test_overnight_park_uses_morning_delivery_day_for_day_ninety_boundary():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u1'
    sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '19:00'}
    sender._v2_local_now_cache = datetime(2026, 9, 18, 20, 0)
    sender._freeze_park = {
        'slot_at': '2026-09-18T23:00:00+00:00',
        'render_at': '2026-09-19T10:01:00+00:00',
        'release_at': '2026-09-19T10:01:00+00:00',
        'overnight_hold': True,
    }
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Day ninety after delivery',
                    'date': '2026-12-18'}],
        'action_items': [],
    }

    rendered = sender.generate_and_send('parent@example.com', parsed, 1,
                                        dry_run=True)

    assert 'Day ninety after delivery' in rendered['html']
    assert sender._render_horizon_days == 90
    assert sender._v2_local_now_cache.date().isoformat() == '2026-09-19'


def test_one_brain_live_ledger_conserves_only_rows_due_for_this_render():
    """Catches horizon-deferred IDs becoming false missing-row failures."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    near_ids = [f'n{index}' for index in range(10)]
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': near_ids + ['far'],
        'events': [
            *[{'title': f'near {index}', 'date': '2026-09-19',
               '_ledger_id': row_id}
              for index, row_id in enumerate(near_ids)],
            {'title': 'next summer', 'date': '2027-06-28',
             '_ledger_id': 'far'},
        ],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 11)
    manifest = sender._enforce_letter_ledger_conservation(parsed)

    assert manifest['conservation_ok'] is True
    assert manifest['due_ids'] == near_ids
    assert manifest['render_deferred_ids'] == ['far']
    assert manifest['rendered_ids'] == near_ids
    assert parsed['_letter_ledger_due_ids'] == near_ids + ['far']


def test_one_brain_live_ledger_accepts_a_letter_with_every_row_deferred():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['far'],
        'events': [{
            'title': 'next summer', 'date': '2027-06-28',
            '_ledger_id': 'far',
        }],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 1)
    manifest = sender._enforce_letter_ledger_conservation(parsed)

    assert manifest['conservation_ok'] is True
    assert manifest['due_ids'] == []
    assert manifest['render_deferred_ids'] == ['far']
    assert manifest['rendered_ids'] == []


def test_one_brain_live_ledger_still_fails_for_a_due_id_missing_from_input():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['missing', 'far'],
        'events': [{
            'title': 'next summer', 'date': '2027-06-28',
            '_ledger_id': 'far',
        }],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 1)
    with pytest.raises(RuntimeError, match='missing=missing'):
        sender._enforce_letter_ledger_conservation(parsed)


def test_one_brain_live_ledger_does_not_exempt_an_eligible_duplicate_id():
    """A future twin cannot hide an eligible row with the same ledger id."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['same'],
        'events': [
            {'title': 'Due now', 'date': '2026-09-19', '_ledger_id': 'same'},
            {'title': 'Next summer', 'date': '2027-06-28',
             '_ledger_id': 'same'},
        ],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 2)
    with pytest.raises(RuntimeError, match='repeated=same'):
        sender._enforce_letter_ledger_conservation(parsed)


def test_one_brain_live_ledger_fails_closed_on_duplicate_deferred_due_ids():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['far', 'far'],
        'events': [{
            'title': 'Next summer', 'date': '2027-06-28',
            '_ledger_id': 'far',
        }],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 1)
    with pytest.raises(RuntimeError, match='repeated=far'):
        sender._enforce_letter_ledger_conservation(parsed)


def test_one_brain_live_ledger_rejects_input_and_deferred_ids_not_in_due_set():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': [],
        'events': [{
            'title': 'Unowned future row', 'date': '2027-06-28',
            '_ledger_id': 'ghost',
        }],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 1)
    with pytest.raises(
            RuntimeError,
            match=r'unexpected_input=ghost; unexpected_deferred=ghost'):
        sender._enforce_letter_ledger_conservation(parsed)


def test_one_brain_live_ledger_keeps_emitted_unexpected_check_separate():
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['owned'],
        'events': [{
            'title': 'Owned row', 'date': '2026-09-19',
            '_ledger_id': 'owned',
        }],
        'action_items': [],
    }

    sender._generate_html_v2(parsed, 1)
    sender._v2_rendered_op_items.append(
        ('event', {'title': 'Injected', '_ledger_id': 'emitted-ghost'}))
    with pytest.raises(RuntimeError, match=r'unexpected=emitted-ghost'):
        sender._enforce_letter_ledger_conservation(parsed)


def test_one_brain_selected_horizon_filters_floor_hidden_footer_and_gate_date():
    sender = _one_brain_sender()
    sender.user_id = 'u1'
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [
            {'title': f'Near {index}', 'date': '2026-09-19'}
            for index in range(10)
        ],
        'action_items': [],
        '_letter_ledger_floor_hidden': [
            {'id': 'hidden-near', 'title': 'Hidden near',
             'date': '2026-09-20'},
            {'id': 'hidden-later', 'title': 'Hidden later',
             'date': '2026-11-17'},
        ],
    }

    html = sender._generate_html_v2(parsed, 12)

    assert 'Hidden near' in html
    assert 'Hidden later' not in html
    assert sender._v2_gate_horizon_days() == 30


def test_one_brain_renderer_is_one_complete_chronological_letter():
    """Writer layers cannot override date order or delete the long tail."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'Everything important, in the order you need it.',
        'events': [{
            'title': 'Picture day today', 'date': '2026-08-29',
            'time': '9:00 AM', 'child': 'Jack',
            'location': 'PS 87 auditorium',
            'description': 'Wear the blue shirt.',
            '_editorial_layer': 'worth_knowing',
        }, {
            'title': 'Fall soccer calendar', 'date': '2026-09-20',
            'child': 'Jack', 'description': 'League dates through October.',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Pay ballet tuition tomorrow', 'deadline': '2026-08-30',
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
    body = _body_only(html)
    assert 'Must know' not in html
    assert 'Worth knowing' not in html
    assert 'Your daily briefing.' in html
    assert body.index('Today') < body.index('Picture day today')
    assert body.index('Picture day today') < body.index('Tomorrow')
    assert body.index('Tomorrow') < body.index('Pay ballet tuition tomorrow')
    # LETTER FIT (2026-09-20): a row three weeks out sits under "Further
    # out"; it is must-know, so it keeps its full row there.
    assert body.index('Pay ballet tuition tomorrow') < body.index('Further out')
    assert body.index('Further out') < body.index('Fall soccer calendar')
    assert body.index('Fall soccer calendar') < body.index('To do')
    assert body.index('To do') < body.index('Save the pediatrician paperwork')
    for text in (
        'Picture day today', 'Pay ballet tuition tomorrow', 'Fall soccer calendar',
        'Save the pediatrician paperwork', 'Wear the blue shirt.',
        'PS 87 auditorium',
        'League dates through October.', 'The invoice is in the email.',
        'Bring it to the appointment.',
    ):
        assert body.count(text) == 1


def test_one_brain_letter_restores_the_original_unaddressed_headline():
    """The clean original shell never prints the writer's addressee guess."""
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
    assert 'Your daily briefing.' in html
    assert 'Good morning, Aaron' not in html
    assert 'Hi Alix' not in html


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


def test_one_brain_renderer_emits_each_letter_ledger_id_once():
    sender = _one_brain_sender()
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_due_ids': ['r1', 'r2'],
        'events': [{
            'title': 'Field Day', 'date': '2026-09-02',
            'gmail_id': 'mail-1', '_ledger_id': 'r1',
        }],
        'action_items': [{
            'task': 'Return the permission slip',
            'deadline': '2026-09-03', 'gmail_id': 'mail-2',
            '_ledger_id': 'r2',
        }],
    }

    html = sender._generate_html_v2(parsed, 2)

    assert html.count('data-dn-ledger-id="r1"') == 1
    assert html.count('data-dn-ledger-id="r2"') == 1
    emitted = [
        item.get('_ledger_id')
        for _kind, item in sender._v2_rendered_op_items
    ]
    assert emitted == ['r1', 'r2']


def test_one_brain_renderer_shows_when_school_changed_a_parent_edit():
    sender = _one_brain_sender()
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Recital', 'date': '2026-09-26',
            '_changed_since_parent_edit': True,
        }],
        'action_items': [],
    }

    html = sender._generate_html_v2(parsed, 1)

    assert 'Changed since your edit' in html


def test_one_brain_renderer_gives_floor_hidden_rows_an_undo_link(monkeypatch):
    sender = _one_brain_sender()
    sender.user_id = 'u1'
    monkeypatch.setenv('SECRET_KEY', 'ledger-test-secret')
    parsed = {
        '_one_brain_two_layer': True,
        'events': [], 'action_items': [],
        '_letter_ledger_floor_hidden': [{
            'id': 'r9', 'title': 'Nordy Club promotion',
            'floor_name': 'junk_needles_floor',
        }],
    }

    html = sender._generate_html_v2(parsed, 1)

    assert 'Hidden by a safety check (1)' in html
    assert 'Nordy Club promotion' in html
    assert '/letter-ledger/r9/undismiss?' in html
    assert '>Undo</a>' in html


def test_advance_render_uses_the_delivery_day_not_the_build_evening():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-founder'
    sender.db.get_user.return_value = {
        'email': FOUNDER, 'timezone': 'America/New_York',
        'digest_time': '07:00',
    }
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_due_ids': ['r1'],
        'events': [{
            'title': 'First day of school', 'date': '2026-09-02',
            '_ledger_id': 'r1',
        }],
        'action_items': [],
    }

    rendered = sender.generate_and_send(
        FOUNDER, parsed, 1, dry_run=True)

    assert sender._v2_now_local().strftime('%Y-%m-%d %H:%M') \
        == '2026-09-02 07:00'
    assert 'WEDNESDAY · SEPTEMBER 2' in rendered['html']
    assert '>Today</div>' in rendered['html']
    assert '>Tomorrow</div>' not in rendered['html']


def test_one_brain_calendar_source_keeps_honest_disabled_source_control():
    sender = _one_brain_sender()
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Field Day', 'date': '2026-09-18',
            'source_kind': 'school_calendar',
            'source_subject': 'published school calendar',
            'source_url': 'https://school.example/calendar',
            'source_label': 'Avenues published calendar',
        }],
        'action_items': [],
    }

    html = sender._generate_html_v2(parsed, 0)

    from bs4 import BeautifulSoup
    row = BeautifulSoup(html, 'html.parser').select_one('[data-dn-one-brain-row]')
    controls = row.select('a.dn-quiet-link, [aria-disabled="true"]')
    assert [control.get_text() for control in controls] == ['+Calendar', 'See source', 'Hide']
    assert controls[1].get('aria-disabled') == 'true'
    assert controls[1].get('title') == 'Published source unavailable'
    assert not controls[1].has_attr('href')
    assert 'https://school.example/calendar' not in html
    assert 'Avenues published calendar' not in html
    assert 'mail.google.com' not in html


def test_live_ledger_row_has_a_signed_parent_hide_link(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'ledger-link-test')
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=MagicMock(), user_id='u-parent')
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = FOUNDER
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['r1'],
        'events': [{
            'title': 'Field Day', 'date': '2026-09-18',
            '_ledger_id': 'r1', 'gmail_id': 'mail-1',
        }],
        'action_items': [],
    }

    html = sender._generate_html_v2(parsed, 1)

    assert '/letter-ledger/r1/dismiss?u=u-parent&amp;t=' in html
    assert '>Hide</a>' in html


def test_letter_ledger_conservation_fails_before_a_missing_row_can_send():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-founder'
    sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_due_ids': ['r1'],
        'events': [], 'action_items': [],
    }

    with pytest.raises(RuntimeError, match='missing=r1'):
        sender.generate_and_send('alix@example.com', parsed, 1, dry_run=True)


def test_letter_ledger_conservation_fails_on_a_repeated_row():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-founder'
    sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_due_ids': ['r1'],
        'events': [
            {'title': 'Field Day', 'date': '2026-09-02', '_ledger_id': 'r1'},
            {'title': 'Field Day again', 'date': '2026-09-03',
             '_ledger_id': 'r1'},
        ],
        'action_items': [],
    }

    with pytest.raises(RuntimeError, match='repeated=r1'):
        sender.generate_and_send('alix@example.com', parsed, 1, dry_run=True)


def test_letter_ledger_conservation_accepts_exact_and_proven_empty_letters():
    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-founder'
    sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '07:00'}
    exact = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_due_ids': ['r1'],
        'events': [{
            'title': 'Field Day', 'date': '2026-09-02', '_ledger_id': 'r1',
        }],
        'action_items': [],
    }
    rendered = sender.generate_and_send(
        'alix@example.com', exact, 1, dry_run=True)
    assert rendered['html']
    assert exact['_letter_ledger_manifest']['conservation_ok'] is True

    empty_sender = _one_brain_sender()
    empty_sender.db = MagicMock()
    empty_sender.user_id = 'u-founder'
    empty_sender.db.get_user.return_value = {
        'timezone': 'America/New_York', 'digest_time': '07:00'}
    empty = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_due_ids': [],
        '_empty_proven': True,
        '_empty_explanation': 'We checked every connected family source.',
        'events': [], 'action_items': [],
    }
    rendered_empty = empty_sender.generate_and_send(
        'alix@example.com', empty, 0, dry_run=True)
    assert 'We checked every connected family source.' in rendered_empty['html']


def _live_ledger_parsed():
    return {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_version': 7,
        '_letter_ledger_source_cursor': {
            'seen_count': 12, 'seen_hash': 'cursor-proof'},
        '_letter_ledger_due_ids': ['r1'],
        'events': [{
            'title': 'Field Day', 'date': '2026-09-02',
            '_ledger_id': 'r1',
        }],
        'action_items': [],
    }


def _live_ledger_parking_sender():
    db = MagicMock()
    db.get_user.return_value = {'email': FOUNDER}
    db.get_open_hold_for_user.return_value = None
    db.get_open_safety_hold_for_user.return_value = None
    db.replace_held_digest.return_value = 77
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=db, user_id='u-founder')
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = FOUNDER
    sender._freeze_park = {
        'slot_at': '2026-09-02T11:00:00+00:00',
        'release_at': '2026-09-02T11:01:00+00:00',
        'automatic_advance_snapshot': True,
    }
    return sender


def test_live_ledger_zero_row_snapshot_fails_before_it_can_park(monkeypatch):
    sender = _live_ledger_parking_sender()
    monkeypatch.setattr(
        sender, '_maybe_send_quiet_start',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('zero-row barrier ran too late')))
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-02',
        '_letter_ledger_version': 7,
        '_letter_ledger_due_ids': [],
        '_empty_proven': True,
        '_empty_explanation': 'We checked the available family sources.',
        'events': [], 'action_items': [],
    }

    with pytest.raises(RuntimeError, match='zero-row Digest'):
        sender.generate_and_send([FOUNDER], parsed, 0)
    sender.db.replace_held_digest.assert_not_called()


def test_live_ledger_park_failure_never_falls_through_to_an_early_send(
        monkeypatch):
    sender = _live_ledger_parking_sender()
    sender.db.replace_held_digest.side_effect = RuntimeError(
        'disk unavailable')
    provider = MagicMock()
    monkeypatch.setattr(sender, '_send_via_provider', provider, raising=False)

    with pytest.raises(RuntimeError, match='advance snapshot park failed'):
        sender.generate_and_send([FOUNDER], _live_ledger_parsed(), 1)

    provider.assert_not_called()


def test_every_advance_build_park_failure_refuses_an_early_send(monkeypatch):
    sender = _live_ledger_parking_sender()
    sender._freeze_park = {
        'release_at': '2026-09-02T11:01:00+00:00',
        'automatic_advance_snapshot': False,
    }
    sender.db.replace_held_digest.side_effect = RuntimeError(
        'disk unavailable')
    provider = MagicMock()
    monkeypatch.setattr(sender, '_send_via_provider', provider, raising=False)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Field Day', 'date': '2026-09-02'}],
        'action_items': [],
    }

    with pytest.raises(RuntimeError, match='advance snapshot park failed'):
        sender.generate_and_send([FOUNDER], parsed, 1)

    provider.assert_not_called()


def test_live_ledger_snapshot_carries_version_and_conservation_manifest(monkeypatch):
    # The source contract refuses to deliver signed See email links with no
    # signing key, so a key-less run parks the letter for review instead.
    monkeypatch.setenv('SECRET_KEY', 'ledger-test-secret')
    sender = _live_ledger_parking_sender()
    parsed = _live_ledger_parsed()

    assert sender.generate_and_send([FOUNDER], parsed, 1) is True

    reason = sender.db.replace_held_digest.call_args.args[2]
    prefix, raw = reason.split('|', 1)
    meta = json.loads(raw)
    assert prefix == 'advance_snapshot'
    assert meta['letter_ledger_version'] == 7
    assert meta['letter_ledger_source_cursor'] == {
        'seen_count': 12, 'seen_hash': 'cursor-proof'}
    assert meta['letter_ledger_manifest']['conservation_ok'] is True
    assert meta['letter_ledger_manifest']['due_ids'] == ['r1']


def test_one_brain_held_snapshot_count_matches_rendered_body(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'ledger-test-secret')
    sender = _live_ledger_parking_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    near = [
        {'title': f'Near {index}', 'date': '2026-09-19',
         '_ledger_id': f'n{index}'}
        for index in range(10)
    ]
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-18',
        '_letter_ledger_due_ids': [f'n{index}' for index in range(10)] + ['far'],
        'events': near + [{
            'title': 'Next summer', 'date': '2027-06-28',
            '_ledger_id': 'far',
        }],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 11) is True

    reason = sender.db.replace_held_digest.call_args.args[2]
    meta = json.loads(reason.split('|', 1)[1])
    assert meta['items_count'] == 10


def test_one_brain_sent_history_count_matches_rendered_body(monkeypatch):
    import email_service

    monkeypatch.setenv('SECRET_KEY', 'ledger-test-secret')

    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u1'
    sender.db.get_user.return_value = {
        'email': FOUNDER, 'timezone': 'America/New_York',
        'digest_time': '07:00',
    }
    sender.db.get_user_recipients.return_value = []
    sender.db.log_digest.return_value = 44
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **_kwargs: {'id': 'message-1'})
    near = [
        {'title': f'Near {index}', 'date': '2026-09-19'}
        for index in range(10)
    ]
    parsed = {
        '_one_brain_two_layer': True,
        'events': near + [{
            'title': 'Next summer', 'date': '2027-06-28',
        }],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 11) is True

    assert sender.db.log_digest.call_args.args[1] == 10


def test_one_brain_all_beyond_ninety_is_an_intentional_no_send(monkeypatch):
    import email_service

    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u1'
    sender.db.get_user.return_value = {
        'email': FOUNDER, 'timezone': 'America/New_York',
        'digest_time': '07:00',
    }
    sender.db.get_user_recipients.return_value = []
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    provider = MagicMock()
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Next summer', 'date': '2027-06-28'}],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 1) is True

    assert sender._horizon_empty_skipped is True
    provider.assert_not_called()
    sender.db.log_digest.assert_not_called()


def test_all_beyond_ninety_still_sends_a_rendered_classroom_opening(
        monkeypatch):
    import email_service

    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u1'
    sender.db.get_user.return_value = {
        'email': FOUNDER, 'timezone': 'America/New_York',
        'digest_time': '07:00',
    }
    sender.db.get_user_recipients.return_value = []
    sender.db.log_digest.return_value = 45
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    monkeypatch.setattr(
        sender, '_classroom_opening_parts',
        lambda _parsed: {
            'html': '<section data-dn-classroom-opening="1">One spot</section>',
            'text': 'One classroom spot is open.',
        })
    provider = MagicMock(return_value={'id': 'message-opening'})
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Next summer', 'date': '2027-06-28'}],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 1) is True

    assert sender._horizon_empty_skipped is False
    provider.assert_called_once()
    sender.db.log_digest.assert_called_once()


def test_advance_all_carried_still_parks_a_rendered_classroom_opening(
        monkeypatch):
    import email_service

    sender = _live_ledger_parking_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    monkeypatch.setattr(
        sender, '_classroom_opening_parts',
        lambda _parsed: {
            'html': '<section data-dn-classroom-opening="1">One spot</section>',
            'text': 'One classroom spot is open.',
        })
    provider = MagicMock()
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-18',
        '_letter_ledger_due_ids': [],
        '_letter_ledger_carried_ids': ['far'],
        'events': [], 'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 0) is True

    assert sender._horizon_empty_skipped is False
    provider.assert_not_called()
    reason = sender.db.replace_held_digest.call_args.args[2]
    assert reason.startswith('advance_snapshot|')
    assert json.loads(reason.split('|', 1)[1]).get('no_send') is None
    assert 'data-dn-classroom-opening="1"' in (
        sender.db.replace_held_digest.call_args.args[3])


def test_live_ledger_all_carried_rows_parks_a_no_send_marker(monkeypatch):
    import email_service

    sender = _live_ledger_parking_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    provider = MagicMock()
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_day': '2026-09-18',
        '_letter_ledger_due_ids': [],
        '_letter_ledger_carried_ids': ['far'],
        'events': [], 'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 0) is True

    assert sender._horizon_empty_skipped is True
    assert sender._freeze_parked is True
    provider.assert_not_called()
    reason = sender.db.replace_held_digest.call_args.args[2]
    meta = json.loads(reason.split('|', 1)[1])
    assert meta['no_send'] == 'horizon_empty'
    assert meta['items_count'] == 0
    assert meta['slot_at'] == '2026-09-02T11:00:00+00:00'
    assert meta['letter_ledger_manifest']['intentional_no_send'] is True
    assert meta['letter_ledger_manifest']['conservation_ok'] is True


def test_founder_test_horizon_empty_keeps_review_prefix_and_semantics(
        monkeypatch):
    import email_service

    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-founder'
    sender.db.get_user.return_value = {'email': FOUNDER}
    sender.db.replace_held_digest.return_value = 91
    sender._freeze_park = {
        'slot_at': '2026-09-18T11:00:00+00:00',
        'release_at': '2026-09-18T11:01:00+00:00',
        'founder_test': True,
    }
    sender._v2_local_now_cache = datetime(2026, 9, 18, 7, 0)
    provider = MagicMock()
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Next summer', 'date': '2027-06-28'}],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 1) is True

    provider.assert_not_called()
    reason = sender.db.replace_held_digest.call_args.args[2]
    assert reason.startswith('first_letter_freeze|')
    meta = json.loads(reason.split('|', 1)[1])
    assert meta['founder_test'] is True
    assert meta['no_send'] == 'horizon_empty'


def test_overnight_horizon_marker_keeps_actual_scheduled_slot(monkeypatch):
    import email_service

    sender = _one_brain_sender()
    sender.db = MagicMock()
    sender.user_id = 'u-overnight'
    sender.db.get_user.return_value = {
        'email': FOUNDER, 'timezone': 'America/New_York',
        'digest_time': '19:00'}
    sender.db.replace_held_digest.return_value = 92
    sender._freeze_park = {
        'slot_at': '2026-09-18T23:00:00+00:00',
        'release_at': '2026-09-19T10:01:00+00:00',
        'overnight_hold': True,
    }
    provider = MagicMock()
    monkeypatch.setattr(email_service, 'send_email', provider)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{'title': 'Next summer', 'date': '2027-06-28'}],
        'action_items': [],
    }

    assert sender.generate_and_send([FOUNDER], parsed, 1) is True

    provider.assert_not_called()
    reason = sender.db.replace_held_digest.call_args.args[2]
    meta = json.loads(reason.split('|', 1)[1])
    assert meta['slot_at'] == '2026-09-18T23:00:00+00:00'
    assert meta['release_at'] == '2026-09-19T10:01:00+00:00'
    assert meta['overnight_hold'] is True


def test_live_ledger_snapshot_uses_atomic_replacement(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'ledger-test-secret')
    sender = _live_ledger_parking_sender()

    assert sender.generate_and_send(
        [FOUNDER], _live_ledger_parsed(), 1) is True

    sender.db.replace_held_digest.assert_called_once()
    assert sender.db.replace_held_digest.call_args.kwargs[
        'replace_reason_prefixes'] == (
            'first_letter_freeze', 'advance_snapshot')
    sender.db.create_held_digest.assert_not_called()
    sender.db.update_held_digest_status.assert_not_called()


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


def test_one_brain_text_part_matches_complete_chronological_letter():
    """Plain-text clients get the same chronology and every writer row."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 29, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'summary': 'One complete chronological letter.',
        'events': [{
            'title': 'Today event', 'date': '2026-08-29', 'child': 'Jack',
            'description': 'Today detail.', '_editorial_layer': 'worth_knowing',
        }, {
            'title': 'Later event', 'date': '2026-09-20', 'child': 'Lucie',
            'description': 'Later detail.',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [{
            'task': 'Tomorrow action', 'deadline': '2026-08-30', 'child': 'Jack',
            'description': 'Action detail.', '_editorial_layer': 'must_know',
        }, {
            'task': 'Undated task', 'deadline': None, 'child': 'Lucie',
            'description': 'Task detail.', '_editorial_layer': 'worth_knowing',
        }],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
    }
    text = sender._generate_text(parsed, 4)
    assert 'MUST KNOW' not in text
    assert 'WORTH KNOWING' not in text
    assert text.index('TODAY') < text.index('Today event')
    assert text.index('Today event') < text.index('TOMORROW')
    assert text.index('TOMORROW') < text.index('Tomorrow action')
    assert text.index('Tomorrow action') < text.index('LATER')
    assert text.index('LATER') < text.index('Later event')
    assert text.index('Later event') < text.index('TO DO')
    assert text.index('TO DO') < text.index('Undated task')
    for value in ('Today event', 'Today detail.', 'Tomorrow action',
                  'Action detail.', 'Later event', 'Later detail.',
                  'Undated task', 'Task detail.'):
        assert text.count(value) == 1


def test_one_brain_subject_leads_from_writer_must_know_layer(monkeypatch):
    """Catches subject policy selecting a Worth knowing row over the writer."""
    # Pinned off: on a Sunday (family clock) the Sunday subject
    # "The week ahead" replaces the one being tested.
    monkeypatch.setenv("SUNDAY_PLANNING", "0")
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


def test_one_brain_subject_does_not_expose_removed_layer_labels(monkeypatch):
    # Pinned off: on a Sunday (family clock) the Sunday subject
    # "The week ahead" replaces the one being tested.
    monkeypatch.setenv("SUNDAY_PLANNING", "0")
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Fall club calendar', 'date': '2026-09-20',
            '_editorial_layer': 'worth_knowing',
        }],
        'action_items': [],
    }
    subject = _one_brain_sender()._generate_subject(parsed)
    assert subject == 'DailyNest: Your daily briefing'
    assert 'Worth knowing' not in subject


def test_one_brain_subject_uses_the_same_visible_rows_as_body(monkeypatch):
    """Catches a parent-hidden row surviving only in the subject line."""
    # Pinned off: on a Sunday (family clock) the Sunday subject
    # "The week ahead" replaces the one being tested.
    monkeypatch.setenv("SUNDAY_PLANNING", "0")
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


def test_customer_send_has_no_legacy_fallback(monkeypatch):
    source = inspect.getsource(main.run_digest_for_user)
    assert 'return _run_oneshot_live_digest(' in source
    assert 'ClaudeParser(' not in source
    assert 'SmartScanner(' not in source
    assert 'dual trial' not in source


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




def test_one_brain_safety_checks_can_never_create_a_hold(monkeypatch):
    """Catches the deterministic safety gate becoming a waiting room."""
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '1')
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
        recipients=[OUTSIDER])

    assert result['action'] == 'send'
    db.create_held_digest.assert_not_called()




def test_one_brain_59_row_letter_keeps_every_title_without_gmail_clip():
    """Catches brevity being achieved by deletion instead of dense rendering.

    LETTER FIT (2026-09-20): every title still renders exactly once. Rows
    inside the near window keep their detail line; rows further out are
    one compact line each and grow back as their date approaches. The
    clock is pinned so the near window is the same on every run.
    """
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

    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 9, 1, 7, 0)
    html = sender._generate_html_v2(parsed, 59)
    body = _body_only(html)
    near_days = {f'2026-09-{day:02d}' for day in range(1, 9)}
    for idx in range(59):
        assert body.count(f'Kid information row {idx + 1:02d}') == 1
        detail = body.count(f'Complete source-backed detail {idx + 1:02d}.')
        if events[idx]['date'] in near_days or idx < 4:
            assert detail == 1, idx
    assert body.count('Complete source-backed detail') >= 8
    assert 'Further out' in body
    # Stay under DailyNest's own conservative pre-send ceiling, not merely
    # Gmail's larger clipping boundary.
    assert len(html.encode('utf-8')) < 61_608
    assert lint_digest_html(html, {'oneshot': True}) == []


# ================================================ empty letter (2026-08-31)
# Founder: "there's just no way a parent signing up for this would have
# NOTHING about their kids since May." An empty letter must re-search the
# spring before it is allowed to claim the inbox is quiet, and a parent
# must never be met with silence.

_SPRING_MAIL = [{
    'gmail_id': 'spring-1', 'sender': 'Edgemont <news@edgemont.org>',
    'subject': 'Kindergarten orientation',
    'body': 'Orientation Sep 8 at 9am.', 'date': '2026-05-20',
}]
_RESCUED = {
    'summary': '', 'action_items': [],
    'events': [{'title': 'Kindergarten orientation', 'date': '2026-09-08',
                'child': 'Adaleigh', 'gmail_id': 'spring-1',
                'description': 'Orientation at 9am.'}],
}
_EMPTY = {'summary': '', 'events': [], 'action_items': []}
_ROSTER = [{'name': 'Adaleigh', 'school': 'Edgemont'}]


def test_an_empty_letter_researches_the_spring_and_recovers_rows():
    """felicia.me3, 2026-08-30: a blank letter shipped while her 1.0
    digest that morning carried three things."""
    with patch.object(oneshot_digest, 'gather_lookback_emails',
                      return_value=_SPRING_MAIL), \
         patch.object(oneshot_digest, '_brief_gathered',
                      return_value=_RESCUED):
        parsed, _ = oneshot_digest.rescue_empty_letter(
            'u1', dict(_EMPTY), _ROSTER, [], '2026-08-30',
            MagicMock(), 'm', user={'email': 'f@x.com'},
            rescue_emails=_SPRING_MAIL, one_brain=True)

    assert oneshot_digest.letter_has_any_row(parsed)
    assert parsed['_empty_rescue'] == 'recovered'
    assert not parsed.get('_empty_proven'), 'a recovered letter is not empty'


def test_a_proven_empty_letter_still_says_something():
    """Looked, found nothing. That is an answer, and the reader gets it.
    A blank page is not an answer."""
    with patch.object(oneshot_digest, 'gather_lookback_emails',
                      return_value=[]), \
         patch.object(oneshot_digest, '_brief_gathered', return_value=None):
        parsed, _ = oneshot_digest.rescue_empty_letter(
            'u1', dict(_EMPTY), _ROSTER, [], '2026-08-30',
            MagicMock(), 'm', user={'email': 'f@x.com'},
            rescue_emails=[], one_brain=True)

    assert parsed['_empty_proven'] is True
    assert parsed['summary'] == oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY


def test_a_proven_empty_letter_renders_the_explanation_on_both_surfaces():
    """The proof copy is customer-visible HTML and text, not dead metadata."""
    sender = _one_brain_sender()
    sender._v2_local_now_cache = datetime(2026, 8, 31, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        '_empty_proven': True,
        '_empty_explanation': oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY,
        'summary': oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY,
        'events': [], 'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }

    html = sender._generate_html_v2(parsed, 0)
    text = sender._generate_text(parsed, 0)

    assert 'data-dn-empty-explanation="1"' in html
    assert 'We looked back through the spring' in html
    assert 'moment something needs you.' in html
    assert oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY in text


def test_empty_proof_metadata_never_contradicts_real_rows_on_text_surface():
    """HTML and text share the same truth: rows make stale empty metadata
    ineligible for customer-visible copy."""
    sender = _one_brain_sender()
    parsed = {
        '_one_brain_two_layer': True,
        '_empty_proven': True,
        '_empty_explanation': oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY,
        'events': [{
            'title': 'Soccer practice', 'date': '2026-09-01',
            'child': 'Avery', 'time': '4:00 PM',
        }],
        'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
    }

    html = sender._generate_html_v2(parsed, 1)
    text = sender._generate_text(parsed, 1)

    assert oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY not in html
    assert oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY not in text
    assert 'Soccer practice' in html
    assert 'Soccer practice' in text


def test_a_letter_with_rows_is_never_re_searched():
    """The rescue must not spend a Gmail fetch or a model call on a
    letter that already has something to say."""
    with patch.object(oneshot_digest, 'gather_lookback_emails') as gather:
        parsed, _ = oneshot_digest.rescue_empty_letter(
            'u1', dict(_RESCUED), _ROSTER, [], '2026-08-30',
            MagicMock(), 'm', user={'email': 'f@x.com'}, one_brain=True)

    assert gather.called is False
    assert '_empty_rescue' not in parsed


def test_a_failed_rescue_leaves_the_letter_alone():
    """Never raises, never claims proven-empty on an error."""
    with patch.object(oneshot_digest, 'gather_lookback_emails',
                      side_effect=RuntimeError('gmail down')):
        parsed, _ = oneshot_digest.rescue_empty_letter(
            'u1', dict(_EMPTY), _ROSTER, [], '2026-08-30',
            MagicMock(), 'm', user={'email': 'f@x.com'},
            rescue_emails=_SPRING_MAIL, one_brain=True)

    assert parsed['_empty_rescue'] == 'error'
    assert not parsed.get('_empty_proven'), 'an error never proves anything'
    assert parsed['error'] == oneshot_digest.EMPTY_LETTER_RESCUE_ERROR


def test_a_failed_rescue_brief_cannot_claim_the_spring_was_empty():
    """Spring mail existed, but the writer never read it. That is a retryable
    build error, not proof that the household has nothing."""
    with patch.object(oneshot_digest, 'gather_lookback_emails',
                      return_value=_SPRING_MAIL), \
         patch.object(oneshot_digest, '_brief_chunk',
                      side_effect=RuntimeError('model unavailable')):
        parsed, _ = oneshot_digest.rescue_empty_letter(
            'u1', dict(_EMPTY), _ROSTER, [], '2026-08-30',
            MagicMock(), 'm', user={'email': 'f@x.com'},
            rescue_emails=_SPRING_MAIL, one_brain=True)

    assert parsed['_empty_rescue'] == 'error'
    assert parsed['error'] == oneshot_digest.EMPTY_LETTER_RESCUE_ERROR
    assert not parsed.get('_empty_proven')
    assert oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY not in str(parsed)


def test_the_rescue_is_not_gated_on_the_may1_first_letter_path():
    """Every empty one-brain build gets the same rescue, independent of
    whether the earlier May-1 first-letter branch ran."""
    rescued = dict(_EMPTY)
    rescued['events'] = [{
        'title': 'First day of school', 'date': '2026-09-08',
        'child': 'Avery'}]
    with patch.object(
            oneshot_digest, 'rescue_empty_letter',
            return_value=(rescued, [])) as rescue:
        parsed, _ = oneshot_digest.ensure_one_brain_letter_has_row(
            MagicMock(), 'u1', 'f@x.com', dict(_EMPTY), [], _ROSTER,
            '2026-08-30', MagicMock(), 'm', user={'email': 'f@x.com'},
            rescue_emails=[])

    rescue.assert_called_once()
    assert parsed['events'][0]['title'] == 'First day of school'


def test_the_rescue_is_not_gated_on_a_listed_school():
    """maybe_school_item_lookback bails when no kid has a school on file.
    A family with no school listed is exactly who cannot afford a blank
    letter, so the rescue must not copy that gate."""
    import inspect
    src = inspect.getsource(oneshot_digest.rescue_empty_letter)
    assert 'children_have_listed_school' not in src


def test_the_proven_empty_copy_is_not_a_day_is_clear_claim():
    """NEVER_CLAIM_DAY_CLEAR (#248, anchored on allisonmgrant4) bans
    "all quiet" / "nothing needs you" / "your day's clear", and the
    stripper DELETES such a sentence. Copy that trips it would leave the
    proven-empty letter blank again -- the exact defect this path
    exists to prevent. Imports the real detector so the two cannot
    drift apart."""
    from digest_sender import (_is_clear_claim_text,
                               _strip_clear_claim_sentences)
    copy = oneshot_digest.EMPTY_AFTER_LOOKBACK_SUMMARY
    assert not _is_clear_claim_text(copy)
    assert _strip_clear_claim_sentences(copy) == copy, (
        'the proven-empty sentence must survive the stripper')
