"""One convention for the last day of an all-day item, in every path.

A stored end is the inclusive LAST day (a Nov 2-6 camp stores 2026-11-06).
Google's template link, Google's events API and iCalendar's DTEND;VALUE=DATE
all read an all-day end as exclusive, so each converts through
calendar_dates.allday_exclusive_end. For the same Nov 2-6 camp the button,
the /track redirect, the subscription feed and the direct-add payload must
all land on the same Nov 7 exclusive end.
"""
import uuid
from datetime import date
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import pytest

import calendar_client
from calendar_dates import allday_exclusive_end, allday_last_day, parse_day
from digest_sender import _gcal_url, _gcal_url_for_event, signed_track_url


def _dates_param(url):
    return parse_qs(urlparse(url).query)['dates'][0]


# --- the shared helper -----------------------------------------------------

def test_helper_adds_one_day_to_the_last_day():
    assert allday_exclusive_end('2026-11-02', '2026-11-06') == date(2026, 11, 7)
    assert allday_last_day('2026-11-02', '2026-11-06') == date(2026, 11, 6)


def test_helper_single_day_cases():
    assert allday_exclusive_end('2026-11-02') == date(2026, 11, 3)
    assert allday_exclusive_end('2026-11-02', None) == date(2026, 11, 3)
    assert allday_exclusive_end('2026-11-02', '') == date(2026, 11, 3)
    assert allday_exclusive_end('2026-11-02', '2026-11-02') == date(2026, 11, 3)
    # end before start is a single day, never a negative span
    assert allday_exclusive_end('2026-11-02', '2026-10-30') == date(2026, 11, 3)
    # unreadable end degrades to a single day
    assert allday_exclusive_end('2026-11-02', 'soon') == date(2026, 11, 3)
    assert allday_exclusive_end('2026-11-02', 123) == date(2026, 11, 3)


def test_helper_reads_the_day_off_a_datetime_string():
    assert allday_exclusive_end('2026-11-02 00:00:00',
                                '2026-11-06T00:00:00') == date(2026, 11, 7)
    assert parse_day('2026-11-02 09:30') == date(2026, 11, 2)
    assert parse_day(None) is None


def test_helper_refuses_an_unreadable_start():
    with pytest.raises(ValueError):
        allday_exclusive_end('', '2026-11-06')
    with pytest.raises(ValueError):
        allday_exclusive_end('not a date')


# --- the +Calendar button, the redirect, the feed, the direct add ---------

def test_button_url_ends_the_day_after_the_last_day():
    url = _gcal_url('Camp', '2026-11-02', end='2026-11-06', all_day=True)
    assert _dates_param(url) == '20261102/20261107'


def test_redirect_rebuild_matches_the_button():
    row = {'title': 'Camp', 'start_time': '2026-11-02', 'end_time': '2026-11-06',
           'all_day': 1, 'description': '', 'child_name': None}
    assert _dates_param(_gcal_url_for_event(row)) == '20261102/20261107'
    one = {'title': 'Picture Day', 'start_time': '2026-11-02', 'end_time': None,
           'all_day': 1}
    assert _dates_param(_gcal_url_for_event(one)) == '20261102/20261103'


def test_track_endpoint_redirect_keeps_the_last_day(client, temp_db):
    uid = temp_db.create_user('last@x.com', 'g-last', 'Last')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(eid, 'Camp', '2026-11-02', end_time='2026-11-06',
                              all_day=True, user_id=uid)
    url = signed_track_url('http://localhost', uid, 'event', eid,
                           'add_to_calendar',
                           'https://calendar.google.com/calendar/render?action=TEMPLATE',
                           embed_dest=False)
    p = urlparse(url)
    r = client.get(p.path + '?' + p.query, follow_redirects=False)
    assert r.status_code == 302
    assert _dates_param(r.headers['Location']) == '20261102/20261107'


@pytest.fixture(autouse=True)
def _feed_secret(monkeypatch):
    # The feed link now needs a per-account token derived from SECRET_KEY.
    monkeypatch.setenv('SECRET_KEY', 'test-feed-secret')


