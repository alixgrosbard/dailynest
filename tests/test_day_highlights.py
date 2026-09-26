"""Contract tests for the bounded, source-proven Daily Digest opening."""
from datetime import datetime
import copy
import json
import os
import shutil
import tempfile
import threading

import day_highlights as dh
import oneshot_digest
import pytest
from database import Database
from digest_sender import DigestSender


FOUNDER = 'alixgrosbard@gmail.com'
BECKY = 'beckykatzdavis@gmail.com'
JORDAN = 'jpkafenbaum@gmail.com'
FRIDAY = datetime(2026, 9, 18, 7, 0)
SUNDAY = datetime(2026, 9, 20, 7, 0)


def _fallback_exact_twin(top_description='Bring friends.',
                         bound_description='Bring friends.'):
    """Production-shaped source-bind fallback: top-level then grouped twin."""
    from oneshot_source_binding import build_registry, bind_parsed_rows_best_effort

    email = {'gmail_id': 'play', 'source_mailbox_user_id': 'box-a',
             'subject': 'Friday plans',
             'body': 'Friday Play Club 3:30 PM at Central Park.'}
    source_ref = build_registry([email], FOUNDER, 'box-a').entries[0].source_ref
    base = {'title': 'Friday Play Club', 'date': '2026-09-18', 'time': '3:30 PM',
            'child': 'Alex', 'location': 'Central Park', 'source_kind': 'email',
            'source_ref': source_ref, 'source_evidence': {
                'identity': 'Friday Play Club', 'date': 'Friday Play Club',
                'time': '3:30 PM'}, 'day_highlight': {
                    'category': 'one_time_event', 'as_of': '2026-09-18',
                    'confidence': 'high',
                    'evidence_quote': 'Friday Play Club 3:30 PM'}}
    top = dict(base, description=top_description)
    bound = dict(base, description=bound_description, _source_grouped_input=True)
    parsed = {'events': [top, bound], 'action_items': []}
    bind_parsed_rows_best_effort(
        parsed, build_registry([email], FOUNDER, 'box-a'), require_groups=True)
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18',
                                  mailbox_user_id='box-a')
    return parsed


def _source_backed_row(title, *, kind='event', date='2026-09-18',
                       tag=None, binding='osrc_play', recurrence=None,
                       layer='must_know'):
    row = {
        'child': 'Alex', 'source_kind': 'email',
        'source_email_id': 'play', 'gmail_id': 'play',
        'source_subject': 'Friday plans',
        'source_sender': 'school@example.org',
        'source_mailbox_user_id': 'box-a',
        '_source_binding_ref': binding, '_editorial_layer': layer,
    }
    if kind == 'event':
        row.update({'title': title, 'date': date, 'time': '3:30 PM',
                    'description': 'Central Park'})
        if recurrence is not None:
            row['recurrence'] = recurrence
    else:
        row.update({'task': title, 'deadline': date})
    if recurrence is not None:
        row['recurrence'] = recurrence
    if tag is not None:
        row['day_highlight'] = dict(tag)
        day_field = 'date' if kind == 'event' else 'deadline'
        row['day_highlight']['_validated_row_signature'] = dh._row_signature(
            row, day_field)
        row['day_highlight']['_source_gmail_id'] = 'play'
        row['day_highlight']['_source_subject'] = 'Friday plans'
    return row


def test_gate_requires_flag_and_pilot_account_on_sunday_too(monkeypatch):
    """Sunday keeps the same narrow account and flag gate."""
    monkeypatch.delenv('DAY_HIGHLIGHTS_ENABLED', raising=False)
    assert dh.enabled_for(FOUNDER, FRIDAY) is False

    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    assert dh.enabled_for(FOUNDER, FRIDAY) is True
    assert dh.enabled_for(f'  {BECKY.upper()}  ', FRIDAY) is False
    assert dh.enabled_for(JORDAN.upper(), FRIDAY) is False
    assert dh.enabled_for('other@example.com', FRIDAY) is False
    assert dh.enabled_for(FOUNDER, SUNDAY) is True


def _restored_memory_highlight_row(**changes):
    row = {
        'title': 'Pizza in the Park', 'date': '2026-09-18', 'time': '',
        'child': 'Jordan', 'source_kind': 'memory',
        '_state_item_id': 'event-1', '_stored_control_id': 'event-1',
        '_stored_control_proof': oneshot_digest._STORED_CONTROL_PROOF,
        'source_email_id': 'original', 'gmail_id': 'original',
        'source_subject': 'Family calendar',
        'source_mailbox_user_id': 'box-a',
        'day_highlight': {
            'category': 'one_time_event', 'as_of': '2026-09-18',
            'confidence': 'high',
            'evidence_quote': 'Pizza in the Park: Friday, September 18th',
        },
    }
    row.update(changes)
    return row


def _restored_memory_source(body=('Pizza in the Park: Friday, September 18th\n'
                                  'Pizza in the Park Celebration! Friday, Sept. 18th, 3:00-5:00pm')):
    return {'gmail_id': 'original', 'subject': 'Family calendar',
            'source_mailbox_user_id': 'box-a', 'body': body}


def _run_restored_memory_validation(row, sources):
    proof = lambda _row, _kind: {
        'control_id': 'event-1', 'source_email_id': 'original',
        'source_subject': 'Family calendar', 'source_mailbox_user_id': 'box-a',
        'source': sources[0] if sources else None,
    } if sources else None
    return dh.validate_restored_memory_highlights(
        {'events': [row], 'action_items': []}, sources, '2026-09-18',
        mailbox_user_id='box-a', source_proof=proof)['events'][0]


def test_restored_memory_highlight_requires_exact_original_source_proof():
    row = _restored_memory_highlight_row()
    row['time'] = '3:00 PM'
    assert 'day_highlight' in _run_restored_memory_validation(
        row, [_restored_memory_source()])


def test_restored_memory_highlight_uses_exact_context_when_quote_is_paraphrase():
    row = _restored_memory_highlight_row()
    row['day_highlight']['evidence_quote'] = 'Jordan has pizza at the park Friday.'
    row['time'] = '3:00 PM'
    assert 'day_highlight' in _run_restored_memory_validation(
        row, [_restored_memory_source()])


def test_restored_memory_highlight_rejects_paraphrase_without_proven_clock():
    row = _restored_memory_highlight_row()
    row['day_highlight']['evidence_quote'] = 'Jordan has pizza at the park Friday.'
    row['time'] = ''
    assert 'day_highlight' not in _run_restored_memory_validation(
        row, [_restored_memory_source()])


def test_restored_memory_highlight_keeps_verbatim_quote_with_unparseable_time():
    row = _restored_memory_highlight_row()
    row['time'] = 'after lunch'
    assert 'day_highlight' in _run_restored_memory_validation(
        row, [_restored_memory_source()])


