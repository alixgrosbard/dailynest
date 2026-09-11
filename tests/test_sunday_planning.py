"""Founder-only Sunday planning trial built from the one-brain rows."""
import html as html_lib
import json
import os
import sys
import types
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sunday_planning as sp
import oneshot_digest
from digest_sender import DigestSender


FOUNDER = 'alixgrosbard@gmail.com'
SUNDAY = datetime(2026, 9, 13, 7, 0)
MONDAY = datetime(2026, 9, 14, 7, 0)


def _sender(email=FOUNDER):
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email
    sender._v2_local_now_cache = SUNDAY
    return sender


def _note(category, text, quote, needed_by='2026-09-18',
          as_of='2026-09-13'):
    return {
        'category': category,
        'text': text,
        'needed_by': needed_by,
        'as_of': as_of,
        'evidence_quote': quote,
    }


def _receipt(identity="Alex's Ramapo camp registration",
             evidence="Alex's Ramapo camp registration was successfully completed.", status='confirmed',
             subject='Ramapo registration confirmation', source_num=1):
    return {
        'status': status,
        'identity_quote': identity,
        'evidence_quote': evidence,
        'source_subject': subject,
        'source_email_num': source_num,
    }


def _letter():
    rows = [
        ('School closed', '2026-09-14', 'different',
         'School is closed Monday.', 'School will be closed on Monday'),
        ('Picture day', '2026-09-15', 'ready',
         'Set out the blue uniform.', 'Students should wear the blue uniform'),
        ('Family curriculum night', '2026-09-16', 'coordinate',
         'A parent needs to attend.', 'A parent is required to attend'),
        ('Field trip', '2026-09-18', 'easier',
         'Return the form by Thursday.', 'Return the form by Thursday'),
        ('October festival', '2026-10-03', None, None, None),
        ('Sunday swim', '2026-09-13', None, None, None),
    ]
    events = []
    emails = []
    for idx, (title, day, category, text, quote) in enumerate(rows, 1):
        subject = f'Update {idx}: {title}'
        row = {
            'title': title, 'date': day, 'child': 'Alex',
            'source_subject': subject, 'source_email_num': idx,
            'gmail_id': f'model-made-{idx}',
        }
        if category:
            row['sunday_planning'] = _note(category, text, quote)
        events.append(row)
        emails.append({
            'gmail_id': f'real-{idx}', 'subject': subject,
            'body': f'Hello. {quote or title}. Thank you.',
        })
    parsed = {
        '_one_brain_two_layer': True,
        'summary': '', 'events': events,
        'action_items': [
            {'task': 'Pack lunch', 'deadline': '2026-09-17',
             'child': 'Alex', 'source_subject': 'Lunch note'},
            {'task': 'Undated to-do', 'deadline': None, 'child': 'Alex'},
        ],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
    }
    return parsed, emails