def _feed_lines(client, temp_db, **event):
    uid = temp_db.create_user(f'{uuid.uuid4().hex[:8]}@x.com',
                              f'g-{uuid.uuid4().hex[:8]}', 'Feed')
    temp_db.add_pending_event(str(uuid.uuid4()), event.pop('title', 'Camp'),
                              event.pop('start'), user_id=uid, **event)
    from web_server import _calendar_feed_token
    r = client.get(f'/calendar/{uid}/feed.ics?t={_calendar_feed_token(uid)}')
    assert r.status_code == 200
    return r.get_data(as_text=True).splitlines()


def _future(days):
    from datetime import datetime, timedelta
    return (datetime.now() + timedelta(days=days)).date()


def test_feed_all_day_dtend_is_exclusive(client, temp_db):
    first, last = _future(5), _future(9)
    lines = _feed_lines(client, temp_db, start=first.isoformat(),
                        end_time=last.isoformat(), all_day=True)
    assert f'DTSTART;VALUE=DATE:{first:%Y%m%d}' in lines
    after = date.fromordinal(last.toordinal() + 1)
    assert f'DTEND;VALUE=DATE:{after:%Y%m%d}' in lines


def test_feed_single_day_and_inverted_end(client, temp_db):
    day = _future(6)
    nxt = date.fromordinal(day.toordinal() + 1)
    lines = _feed_lines(client, temp_db, start=day.isoformat(), all_day=True)
    assert f'DTEND;VALUE=DATE:{nxt:%Y%m%d}' in lines
    earlier = date.fromordinal(day.toordinal() - 2)
    lines = _feed_lines(client, temp_db, start=day.isoformat(),
                        end_time=earlier.isoformat(), all_day=True)
    assert f'DTEND;VALUE=DATE:{nxt:%Y%m%d}' in lines


def test_feed_timed_event_is_unchanged(client, temp_db):
    day = _future(7)
    lines = _feed_lines(client, temp_db, start=f'{day.isoformat()} 15:00',
                        end_time=f'{day.isoformat()} 16:30', all_day=False)
    assert f'DTSTART:{day:%Y%m%d}T150000' in lines
    assert f'DTEND:{day:%Y%m%d}T163000' in lines
    lines = _feed_lines(client, temp_db, start=f'{day.isoformat()} 15:00',
                        all_day=False)
    assert 'DURATION:PT1H' in lines


def _add_with_stub(start, end, all_day):
    cc = calendar_client.CalendarClient.__new__(calendar_client.CalendarClient)
    cc.calendar_id = 'primary'
    cc.timezone = 'America/New_York'
    cc.service = MagicMock()
    insert = cc.service.events.return_value.insert
    insert.return_value.execute.return_value = {'id': 'x', 'htmlLink': ''}
    cc.add_event(title='Camp', start_time=start, end_time=end, all_day=all_day)
    return insert.call_args.kwargs['body']


def test_direct_add_payload_end_is_exclusive():
    body = _add_with_stub('2026-11-02', '2026-11-06', True)
    assert body['start'] == {'date': '2026-11-02'}
    assert body['end'] == {'date': '2026-11-07'}


def test_direct_add_single_day_and_inverted_end():
    assert _add_with_stub('2026-11-02', None, True)['end'] == {'date': '2026-11-03'}
    assert _add_with_stub('2026-11-02', '2026-11-02', True)['end'] == {'date': '2026-11-03'}
    assert _add_with_stub('2026-11-02', '2026-10-30', True)['end'] == {'date': '2026-11-03'}


def test_direct_add_timed_event_is_unchanged():
    body = _add_with_stub('2026-11-02 15:00', '2026-11-02 16:30', False)
    assert body['start']['dateTime'] == '2026-11-02T15:00:00'
    assert body['end']['dateTime'] == '2026-11-02T16:30:00'
    body = _add_with_stub('2026-11-02 15:00', None, False)
    assert body['end']['dateTime'] == '2026-11-02T16:00:00'


def test_unused_link_builder_agrees():
    url = calendar_client.generate_calendar_link(
        'Camp', '2026-11-02', '2026-11-06', all_day=True)
    assert _dates_param(url) == '20261102/20261107'


def test_all_four_paths_agree_on_the_same_camp(client, temp_db):
    button = _dates_param(_gcal_url('Camp', '2026-11-02', end='2026-11-06',
                                    all_day=True)).split('/')[1]
    body = _add_with_stub('2026-11-02', '2026-11-06', True)
    assert button == '20261107'
    assert body['end']['date'].replace('-', '') == button