def test_restored_memory_highlight_accepts_org_prefix_on_row_title():
    row = _restored_memory_highlight_row(title='PS 267: Pizza in the Park')
    assert 'day_highlight' in _run_restored_memory_validation(
        row, [_restored_memory_source()])


def test_restored_memory_highlight_rejects_same_title_wrong_date_source():
    row = _restored_memory_highlight_row()
    source = _restored_memory_source(
        'Pizza in the Park: Saturday, September 19th')
    assert 'day_highlight' not in _run_restored_memory_validation(row, [source])


def test_restored_memory_highlight_rejects_date_on_unrelated_source_line():
    row = _restored_memory_highlight_row()
    source = _restored_memory_source(
        'Pizza in the Park\nFriday, September 18th')
    assert 'day_highlight' not in _run_restored_memory_validation(row, [source])


def test_restored_memory_highlight_rejects_wrong_source_swap():
    row = _restored_memory_highlight_row()
    source = dict(_restored_memory_source(), gmail_id='newer')
    assert 'day_highlight' not in _run_restored_memory_validation(row, [source])


def test_restored_memory_highlight_rejects_unavailable_source():
    row = _restored_memory_highlight_row()
    assert 'day_highlight' not in _run_restored_memory_validation(row, [])


def test_restored_memory_validation_skips_untagged_and_off_day_rows():
    calls = []
    rows = [
        _restored_memory_highlight_row(day_highlight=None),
        _restored_memory_highlight_row(date='2026-09-19'),
    ]
    dh.validate_restored_memory_highlights(
        {'events': rows, 'action_items': []}, [], '2026-09-18',
        mailbox_user_id='box-a',
        source_proof=lambda *_args: calls.append(True))
    assert calls == []


def test_validated_memory_top_copy_keeps_original_after_body_source_swap():
    row = _restored_memory_highlight_row()
    parsed = {'events': [row], 'action_items': []}
    dh.validate_restored_memory_highlights(
        parsed, [_restored_memory_source()], '2026-09-18',
        mailbox_user_id='box-a', source_proof=lambda _row, _kind: {
            'control_id': 'event-1', 'source_email_id': 'original',
            'source_subject': 'Family calendar',
            'source_mailbox_user_id': 'box-a',
            'source': _restored_memory_source(),
        })
    row['source_email_id'] = row['gmail_id'] = 'newer'
    row['source_subject'] = 'Newer linked message'
    selected = dh.collect_highlights(parsed, lambda _row: True, '2026-09-18')
    assert selected[0][1]['source_email_id'] == 'original'
    assert row['source_email_id'] == 'newer'


def test_same_fact_fold_keeps_validated_original_for_top_copy():
    memory = _source_backed_row('Pizza in the Park', date='2026-09-18')
    memory.update({'source_kind': 'memory', '_state_item_id': 'stored-1',
                   'source_email_id': '', 'gmail_id': '',
                   'source_subject': '', '_source_binding_ref': '',
                   'time': '3:00 PM'})
    memory['day_highlight'] = {
        'category': 'one_time_event', 'as_of': '2026-09-18',
        'confidence': 'high', 'evidence_quote': 'Pizza in the Park',
        '_source_gmail_id': 'original', '_source_subject': 'Family calendar',
        '_validated_row_signature': dh._row_signature(memory, 'date')}
    email = _source_backed_row('Pizza in the Park', date='2026-09-18')
    email.update({'source_email_id': 'newer', 'gmail_id': 'newer',
                  'source_subject': 'Newer linked message',
                  '_source_binding_ref': 'newer-ref', 'source_kind': 'email'})
    parsed = {'events': [memory, email], 'action_items': []}
    oneshot_digest.finalize_one_brain_letter(
        parsed, [{'name': 'Alex'}], today_iso='2026-09-18')
    oneshot_digest.attach_source_from_store(
        parsed, open_events=[{
            'event_id': 'stored-1', 'title': 'Pizza in the Park',
            'start_time': '2026-09-18 15:00', 'child_name': 'Alex',
            'source_email_id': 'original', 'source_subject': 'Family calendar',
            'source_mailbox_user_id': 'box-a'}], require_exact=True)
    dh.validate_restored_memory_highlights(
        parsed, [_restored_memory_source()], '2026-09-18', mailbox_user_id='box-a',
        source_proof=lambda _row, _kind: {
            'control_id': 'stored-1', 'source_email_id': 'original',
            'source_subject': 'Family calendar', 'source_mailbox_user_id': 'box-a',
            'source': _restored_memory_source()})
    selected = dh.collect_highlights(parsed, lambda _row: True, '2026-09-18')
    assert selected and selected[0][1]['source_email_id'] == 'original'
    assert parsed['events'][0]['source_email_id'] == 'original'