def _enable(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.setenv('SUNDAY_PLANNING', '1')
    monkeypatch.delenv('SUNDAY_WEEK_VIEW_ACCOUNTS', raising=False)
    monkeypatch.delenv('SUNDAY_PLANNING_ACCOUNTS', raising=False)


def test_gate_requires_both_flags_founder_and_sunday(monkeypatch):
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    assert sp.enabled_for(FOUNDER, SUNDAY) is False
    monkeypatch.setenv('SUNDAY_PLANNING', '1')
    assert sp.enabled_for(FOUNDER, SUNDAY) is True
    assert sp.enabled_for(FOUNDER, MONDAY) is False
    assert sp.enabled_for('other@example.com', SUNDAY) is False
    monkeypatch.setenv('SUNDAY_PLANNING_ACCOUNTS', 'other@example.com')
    assert sp.enabled_for(FOUNDER, SUNDAY) is False


def test_validator_keeps_supported_current_notes_and_binds_real_source():
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    notes = [row['sunday_planning'] for row in parsed['events'][:4]]
    assert [note['category'] for note in notes] == [
        'different', 'ready', 'coordinate', 'easier']
    assert [note['_source_gmail_id'] for note in notes] == [
        'real-1', 'real-2', 'real-3', 'real-4']
    assert notes[0]['_source_subject'] == 'Update 1: School closed'


def test_validator_drops_only_bad_notes_and_never_their_rows():
    bad = [
        _note('ask', 'Ask your kid about art.', 'real words'),
        _note('ready', '', 'real words'),
        _note('ready', 'Pack it.', 'words that are not present'),
        _note('ready', 'Old note.', 'real words', as_of='2026-09-06'),
        _note('ready', 'Past note.', 'real words', needed_by='2026-09-12'),
        _note('ready', 'Too late.', 'real words', needed_by='2026-09-21'),
        _note('ready', 'Open https://example.com now.', 'real words'),
        _note('ready', 'Open forms.school now.', 'real words'),
        'not a dict',
    ]
    parsed = {'events': [], 'action_items': []}
    emails = []
    for idx, note in enumerate(bad, 1):
        parsed['events'].append({
            'title': f'Keep row {idx}', 'date': '2026-09-15',
            'source_subject': f'Source {idx}', 'source_email_num': idx,
            'sunday_planning': note,
        })
        emails.append({
            'gmail_id': f'g{idx}', 'subject': f'Source {idx}',
            'body': 'These are real words from the source.',
        })
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    assert [row['title'] for row in parsed['events']] == [
        f'Keep row {idx}' for idx in range(1, 10)]
    assert all('sunday_planning' not in row for row in parsed['events'])


def test_validator_uses_subject_proof_not_a_chunk_local_index():
    parsed = {'events': [{
        'title': 'Picture day', 'date': '2026-09-15',
        'source_subject': 'The real school note', 'source_email_num': 1,
        'sunday_planning': _note(
            'ready', 'Wear blue.', 'wear blue on picture day'),
    }], 'action_items': []}
    emails = [
        {'gmail_id': 'wrong', 'subject': 'Different email',
         'body': 'wear blue on picture day'},
        {'gmail_id': 'right', 'subject': 'The real school note',
         'body': 'Please wear blue on picture day.'},
    ]
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    assert parsed['events'][0]['sunday_planning']['_source_gmail_id'] == 'right'


def test_active_sunday_regroups_every_original_row_once(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    sender = _sender()
    html = sender._generate_html_v2(parsed, 6)
    text = sender._generate_text_one_brain(parsed)
    assert 'YOUR WEEK AHEAD.' in text
    assert 'Your week ahead.' in html
    assert '<!--dn-week-view-->' not in html
    for title in ('School closed', 'Picture day', 'Family curriculum night',
                  'Field trip', 'October festival', 'Sunday swim',
                  'Pack lunch', 'Undated to-do'):
        assert sum(title in row for row in sender._v2_rendered_op_rows) == 1
        assert text.count(title) == 1
    assert 'No items found for this day' in html
    assert 'No items found for this day' in text
    assert 'Monday, September 14' not in html
    assert html.index('Sunday swim') < html.index('School closed')
    assert html.index('Field trip') < html.index('October festival')
    assert html.index('October festival') < html.index('Undated to-do')


def test_active_sunday_uses_week_ahead_subject_only_inside_gate(monkeypatch):
    parsed, _emails = _letter()
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    baseline = _sender()._generate_subject(parsed)
    _enable(monkeypatch)
    assert _sender()._generate_subject(parsed).startswith('The week ahead, ')
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    assert _sender()._generate_subject(parsed) == baseline


def test_overview_has_all_categories_html_text_and_verified_links(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    sender = _sender()
    html = sender._generate_html_v2(parsed, 6)
    text = sender._generate_text_one_brain(parsed)
    expected = [
        "What's different this week", 'Get these ready',
        'Worth coordinating', 'Do this now to make later easier']
    for heading in expected:
        assert heading in html_lib.unescape(html)
        assert heading.upper() in text
    assert 'Ask your kid about' not in html
    assert 'model-made-' not in html
    assert 'subject%3A%28Update%201%3A%20School%20closed%29' in html
    assert 'See email:' in text


def test_hidden_completed_and_stale_notes_do_not_reach_overview(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    parsed['events'][0]['dismissed_at'] = '2026-09-12'
    parsed['events'][1]['status'] = 'completed'
    parsed['events'][2]['sunday_planning']['as_of'] = '2026-09-06'
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    sender = _sender()
    html = sender._generate_html_v2(parsed, 6)
    assert 'School is closed Monday.' not in html
    assert 'Set out the blue uniform.' not in html
    assert 'A parent needs to attend.' not in html
    assert 'Return the form by Thursday.' in html


def test_new_switch_is_byte_identical_when_off_weekday_or_other_account(
        monkeypatch):
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    old = _sender()._generate_html_v2(parsed, 6)
    other_baseline = _sender('other@example.com')._generate_html_v2(parsed, 6)
    monkeypatch.setenv('SUNDAY_PLANNING', '1')
    assert _sender('other@example.com')._generate_html_v2(
        parsed, 6) == other_baseline
    active = _sender()
    active._v2_local_now_cache = MONDAY
    with_switch = active._generate_html_v2(parsed, 6)
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    baseline = _sender()
    baseline._v2_local_now_cache = MONDAY
    assert with_switch == baseline._generate_html_v2(parsed, 6)
    assert old == _sender()._generate_html_v2(parsed, 6)


def test_regroup_keeps_the_existing_row_markup_and_controls(monkeypatch):
    parsed, emails = _letter()
    parsed['events'][0]['gmail_id'] = 'real-1'
    parsed['action_items'][0].update({
        'gmail_id': 'real-action', '_done_url': 'https://dailynest.io/done/x'})
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    ordinary = _sender()
    ordinary._generate_html_v2(parsed, 6)
    ordinary_rows = list(ordinary._v2_rendered_op_rows)
    _enable(monkeypatch)
    planned = _sender()
    html = planned._generate_html_v2(parsed, 6)
    assert sorted(planned._v2_rendered_op_rows) == sorted(ordinary_rows)
    assert '+ Calendar' in html
    assert 'See email' in html
    assert 'Hide' in html
    assert 'Did it' in html


class _FakeResponse:
    def __init__(self, payload):
        self.content = [types.SimpleNamespace(type='text', text=json.dumps(payload))]
        self.usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)


class _FakeClient:
    def __init__(self, payload):
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                return _FakeResponse(payload)

        self.messages = _Messages()


class APITimeoutError(Exception):
    pass


class _TimeoutThenPayloadClient(_FakeClient):
    def __init__(self, payload):
        super().__init__(payload)
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                if len(outer.calls) == 1:
                    raise APITimeoutError('timeout')
                return _FakeResponse(payload)

        self.messages = _Messages()


def test_one_brain_call_normalizes_and_validates_note_against_its_input(
        monkeypatch):
    _enable(monkeypatch)
    email = {
        'gmail_id': 'real-source', 'sender': 'school@example.org',
        'subject': 'Picture day details', 'date': '2026-09-11',
        'received_at': '2026-09-11T15:00:00-04:00',
        'body': ('Students should wear the blue uniform for picture day. '
                 "Alex's picture day form was successfully submitted."),
    }
    payload = {
        'summary': '',
        'events': [{
            'title': 'Picture day', 'date': '2026-09-15', 'time': '',
            'child': 'Alex', 'location': '', 'description': '',
            'source_subject': 'Picture day details', 'source_email_num': 1,
            'source_quote': 'wear the blue uniform',
            'layer': 'must_know',
            'sunday_planning': _note(
                'ready', 'Set out the blue uniform.',
                'wear the blue uniform'),
        }],
        'action_items': [],
        'already_handled': [_receipt(
            identity="Alex's picture day form",
            evidence="Alex's picture day form was successfully submitted.",
            subject='Picture day details')],
    }
    client = _FakeClient(payload)
    parsed, _response, _data, used_lean = oneshot_digest._brief_daily(
        {'email': FOUNDER, 'display_name': 'Pat'}, [{'name': 'Alex'}],
        [email], '2026-09-13', client, 'claude-sonnet-4-6', 'u1', '',
        'test.sunday', one_brain=True)
    assert len(client.calls) == 1
    assert used_lean is False
    note = parsed['events'][0]['sunday_planning']
    assert note['_source_gmail_id'] == 'real-source'
    assert note['_source_subject'] == 'Picture day details'
    assert parsed['already_handled'][0]['_source_gmail_id'] == 'real-source'


def test_lean_retry_binds_receipt_only_to_the_lean_writer_source(monkeypatch):
    _enable(monkeypatch)
    email = {
        'gmail_id': 'real-source', 'sender': 'camp@example.org',
        'subject': 'Ramapo registration confirmation',
        'received_at': '2026-09-12T12:00:00-04:00',
        'date': '2026-09-12',
        'body': ("You have reserved your spot for Alex's ONE MORE DAY OF CAMP "
                 'registration. ' + ('Details. ' * 180)),
    }
    payload = {'summary': '', 'events': [], 'action_items': [],
               'already_handled': [_receipt(
                   identity="Alex's ONE MORE DAY OF CAMP registration",
                   evidence=("You have reserved your spot for Alex's ONE MORE "
                             'DAY OF CAMP registration.'))]}
    client = _TimeoutThenPayloadClient(payload)

    parsed, _response, _data, used_lean = oneshot_digest._brief_daily(
        {'email': FOUNDER, 'display_name': 'Pat',
         'timezone': 'America/New_York'}, [{'name': 'Alex'}],
        [email], '2026-09-13', client, 'claude-sonnet-4-6', 'u1', '',
        'test.sunday', one_brain=True)

    assert used_lean is True
    assert len(client.calls) == 2
    assert parsed['already_handled'][0]['_source_gmail_id'] == 'real-source'
    assert parsed['_already_handled_coverage']['reason'] == 'lean_writer_input'
    assert sp.collect_already_handled(parsed) == []


def test_validator_keeps_recent_explicit_confirmation_as_server_bound_receipt():
    forged = _receipt()
    forged.update({'_source_gmail_id': 'model-forged',
                   'url': 'https://model-made.example'})
    parsed = {'events': [], 'action_items': [],
              'already_handled': [forged]}
    emails = [{
        'gmail_id': 'real-confirmation',
        'subject': 'Ramapo registration confirmation',
        'received_at': '2026-09-11T15:30:00-04:00',
        'body': "Alex's Ramapo camp registration was successfully completed.",
    }]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == [{
        'status': 'confirmed',
        'identity_quote': "Alex's Ramapo camp registration",
        'evidence_quote': "Alex's Ramapo camp registration was successfully completed.",
        '_source_gmail_id': 'real-confirmation',
        '_source_subject': 'Ramapo registration confirmation',
        '_source_day': '2026-09-11',
        '_source_received_at': '2026-09-11T19:30:00+00:00',
    }]


def test_validator_rejects_unproven_stale_future_generic_and_payment_receipts():
    records = [
        _receipt(status='unknown'),
        _receipt(status='confirmed', source_num=2,
                 subject='Old confirmation'),
        _receipt(status='confirmed', source_num=3,
                 subject='Future confirmation'),
        _receipt(status='confirmed', source_num=4,
                 subject='Missing date'),
        _receipt(identity='Your registration', source_num=5,
                 subject='Generic confirmation'),
        _receipt(evidence='Payment received', source_num=6,
                 subject='Payment receipt'),
        _receipt(identity='Alex registration https://made-up.example',
                 source_num=7, subject='URL record'),
        _receipt(identity="Jamie's Ramapo camp registration", source_num=8,
                 subject='Wrong child'),
    ]
    emails = [
        {'gmail_id': 'unknown', 'subject': 'Ramapo registration confirmation',
         'received_at': '2026-09-11T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'old', 'subject': 'Old confirmation',
         'received_at': '2026-09-06T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'future', 'subject': 'Future confirmation',
         'received_at': '2026-09-14T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'missing', 'subject': 'Missing date',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'generic', 'subject': 'Generic confirmation',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': 'Your registration was successfully completed.'},
        {'gmail_id': 'payment', 'subject': 'Payment receipt',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration payment was received."},
        {'gmail_id': 'url', 'subject': 'URL record',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': ('Alex registration https://made-up.example was '
                  'successfully completed.')},
        {'gmail_id': 'wrong-child', 'subject': 'Wrong child',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': "Jamie's Ramapo camp registration was successfully completed."},
    ]
    parsed = {'events': [], 'action_items': [], 'already_handled': records}

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == []


def test_only_confirmed_receipts_render_and_newer_reversal_wins():
    parsed = {
        'events': [], 'action_items': [],
        'already_handled': [
            _receipt(),
            _receipt(status='pending', subject='Ramapo status update',
                     source_num=2,
                     evidence="Alex's Ramapo camp registration is pending."),
            _receipt(status='canceled', subject='Ramapo cancellation',
                     source_num=3,
                     evidence="Alex's Ramapo camp registration has been canceled."),
        ],
    }
    emails = [
        {'gmail_id': 'confirmed', 'subject': 'Ramapo registration confirmation',
         'received_at': '2026-09-10T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'pending', 'subject': 'Ramapo status update',
         'received_at': '2026-09-11T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration is pending."},
        {'gmail_id': 'canceled', 'subject': 'Ramapo cancellation',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration has been canceled."},
    ]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert [r['status'] for r in parsed['already_handled']] == ['canceled']
    assert sp.collect_already_handled(parsed) == []


def test_confirmation_words_for_another_child_cannot_certify_identity():
    parsed = {'events': [], 'action_items': [], 'already_handled': [
        _receipt(identity="Alex's Chess club registration",
                 evidence=("Alex's Chess club registration was successfully "
                           'completed.')),
    ]}
    emails = [{
        'gmail_id': 'mixed-status',
        'subject': 'Ramapo registration confirmation',
        'received_at': '2026-09-12T12:00:00-04:00',
        'body': ("Alex's Chess club registration is pending. "
                 "Jamie's Ramapo camp registration was successfully completed."),
    }]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == []


def test_wrong_child_inside_identity_and_request_to_finish_are_rejected():
    parsed = {'events': [], 'action_items': [], 'already_handled': [
        _receipt(identity='Registration for Jamie at Ramapo camp',
                 subject='Wrong child', source_num=1),
        _receipt(identity="Alex's Ramapo camp registration",
                 evidence=("To get Alex's Ramapo camp registration confirmed, "
                           'submit the form.'),
                 subject='Action required', source_num=2),
    ]}
    emails = [
        {'gmail_id': 'wrong-child', 'subject': 'Wrong child',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': ('Registration for Jamie at Ramapo camp was successfully '
                  'completed.')},
        {'gmail_id': 'still-open', 'subject': 'Action required',
         'received_at': '2026-09-12T13:00:00-04:00',
         'body': ("To get Alex's Ramapo camp registration confirmed, submit "
                  'the form.')},
    ]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == []


def test_cropped_confirmation_cannot_hide_question_negation_or_reversal():
    bodies = [
        'Alex registration confirmed? Not yet.',
        'Alex registration confirmed, then canceled this morning.',
        'Is Alex registration confirmed? Contact us to check.',
    ]
    parsed = {'events': [], 'action_items': [], 'already_handled': [
        _receipt(identity='Alex registration',
                 evidence='Alex registration confirmed',
                 subject=f'Status {index}', source_num=index)
        for index in range(1, 4)
    ]}
    emails = [
        {'gmail_id': f'status-{index}', 'subject': f'Status {index}',
         'received_at': f'2026-09-12T1{index}:00:00-04:00', 'body': body}
        for index, body in enumerate(bodies, 1)
    ]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == []


def test_union_preserves_receipts_and_cross_chunk_reversal():
    confirmed = _receipt()
    confirmed.update({'_source_gmail_id': 'confirmed',
                      '_source_subject': 'Ramapo registration confirmation',
                      '_source_day': '2026-09-10',
                      '_source_received_at': '2026-09-10T12:00:00-04:00'})
    canceled = _receipt(status='canceled', subject='Ramapo cancellation',
                        evidence=("Alex's Ramapo camp registration has been "
                                  'canceled.'))
    canceled.update({'_source_gmail_id': 'canceled',
                     '_source_subject': 'Ramapo cancellation',
                     '_source_day': '2026-09-12',
                     '_source_received_at': '2026-09-12T12:00:00-04:00'})
    chunks = [
        {'summary': '', 'events': [], 'action_items': [],
         'already_handled': [confirmed]},
        {'summary': '', 'events': [], 'action_items': [],
         'already_handled': [canceled]},
    ]

    combined = oneshot_digest._union_parsed(
        chunks, one_brain=True, children=[{'name': 'Alex'}],
        today_iso='2026-09-13')

    assert [r['status'] for r in combined['already_handled']] == ['canceled']


def test_union_preserves_most_restrictive_receipt_coverage():
    chunks = [
        {'summary': '', 'events': [], 'action_items': [],
         'already_handled': [], '_already_handled_coverage': {
             'status': 'bounded', 'reason': 'candidate_query', 'cap': 30}},
        {'summary': '', 'events': [], 'action_items': [],
         'already_handled': [], '_already_handled_coverage': {
             'status': 'unverified', 'reason': 'writer_chunk_partial',
             'cap': 1}},
    ]

    combined = oneshot_digest._union_parsed(
        chunks, one_brain=True, children=[{'name': 'Alex'}],
        today_iso='2026-09-13')

    assert combined['_already_handled_coverage'] == {
        'status': 'unverified', 'reason': 'writer_chunk_partial', 'cap': 1}


def test_newer_qualified_reversal_suppresses_less_specific_success():
    confirmed = _receipt(
        identity='ONE MORE DAY OF CAMP',
        evidence='You have reserved your spot for ONE MORE DAY OF CAMP.')
    confirmed.update({'_source_gmail_id': 'confirmed',
                      '_source_subject': 'Camp confirmation',
                      '_source_day': '2026-09-12',
                      '_source_received_at': '2026-09-12T15:00:00+00:00'})
    canceled = _receipt(
        identity='Ramapo ONE MORE DAY OF CAMP October 4', status='canceled',
        evidence=('Ramapo ONE MORE DAY OF CAMP October 4 has been canceled.'),
        subject='Camp cancellation')
    canceled.update({'_source_gmail_id': 'canceled',
                     '_source_subject': 'Camp cancellation',
                     '_source_day': '2026-09-12',
                     '_source_received_at': '2026-09-12T18:00:00+00:00'})
    parsed = {'already_handled': [confirmed, canceled]}

    sp.finalize_receipts(parsed)

    assert parsed['already_handled'] == [canceled]


def test_equal_source_timestamp_reversal_wins_in_either_model_order():
    confirmed = _receipt()
    confirmed.update({'_source_gmail_id': 'same-source',
                      '_source_subject': 'Registration update',
                      '_source_day': '2026-09-12',
                      '_source_received_at': '2026-09-12T16:00:00+00:00'})
    canceled = _receipt(
        status='canceled',
        evidence="Alex's Ramapo camp registration has been canceled.")
    canceled.update({'_source_gmail_id': 'same-source',
                     '_source_subject': 'Registration update',
                     '_source_day': '2026-09-12',
                     '_source_received_at': '2026-09-12T16:00:00+00:00'})

    for records in ([canceled, confirmed], [confirmed, canceled]):
        parsed = {'already_handled': list(records)}
        sp.finalize_receipts(parsed)
        assert parsed['already_handled'] == [canceled]


def test_active_sunday_renders_already_handled_without_removing_event(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    parsed['events'][5]['recurrence'] = 'weekly'
    parsed['already_handled'] = [_receipt()]
    emails.append({
        'gmail_id': 'receipt-source',
        'subject': 'Ramapo registration confirmation',
        'received_at': '2026-09-12T12:00:00-04:00',
        'body': "Alex's Ramapo camp registration was successfully completed.",
    })
    parsed['already_handled'][0]['source_email_num'] = len(emails)
    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])
    sender = _sender()

    html = sender._generate_html_v2(parsed, len(emails))
    text = sender._generate_text_one_brain(parsed)

    assert 'Already handled' in html_lib.unescape(html)
    assert 'ALREADY HANDLED' in text
    assert "Alex's Ramapo camp registration" in html_lib.unescape(html)
    assert 'successfully completed' in html
    assert html_lib.unescape(html).count(
        "Alex's Ramapo camp registration") == 1
    assert 'School closed' in html
    assert html.count('School closed') == 1
    assert parsed['events'][5]['recurrence'] == 'weekly'


def test_receipt_display_strips_source_markdown_without_changing_proof():
    record = _receipt(
        identity='ONE MORE DAY OF CAMP',
        evidence=('You have reserved your spot for ONE MORE DAY OF CAMP '
                  '**Sunday, October 4th**.'))
    record.update({'_source_gmail_id': 'source', '_source_subject': 'Confirmed',
                   '_source_received_at': '2026-09-12T16:00:00+00:00'})

    html = sp.render_already_handled_html([record], lambda _record: '')
    text = sp.render_already_handled_text([record], lambda _record: '')

    assert '**' not in html
    assert '**' not in '\n'.join(text)
    assert 'Sunday, October 4th' in html
    assert '**Sunday, October 4th**' in record['evidence_quote']


def test_receipt_normalization_does_not_turn_into_state_update_or_row():
    payload = {'summary': '', 'events': [], 'action_items': [],
               'already_handled': [_receipt()]}

    parsed = oneshot_digest._normalize_parsed(
        payload, [{'name': 'Alex'}], one_brain=True)

    assert parsed['events'] == []
    assert parsed['action_items'] == []
    assert parsed['_state_updates'] == []
    assert len(parsed['already_handled']) == 1


def test_sunday_confirmation_supplement_keeps_regular_window_and_marks_cap(
        monkeypatch):
    regular = [{'gmail_id': 'regular', 'subject': 'Weekly schedule'}]
    fetched = [
        {'gmail_id': f'social-{index}', 'subject': f'Confirmation {index}',
         'received_at': f'2026-09-{12 - (index // 10):02d}T12:00:00-04:00'}
        for index in range(31)
    ]
    seen = {}

    def fake_fetch(user_id, days, **kwargs):
        seen.update({'user_id': user_id, 'days': days, **kwargs})
        return fetched

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fake_fetch)

    merged, coverage = oneshot_digest._supplement_sunday_handled_sources(
        'u1', FOUNDER, '2026-09-13', regular)

    assert merged[0] is regular[0]
    assert len(merged) == 31
    assert seen['days'] == 7
    assert seen['allow_social'] is True
    assert 'registration' in seen['extra_query'].lower()
    assert coverage == {'status': 'unverified', 'reason': 'supplement_cap',
                        'cap': 30,
                        'safe_since': '2026-09-10T16:00:00+00:00'}


def test_sunday_confirmation_supplement_failure_preserves_regular_window(
        monkeypatch):
    regular = [{'gmail_id': 'regular', 'subject': 'Weekly schedule'}]

    def fail_fetch(*_args, **_kwargs):
        raise RuntimeError('gmail unavailable')

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fail_fetch)

    merged, coverage = oneshot_digest._supplement_sunday_handled_sources(
        'u1', FOUNDER, '2026-09-13', regular)

    assert merged == regular
    assert coverage == {'status': 'unverified', 'reason': 'gather_failed',
                        'cap': 30}


def test_unverified_coverage_suppresses_only_receipt_section():
    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'confirmed',
                    '_source_subject': 'Ramapo registration confirmation',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})
    parsed = {'events': [{'title': 'Keep regular event'}],
              'action_items': [], 'already_handled': [receipt],
              '_already_handled_coverage': {
                  'status': 'unverified', 'reason': 'gather_failed', 'cap': 30}}

    assert sp.collect_already_handled(parsed) == []
    assert parsed['events'][0]['title'] == 'Keep regular event'


