"""Known event ends survive every row layout, without filling missing facts."""

from copy import deepcopy
from datetime import date

from bs4 import BeautifulSoup
import pytest

from digest_sender import DigestSender
import letter_standard


@pytest.fixture(params=[(False, False), (True, False), (False, True), (True, True)],
                ids=['full', 'compact', 'full-changes', 'compact-changes'])
def event_html(request, monkeypatch):
    compact, changes = request.param
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    sender._oneshot_read_only = True
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: False)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: changes)

    def render(**facts):
        item = {'title': 'School conference', 'date': '2026-10-21', **facts}
        return sender._v2_one_brain_row(item, 'event', compact=compact)

    return render


@pytest.fixture
def render_event(event_html):
    def render(**facts):
        soup = BeautifulSoup(event_html(**facts), 'html.parser')
        day = soup.select_one('.dn-row-date')
        clock = soup.select_one('.dn-row-time')
        return (day.get_text(' ', strip=True) if day else '',
                clock.get_text(' ', strip=True) if clock else '')

    return render


@pytest.mark.parametrize('end', [
    {'end_time': '12:30 PM'},
    {'end_time': '12:30'},
    {'end_time': '2026-10-21T12:30:00-04:00'},
    {'end_date': '2026-10-21T12:30:00'},
])
def test_same_day_end_clock_is_visible_in_every_row(render_event, end):
    assert render_event(time='10:00 AM', **end) == (
        'Wed, Oct 21', '· 10:00 AM to 12:30 PM')


@pytest.mark.parametrize(('facts', 'day', 'clock'), [
    ({'end_date': '2026-10-22'}, 'Wed, Oct 21 to Oct 22', ''),
    ({'end_time': '2026-10-22'}, 'Wed, Oct 21 to Oct 22', ''),
    ({'time': '10:00 AM', 'end_date': '2026-10-22'},
     'Wed, Oct 21', '· 10:00 AM to Oct 22'),
    ({'time': '10:00 AM', 'end_time': '2026-10-22T12:30:00-04:00'},
     'Wed, Oct 21', '· 10:00 AM to Oct 22 12:30 PM'),
    ({'time': '10:00 AM', 'end_time': '2026-10-22T00:00:00Z'},
     'Wed, Oct 21', '· 10:00 AM to Oct 22 12:00 AM'),
    ({'time': '10:00 PM', 'end_time': '2026-10-22T01:00:00'},
     'Wed, Oct 21', '· 10:00 PM to Oct 22 1:00 AM'),
])
def test_multi_day_event_keeps_its_known_last_day(render_event, facts, day, clock):
    assert render_event(**facts) == (day, clock)


@pytest.mark.parametrize(('end', 'clock'), [
    ('2026-10-21T12:30:00-04:00', '· 10:00 AM to 12:30 PM'),
    ('2026-10-22T12:30:00-04:00', '· 10:00 AM to Oct 22 12:30 PM'),
])
def test_start_timestamp_and_end_timestamp_use_the_same_day_and_clock_rules(
        render_event, end, clock):
    assert render_event(date='2026-10-21T10:00:00-04:00', end_time=end) == (
        'Wed, Oct 21', clock)


@pytest.mark.parametrize('facts', [
    {},
    {'end_date': '2026-10-21'},
    {'time': '10:00 AM'},
    {'time': '10:00 AM', 'end_date': '2026-10-21'},
    {'time': '10:00 AM', 'description': 'The old slot was noon to 2 PM.'},
])
def test_missing_end_fact_never_becomes_an_end_clock_or_extra_day(render_event, facts):
    assert render_event(**facts) == (
        'Wed, Oct 21', '· 10:00 AM' if facts.get('time') else '')


@pytest.mark.parametrize('end', [
    {'end_time': '2026-10-22Tnot-a-time'},
    {'end_date': '2026-02-30'},
    {'end_time': 'sometime after lunch'},
    {'end_time': '2026-10-20T12:30:00'},
    {'end_date': '2026-10-20'},
    {'end_time': '2026-10-21T09:00:00'},
    {'end_time': '9:00 AM'},
])
def test_invalid_or_reversed_end_is_not_printed_as_a_range(render_event, end):
    assert render_event(time='10:00 AM', **end) == ('Wed, Oct 21', '· 10:00 AM')


@pytest.mark.parametrize('end', ['2026-10-20', '2026-02-30', 'not a date'])
def test_all_day_event_does_not_show_an_invalid_or_backwards_last_day(render_event, end):
    assert render_event(end_date=end) == ('Wed, Oct 21', '')


@pytest.mark.parametrize(('start', 'end', 'letter_day', 'expected'), [
    ('2026-10-21', '2026-10-22', date(2026, 10, 16), '2026-10-22'),
    ('2026-10-21', '2026-10-22T12:30:00', date(2026, 10, 16), '2026-10-22'),
    ('2026-10-31', '2026-11-02T12:30:00', date(2026, 10, 28), '2026-11-02'),
    ('2026-12-31', '2027-01-02T12:30:00', date(2026, 12, 28), '2027-01-02'),
    ('2026-12-31', '2027-01-02', date(2027, 1, 1), '2027-01-02'),
])
def test_letter_parser_reads_the_last_day_printed_in_the_events_clock_span(
        event_html, start, end, letter_day, expected):
    html = event_html(date=start, time='10:00 AM', end_time=end)
    row = letter_standard.parse(html, letter_day=letter_day)['rows'][0]
    assert row['date'] == start
    assert row['end_date'] == expected


