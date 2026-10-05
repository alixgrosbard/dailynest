"""Every one-brain letter fits in Gmail and reads as what matters now.

Founder 2026-09-20, off Meg Vlasto's delivered Sunday letter (60 rows,
107 KB, Gmail clipped it): "trim it and make sure only important items
are in, and set up a way to make sure it stays that way and is true for
all users." See letter_fit.py for the three rules these tests pin.
"""

import os
import re
import sys
import pytest
from datetime import date, datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_fit  # noqa: E402
import digest_qa_checks  # noqa: E402
import digest_safety_gate  # noqa: E402
from digest_lint import lint_digest_html  # noqa: E402
from digest_qa_checks import (FINAL_BYTE_BUDGET, GMAIL_CLIP_HTML_BYTES,  # noqa: E402
                              HARD_FIT_CEILING)
from digest_sender import DigestSender  # noqa: E402


@pytest.fixture(autouse=True)
def _old_letter_layout(monkeypatch):
    """This file pins the pre-2026-09-29 letter: to-dos nested under their
    events and no five-item cap. The bottom-list layout has its own tests
    in tests/test_letter_extra_work.py."""
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    monkeypatch.setenv('TODO_CAP', '0')


TODAY = date(2026, 9, 20)
KIDS = ['Eddie', 'Louie', 'Charlie']


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'parent@example.com'
    sender._v2_local_now_cache = datetime(2026, 9, 20, 7, 0)
    return sender


def _event(i, day, layer='worth_knowing', **extra):
    row = {
        'title': f'Westside MMA: Little Champs BBT try-out session {i + 1:03d}',
        'date': day.isoformat(), 'time': '4:30 PM', 'child': KIDS[i % 3],
        'location': 'Westside MMA, 135 W 106th St',
        'description': ('Try-out with Ms. Sherise for the invitation-only '
                        'advanced Little Champs program, bring water.'),
        '_editorial_layer': layer, 'gmail_id': f'1a0a{i:012x}',
        'source_subject': f'Subject {i}', 'event_id': f'e{i}',
    }
    row.update(extra)
    return row


def _action(i, day, **extra):
    row = {
        'task': f'RSVP for Fieldston Middle Open School Night bus option {i + 1:03d}',
        'deadline': day.isoformat() if day else None, 'child': KIDS[i % 3],
        'description': 'Reply to the form in the email so the seat is held.',
        '_editorial_layer': 'worth_knowing', 'gmail_id': f'2b0b{i:012x}',
        'source_subject': f'Task {i}', 'item_id': f'a{i}',
        '_done_url': f'https://dailynest.io/done/a{i}',
    }
    row.update(extra)
    return row