def test_partial_coverage_renders_only_receipts_newer_than_safe_watermark():
    older = _receipt(
        identity="Alex's Older camp registration",
        evidence="Alex's Older camp registration was successfully completed.")
    older.update({'_source_gmail_id': 'older', '_source_subject': 'Older',
                  '_source_day': '2026-09-09',
                  '_source_received_at': '2026-09-09T16:00:00+00:00'})
    newer = _receipt(
        identity="Alex's Newer camp registration",
        evidence="Alex's Newer camp registration was successfully completed.")
    newer.update({'_source_gmail_id': 'newer', '_source_subject': 'Newer',
                  '_source_day': '2026-09-12',
                  '_source_received_at': '2026-09-12T16:00:00+00:00'})
    parsed = {'already_handled': [older, newer],
              '_already_handled_coverage': {
                  'status': 'unverified', 'reason': 'supplement_cap', 'cap': 30,
                  'safe_since': '2026-09-10T16:00:00+00:00'}}

    assert sp.collect_already_handled(parsed) == [newer]


def test_persisting_receipt_only_payload_makes_no_database_write():
    class NoWrites:
        pass

    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'confirmed',
                    '_source_subject': 'Ramapo registration confirmation',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})
    parsed = {'events': [], 'action_items': [], 'already_handled': [receipt]}

    result = oneshot_digest.persist_one_brain_letter(
        NoWrites(), 'u1', parsed, 'https://dailynest.io')

    assert result['already_handled'] == [receipt]


def test_collect_rechecks_date_and_empty_letter_does_not_grow_weekdays():
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    assert sp.collect_notes(parsed, lambda _row: True, datetime(2026, 9, 20)) == []
    assert sp.group_sections(
        {'events': [], 'action_items': []}, SUNDAY.date(),
        lambda _row: True) == []
    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'old', '_source_subject': 'Old',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})
    assert sp.collect_already_handled(
        {'already_handled': [receipt]}, datetime(2026, 9, 20)) == []


def test_local_fixture_renderer_labels_artifact_and_never_sends(tmp_path):
    from scripts.sunday_planning_fixture import render_fixture
    output = tmp_path / 'sunday-planning.html'
    render_fixture(output)
    html = Path(output).read_text()
    assert 'Illustrative local preview' in html
    assert '<!--dn-sunday-planning-->' in html
    assert "What's different this week" in html_lib.unescape(html)
    assert 'Already handled' in html_lib.unescape(html)
    assert 'Alex: Riverside soccer RSVP' in html
