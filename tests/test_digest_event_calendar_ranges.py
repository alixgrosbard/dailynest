"""Calendar prefill carries complete event ranges without inventing bounds."""

from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
import pytest

from digest_sender import DigestSender


@pytest.fixture(params=[(False, False), (True, False), (False, True), (True, True)],
                ids=['flags-off', 'upgrades', 'changes', 'both'])
def calendar_params(request, monkeypatch):
    upgrades, changes = request.param
    sender = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    monkeypatch.setattr(sender, '_briefing_upgrades_enabled', lambda: upgrades)
    monkeypatch.setattr(sender, '_briefing_schedule_changes_enabled', lambda: changes)

    def render(**facts):
        row = {'title': 'School conference', 'date': '2026-10-21',
               'description': 'Meet with the teacher.', **facts}
        html = sender._v2_one_brain_row(row, 'event')
        soup = BeautifulSoup(html, 'html.parser')
        link = next(a for a in soup.select('a') if a.get_text() == '+Calendar')
        params = parse_qs(urlparse(link['href']).query)
        assert params['text'] == ['School conference']
        assert params['details'] == ['Meet with the teacher.']
        return params

    return render


@pytest.mark.parametrize(('facts', 'dates'), [
    ({'time': '10:00 AM', 'end_time': '2026-10-21T12:30:00'},
     '20261021T100000/20261021T123000'),
    ({'time': '10:00 AM', 'end_time': '2026-10-21T12:30:00-04:00'},
     '20261021T140000Z/20261021T163000Z'),
    ({'time': '10:00 AM', 'end_date': '2026-10-21T12:30:00-04:00'},
     '20261021T140000Z/20261021T163000Z'),
    ({'time': '10:00 AM', 'end_time': '12:30 PM'},
     '20261021T100000/20261021T123000'),
    ({'time': '10:00 AM', 'end_time': '2026-10-22T12:30:00-04:00'},
     '20261021T140000Z/20261022T163000Z'),
    ({'date': '2026-10-21T10:00:00-04:00',
      'end_time': '2026-10-22T12:30:00-05:00'},
     '20261021T140000Z/20261022T173000Z'),
])
def test_complete_timed_range_prefills_its_actual_clocks(calendar_params, facts, dates):
    assert calendar_params(**facts)['dates'] == [dates]


@pytest.mark.parametrize(('facts', 'dates'), [
    ({'all_day': True, 'end_date': '2026-10-21'}, '20261021/20261022'),
    ({'all_day': True, 'end_time': '2026-10-21'}, '20261021/20261022'),
    ({'all_day': True, 'end_date': '2026-10-23'}, '20261021/20261024'),
    ({'end_date': '2026-10-23'}, '20261021/20261024'),
    ({'all_day': True, 'end_time': '2026-10-22T00:00:00'}, '20261021/20261023'),
    ({'date': '2026-12-31', 'all_day': 1, 'end_date': '2027-01-02'},
     '20261231/20270103'),
])
def test_all_day_calendar_uses_the_day_after_the_displayed_last_day(
        calendar_params, facts, dates):
    assert calendar_params(**facts)['dates'] == [dates]


@pytest.mark.parametrize('facts', [
    {'time': '10:00 AM', 'end_date': '2026-10-21'},
    {'time': '11:30 PM', 'end_date': '2026-10-21'},
    {'time': '10:00 AM', 'end_date': '2026-10-22'},
    {'time': '', 'end_time': '2026-10-21T12:30:00'},
    {'time': '', 'all_day': False, 'end_time': '2026-10-22T12:30:00'},
    {'time': '', 'all_day': False, 'end_date': '2026-10-22'},
    {'date': '', 'time': '10:00 AM', 'end_time': '2026-10-21T12:30:00'},
])
def test_incomplete_explicit_range_opens_a_form_with_dates_unfilled(calendar_params, facts):
    assert 'dates' not in calendar_params(**facts)


@pytest.mark.parametrize('end', [
    '2026-10-20T12:30:00', '2026-10-20', '2026-10-21T09:00:00',
    '9:00 AM', '2026-10-22Tnot-a-time', '2026-02-30', 'after lunch',
])
def test_rejected_explicit_end_never_becomes_a_calendar_interval(calendar_params, end):
    assert 'dates' not in calendar_params(time='10:00 AM', end_time=end)


@pytest.mark.parametrize('end', ['2026-10-20', '2026-02-30'])
def test_rejected_all_day_end_does_not_prefill_a_calendar_range(calendar_params, end):
    assert 'dates' not in calendar_params(all_day=True, end_date=end)


@pytest.mark.parametrize(('facts', 'dates'), [
    ({}, '20261021/20261022'),
    ({'date': '2026-10-21T10:00:00'}, '20261021T100000/20261021T110000'),
])
def test_no_end_fact_keeps_existing_calendar_defaults(calendar_params, facts, dates):
    assert calendar_params(**facts)['dates'] == [dates]