def _meg_shaped_letter():
    """34 events and 26 to-dos over the next 30 days, the shape that clipped."""
    events = [_event(i, TODAY + timedelta(days=(i * 29) // 34),
                     'must_know' if i % 7 == 0 else 'worth_knowing')
              for i in range(34)]
    actions = [_action(i, TODAY + timedelta(days=(i * 20) // 26) if i < 20 else None)
               for i in range(26)]
    return {'_one_brain_two_layer': True, 'events': events,
            'action_items': actions, 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': []}


SNAPSHOT = '<!--dn-briefing-snapshot:' + ('QUJD' * 7000) + '-->'
_PREHEADER = re.compile(
    r'<div style="display:none;max-height:0;overflow:hidden;opacity:0;">'
    r'.*?</div>', re.S)


def _body_only(html):
    """The letter without the hidden inbox-preview line, which quotes the
    first rendered row and would double a count."""
    return _PREHEADER.sub('', html or '')


# ------------------------------------------------------------ rule 1: bytes
def test_mailed_copy_drops_the_invisible_snapshot_and_the_stored_copy_keeps_it(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    stored = '<html><body><p>Hi</p>' + SNAPSHOT + '</body></html>'
    mailed = letter_fit.mailed_html(stored)
    assert 'dn-briefing-snapshot' not in mailed
    assert mailed == '<html><body><p>Hi</p></body></html>'
    assert 'dn-briefing-snapshot' in stored          # caller's copy untouched
    assert letter_fit.mailed_bytes(stored) == len(mailed.encode('utf-8'))


def test_kill_switch_keeps_the_snapshot_in_the_mailed_copy(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    stored = '<html><body>' + SNAPSHOT + '</body></html>'
    assert letter_fit.mailed_html(stored) == stored


def test_size_checks_measure_what_gmail_gets_not_what_history_stores(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    visible = '<html><body>' + ('x' * (FINAL_BYTE_BUDGET - 2_000)) + '</body></html>'
    stored = visible.replace('</body>', SNAPSHOT + '</body>')
    assert len(stored.encode('utf-8')) > GMAIL_CLIP_HTML_BYTES
    assert digest_qa_checks.check_clip_size(stored) == []
    assert digest_safety_gate.check_size(stored) == []
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    assert digest_qa_checks.check_clip_size(stored)
    assert digest_safety_gate.check_size(stored)


def test_live_send_path_strips_the_snapshot_before_the_provider():
    """The strip sits in the recipient envelope, before the body hash, and
    in the parked-letter release. A grep is the cheapest guarantee that
    neither seam quietly loses it."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sender_src = open(os.path.join(root, 'digest_sender.py')).read()
    web_src = open(os.path.join(root, 'web_server.py')).read()
    assert 'html_to_send = _letter_fit.mailed_html(html_to_send)' in sender_src
    assert sender_src.index('html_to_send = _letter_fit.mailed_html(html_to_send)') \
        < sender_src.index("idem_key = 'dn-' + _hashlib.sha256")
    assert 'html_body=_letter_fit.mailed_html(html_to_send)' in web_src


# -------------------------------------------------------- rule 2: the window
def test_near_rows_are_full_and_far_rows_compact_unless_they_need_the_parent():
    near = TODAY + timedelta(days=3)
    far = TODAY + timedelta(days=20)
    level = letter_fit.LEVEL_PRODUCT
    assert letter_fit.render_mode('event', _event(0, near), near, TODAY, level) == 'full'
    assert letter_fit.render_mode('event', _event(0, far), far, TODAY, level) == 'compact'
    # Still needs the parent however far out: must-know, a to-do with a
    # deadline, a school closure, a curated row, an event carrying to-dos.
    assert letter_fit.render_mode('event', _event(0, far, 'must_know'), far, TODAY, level) == 'full'
    assert letter_fit.render_mode('action', _action(0, far), far, TODAY, level) == 'full'
    closure = _event(0, far, title='ECFS: Indigenous Peoples\' Day (school closed)')
    assert letter_fit.render_mode('event', closure, far, TODAY, level) == 'full'
    curated = _event(0, far, source_sender='admin manual add')
    assert letter_fit.render_mode('event', curated, far, TODAY, level) == 'full'
    nested = _event(0, far, _context_actions=[{'task': 'Pay'}])
    assert letter_fit.render_mode('event', nested, far, TODAY, level) == 'full'
    grouped_game = _event(0, far, _context_event_titles=['Bring post-game treats'])
    assert letter_fit.render_mode('event', grouped_game, far, TODAY, level) == 'full'
    # Undated, today and tomorrow are always full.
    assert letter_fit.render_mode('event', _event(0, far), None, TODAY, 2) == 'full'
    assert letter_fit.render_mode('event', _event(0, TODAY), TODAY, TODAY, 2) == 'full'
    assert letter_fit.render_mode(
        'event', _event(0, TODAY + timedelta(days=1)),
        TODAY + timedelta(days=1), TODAY, 2) == 'full'
    assert letter_fit.render_mode('event', nested, far, TODAY,
                                  letter_fit.LEVEL_WEEK_COMPACT) == 'full'


def test_meg_shaped_letter_fits_under_the_budget_with_every_row_present(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    # Every row present is the fit ladder's promise; the five-to-do cap
    # (todo_cap.py) is a separate rule with its own tests.
    monkeypatch.setenv('TODO_CAP', '0')
    parsed = _meg_shaped_letter()
    sender = _sender()
    html = sender._generate_html_v2(dict(parsed), 67)
    text = sender._generate_text(dict(parsed), 67)
    body = _body_only(html)
    assert body.count('data-dn-one-brain-row="1"') == 60
    for row in parsed['events']:
        assert body.count(row['title']) == 1
    for row in parsed['action_items']:
        assert body.count(row['task']) == 1
    assert 'Further out' in html
    assert html.count('data-dn-compact="1"') > 0
    # The fit ladder measures the letter without the invisible row-origin
    # attributes (row_origin.py), so a measurement tag never changes what
    # a parent sees; the real size still has to clear the hard ceiling.
    assert letter_fit.fit_bytes(html) <= FINAL_BYTE_BUDGET
    assert len(html.encode('utf-8')) <= FINAL_BYTE_BUDGET + 4000
    assert lint_digest_html(html, {'oneshot': True}) == []
    assert sender._one_brain_fit_deferred == 0
    assert 'more thing' not in html
    # The text twin agrees on rows and on the far-out framing.
    assert sender._v2_text_item_count == 60
    assert 'FURTHER OUT' in text


def test_kill_switch_renders_the_pre_fit_letter(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_FIT_LETTER', '0')
    monkeypatch.setenv('TODO_CAP', '0')
    html = _sender()._generate_html_v2(_meg_shaped_letter(), 67)
    assert html.count('data-dn-one-brain-row="1"') == 60
    assert 'data-dn-compact' not in html
    assert 'Further out' not in html
    assert '<div class="dn-row-detail">' in html


def test_today_and_tomorrow_rows_keep_their_detail_even_on_a_fat_letter(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    parsed = _meg_shaped_letter()
    parsed['events'][0] = _event(0, TODAY, description='Bring the blue folder today.')
    parsed['events'][1] = _event(1, TODAY + timedelta(days=1),
                                 description='Tomorrow needs the red folder.')
    html = _sender()._generate_html_v2(parsed, 67)
    assert 'Bring the blue folder today.' in html
    assert 'Tomorrow needs the red folder.' in html


# ---------------------------------------------------------- rule 3: ladder
def test_a_whale_defers_the_farthest_obligation_free_rows_and_says_so(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    events = [_event(i, TODAY + timedelta(days=2 + (i * 27) // 200),
                     'must_know' if i < 5 else 'worth_knowing')
              for i in range(200)]
    actions = [_action(i, TODAY + timedelta(days=10 + i % 15)) for i in range(20)]
    parsed = {'_one_brain_two_layer': True, 'events': events,
              'action_items': actions, 'schedule_changes': [],
              'items_to_bring': [], 'coming_up': []}
    sender = _sender()
    html = sender._generate_html_v2(parsed, 200)
    assert len(html.encode('utf-8')) <= HARD_FIT_CEILING
    deferred = sender._one_brain_fit_deferred
    assert deferred > 0
    assert f'{deferred} more things further out.' in html
    rendered = html.count('data-dn-one-brain-row="1"')
    assert rendered + deferred == 220
    # Never deferred: must-know rows and every to-do.
    for i in range(5):
        assert events[i]['title'] in html
    for row in actions:
        assert row['task'] in html
    # Farthest first: the last-dated worth-knowing rows are the ones waiting.
    assert events[-1]['title'] not in html
    assert lint_digest_html(html, {'oneshot': True}) == []


def test_deferral_picks_farthest_rows_and_never_an_obligation():
    far_rows = [
        (TODAY + timedelta(days=10), 'event', _event(0, TODAY + timedelta(days=10))),
        (TODAY + timedelta(days=25), 'event', _event(1, TODAY + timedelta(days=25))),
        (TODAY + timedelta(days=30), 'event', _event(2, TODAY + timedelta(days=30), 'must_know')),
        (TODAY + timedelta(days=28), 'action', _action(3, TODAY + timedelta(days=28))),
        (TODAY + timedelta(days=20), 'event', _event(4, TODAY + timedelta(days=20))),
    ]
    assert letter_fit.plan_deferrals(far_rows, 2) == [1, 4]
    assert letter_fit.plan_deferrals(far_rows, 10) == [0, 1, 4]
    assert letter_fit.plan_deferrals(far_rows, 0) == []
    assert letter_fit.deferred_line(1) == (
        '1 more thing further out. They will show up here as they get closer.')
    assert letter_fit.deferred_line(0) == ''


def test_flag_is_registered_as_a_kill_switch():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, 'web_server.py')).read()
    assert "('ONE_BRAIN_FIT_LETTER', 'killsw', None)" in src


def test_a_row_that_changed_since_yesterday_keeps_its_full_row(monkeypatch):
    """A confirmed schedule change is "changed", which the must-know layer
    covers: the row stays full so the notice and the new values show."""
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    from briefing_changes import build_snapshot
    far = TODAY + timedelta(days=15)
    row = _event(0, far, event_id='night', end_time='8:30 PM',
                 description='Bring the folder.')
    old = dict(row, end_time='8:00 PM')
    sender = _sender()
    sender._briefing_changes_baseline = build_snapshot(
        [('event', old)], '2026-09-19T07:00:00-04:00')
    parsed = {'_one_brain_two_layer': True, 'events': [row],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html = sender._generate_html_v2(parsed, 1)
    assert 'data-dn-compact' not in html
    assert 'Bring the folder.' in html


def test_a_compact_row_still_shows_its_time_range(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_FIT_LETTER', raising=False)
    far = TODAY + timedelta(days=15)
    parsed = {'_one_brain_two_layer': True,
              'events': [_event(0, far, time='6:00 PM', end_time='8:30 PM')],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    html = _sender()._generate_html_v2(parsed, 1)
    assert 'data-dn-compact="1"' in html
    assert '6:00 PM to 8:30 PM' in html


def test_compact_event_keeps_date_title_details_and_controls_separate(monkeypatch):
    """Sanitized shape from delivered HTML; values and identifiers are fake."""
    from bs4 import BeautifulSoup
    sender = _sender()
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: True)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: True)
    sender.user_id = 'fixture-user'
    row = {
        'title': 'Sanitized camp event', 'date': '2026-10-04',
        'time': '11:00 AM', 'end_time': '2026-10-04T15:00:00-04:00',
        'location': 'Sanitized field', 'description': 'Bring a water bottle.',
        'event_id': 'fixture-event-1', '_ledger_id': 'fixture-ledger-1',
        'gmail_id': 'fixture-message-1', 'source_subject': 'Fixture source',
    }
    rendered = sender._v2_one_brain_row_compact(row, 'event')
    soup = BeautifulSoup(rendered, 'html.parser')
    title = soup.select_one('.dn-row-title')
    links = soup.select('.dn-row-links a, .dn-row-links [aria-disabled="true"]')
    assert soup.select_one('.dn-row-date').get_text(' ', strip=True) == 'Sun, Oct 4'
    assert title.get_text(' ', strip=True) == 'Sanitized camp event · 11:00 AM to 3:00 PM'
    assert soup.select_one('.dn-row-detail').get_text(' ', strip=True) == (
        'Sanitized field · Bring a water bottle.')
    assert [link.get_text(' ', strip=True) for link in links] == [
        'See email', 'Hide']
    assert not title.select('.dn-row-links')
    assert 'fixture-' not in title.get_text()
    assert 'data-dn-one-brain-row="1"' in rendered
    assert '<!--dn-acts:2-->' in rendered
    assert 'Sanitized camp event' in digest_qa_checks.parse_rendered_rows(rendered)[0]['title']


@pytest.mark.parametrize(('end_time', 'end_date', 'expected'), [
    ('2026-10-08T20:00:00-04:00', '', '6:00 PM to 8:00 PM'),
    ('2026-10-08T20:00:00', '', '6:00 PM to 8:00 PM'),
    ('', '2026-10-08T20:00:00-04:00', '6:00 PM to 8:00 PM'),
    ('', '2026-10-08', '6:00 PM'),
    ('', '2026-10-09', '6:00 PM to Oct 9'),
    ('', '2026-10-09T00:00:00Z', '6:00 PM to Oct 9 12:00 AM'),
    ('', '8:00 PM', '6:00 PM to 8:00 PM'),
])
def test_compact_event_normalizes_available_end_shapes(end_time, end_date, expected):
    sender = _sender()
    rendered = sender._v2_one_brain_row_compact({
        'title': 'Sanitized evening event', 'date': '2026-10-08',
        'time': '6:00 PM', 'end_time': end_time, 'end_date': end_date,
    }, 'event')
    assert expected in rendered


def test_compact_all_day_event_does_not_invent_a_clock():
    rendered = _sender()._v2_one_brain_row_compact({
        'title': 'Sanitized school closure', 'date': '2026-10-23',
        'end_date': '2026-10-24',
    }, 'event')
    assert 'dn-row-time' not in rendered
    assert 'Fri, Oct 23 to Oct 24' in rendered


def test_compact_invalid_end_timestamp_is_not_shown_as_machine_text():
    rendered = _sender()._v2_one_brain_row_compact({
        'title': 'Sanitized event', 'date': '2026-10-08', 'time': '6:00 PM',
        'end_time': '2026-10-08Tnot-a-time',
    }, 'event')
    assert 'not-a-time' not in rendered
    assert '2026-10-08T' not in rendered


@pytest.mark.parametrize(('source', 'expected', 'forbidden'), [
    ({'source_kind': 'email', 'gmail_id': 'fixture-source-1'},
     'See email', 'See source'),
    ({'source_kind': 'school_calendar', 'source_url': 'https://fixture.invalid/calendar'},
     'See source', 'https://fixture.invalid'),
    ({'source_kind': 'text'},
     '', 'See email'),
])
def test_compact_source_contract_uses_only_the_appropriate_source_link(source, expected,
                                                                       forbidden):
    rendered = _sender()._v2_one_brain_row_compact({
        'title': 'Sanitized event', 'date': '2026-10-08', **source,
    }, 'event')
    assert expected in rendered
    assert forbidden not in rendered


def test_compact_terminal_event_disables_calendar_and_hide(monkeypatch):
    sender = _sender()
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: True)
    rendered = sender._v2_one_brain_row_compact({
        'title': 'Sanitized completed event', 'date': '2026-10-08',
        '_state_status': 'completed', 'event_id': 'fixture-event-terminal',
        '_ledger_id': 'fixture-ledger-terminal',
    }, 'event')
    assert '+Calendar' not in rendered
    assert 'Hide</a>' not in rendered
    assert 'Hide unavailable: item canceled or completed' in rendered


def test_compact_title_escaping_child_and_manifest_are_preserved(monkeypatch):
    from bs4 import BeautifulSoup
    sender = _sender()
    sender._manifest_rows = []
    monkeypatch.setattr(sender, '_manifest_write_allowed', lambda: True)
    monkeypatch.setattr(sender, '_manifest_mint_key', lambda ledger: 'fixture_0001')
    rendered = sender._v2_one_brain_row_compact({
        'title': 'Sanitized camp <&> day', 'date': '2026-10-08',
        'child': 'Eddie', 'event_id': 'fixture-event-child',
    }, 'event')
    soup = BeautifulSoup(rendered, 'html.parser')
    assert soup.select_one('.dn-row-title').get_text(' ', strip=True) == 'Sanitized camp <&> day'
    assert '&lt;&amp;&gt;' in rendered
    assert soup.select_one('.dn-kid-cell .dn-kid').get_text(strip=True) == 'Eddie'
    assert '<!--dn-mf:fixture_0001-->' in rendered
    assert sender._manifest_rows[0][1] == 'event'
    assert sender._manifest_rows[0][2]['title'] == 'Sanitized camp <&> day'


def test_compact_start_iso_clock_is_human_readable():
    rendered = _sender()._v2_one_brain_row_compact({
        'title': 'Sanitized evening event',
        'date': '2026-10-05T18:00:00-04:00',
    }, 'event')
    assert 'Mon, Oct 5' in rendered
    assert '6:00 PM' in rendered
    assert '2026-10-05T18:00:00' not in rendered


@pytest.mark.parametrize(('title', 'day'), [
    ('Sanitized school night', '2026-10-08'),
    ('Sanitized birthday party', '2026-10-03'),
    ('Sanitized early release', '2026-10-20'),
    ('Sanitized family night', '2026-10-09'),
    ('Sanitized picture retake', '2026-10-22'),
])
def test_compact_report_shapes_keep_exact_title_and_date(title, day):
    """Other anonymized event shapes from the delivered-letter report."""
    from bs4 import BeautifulSoup
    row = {'title': title, 'date': day, 'location': '', 'description': ''}
    rendered = _sender()._v2_one_brain_row_compact(row, 'event')
    soup = BeautifulSoup(rendered, 'html.parser')
    assert soup.select_one('.dn-row-title').get_text(' ', strip=True) == title
    assert soup.select_one('.dn-row-date').get_text(' ', strip=True)
    assert soup.select_one('.dn-row-detail') is None
    parsed = digest_qa_checks.parse_rendered_rows(rendered)
    assert parsed[0]['title'] == title


def test_compact_untimed_event_keeps_its_hide_control_without_inventing_details():
    """Sanitized untimed festival shape; fixture IDs and source facts are fake."""
    from bs4 import BeautifulSoup
    rendered = _sender()._v2_one_brain_row_compact({
        'title': 'Sanitized fall festival', 'date': '2026-10-17',
        'event_id': 'fixture-event-untimed', '_ledger_id': 'fixture-ledger-untimed',
        'source_kind': 'text',
    }, 'event')
    soup = BeautifulSoup(rendered, 'html.parser')
    title = soup.select_one('.dn-row-title')
    assert title.get_text(' ', strip=True) == 'Sanitized fall festival'
    assert soup.select_one('.dn-row-detail') is None
    assert soup.select_one('.dn-row-time') is None
    controls = soup.select('.dn-row-links a, .dn-row-links [aria-disabled="true"]')
    assert [x.get_text(' ', strip=True) for x in controls] == ['Hide']
    assert 'See email' not in rendered