def test_fallback_uses_final_source_bound_rows_and_keeps_normal_body(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    temporary = {
        'category': 'temporary_change', 'as_of': '2026-09-18',
        'confidence': 'high', 'evidence_quote': 'Friday Play Club changed',
    }
    parsed = {
        'events': [
            _source_backed_row('Friday Play Club'),
            _source_backed_row('Early pickup', tag=temporary),
        ],
        'action_items': [
            _source_backed_row('Return folder', kind='action'),
            _source_backed_row('Bring water bottle', kind='action', date=''),
            _source_backed_row('Pack P.E. shoes', kind='action', date=''),
            _source_backed_row('Pack folder', kind='action', date=''),
            _source_backed_row('Apply sunscreen', kind='action', date=''),
            _source_backed_row('Follow pickup instruction', kind='action', date=''),
        ],
        '_one_brain_two_layer': True,
    }
    sender = DigestSender(None, 'https://dailynest.io', None, 'u1')
    sender._cached_user_email = FOUNDER
    sender._v2_local_now_cache = FRIDAY

    before_opening = copy.deepcopy(parsed)
    opening = sender._one_brain_day_highlights_html(parsed)
    assert parsed == before_opening
    assert opening.index('Friday Play Club') < opening.index('Early pickup')
    assert opening.index('Early pickup') < opening.index('Return folder')
    for routine in ('Bring water bottle', 'Pack P.E. shoes', 'Pack folder',
                    'Apply sunscreen', 'Follow pickup instruction'):
        assert routine not in opening

    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    full_html = sender._generate_html_v2(parsed, 1)
    assert '<!--dn-day-highlights-->' in full_html
    for routine in ('Bring water bottle', 'Pack P.E. shoes', 'Pack folder',
                    'Apply sunscreen', 'Follow pickup instruction'):
        assert routine in full_html
    assert full_html.index('Friday Play Club') < full_html.index('Bring water bottle')


def test_fallback_survives_normalize_bind_finalize_pipeline(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    from oneshot_source_binding import bind_parsed_rows, build_registry

    email = {
        'gmail_id': 'play', 'source_mailbox_user_id': 'box-a',
        'subject': 'Friday plans', 'sender': 'school@example.org',
        'body': 'Friday Play Club is on September 18, 2026 at 3:30 PM '
                'at Central Park.',
    }
    registry = build_registry([email], FOUNDER, 'box-a')
    raw = {
        'events': [{
            'title': 'Friday Play Club', 'date': '2026-09-18',
            'time': '3:30 PM', 'child': 'Alex', 'source_kind': 'email',
            'layer': 'must_know',
            'source_ref': registry.entries[0].source_ref,
            '_source_grouped_input': True,
            'source_evidence': {
                'identity': 'Friday Play Club',
                'date': 'September 18, 2026', 'time': '3:30 PM',
            },
        }],
        'action_items': [],
    }
    parsed = oneshot_digest._normalize_parsed(
        raw, [{'name': 'Alex'}], one_brain=True)
    bind_parsed_rows(parsed, registry, require_groups=True)
    parsed = oneshot_digest.finalize_one_brain_letter(
        parsed, [{'name': 'Alex'}], '2026-09-18')

    sender = DigestSender(None, 'https://dailynest.io', None, 'u1')
    sender._cached_user_email = FOUNDER
    sender._v2_local_now_cache = FRIDAY
    assert 'Friday Play Club' in sender._one_brain_day_highlights_html(parsed)


def test_same_kind_fold_keeps_validated_highlight_source_row():
    """A same-kind duplicate cannot discard a source-backed opening row."""
    source = {
        'child': 'Family', 'source_kind': 'email',
        'source_email_id': 'school-1', 'gmail_id': 'school-1',
        'source_subject': 'School update', 'source_mailbox_user_id': 'box-a',
        '_source_binding_ref': 'bound-school-1',
        '_editorial_layer': 'worth_knowing',
    }
    event = dict(source, title='Open School Night', date='2026-09-24',
                 time='6:00 PM', description='School')
    event['day_highlight'] = {
        'category': 'one_time_event', 'as_of': '2026-09-24',
        'confidence': 'high', 'evidence_quote': 'Open School Night',
    }
    event['day_highlight']['_validated_row_signature'] = dh._row_signature(
        event, 'date')
    event['day_highlight']['_source_gmail_id'] = 'school-1'
    event['day_highlight']['_source_subject'] = 'School update'
    twin = dict(
        source,
        title='Ethical Culture Fieldston School: 2nd–3rd Grade Open School Night',
        source_email_id='school-2', gmail_id='school-2',
        source_subject='Fieldston calendar', _source_binding_ref='bound-school-2',
        date='2026-09-24', time='6:00 PM', description='School')

    parsed = oneshot_digest.finalize_one_brain_letter(
        {'events': [twin, event], 'action_items': []},
        [{'name': 'Alex', 'school': 'Ethical Culture Fieldston School'}],
        '2026-09-24')

    assert len(parsed['events']) == 1
    assert parsed['events'][0]['title'].startswith('Ethical Culture Fieldston')
    selected = dh.collect_highlights(
        parsed, lambda _row: True, '2026-09-24')
    assert len(selected) == 1
    assert selected[0][0] == 'event'
    assert selected[0][1]['title'] == 'Open School Night'

    parsed['events'][0]['day_highlight']['_opening_snapshot']['source_subject'] = (
        'Forged source')
    assert not dh.collect_highlights(
        parsed, lambda _row: True, '2026-09-24')


def test_same_kind_fold_snapshots_the_unsafe_tag_when_both_rows_are_tagged():
    source = {
        'child': 'Family', 'source_kind': 'email',
        'source_email_id': 'school-1', 'gmail_id': 'school-1',
        'source_subject': 'School update', 'source_mailbox_user_id': 'box-a',
        '_source_binding_ref': 'bound-school-1',
        '_editorial_layer': 'worth_knowing',
    }
    event = dict(source, title='Open School Night', date='2026-09-24',
                 time='6:00 PM', description='School')
    event['day_highlight'] = {
        'category': 'one_time_event', 'as_of': '2026-09-24',
        'confidence': 'high', 'evidence_quote': 'Open School Night',
        '_source_gmail_id': 'school-1', '_source_subject': 'School update',
        '_validated_row_signature': dh._row_signature(event, 'date'),
    }
    twin = dict(
        source,
        title='Ethical Culture Fieldston School: 2nd–3rd Grade Open School Night',
        source_email_id='school-2', gmail_id='school-2',
        source_subject='Fieldston calendar', _source_binding_ref='bound-school-2',
        date='2026-09-24', time='6:00 PM', description='School')
    twin['day_highlight'] = {
        'category': 'one_time_event', 'as_of': '2026-09-24',
        'confidence': 'high', 'evidence_quote': twin['title'],
        '_source_gmail_id': 'school-2', '_source_subject': 'Fieldston calendar',
        '_validated_row_signature': dh._row_signature(twin, 'date'),
    }
    parsed = oneshot_digest.finalize_one_brain_letter(
        {'events': [twin, event], 'action_items': []},
        [{'name': 'Alex', 'school': 'Ethical Culture Fieldston School'}],
        '2026-09-24')
    assert len(parsed['events']) == 1
    selected = dh.collect_highlights(
        parsed, lambda _row: True, '2026-09-24')
    assert selected[0][1]['title'] == 'Open School Night'


def test_opening_snapshot_rejects_empty_source_identity():
    row = _source_backed_row(
        'Open School Night', date='2026-09-24',
        tag={'category': 'one_time_event', 'as_of': '2026-09-24',
             'confidence': 'high', 'evidence_quote': 'Open School Night'})
    snapshot = dict(row)
    snapshot.pop('day_highlight', None)
    row['day_highlight']['_opening_snapshot'] = snapshot
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(
        snapshot, 'date')
    row['title'] = 'Different final row'
    row['day_highlight']['_source_gmail_id'] = ''
    row['day_highlight']['_source_subject'] = ''
    assert not dh.collect_highlights(
        {'events': [row], 'action_items': []}, lambda _row: True,
        '2026-09-24')


def test_fallback_requires_source_identity_and_control_and_caps_at_three(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    parsed = {
        'events': [
            _source_backed_row('First event'),
            _source_backed_row('Second event'),
            _source_backed_row('Third event'),
            _source_backed_row('Worth knowing event', layer='worth_knowing'),
            _source_backed_row('Recurring class', recurrence='weekly'),
            _source_backed_row('No control', binding=''),
        ],
        'action_items': [
            _source_backed_row('Fourth deadline', kind='action'),
            _source_backed_row('Daily shoes', kind='action', recurrence='daily'),
        ],
    }
    sender = DigestSender(None, 'https://dailynest.io', None, 'u1')
    sender._cached_user_email = FOUNDER
    sender._v2_local_now_cache = FRIDAY

    opening = sender._one_brain_day_highlights_html(parsed)
    assert opening.count('dn-row-title') == 3
    assert all(title in opening for title in ('First event', 'Second event',
                                               'Third event'))
    assert 'Worth knowing event' not in opening
    assert 'Recurring class' not in opening
    assert 'No control' not in opening
    assert 'Fourth deadline' not in opening
    assert 'Daily shoes' not in opening


def test_fallback_stays_off_for_other_accounts_but_runs_on_sunday(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    parsed = {'events': [_source_backed_row('Sunday Play Club', date='2026-09-20')],
              'action_items': []}
    other = DigestSender(None, 'https://dailynest.io', None, 'u1')
    other._cached_user_email = 'other@example.com'
    other._v2_local_now_cache = FRIDAY
    sunday = DigestSender(None, 'https://dailynest.io', None, 'u2')
    sunday._cached_user_email = FOUNDER
    sunday._v2_local_now_cache = SUNDAY

    assert other._one_brain_day_highlights_html(parsed) == ''
    assert 'Sunday Play Club' in sunday._one_brain_day_highlights_html(parsed)


def test_pilot_gate_suppresses_founder_classroom_opening_even_on_sunday(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    assert dh.pilot_enabled_for(FOUNDER) is True
    assert dh.pilot_enabled_for('other@example.com') is False


def test_classroom_opening_is_suppressed_only_for_enabled_founder(monkeypatch):
    import classroom_opening
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    calls = []
    monkeypatch.setattr(classroom_opening, 'freeze_for_send',
                        lambda *_args, **_kwargs: calls.append(1) or {
                            'html': 'OLD CLASSROOM', 'text': 'OLD CLASSROOM'})
    founder = DigestSender(None, 'https://dailynest.io', None, 'u1')
    founder._cached_user_email, founder._v2_local_now_cache = FOUNDER, SUNDAY
    founder._classroom_opening_frozen = {'html': 'OLD CACHED CLASSROOM',
                                         'text': 'OLD CACHED CLASSROOM'}
    assert founder._classroom_opening_parts({'_one_brain_two_layer': True}) == {
        'html': '', 'text': ''}
    assert not calls
    other = DigestSender(None, 'https://dailynest.io', None, 'u2')
    other._cached_user_email, other._v2_local_now_cache = 'other@example.com', SUNDAY
    assert other._classroom_opening_parts({'_one_brain_two_layer': True})['html'] == 'OLD CLASSROOM'
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '0')
    off = DigestSender(None, 'https://dailynest.io', None, 'u3')
    off._cached_user_email, off._v2_local_now_cache = FOUNDER, SUNDAY
    assert off._classroom_opening_parts({'_one_brain_two_layer': True})['text'] == 'OLD CLASSROOM'


def test_validator_keeps_only_same_day_high_confidence_source_proven_rows():
    """The validator checks source and date; the writer owns classification."""
    parsed = {'events': [
        {'title': 'Friday Play Club', 'date': '2026-09-18', 'child': 'Alex',
         'source_subject': 'Friday plans', 'source_email_num': 1, 'source_email_id': 'play', '_source_binding_ref': 'bound',
         'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-18',
                           'confidence': 'high',
                           'evidence_quote': 'Friday 9/18: Friday Play Club (3:30pm-5:00pm).'}},
        {'title': 'Regular pickup', 'date': '2026-09-18', 'child': 'Alex',
         'source_subject': 'Routine note', 'source_email_num': 2, 'source_email_id': 'routine', '_source_binding_ref': 'bound',
         'day_highlight': {'category': 'temporary_change', 'as_of': '2026-09-18',
                           'confidence': 'high',
                           'evidence_quote': 'Pick up at the usual time.'}},
        {'title': 'Old special event', 'date': '2026-09-18', 'child': 'Alex',
         'source_subject': 'Old note', 'source_email_num': 3, 'source_email_id': 'old', '_source_binding_ref': 'bound',
         'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-17',
                           'confidence': 'high', 'evidence_quote': 'One time only.'}},
    ], 'action_items': []}
    emails = [
        {'gmail_id': 'play', 'subject': 'Friday plans',
         'body': 'Friday 9/18: Friday Play Club (3:30pm-5:00pm).'},
        {'gmail_id': 'routine', 'subject': 'Routine note',
         'body': 'Pick up at the usual time.'},
        {'gmail_id': 'old', 'subject': 'Old note', 'body': 'One time only.'},
    ]

    dh.validate_parsed_highlights(parsed, emails, '2026-09-18')

    kept = parsed['events'][0]['day_highlight']
    assert kept['category'] == 'one_time_event'
    assert kept['as_of'] == '2026-09-18'
    assert kept['confidence'] == 'high'
    assert kept['evidence_quote'] == 'Friday 9/18: Friday Play Club (3:30pm-5:00pm).'
    assert (kept['_source_gmail_id'], kept['_source_subject']) == (
        'play', 'Friday plans')
    assert 'day_highlight' in parsed['events'][1]
    assert 'day_highlight' not in parsed['events'][2]


def test_collector_ranks_one_time_before_temporary_then_deadline_and_caps():
    """The opening uses final visible rows, never a second editorial list."""
    rows = []
    for title, category in [
            ('Early pickup', 'temporary_change'), ('Play Club', 'one_time_event'),
            ('Form due', 'deadline'), ('Second special event', 'one_time_event')]:
        row = {'title': title, 'date': '2026-09-18', 'child': 'Alex',
               'source_subject': title, 'gmail_id': title,
               'day_highlight': {'category': category, 'as_of': '2026-09-18',
                                 'confidence': 'high', 'evidence_quote': 'x'}}
        row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
        rows.append(row)
    parsed = {'events': rows, 'action_items': []}

    selected = dh.collect_highlights(parsed, lambda row: row['title'] != 'Form due',
                                     '2026-09-18')

    assert [item[1]['title'] for item in selected] == [
        'Play Club', 'Second special event', 'Early pickup']


def test_collector_drops_a_tag_after_a_checker_repairs_its_row():
    """A pre-repair source stamp cannot be reused for a repaired final row."""
    row = {'title': 'Early pickup', 'date': '2026-09-18', 'child': 'Alex',
           'source_subject': 'School update', 'gmail_id': 'original',
           'day_highlight': {'category': 'temporary_change', 'as_of': '2026-09-18',
                             'confidence': 'high', 'evidence_quote': 'Pickup is early today.'}}
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
    row['gmail_id'] = 'repaired-source'

    assert dh.collect_highlights({'events': [row], 'action_items': []},
                                 lambda _row: True, '2026-09-18') == []


def test_live_oneshot_renderer_keeps_valid_timed_event_highlight(monkeypatch):
    """Clock stamping must not make a source-validated same-day tag stale."""
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    from oneshot_source_binding import build_registry, bind_parsed_rows

    email = {'gmail_id': 'play', 'source_mailbox_user_id': 'box-a',
             'subject': 'Friday plans',
             'body': 'Friday Play Club 3:30 PM at Central Park.'}
    registry = build_registry([email], FOUNDER, 'box-a')
    row = {
        'title': 'Friday Play Club', 'date': '2026-09-18', 'time': '3:30 PM',
        'child': 'Alex', 'location': 'Central Park',
        'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
        '_source_grouped_input': True, 'source_evidence': {
            'identity': 'Friday Play Club', 'date': 'Friday Play Club',
            'time': '3:30 PM'},
        'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-18',
                          'confidence': 'high', 'evidence_quote': 'Friday Play Club'},
    }
    parsed = {'_one_brain_two_layer': True, 'events': [row], 'action_items': []}
    bind_parsed_rows(parsed, registry, require_groups=True)
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18',
                                  mailbox_user_id='box-a')
    assert parsed['events'][0]['day_highlight'].get('_validated_row_signature')
    folder = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(folder, 'render.db'))
        user_id = db.create_user(FOUNDER, 'g-founder', 'Founder')
        assert db.update_user(user_id, digest_time='12:00')
        html, text, _subject = oneshot_digest.render_oneshot_html(
            db, user_id, parsed, now=datetime(2026, 9, 18, 12, 0))
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    assert 'Worth knowing' in html
    assert 'WORTH KNOWING.' in text