@pytest.mark.parametrize('facts', [
    {'time': '10:00 AM', 'end_time': '12:30 PM'},
    {'time': '10:00 AM', 'title': 'Open house to Oct 22'},
    {'time': '10:00 AM', 'description': 'Previously scheduled to Oct 22.'},
])
def test_parser_does_not_invent_a_last_day_from_clocks_titles_or_details(event_html, facts):
    html = event_html(**facts)
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['end_date'] == ''


@pytest.mark.parametrize('end_label', ['Feb 30', 'Oct 222', 'Oct 22oops',
                                       'unknown', 'after lunch on Oct 22'])
def test_parser_rejects_invalid_end_labels_inside_a_clock_span(event_html, end_label):
    html = event_html(time='10:00 AM', end_date='2026-10-22')
    html = html.replace('10:00 AM to Oct 22', '10:00 AM to ' + end_label)
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['end_date'] == ''


def test_parser_keeps_each_events_printed_end_in_its_own_row(event_html):
    html = event_html(time='10:00 AM') + event_html(
        time='10:00 AM', end_date='2026-10-22')
    first, second = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows']
    assert first['end_date'] == ''
    assert second['end_date'] == '2026-10-22'


def test_parser_does_not_give_an_action_an_event_end_from_its_clock_span(event_html):
    html = event_html(time='10:00 AM', end_date='2026-10-22')
    html = html.replace('data-dn-one-brain-row="1"',
                        'data-dn-one-brain-row="1" '
                        'data-dn-briefing-id="action:fixture-action"')
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['kind'] == 'action'
    assert row['end_date'] == ''


def test_parser_preserves_the_existing_date_label_range_when_a_clock_also_has_a_day(
        event_html):
    html = event_html(time='10:00 AM', end_date='2026-10-23')
    html = html.replace('Wed, Oct 21', 'Wed, Oct 21 to Oct 22')
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['end_date'] == '2026-10-22'


@pytest.mark.parametrize(('end', 'day', 'end_day', 'clock'), [
    ({'end_time': '12:30 PM'}, 'Wed, Oct 21', '', '12:30 PM'),
    ({'end_time': '9:00 AM'}, 'Wed, Oct 21', '', '9:00 AM'),
    ({'end_time': '2026-10-21T12:30:00'}, 'Wed, Oct 21', '', '12:30 PM'),
    ({'end_date': '2026-10-21T12:30:00'}, 'Wed, Oct 21', '', '12:30 PM'),
    ({'end_time': '2026-10-22T12:30:00'},
     'Wed, Oct 21 to Oct 22', '2026-10-22', '12:30 PM'),
    ({'end_time': '2026-10-22T00:00:00'},
     'Wed, Oct 21 to Oct 22', '2026-10-22', '12:00 AM'),
])
def test_end_clock_without_a_start_is_labelled_as_an_end_in_the_detail(
        event_html, end, day, end_day, clock):
    from digest_qa_checks import parse_rendered_rows

    html = event_html(time='', **end)
    soup = BeautifulSoup(html, 'html.parser')
    assert soup.select_one('.dn-row-date').get_text(' ', strip=True) == day
    detail = soup.select_one('.dn-row-detail')
    assert detail is not None
    assert detail.get_text(' ', strip=True) == 'Ends at ' + clock
    assert not soup.select('.dn-row-time')
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['title'] == 'School conference'
    assert row['time'] == ''
    assert row['end_date'] == end_day
    qa_row = parse_rendered_rows(html)[0]
    assert qa_row['title'] == 'School conference'
    assert qa_row['time'] == ''


@pytest.mark.parametrize('all_day', [True, 1])
def test_explicit_all_day_midnight_boundary_does_not_become_an_end_clock(
        event_html, all_day):
    html = event_html(all_day=all_day, end_time='2026-10-22T00:00:00')
    soup = BeautifulSoup(html, 'html.parser')
    assert soup.select_one('.dn-row-date').get_text(' ', strip=True) == (
        'Wed, Oct 21 to Oct 22')
    assert 'Ends at' not in soup.get_text()
    assert '12:00' not in soup.get_text()
    assert not soup.select('.dn-row-time')


@pytest.mark.parametrize('end', ['2026-10-20T12:30:00', '2026-10-22Tnot-a-time',
                                '2026-02-30', 'after lunch'])
def test_invalid_or_backwards_end_without_a_start_clock_stays_unprinted(event_html, end):
    html = event_html(time='', end_time=end)
    soup = BeautifulSoup(html, 'html.parser')
    assert soup.select_one('.dn-row-date').get_text(' ', strip=True) == 'Wed, Oct 21'
    assert 'Ends at' not in soup.get_text()
    assert not soup.select('.dn-row-time')


def test_rendering_end_only_fact_keeps_the_canonical_source_row_unchanged(monkeypatch):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id=None)
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: False)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: False)
    sender._v2_rendered_op_items = []
    sender._v2_rendered_op_rows = []
    source = {'title': 'School conference', 'event_id': 'conference-source',
              'date': '2026-10-21', 'time': '', 'start_time': '2026-10-21',
              'end_time': '2026-10-22T12:30:00', 'all_day': False,
              'source_email_id': 'fixture-source', 'child': 'Avery'}
    original = deepcopy(source)
    html = sender._v2_one_brain_row(source, 'event')
    assert 'Ends at 12:30 PM' in html
    assert source == original
    assert sender._v2_rendered_op_items == [('event', original)]
    row = letter_standard.parse(html, letter_day=date(2026, 10, 16))['rows'][0]
    assert row['time'] == ''
    assert row['end_date'] == '2026-10-22'
