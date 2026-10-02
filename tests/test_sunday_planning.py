"""Founder-only Sunday planning trial built from the one-brain rows."""
import html as html_lib
import json
import os
import sys
import types
from datetime import datetime, timezone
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
        database=None, user_id='u1')
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email
    sender._v2_local_now_cache = SUNDAY
    return sender


def _note(category, text, quote, needed_by='2026-09-18',
          as_of='2026-09-13', confidence='high'):
    return {
        'category': category,
        'text': text,
        'needed_by': needed_by,
        'as_of': as_of,
        'confidence': confidence,
        'evidence_quote': quote,
    }


def _receipt(identity="Alex's Ramapo camp registration",
             evidence="Alex's Ramapo camp registration was successfully completed.", status='confirmed',
             subject='Ramapo registration confirmation', source_num=1,
             confidence='high'):
    return {
        'status': status,
        'confidence': confidence,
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
        'gmail_id': f'real-{idx}',
        }
        if category:
            row['sunday_planning'] = _note(
                category, text, quote, needed_by=day)
        events.append(row)
        emails.append({
            'gmail_id': f'real-{idx}', 'subject': subject,
            'received_at': '2026-09-12T12:00:00-04:00',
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
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    monkeypatch.delenv('SUNDAY_WEEK_VIEW_ACCOUNTS', raising=False)
    monkeypatch.delenv('SUNDAY_PLANNING_ACCOUNTS', raising=False)


def test_gate_defaults_to_every_valid_account_on_local_sunday(monkeypatch):
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    assert sp.enabled_for(FOUNDER, SUNDAY) is True
    assert sp.enabled_for('family-two@example.com', SUNDAY) is True


def test_writer_prompt_keeps_prep_dates_and_negative_statuses_fail_safe(
        monkeypatch):
    _enable(monkeypatch)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': FOUNDER, 'display_name': 'Pat'}, [{'name': 'Alex'}], [],
        '2026-09-13', one_brain_override=True)

    assert 'needed_by must be no later than this row\'s explicit' in prompt
    assert 'matching success\nis not in this chunk and regardless of confidence' in prompt
    assert 'high for confirmed; high|medium|low for a negative status' in prompt
    assert sp.enabled_for(FOUNDER, MONDAY) is False
    assert sp.enabled_for('', SUNDAY) is False
    monkeypatch.setenv('SUNDAY_PLANNING', '')
    assert sp.enabled_for(FOUNDER, SUNDAY) is True
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    assert sp.enabled_for(FOUNDER, SUNDAY) is False
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    monkeypatch.setenv('SUNDAY_PLANNING_ACCOUNTS', 'family-two@example.com')
    assert sp.enabled_for(FOUNDER, SUNDAY) is False
    assert sp.enabled_for('family-two@example.com', SUNDAY) is True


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
            'ready', 'Wear blue.', 'wear blue on picture day',
            needed_by='2026-09-15'),
    }], 'action_items': []}
    emails = [
        {'gmail_id': 'wrong', 'subject': 'Different email',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': 'wear blue on picture day'},
        {'gmail_id': 'right', 'subject': 'The real school note',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': 'Please wear blue on picture day.'},
    ]
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    assert parsed['events'][0]['sunday_planning']['_source_gmail_id'] == 'right'


def test_active_sunday_adds_only_top_section_and_preserves_regular_rows(monkeypatch):
    # Pins the planning panel alone. A schedule change prints above the
    # panel (tests/test_schedule_change_lead.py), so it is switched off here.
    monkeypatch.setenv('SCHEDULE_CHANGE_FIRST', '0')
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    ordinary = _sender()
    ordinary_html = ordinary._generate_html_v2(parsed, 6)
    ordinary_text = ordinary._generate_text_one_brain(parsed)
    ordinary_rows = list(ordinary._v2_rendered_op_rows)

    _enable(monkeypatch)
    sender = _sender()
    html = sender._generate_html_v2(parsed, 6)
    text = sender._generate_text_one_brain(parsed)
    assert 'YOUR WEEK AHEAD.' in text
    assert 'Your week ahead.' in html
    assert '<!--dn-week-view-->' not in html
    assert sender._v2_rendered_op_rows == ordinary_rows
    for title in ('School closed', 'Picture day', 'Family curriculum night',
                  'Field trip', 'October festival', 'Sunday swim',
                  'Pack lunch', 'Undated to-do'):
        assert sum(title in row for row in sender._v2_rendered_op_rows) == 1
    ordinary_headings = [heading for heading, _rows in
                         ordinary._one_brain_chronological_sections(parsed)]
    planned_headings = [heading for heading, _rows in
                        sender._one_brain_chronological_sections(parsed)]
    assert planned_headings == ordinary_headings
    ordinary_regular = ordinary_text.split('YOUR DAILY BRIEFING.\n\n', 1)[1]
    assert text.endswith(ordinary_regular)
    assert ordinary_html.count('<!--dn-row-->') == html.count('<!--dn-row-->')


def test_active_sunday_uses_week_ahead_subject_only_inside_gate(monkeypatch):
    parsed, _emails = _letter()
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    baseline = _sender()._generate_subject(parsed)
    _enable(monkeypatch)
    assert _sender()._generate_subject(parsed).startswith('The week ahead, ')
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    assert _sender()._generate_subject(parsed) == baseline


def test_overview_has_all_categories_html_text_and_verified_links(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    sender = _sender()
    html = sender._generate_html_v2(parsed, 6)
    text = sender._generate_text_one_brain(parsed)
    expected = [
        "What's different", 'Get these ready',
        'Worth coordinating', 'Make later easier']
    for heading in expected:
        assert heading in html_lib.unescape(html)
        assert heading.upper() in text
    assert 'Ask your kid about' not in html
    assert 'model-made-' not in html
    assert '/email/real-1?' in html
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
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    old = _sender()._generate_html_v2(parsed, 6)
    monkeypatch.setenv('SUNDAY_PLANNING_ACCOUNTS', FOUNDER)
    monkeypatch.delenv('SUNDAY_PLANNING', raising=False)
    other_baseline = _sender('other@example.com')._generate_html_v2(parsed, 6)
    assert _sender('other@example.com')._generate_html_v2(
        parsed, 6) == other_baseline
    active = _sender()
    active._v2_local_now_cache = MONDAY
    with_switch = active._generate_html_v2(parsed, 6)
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    baseline = _sender()
    baseline._v2_local_now_cache = MONDAY
    assert with_switch == baseline._generate_html_v2(parsed, 6)
    monkeypatch.delenv('SUNDAY_PLANNING_ACCOUNTS', raising=False)
    assert old == _sender()._generate_html_v2(parsed, 6)


def test_regroup_keeps_the_existing_row_markup_and_controls(monkeypatch):
    parsed, emails = _letter()
    parsed['events'][0]['gmail_id'] = 'real-1'
    parsed['action_items'][0].update({
        'gmail_id': 'real-action', 'deadline': None,
        '_done_url': 'https://dailynest.io/done/x'})
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    ordinary = _sender()
    ordinary._generate_html_v2(parsed, 6)
    ordinary_rows = list(ordinary._v2_rendered_op_rows)
    _enable(monkeypatch)
    planned = _sender()
    html = planned._generate_html_v2(parsed, 6)
    assert sorted(planned._v2_rendered_op_rows) == sorted(ordinary_rows)
    assert '+Calendar' in html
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
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '0')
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
                    'wear the blue uniform', needed_by='2026-09-15'),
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


def test_note_requires_high_confidence_matching_date_and_fresh_source():
    parsed = {'events': [], 'action_items': []}
    emails = []
    cases = [
        (_note('ready', 'Bring the blue folder.', 'Bring the blue folder.',
               needed_by='2026-09-15', confidence='low'),
         '2026-09-12T12:00:00-04:00'),
        (_note('ready', 'Pack everything.', 'Bring the blue folder.',
               needed_by='2026-09-15'), '2026-09-12T12:00:00-04:00'),
        (_note('ready', 'Bring the blue folder.', 'Bring the blue folder.',
               needed_by='2026-09-16'), '2026-09-12T12:00:00-04:00'),
        (_note('ready', 'Bring the blue folder.', 'Bring the blue folder.',
               needed_by='2026-09-15'), '2026-09-05T12:00:00-04:00'),
    ]
    for index, (note, received_at) in enumerate(cases, 1):
        subject = f'Source {index}'
        parsed['events'].append({
            'title': 'Folder day', 'date': '2026-09-15', 'child': 'Alex',
            'source_subject': subject, 'source_email_num': index,
            'sunday_planning': note,
        })
        emails.append({
            'gmail_id': f'g{index}', 'subject': subject,
            'received_at': received_at,
            'body': 'Alex should Bring the blue folder.',
        })

    sp.validate_parsed_notes(parsed, emails, '2026-09-13',
                             timezone_name='America/New_York')

    kept = [row.get('sunday_planning') for row in parsed['events']]
    assert kept[0] is None
    assert kept[1]['text'] == 'Pack everything.'
    assert kept[2:] == [None, None]


def test_note_can_prepare_before_a_later_source_backed_event():
    parsed = {'events': [{
        'title': 'Picture day', 'date': '2026-09-22', 'child': 'Alex',
        'source_subject': 'Picture day details', 'source_email_num': 1,
        'sunday_planning': _note(
            'ready', 'Set out the blue uniform.',
            'Students should wear the blue uniform for picture day.',
            needed_by='2026-09-15'),
    }], 'action_items': []}
    emails = [{
        'gmail_id': 'picture', 'subject': 'Picture day details',
        'received_at': '2026-09-12T12:00:00-04:00',
        'body': 'Students should wear the blue uniform for picture day.',
    }]

    sp.validate_parsed_notes(parsed, emails, '2026-09-13')

    assert parsed['events'][0]['sunday_planning']['_source_gmail_id'] == 'picture'


def test_cross_chunk_conflicting_dates_suppress_only_top_notes():
    first = {'title': 'School photo day', 'date': '2026-09-15',
             'child': 'Alex', 'sunday_planning': {
                 **_note('ready', 'Wear the blue uniform.', 'Wear blue.',
                         needed_by='2026-09-15'),
                 '_source_gmail_id': 'one', '_source_subject': 'First'}}
    second = {'title': 'School photo day', 'date': '2026-09-16',
              'child': 'Alex', 'sunday_planning': {
                  **_note('ready', 'Wear the blue uniform.', 'Wear blue.',
                          needed_by='2026-09-16'),
                  '_source_gmail_id': 'two', '_source_subject': 'Second'}}
    parsed = {'events': [first, second], 'action_items': []}

    assert sp.collect_notes(parsed, lambda _row: True, SUNDAY.date()) == []
    assert parsed['events'] == [first, second]


def test_family_delivery_date_uses_account_timezone_boundaries():
    saturday_utc = datetime(2026, 9, 13, 2, 30, tzinfo=timezone.utc)
    sunday_utc = datetime(2026, 9, 14, 2, 30, tzinfo=timezone.utc)
    assert oneshot_digest._family_today_iso(
        {'timezone': 'Pacific/Auckland'}, now_utc=saturday_utc) == '2026-09-13'
    assert oneshot_digest._family_today_iso(
        {'timezone': 'America/Los_Angeles'}, now_utc=sunday_utc) == '2026-09-13'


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
    parsed['_already_handled_coverage'] = {
        'status': 'complete', 'reason': 'test_full_window', 'cap': 30}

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


def test_receipt_requires_high_confidence_and_rejects_later_qualification():
    body = ("Alex's Ramapo camp registration is confirmed. "
            'This is a provisional place and still requires payment.')
    records = [
        _receipt(evidence="Alex's Ramapo camp registration is confirmed.",
                 confidence='medium'),
        _receipt(evidence="Alex's Ramapo camp registration is confirmed.",
                 source_num=2, subject='Qualified confirmation'),
    ]
    parsed = {'events': [], 'action_items': [], 'already_handled': records}
    emails = [
        {'gmail_id': 'low', 'subject': 'Ramapo registration confirmation',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration is confirmed."},
        {'gmail_id': 'qualified', 'subject': 'Qualified confirmation',
         'received_at': '2026-09-12T13:00:00-04:00', 'body': body},
    ]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'] == []


def test_low_confidence_reversal_still_suppresses_older_success():
    parsed = {'events': [], 'action_items': [], 'already_handled': [
        _receipt(source_num=1),
        _receipt(status='canceled', confidence='low', source_num=2,
                 subject='Registration canceled',
                 evidence="Alex's Ramapo camp registration was canceled."),
    ]}
    emails = [
        {'gmail_id': 'confirmed', 'subject': 'Ramapo registration confirmation',
         'received_at': '2026-09-11T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was successfully completed."},
        {'gmail_id': 'canceled', 'subject': 'Registration canceled',
         'received_at': '2026-09-12T12:00:00-04:00',
         'body': "Alex's Ramapo camp registration was canceled."},
    ]

    sp.validate_parsed_receipts(
        parsed, emails, '2026-09-13', children=[{'name': 'Alex'}])

    assert parsed['already_handled'][0]['status'] == 'canceled'


def test_top_section_has_fixed_scannability_caps():
    events = []
    for index in range(5):
        events.append({
            'title': f'Event {index}', 'date': '2026-09-15', 'child': 'Alex',
            'sunday_planning': {
                **_note('ready', f'Prepare item {index}.', f'Proof {index}.',
                        needed_by='2026-09-14'),
                '_source_gmail_id': f'g{index}', '_source_subject': f'S{index}',
            },
        })
    groups = sp.collect_notes(
        {'events': events, 'action_items': []}, lambda _row: True, SUNDAY.date())
    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'g', '_source_subject': 'S',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})
    handled = sp.collect_already_handled({
        'already_handled': [dict(receipt, identity_quote=f'Event {i} registration')
                            for i in range(4)],
        '_already_handled_coverage': {'status': 'complete'}}, SUNDAY.date())

    assert sum(len(entries) for _label, entries in groups) == 4
    assert len(handled) == 3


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
    parsed['_already_handled_coverage'] = {
        'status': 'complete', 'reason': 'test_full_window', 'cap': 30}
    sender = _sender()

    html = sender._generate_html_v2(parsed, len(emails))
    text = sender._generate_text_one_brain(parsed)

    assert 'Already handled' in html_lib.unescape(html)
    assert 'ALREADY HANDLED' in text
    assert "Alex's Ramapo camp registration" in html_lib.unescape(html)
    assert 'Confirmed Sep 12' in html
    assert html_lib.unescape(html).count(
        "Alex's Ramapo camp registration") == 1
    assert 'School closed' in html
    # Once in the body; the inbox preview may also name it (a closure leads).
    body = html.split('opacity:0;">', 1)[1].split('</div>', 1)[1]
    assert body.count('School closed') == 1
    assert parsed['events'][5]['recurrence'] == 'weekly'


def test_email_top_cards_use_inline_tables_without_browser_widgets(monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    block = sp.render_notes_html(
        sp.collect_notes(parsed, lambda _row: True, SUNDAY.date()),
        lambda _record: 'https://mail.example/source')

    assert '<table role="presentation"' in block
    assert 'background:#FDF8F3' in block
    assert '<details' not in block
    assert '<script' not in block
    assert '@font-face' not in block


def test_sunday_one_brain_head_loads_brand_fonts_and_stacks_plan_rows(
        monkeypatch):
    _enable(monkeypatch)
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')

    html = _sender()._generate_html_v2(parsed, len(emails))

    assert 'https://fonts.googleapis.com/css2?family=Fraunces' in html
    assert '.dn-plan-label,.dn-plan-copy{display:block!important;' in html
    assert 'class="dn-plan-label"' in html
    assert 'class="dn-plan-copy"' in html


def test_weekday_one_brain_head_stays_free_of_sunday_assets(monkeypatch):
    _enable(monkeypatch)
    parsed, _emails = _letter()
    sender = _sender()
    sender._v2_local_now_cache = MONDAY

    html = sender._generate_html_v2(parsed, 0)

    assert 'https://fonts.googleapis.com/css2?family=Fraunces' not in html
    assert '.dn-plan-label' not in html


def test_receipt_only_card_does_not_render_empty_plan_panel():
    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'confirmed',
                    '_source_subject': 'Ramapo registration confirmation',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})

    block = sp.render_notes_html(
        [], lambda _record: 'https://mail.example/source', [receipt])

    assert 'background:#E8EFDF' in block
    assert 'background:#FDF8F3' not in block