def test_live_renderer_keeps_legacy_date_only_signature_after_finalize(monkeypatch):
    """A stored date-only signature survives the renderer's clock stamp."""
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    row = _source_backed_row(
        'Friday Play Club',
        tag={'category': 'one_time_event', 'as_of': '2026-09-18',
             'confidence': 'high', 'evidence_quote': 'Friday Play Club'})
    # This is the durable shape from before event clocks were folded into the
    # date field.  Finalization leaves the row facts and source proof intact.
    row['day_highlight']['_validated_row_signature'][1] = '2026-09-18'
    parsed = {'_one_brain_two_layer': True, 'events': [row],
              'action_items': []}
    parsed = oneshot_digest.finalize_one_brain_letter(
        parsed, [{'name': 'Alex'}], '2026-09-18')

    folder = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(folder, 'render.db'))
        user_id = db.create_user(FOUNDER, 'g-founder', 'Founder')
        assert db.update_user(user_id, digest_time='12:00')
        html, _text, _subject = oneshot_digest.render_oneshot_html(
            db, user_id, parsed, now=datetime(2026, 9, 18, 12, 0))
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    assert '<!--dn-day-highlights-->' in html
    assert 'Friday Play Club' in html


@pytest.mark.parametrize('time_value', ['3:30 PM', '3:30 p.m.', '15:30:00'])
def test_clock_signature_matches_each_renderer_time_format(time_value):
    row = {'title': 'Friday Play Club', 'date': '2026-09-18',
           'time': time_value, 'child': 'Alex', 'gmail_id': 'play',
           'source_email_id': 'play', 'source_subject': 'Friday plans',
           'source_mailbox_user_id': 'box-a', '_source_binding_ref': 'osrc_play'}
    before = dh._row_signature(row, 'date')
    stamped = oneshot_digest._stamp_parsed_clocks({'events': [row]})

    assert dh._row_signature(stamped['events'][0], 'date') == before