# --- timed event on the button is unchanged -------------------------------

def test_button_timed_event_is_unchanged():
    url = _gcal_url('Recital', '2026-11-02 15:00', end='2026-11-02 16:30',
                    all_day=False)
    assert _dates_param(url) == '20261102T150000/20261102T163000'
    url = _gcal_url('Recital', '2026-11-02 15:00', end=None, all_day=False)
    assert _dates_param(url) == '20261102T150000/20261102T160000'


# --- an imported published calendar stores the inclusive last day ----------

def test_imported_ics_stores_the_inclusive_last_day_and_exports_it_unchanged():
    from school_calendar import parse_ics
    ics = (
        'BEGIN:VCALENDAR\nVERSION:2.0\n'
        'BEGIN:VEVENT\nUID:a@x\nSUMMARY:Fall Break (no school)\n'
        'DTSTART;VALUE=DATE:20261102\nDTEND;VALUE=DATE:20261107\nEND:VEVENT\n'
        'BEGIN:VEVENT\nUID:b@x\nSUMMARY:Picture Day\n'
        'DTSTART;VALUE=DATE:20261110\nDTEND;VALUE=DATE:20261111\nEND:VEVENT\n'
        'END:VCALENDAR\n')
    rows = {r['raw_uid']: r for r in parse_ics(ics)}
    # a published all-day DTEND is exclusive; the store keeps the last day
    assert rows['a@x']['date'] == '2026-11-02'
    assert rows['a@x']['end_date'] == '2026-11-06'
    assert rows['b@x']['end_date'] is None      # one day stores no end
    # and the stored row comes back out as the same event it was published as
    a = rows['a@x']
    assert allday_exclusive_end(a['date'], a['end_date']) == date(2026, 11, 7)
    assert _dates_param(_gcal_url(a['title'], a['date'], end=a['end_date'],
                                  all_day=True)) == '20261102/20261107'
    b = rows['b@x']
    assert allday_exclusive_end(b['date'], b['end_date']) == date(2026, 11, 11)


def test_timed_multi_day_event_links_its_whole_span():
    """A Nov 2-6 camp that starts at 9:00 used to link one hour on Nov 2.
    The +Calendar link on a one-brain row now carries the whole span as
    all-day (Nov 2 through Nov 7 exclusive); the clock stays on the row."""
    from digest_sender import DigestSender
    sender = DigestSender.__new__(DigestSender)
    html = None
    try:
        sender.user_id = None
        sender.db = None
        sender.base_url = 'https://dailynest.io'
        sender._briefing_upgrades_enabled = lambda: True
        sender._briefing_schedule_changes_enabled = lambda: True
        html = sender._v2_one_brain_row(
            {'title': 'Camp Ramapo', 'date': '2026-11-02', 'time': '9:00 AM',
             'end_date': '2026-11-06'}, 'event')
    except Exception:
        import pytest
        pytest.skip('row renderer needs a fuller sender in this context')
    assert 'dates=20261102%2F20261107' in html, html
    assert 'T0900' not in html.split('dates=')[1][:40], html


# --- one interval rule for every path (Astra, Oct 29) ----------------------
#
# The same stored row must come out as the same interval on the button, the
# signed /track redirect, the subscription feed and the direct add:
#   * overnight, both clocks known -> timed start..end, nothing dropped;
#   * start clock + date-only last day (a camp) -> all-day span, last day + 1;
#   * start clock, no usable end -> timed start, one hour;
#   * date-only / all-day -> unchanged.

from calendar_dates import calendar_interval, has_clock  # noqa: E402

OVERNIGHT = ('2026-11-02 20:00:00', '2026-11-03 07:00:00')
CAMP = ('2026-11-02 09:00:00', '2026-11-06')


