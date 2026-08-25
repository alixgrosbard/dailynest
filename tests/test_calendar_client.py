"""Google Calendar write path — date parsing, not the live API.

The founder just got a Calendar tap. A malformed start time puts the
event on the wrong day. These tests pin the helpers that build the
event body. The Google service is a mock.
"""
from unittest.mock import MagicMock

from googleapiclient.errors import HttpError

from calendar_client import CalendarClient


def _client():
    c = CalendarClient.__new__(CalendarClient)
    c.calendar_id = 'primary'
    c.timezone = 'America/New_York'
    c.service = MagicMock()
    return c


def test_normalize_space_time_gains_seconds():
    c = _client()
    assert c._normalize_datetime('2026-05-02 10:30') == '2026-05-02T10:30:00'


def test_normalize_date_only_defaults_to_nine():
    c = _client()
    assert c._normalize_datetime('2026-05-02') == '2026-05-02T09:00:00'


def test_normalize_iso_missing_seconds():
    c = _client()
    assert c._normalize_datetime('2026-05-02T10:30') == '2026-05-02T10:30:00'


def test_normalize_keeps_full_iso():
    c = _client()
    assert c._normalize_datetime('2026-05-02T10:30:00') == '2026-05-02T10:30:00'


def test_all_day_event_ends_the_next_day():
    c = _client()
    created = {'htmlLink': 'https://calendar.google.com/event'}
    c.service.events.return_value.insert.return_value.execute.return_value = (
        created)

    out = c.add_event('Picture day', '2026-09-08', all_day=True)

    assert out is created
    body = c.service.events.return_value.insert.call_args.kwargs['body']
    assert body['start'] == {'date': '2026-09-08'}
    assert body['end'] == {'date': '2026-09-09'}
    assert 'dateTime' not in body['start']


def test_timed_event_defaults_to_one_hour():
    c = _client()
    c.service.events.return_value.insert.return_value.execute.return_value = {
        'htmlLink': 'x'}

    c.add_event('Soccer', '2026-09-08 15:00')

    body = c.service.events.return_value.insert.call_args.kwargs['body']
    assert body['start']['dateTime'] == '2026-09-08T15:00:00'
    assert body['end']['dateTime'] == '2026-09-08T16:00:00'
    assert body['start']['timeZone'] == 'America/New_York'


def test_delete_event_is_false_on_http_error():
    c = _client()
    c.service.events.return_value.delete.return_value.execute.side_effect = (
        HttpError())
    assert c.delete_event('evt-1') is False


def test_get_event_is_none_on_http_error():
    c = _client()
    c.service.events.return_value.get.return_value.execute.side_effect = (
        HttpError())
    assert c.get_event('evt-1') is None