def test_clock_stamping_rejects_an_actual_clock_change():
    row = {
        'title': 'Friday Play Club', 'date': '2026-09-18', 'time': '3:30 PM',
        'child': 'Alex', 'source_subject': 'Friday plans',
        'source_email_id': 'play', 'gmail_id': 'play',
        'source_mailbox_user_id': 'box-a', '_source_binding_ref': 'osrc_play',
        'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-18',
                          'confidence': 'high', 'evidence_quote': 'Friday Play Club'},
    }
    row['day_highlight']['_source_gmail_id'] = 'play'
    row['day_highlight']['_source_subject'] = 'Friday plans'
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
    stamped = oneshot_digest._stamp_parsed_clocks({'events': [row], 'action_items': []})

    assert dh.collect_highlights(stamped, lambda _row: True, '2026-09-18')
    stamped['events'][0]['day_highlight']['_validated_row_signature'][1] = (
        '2026-09-18')
    stamped['events'][0]['date'] = '2026-09-18 17:00'
    assert not dh.collect_highlights(stamped, lambda _row: True, '2026-09-18')
    stamped['events'][0]['day_highlight']['_validated_row_signature'][1] = (
        '2026-09-18 15:30')
    assert not dh.collect_highlights(stamped, lambda _row: True, '2026-09-18')


def test_source_bound_exact_twin_survives_fallback_without_retargeting():
    parsed = _fallback_exact_twin()
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, [{'name': 'Alex'}], '2026-09-18')

    assert len(out['events']) == 1
    assert out['events'][0]['source_email_id'] == 'play'
    assert dh.collect_highlights(out, lambda _row: True, '2026-09-18')


def test_fallback_twin_uses_source_snapshot_when_display_detail_wins():
    parsed = _fallback_exact_twin(
        top_description='Bring friends and a picnic blanket.',
        bound_description='Bring friends.')
    out = oneshot_digest.finalize_one_brain_letter(
        parsed, [{'name': 'Alex'}], '2026-09-18')

    assert len(out['events']) == 1
    assert out['events'][0]['description'] == 'Bring friends and a picnic blanket.'
    selected = dh.collect_highlights(out, lambda _row: True, '2026-09-18')
    assert selected[0][1]['description'] == 'Bring friends.'
    assert out['events'][0]['description'] == (
        'Bring friends and a picnic blanket.')


def test_exact_action_fold_keeps_original_source_for_opening():
    tagged = _source_backed_row(
        'Respond to the Support: JG invite', kind='action',
        date='2026-09-25', tag={'category': 'deadline', 'as_of': '2026-09-25',
                                'confidence': 'high', 'evidence_quote': 'x'})
    tagged['description'] = 'old'
    tagged['day_highlight']['_validated_row_signature'] = dh._row_signature(
        tagged, 'deadline')
    other = _source_backed_row(
        'Respond to the Support: JG invite', kind='action',
        date='2026-09-25')
    other.update({'source_email_id': 'other', 'gmail_id': 'other',
                  'source_subject': 'Other source',
                  '_source_binding_ref': 'other',
                  'description': 'A longer unvalidated detail.'})
    out = oneshot_digest.finalize_one_brain_letter(
        {'events': [], 'action_items': [other, tagged]},
        [{'name': 'Alex'}], '2026-09-25')
    assert len(out['action_items']) == 1
    assert out['action_items'][0]['description'] == (
        'A longer unvalidated detail.')
    selected = dh.collect_highlights(
        out, lambda _row: True, '2026-09-25')
    assert selected[0][1]['description'] == 'old'


