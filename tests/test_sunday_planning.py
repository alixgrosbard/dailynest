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


def test_one_brain_call_normalizes_and_validates_note_against_its_input(
        monkeypatch):
    _enable(monkeypatch)
    email = {
        'gmail_id': 'real-source', 'sender': 'school@example.org',
        'subject': 'Picture day details', 'date': '2026-09-11',
        'body': 'Students should wear the blue uniform for picture day.',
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


def test_collect_rechecks_date_and_empty_letter_does_not_grow_weekdays():
    parsed, emails = _letter()
    sp.validate_parsed_notes(parsed, emails, '2026-09-13')
    assert sp.collect_notes(parsed, lambda _row: True, datetime(2026, 9, 20)) == []
    assert sp.group_sections(
        {'events': [], 'action_items': []}, SUNDAY.date(),
        lambda _row: True) == []


def test_local_fixture_renderer_labels_artifact_and_never_sends(tmp_path):
    from scripts.sunday_planning_fixture import render_fixture
    output = tmp_path / 'sunday-planning.html'
    render_fixture(output)
    html = Path(output).read_text()
    assert 'Illustrative local preview' in html
    assert '<!--dn-sunday-planning-->' in html
    assert "What's different this week" in html_lib.unescape(html)