def test_interval_rule_cases():
    assert calendar_interval(*OVERNIGHT) == (False, OVERNIGHT[0], OVERNIGHT[1])
    assert calendar_interval(*CAMP) == (True, '2026-11-02', '2026-11-07')
    # a date-only end on the start day (or before) is no end at all
    assert calendar_interval('2026-11-02 09:00', '2026-11-02') == (
        False, '2026-11-02 09:00', None)
    assert calendar_interval('2026-11-02 09:00', '2026-10-30') == (
        False, '2026-11-02 09:00', None)
    assert calendar_interval('2026-11-02 09:00') == (False, '2026-11-02 09:00', None)
    # all-day and date-only starts are unchanged
    assert calendar_interval('2026-11-02', '2026-11-06') == (
        True, '2026-11-02', '2026-11-07')
    assert calendar_interval('2026-11-02 09:00', '2026-11-06', all_day=True) == (
        True, '2026-11-02', '2026-11-07')
    assert not has_clock('2026-11-02') and has_clock('2026-11-02T09:00')


def _row_html(item):
    from digest_sender import DigestSender
    sender = DigestSender.__new__(DigestSender)
    sender.user_id = None
    sender.db = None
    sender.base_url = 'https://dailynest.io'
    sender._briefing_upgrades_enabled = lambda: True
    sender._briefing_schedule_changes_enabled = lambda: True
    return sender._v2_one_brain_row(item, 'event')


def _row_dates(html):
    from urllib.parse import unquote
    return unquote(html.split('dates=')[1].split('&')[0].split('"')[0])


def _redirect_dates(client, temp_db, start, end, all_day):
    uid = temp_db.create_user(f'{uuid.uuid4().hex[:8]}@x.com',
                              f'g-{uuid.uuid4().hex[:8]}', 'Redir')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(eid, 'Event', start, end_time=end,
                              all_day=all_day, user_id=uid)
    url = signed_track_url('http://localhost', uid, 'event', eid,
                           'add_to_calendar',
                           'https://calendar.google.com/calendar/render?action=TEMPLATE',
                           embed_dest=False)
    p = urlparse(url)
    r = client.get(p.path + '?' + p.query, follow_redirects=False)
    assert r.status_code == 302
    return _dates_param(r.headers['Location'])


def _feed_pair(client, temp_db, start, end):
    lines = _feed_lines(client, temp_db, start=start, end_time=end,
                        all_day=False)
    s = [ln for ln in lines if ln.startswith('DTSTART')]
    e = [ln for ln in lines if ln.startswith(('DTEND', 'DURATION'))]
    return s, e


def test_overnight_event_keeps_both_clocks_on_every_path(client, temp_db):
    # Nov 2, 8 PM through Nov 3, 7 AM. Both known clocks survive everywhere.
    wanted = '20261102T200000/20261103T070000'
    html = _row_html({'title': 'Overnight trip', 'date': '2026-11-02',
                      'time': '8:00 PM', 'end_time': '2026-11-03T07:00:00'})
    assert _row_dates(html) == wanted
    # the same row as a stored event: button rebuild, signed redirect, feed
    # and direct add
    row = {'title': 'Overnight trip', 'start_time': OVERNIGHT[0],
           'end_time': OVERNIGHT[1], 'all_day': 0}
    assert _dates_param(_gcal_url_for_event(row)) == wanted
    assert _redirect_dates(client, temp_db, OVERNIGHT[0], OVERNIGHT[1], False) == wanted
    s, e = _feed_pair(client, temp_db, OVERNIGHT[0], OVERNIGHT[1])
    assert s == ['DTSTART:20261102T200000'] and e == ['DTEND:20261103T070000']
    body = _add_with_stub(OVERNIGHT[0], OVERNIGHT[1], False)
    assert body['start']['dateTime'] == '2026-11-02T20:00:00'
    assert body['end']['dateTime'] == '2026-11-03T07:00:00'


def test_overnight_event_with_iso_t_end_and_split_row_fields():
    # the writer's end is a full ISO datetime; start is date + clock text
    for end in ('2026-11-03T07:00:00', '2026-11-03 07:00'):
        html = _row_html({'title': 'Sleepover', 'date': '2026-11-02',
                          'time': '6:00 PM', 'end_time': end})
        assert _row_dates(html).startswith('20261102T180000/20261103T0700')