def test_validator_rejects_unbound_wrong_quote_or_id_and_accepts_attachment():
    row = {'title': 'Pickup change', 'date': '2026-09-18', 'child': 'Alex',
           'source_subject': 'Friday timetable', 'source_email_id': 'mail-1',
           '_source_binding_ref': 'bound-part', 'day_highlight': {
               'category': 'temporary_change', 'as_of': '2026-09-18',
               'confidence': 'high', 'evidence_quote': 'Dismissal: 1:00 PM'}}
    email = {'gmail_id': 'mail-1', 'subject': 'Friday timetable', 'body': '',
             'source_parts': [{'body': 'Dismissal: 1:00 PM'}]}
    parsed = {'events': [row], 'action_items': []}
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18')
    assert 'day_highlight' in row
    row.pop('_source_binding_ref')
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18')
    assert 'day_highlight' not in row
    row['_source_binding_ref'] = 'bound-part'
    row['day_highlight'] = {'category': 'temporary_change', 'as_of': '2026-09-18',
                            'confidence': 'high', 'evidence_quote': 'Not in this source'}
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18')
    assert 'day_highlight' not in row
    row['day_highlight'] = {'category': 'temporary_change', 'as_of': '2026-09-18',
                            'confidence': 'high', 'evidence_quote': 'Dismissal: 1:00 PM'}
    row['source_email_id'] = 'wrong-id'
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18')
    assert 'day_highlight' not in row


def test_json_roundtrip_and_description_repair_invalidate_tag():
    row = {'title': 'Play Club', 'date': '2026-09-18', 'child': 'Alex',
           'description': 'Central Park', 'gmail_id': 'm', 'source_email_id': 'm',
           'source_subject': 'Plans', 'day_highlight': {'category': 'one_time_event',
           'as_of': '2026-09-18', 'confidence': 'high'}}
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
    roundtrip = json.loads(json.dumps({'events': [row], 'action_items': []}))
    assert dh.collect_highlights(roundtrip, lambda _row: True, '2026-09-18')
    roundtrip['events'][0]['description'] = 'Changed location'
    assert not dh.collect_highlights(roundtrip, lambda _row: True, '2026-09-18')


def test_preview_diagnostics_counts_validated_and_dropped_tags_without_row_data():
    source = {'gmail_id': 'mail-1', 'source_mailbox_user_id': 'box-a',
              'subject': 'Friday plans',
              'body': 'Friday Play Club 3:30 PM at Central Park.'}

    def row(binding='bound'):
        return {'title': 'Friday Play Club', 'date': '2026-09-18',
                'time': '3:30 PM', 'child': 'Alex',
                'source_subject': 'Friday plans', 'source_email_id': 'mail-1',
                'source_mailbox_user_id': 'box-a',
                '_source_binding_ref': binding,
                'day_highlight': {'category': 'one_time_event',
                                  'as_of': '2026-09-18', 'confidence': 'high',
                                  'evidence_quote': 'Friday Play Club 3:30 PM'}}

    valid = {'events': [row()], 'action_items': []}
    dropped = {'events': [row(binding='')], 'action_items': []}
    with dh.preview_diagnostics() as collector:
        for parsed in (valid, dropped):
            dh.record_writer_raw(parsed)
            dh.record_normalized(parsed)
            dh.record_bound(parsed)
            dh.validate_parsed_highlights(parsed, [source], '2026-09-18',
                                          mailbox_user_id='box-a')
            oneshot_digest.finalize_one_brain_letter(
                parsed, [{'name': 'Alex'}], '2026-09-18')
        dh.collect_highlights(valid, lambda _row: True, '2026-09-18')
        dh.collect_highlights(dropped, lambda _row: True, '2026-09-18')
        dh.record_rendered_html('<!--dn-day-highlights-->')
        payload = dh.preview_diagnostics_payload(collector)

    assert payload['stages']['writer_raw_initial'] == {'tags': 2, 'invocations': 2}
    assert payload['stages']['writer_normalized_initial'] == {
        'tags': 2, 'invocations': 2}
    assert payload['stages']['post_binding_initial'] == {
        'tags': 2, 'invocations': 2}
    assert payload['stages']['post_validation'] == {'tags': 1, 'invocations': 2}
    assert payload['stages']['post_finalize'] == {'tags': 1, 'invocations': 2}
    assert payload['stages']['rendered_output'] == {'selected': 1, 'marker': 1}
    assert payload['rejections']['source_binding'] == 1
    serialized = json.dumps(payload, sort_keys=True)
    assert 'Friday Play Club' not in serialized
    assert 'mail-1' not in serialized
    assert 'box-a' not in serialized
    assert 'Central Park' not in serialized
    assert set(payload) == {'version', 'stages', 'rejections'}
    assert all(isinstance(value, int)
               for values in payload['stages'].values()
               for value in values.values())
    assert all(isinstance(value, int) for value in payload['rejections'].values())