def test_receipt_display_strips_source_markdown_without_changing_proof():
    record = _receipt(
        identity='ONE MORE DAY OF CAMP',
        evidence=('You have reserved your spot for ONE MORE DAY OF CAMP '
                  '**Sunday, October 4th**.'))
    record.update({'_source_gmail_id': 'source', '_source_subject': 'Confirmed',
                   '_source_day': '2026-09-12',
                   '_source_received_at': '2026-09-12T16:00:00+00:00'})

    html = sp.render_already_handled_html([record], lambda _record: '')
    text = sp.render_already_handled_text([record], lambda _record: '')

    assert '**' not in html
    assert '**' not in '\n'.join(text)
    assert 'ONE MORE DAY OF CAMP' in html
    assert 'Sunday, October 4th' not in html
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
                        'cap': 30}
    assert seen['max_scanned'] == 200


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


def test_partial_coverage_suppresses_all_receipts_even_above_watermark():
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

    assert sp.collect_already_handled(parsed) == []


def test_missing_coverage_suppresses_receipts():
    receipt = _receipt()
    receipt.update({'_source_gmail_id': 'confirmed',
                    '_source_subject': 'Ramapo registration confirmation',
                    '_source_day': '2026-09-12',
                    '_source_received_at': '2026-09-12T16:00:00+00:00'})
    assert sp.collect_already_handled({'already_handled': [receipt]}) == []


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
    assert "What's different" in html_lib.unescape(html)
    assert 'Already handled' in html_lib.unescape(html)
    assert 'Alex: Riverside soccer RSVP' in html