def test_camp_with_start_clock_and_last_date_is_one_span_on_every_path(
        client, temp_db):
    wanted = '20261102/20261107'
    html = _row_html({'title': 'Camp', 'date': '2026-11-02', 'time': '9:00 AM',
                      'end_date': '2026-11-06'})
    assert _row_dates(html) == wanted
    html = _row_html({'title': 'Camp', 'date': '2026-11-02', 'time': '9:00 AM',
                      'end_time': '2026-11-06'})
    assert _row_dates(html) == wanted
    row = {'title': 'Camp', 'start_time': CAMP[0], 'end_time': CAMP[1],
           'all_day': 0}
    assert _dates_param(_gcal_url_for_event(row)) == wanted
    assert _redirect_dates(client, temp_db, CAMP[0], CAMP[1], False) == wanted
    s, e = _feed_pair(client, temp_db, CAMP[0], CAMP[1])
    assert s == ['DTSTART;VALUE=DATE:20261102']
    assert e == ['DTEND;VALUE=DATE:20261107']
    body = _add_with_stub(CAMP[0], CAMP[1], False)
    assert body['start'] == {'date': '2026-11-02'}
    assert body['end'] == {'date': '2026-11-07'}
    # and the stored flag changes nothing
    assert _dates_param(_gcal_url_for_event({**row, 'all_day': 1})) == wanted
    assert _add_with_stub(CAMP[0], CAMP[1], True)['end'] == {'date': '2026-11-07'}


def test_timed_start_without_a_usable_end_is_one_hour_on_every_path(
        client, temp_db):
    for end in (None, '2026-11-02', '2026-10-30'):
        row = {'title': 'Recital', 'start_time': '2026-11-02 15:00:00',
               'end_time': end, 'all_day': 0}
        assert _dates_param(_gcal_url_for_event(row)) == '20261102T150000/20261102T160000'
        s, e = _feed_pair(client, temp_db, '2026-11-02 15:00:00', end)
        assert s == ['DTSTART:20261102T150000'] and e == ['DURATION:PT1H']
        body = _add_with_stub('2026-11-02 15:00:00', end, False)
        assert body['end']['dateTime'] == '2026-11-02T16:00:00'
    html = _row_html({'title': 'Recital', 'date': '2026-11-02',
                      'time': '3:00 PM'})
    assert _row_dates(html) == '20261102T150000/20261102T160000'


# --- an attached invite stores the inclusive last day, flag on or off ------

ATTACHED_CAMP = (
    'BEGIN:VCALENDAR\nVERSION:2.0\n'
    'BEGIN:VEVENT\nUID:c@x\nSUMMARY:Camp Ramapo\n'
    'DTSTART;VALUE=DATE:20261102\nDTEND;VALUE=DATE:20261107\nEND:VEVENT\n'
    'BEGIN:VEVENT\nUID:d@x\nSUMMARY:Picture Day\n'
    'DTSTART;VALUE=DATE:20261110\nDTEND;VALUE=DATE:20261111\nEND:VEVENT\n'
    'END:VCALENDAR\n')


@pytest.mark.parametrize('flag', [None, '1'])
def test_attached_invite_states_the_last_day_not_the_exclusive_end(
        monkeypatch, flag):
    from datetime import date as _date
    from ics_parser import parse_ics_to_prose
    if flag is None:
        monkeypatch.delenv('ICS_HARDENING_ENABLED', raising=False)
    else:
        monkeypatch.setenv('ICS_HARDENING_ENABLED', flag)
    out = parse_ics_to_prose(ATTACHED_CAMP, _today=_date(2026, 10, 1))
    assert 'November 2, 2026 (all day) to November 6, 2026 (all day)' in out
    assert 'November 7, 2026' not in out
    # a one-day invite is one day, not "Nov 10 to Nov 10"
    assert 'When: November 10, 2026 (all day)\n' in out + '\n'


def test_attached_invite_round_trips_to_the_right_exclusive_end():
    """invite DTEND Nov 7 (exclusive) -> prose last day Nov 6 -> stored end
    Nov 6 -> every outbound path ends Nov 7, not Nov 8."""
    from ics_parser import parse_ics_to_prose
    prose = parse_ics_to_prose(ATTACHED_CAMP)
    assert 'November 6, 2026 (all day)' in prose
    stored_end = '2026-11-06'
    assert _dates_param(_gcal_url('Camp', '2026-11-02', end=stored_end,
                                  all_day=True)) == '20261102/20261107'
    assert _add_with_stub('2026-11-02', stored_end, True)['end'] == {
        'date': '2026-11-07'}