def test_preview_diagnostics_are_context_local_and_inactive_by_default():
    before = {'events': [{'day_highlight': {'category': 'bad'}}],
              'action_items': []}
    # No collector means an ordinary scheduled path receives no diagnostic state.
    dh.record_writer_raw(before)
    assert dh._PREVIEW_DIAGNOSTICS.get() is None

    payloads = []

    def collect(tag_count):
        raw = {'events': [{'day_highlight': {}} for _ in range(tag_count)],
               'action_items': []}
        with dh.preview_diagnostics() as collector:
            dh.record_writer_raw(raw)
            payloads.append(dh.preview_diagnostics_payload(collector))

    threads = [threading.Thread(target=collect, args=(count,))
               for count in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(p['stages']['writer_raw_initial']['tags'] for p in payloads) == [1, 2]
    assert dh._PREVIEW_DIAGNOSTICS.get() is None


def test_preview_diagnostics_observe_raw_writer_tags_before_normalization(monkeypatch):
    """An unsupported writer tag is visible before normalization drops it."""
    import digest_controls_config
    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    raw = {'events': [{'title': 'Friday Play Club', 'date': '2026-09-18',
                       'day_highlight': {'category': 'unsupported'}}],
           'action_items': []}
    with dh.preview_diagnostics() as collector:
        parsed, _resp, _data = oneshot_digest._normalize_and_bind_sources(
            raw, [{'name': 'Alex'}], [], {'email': FOUNDER}, 'box-a',
            None, 'model', 'prompt', None, 'test', True)
        payload = dh.preview_diagnostics_payload(collector)

    assert parsed['events'][0].get('day_highlight') is None
    assert payload['stages']['writer_raw_initial'] == {'tags': 1, 'invocations': 1}
    assert payload['stages']['writer_normalized_initial'] == {
        'tags': 0, 'invocations': 1}
    assert payload['stages']['post_binding_initial'] == {}


def test_preview_diagnostics_are_a_true_noop_without_a_collector(monkeypatch):
    """Scheduled work never traverses diagnostic input or gains output fields."""
    class Explodes(dict):
        def get(self, *_args, **_kwargs):
            raise AssertionError('scheduled path must not inspect diagnostics')

    malformed = Explodes()
    dh.record_writer_raw(malformed)
    dh.record_normalized(malformed)
    dh.record_bound(malformed)
    dh.record_finalized(malformed)

    import digest_controls_config
    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    raw = {'events': [{'title': 'Friday Play Club', 'date': '2026-09-18'}],
           'action_items': []}
    ordinary, _resp, _data = oneshot_digest._normalize_and_bind_sources(
        raw, [{'name': 'Alex'}], [], {'email': FOUNDER}, 'box-a',
        None, 'model', 'prompt', None, 'test', True)
    with dh.preview_diagnostics() as collector:
        preview, _resp, _data = oneshot_digest._normalize_and_bind_sources(
            raw, [{'name': 'Alex'}], [], {'email': FOUNDER}, 'box-a',
            None, 'model', 'prompt', None, 'test', True)
        payload = dh.preview_diagnostics_payload(collector)

    assert json.dumps(preview, sort_keys=True) == json.dumps(ordinary, sort_keys=True)
    assert payload['stages']['writer_raw_initial']['invocations'] == 1


def test_preview_diagnostics_follow_real_binding_then_quote_rejection(monkeypatch):
    """The binding checkpoint precedes the validator's source-quote drop."""
    import digest_controls_config
    from oneshot_source_binding import build_registry

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: True)
    source = {'gmail_id': 'mail-1', 'source_mailbox_user_id': 'box-a',
              'sender': 'school@example.org', 'subject': 'Friday plans',
              'body': 'Friday Play Club Friday September 18 at 3:30 PM.'}
    entry = build_registry([source], FOUNDER, 'box-a').entries[0]
    raw = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': entry.source_ref,
        'events': [{'title': 'Friday Play Club', 'date': '2026-09-18',
                    'time': '3:30 PM', 'child': 'Alex',
                    'source_evidence': {'identity': 'Friday Play Club',
                                        'date': 'Friday September 18',
                                        'time': '3:30 PM'},
                    'day_highlight': {
                        'category': 'one_time_event', 'as_of': '2026-09-18',
                        'confidence': 'high', 'evidence_quote': 'not in source'}}],
        'action_items': []}]}
    with dh.preview_diagnostics() as collector:
        parsed, _resp, _data = oneshot_digest._normalize_and_bind_sources(
            raw, [{'name': 'Alex'}], [source], {'email': FOUNDER}, 'box-a',
            None, 'model', 'prompt', None, 'test', True)
        assert parsed['events'][0].get('_source_binding_ref')
        dh.validate_parsed_highlights(parsed, [source], '2026-09-18',
                                      mailbox_user_id='box-a')
        payload = dh.preview_diagnostics_payload(collector)

    assert 'day_highlight' not in parsed['events'][0]
    assert payload['stages']['post_binding_initial'] == {
        'tags': 1, 'invocations': 1}
    assert payload['stages']['post_validation'] == {'invocations': 1}
    assert payload['rejections']['source_quote'] == 1


def test_preview_diagnostics_marks_source_correction_semantic_change(monkeypatch):
    import digest_controls_config

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: True)
    original = {'events': [{'title': 'Original row', 'date': '2026-09-18',
                            'child': 'Alex', 'day_highlight': {
                                'category': 'one_time_event', 'as_of': '2026-09-18',
                                'confidence': 'high', 'evidence_quote': 'source'}}],
                'action_items': []}
    changed = {'events': [{'title': 'Changed row', 'date': '2026-09-18',
                           'child': 'Alex', 'day_highlight': {
                               'category': 'one_time_event', 'as_of': '2026-09-18',
                               'confidence': 'high', 'evidence_quote': 'source'}}],
               'action_items': []}
    monkeypatch.setattr(oneshot_digest, '_messages_create', lambda *_args, **_kwargs: object())
    monkeypatch.setattr(oneshot_digest, '_response_text', lambda *_args: '{}')
    monkeypatch.setattr(oneshot_digest, '_extract_json', lambda *_args: changed)
    monkeypatch.setattr(oneshot_digest, '_log_oneshot_call', lambda *_args, **_kwargs: None)
    with dh.preview_diagnostics() as collector:
        parsed, _resp, _data = oneshot_digest._normalize_and_bind_sources(
            original, [{'name': 'Alex'}], [], {'email': FOUNDER}, 'box-a',
            object(), 'model', 'prompt', object(), 'test', True)
        payload = dh.preview_diagnostics_payload(collector)

    assert parsed['events'][0]['title'] == 'Original row'
    assert payload['stages']['writer_raw_initial'] == {'tags': 1, 'invocations': 1}
    assert payload['stages']['writer_raw_correction'] == {'tags': 1, 'invocations': 1}
    assert payload['rejections']['source_correction_semantic_change'] == 1


def test_writer_prompt_requests_row_metadata_only_for_the_target_founder_day(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    target = oneshot_digest.build_oneshot_prompt(
        {'email': FOUNDER}, [{'name': 'Alex'}], [], '2026-09-18',
        one_brain_override=True)
    sunday = oneshot_digest.build_oneshot_prompt(
        {'email': FOUNDER}, [{'name': 'Alex'}], [], '2026-09-20',
        one_brain_override=True)

    assert 'day_highlight' in target
    assert 'daily routine' in target
    assert 'phase-in timetable, early dismissal, or temporary school hours is always' in target
    assert 'temporary_change, even when it occurs only once' in target
    assert 'day_highlight' in sunday


def test_normalization_preserves_grouped_row_metadata_for_later_source_binding():
    raw = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': 'osrc_test', 'events': [{
            'title': 'Friday Play Club', 'date': '2026-09-18', 'child': 'Alex',
            'source_evidence': {'identity': 'Play Club announcement',
                                'date': 'Friday September 18', 'time': ''},
            'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-18',
                              'confidence': 'high',
                              'evidence_quote': 'Friday Play Club is this Friday only.'},
        }], 'action_items': []}]}
    from oneshot_source_binding import expand_source_groups

    expanded = expand_source_groups(raw)
    parsed = oneshot_digest._normalize_parsed(
        expanded, [{'name': 'Alex'}], one_brain=True)

    assert parsed['events'][0]['day_highlight']['category'] == 'one_time_event'


def test_attachment_metadata_survives_real_source_binding_and_mailbox_scope():
    from oneshot_source_binding import build_registry, bind_parsed_rows, expand_source_groups
    emails = [{'gmail_id': 'mail-1', 'source_mailbox_user_id': 'box-a',
               'subject': 'Friday timetable', 'sender': 'school@example.org', 'body': '',
               'source_parts': [{'kind': 'pdf', 'body': 'Dismissal: 1:00 PM'}]}]
    child = next(entry for entry in build_registry(emails, FOUNDER, 'box-a').entries
                 if entry.parent_ref)
    raw = {'events': [], 'action_items': [], 'source_groups': [{'source_ref': child.source_ref,
           'events': [{'title': 'Pickup change', 'date': '2026-09-18', 'child': 'Alex',
           'source_evidence': {'identity': 'Dismissal 1:00 PM', 'date': 'Dismissal 1:00 PM'},
           'day_highlight': {'category': 'temporary_change', 'as_of': '2026-09-18',
           'confidence': 'high', 'evidence_quote': 'Dismissal: 1:00 PM'}}], 'action_items': []}]}
    parsed = oneshot_digest._normalize_parsed(expand_source_groups(raw), [{'name': 'Alex'}], one_brain=True)
    bind_parsed_rows(parsed, build_registry(emails, FOUNDER, 'box-a'), require_groups=True)
    dh.validate_parsed_highlights(parsed, emails, '2026-09-18')
    assert parsed['events'][0]['day_highlight']['_source_gmail_id'] == 'mail-1'


def test_binder_default_mailbox_validates_blank_source_but_rejects_wrong_one():
    email = {'gmail_id': 'mail-1', 'subject': 'Friday timetable',
             'body': 'Dismissal: 1:00 PM'}
    from oneshot_source_binding import build_registry, bind_parsed_rows
    registry = build_registry([email], FOUNDER, 'box-a')
    entry = registry.entries[0]
    parsed = {'events': [{'title': 'Pickup change', 'date': '2026-09-18',
        'child': 'Alex', 'source_kind': 'email', 'source_ref': entry.source_ref,
        '_source_grouped_input': True, 'source_evidence': {
            'identity': 'Dismissal 1:00 PM', 'date': 'Dismissal 1:00 PM'},
        'day_highlight': {'category': 'temporary_change', 'as_of': '2026-09-18',
        'confidence': 'high', 'evidence_quote': 'Dismissal: 1:00 PM'}}], 'action_items': []}
    bind_parsed_rows(parsed, registry, require_groups=True)
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18', mailbox_user_id='box-a')
    assert 'day_highlight' in parsed['events'][0]
    parsed['events'][0]['day_highlight'] = {'category': 'temporary_change',
        'as_of': '2026-09-18', 'confidence': 'high', 'evidence_quote': 'Dismissal: 1:00 PM'}
    parsed['events'][0]['source_mailbox_user_id'] = 'wrong-box'
    dh.validate_parsed_highlights(parsed, [email], '2026-09-18', mailbox_user_id='box-a')
    assert 'day_highlight' not in parsed['events'][0]


def test_active_opening_keeps_normal_rows_and_plain_text_in_sync(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    row = {'title': 'Friday Play Club', 'date': '2026-09-18', 'time': '3:30 PM', 'end_time': '5:00 PM', 'description': 'Central Park green space',
           'child': 'Alex', 'source_subject': 'Friday plans', 'gmail_id': 'play',
           'day_highlight': {'category': 'one_time_event', 'as_of': '2026-09-18',
                             'confidence': 'high', 'evidence_quote': 'x'}}
    row['day_highlight']['_source_gmail_id'] = 'play'
    row['day_highlight']['_source_subject'] = 'Friday plans'
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
    parsed = {'_one_brain_two_layer': True, 'events': [row], 'action_items': []}
    sender = DigestSender(None, 'https://dailynest.io', None, 'u1')
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._cached_user_email = FOUNDER
    sender._v2_local_now_cache = FRIDAY
    monkeypatch.setattr(sender, '_classroom_opening_parts',
                        lambda _parsed: {'html': '<div>CLASSROOM FRAGMENT</div>',
                                         'text': 'CLASSROOM FRAGMENT'})

    html = sender._generate_html_v2(parsed, 1)
    text = sender._generate_text_one_brain(parsed)

    assert 'Before you head out' in html
    assert 'BEFORE YOU HEAD OUT.' in text
    assert html.count('Friday Play Club') >= 2
    assert text.count('Friday Play Club') == 2
    assert '3:30 PM to 5:00 PM' in html and 'Central Park green space' in text
    assert html.index('Before you head out') < html.index('CLASSROOM FRAGMENT')
    assert text.index('BEFORE YOU HEAD OUT.') < text.index('CLASSROOM FRAGMENT')
    assert sender._v2_rendered_op_row_count == 1


def test_opening_heading_uses_the_recipient_slot_not_overnight_render_clock():
    class _Db:
        def __init__(self, slot): self.slot = slot
        def get_user(self, _user_id): return {'digest_time': self.slot}
    for slot, expected in [('11:59', 'Before you head out'), ('12:00', 'Worth knowing'),
                           ('18:00', 'Worth knowing')]:
        sender = DigestSender(None, 'https://dailynest.io', _Db(slot), 'u1')
        sender._v2_local_now_cache = datetime(2026, 9, 17, 22, 0)
        assert sender._one_brain_day_highlights_heading() == expected


def test_sunday_opening_uses_morning_and_noon_headings(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    parsed = {'events': [_source_backed_row('Sunday event', date='2026-09-20')],
              'action_items': []}
    for slot, expected in [('08:00', 'Before you head out'),
                           ('12:00', 'Worth knowing')]:
        class _Db:
            def get_user(self, _user_id):
                return {'digest_time': slot}
        sender = DigestSender(None, 'https://dailynest.io', _Db(), 'u1')
        sender._cached_user_email = FOUNDER
        sender._v2_local_now_cache = SUNDAY
        html = sender._one_brain_day_highlights_html(parsed)
        assert expected in html


def test_opening_does_not_relabel_unknown_child_as_family(monkeypatch):
    monkeypatch.setenv('DAY_HIGHLIGHTS_ENABLED', '1')
    row = {'title': 'Pickup change', 'date': '2026-09-18', 'child': 'Unknown',
           'gmail_id': 'm', 'source_email_id': 'm', 'source_subject': 'School',
           'day_highlight': {'category': 'temporary_change', 'as_of': '2026-09-18',
                             'confidence': 'high', '_source_gmail_id': 'm',
                             '_source_subject': 'School'}}
    row['day_highlight']['_validated_row_signature'] = dh._row_signature(row, 'date')
    sender = DigestSender(None, 'https://dailynest.io', None, 'u1')
    sender._cached_user_email, sender._v2_local_now_cache = FOUNDER, FRIDAY
    html = sender._one_brain_day_highlights_html({'events': [row], 'action_items': []})
    assert 'Pickup change' in html
    assert 'Family' not in html
