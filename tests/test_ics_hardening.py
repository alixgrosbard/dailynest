"""ICS hardening (camp readiness, 2026-06-27).

Four deterministic edits behind ICS_HARDENING_ENABLED (default OFF):
  1. Skip CANCELLED VEVENTs.
  2. Future-only: drop past one-offs; roll RRULE rows to the next occurrence.
  3. Convert UTC/TZID times into the user's timezone.
  4. All-day DTEND is exclusive (RFC 5545) — subtract one day.

Flag OFF must reproduce the pre-hardening output exactly (covered by the
existing test_ics_parser.py suite).
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from ics_parser import parse_ics_to_prose


# ---- (1) CANCELLED ----

CANCELLED_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260815T093000
SUMMARY:Field Trip CANCELLED ONE
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260815T093000
SUMMARY:Field Trip THAT HAPPENS
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR"""


def test_cancelled_dropped_when_flag_on(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(CANCELLED_ICS, _today=date(2026, 1, 1))
    assert 'Field Trip THAT HAPPENS' in out
    assert 'Field Trip CANCELLED ONE' not in out


def test_cancelled_kept_when_flag_off(monkeypatch):
    monkeypatch.delenv('ICS_HARDENING_ENABLED', raising=False)
    out = parse_ics_to_prose(CANCELLED_ICS)
    assert 'Field Trip CANCELLED ONE' in out
    assert 'Status: CANCELLED' in out


# ---- (2) Future-only one-off ----

PAST_AND_FUTURE_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260101T093000
SUMMARY:Last Winter Concert
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260901T093000
SUMMARY:Fall Open House
END:VEVENT
END:VCALENDAR"""


def test_past_oneoff_dropped_future_kept(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(PAST_AND_FUTURE_ICS, _today=date(2026, 6, 27))
    assert 'Fall Open House' in out
    assert 'Last Winter Concert' not in out


def test_past_oneoff_kept_when_flag_off(monkeypatch):
    monkeypatch.delenv('ICS_HARDENING_ENABLED', raising=False)
    out = parse_ics_to_prose(PAST_AND_FUTURE_ICS, _today=date(2026, 6, 27))
    assert 'Last Winter Concert' in out


# ---- (2) RRULE roll-forward ----

WEEKLY_RRULE_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260105T090000
DTEND;TZID=America/New_York:20260105T100000
SUMMARY:Monday Chess Club
RRULE:FREQ=WEEKLY;BYDAY=MO
END:VEVENT
END:VCALENDAR"""


def test_rrule_rolls_to_next_future_occurrence(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(WEEKLY_RRULE_ICS, _today=date(2026, 6, 29))
    assert 'Monday Chess Club' in out
    # Next Monday occurrence on/after 2026-06-29 is 2026-06-29 itself.
    assert 'June 29, 2026' in out
    # The stale first DTSTART must not be emitted as the When.
    assert 'January 5, 2026' not in out


ENDED_RRULE_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260105T090000
SUMMARY:Spring Reading Group
RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20260330T235959Z
END:VEVENT
END:VCALENDAR"""


def test_rrule_ended_is_dropped(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(ENDED_RRULE_ICS, _today=date(2026, 6, 29))
    assert 'Spring Reading Group' not in out


# ---- (3) Timezone conversion ----

UTC_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART:20260915T140000Z
SUMMARY:Online Webinar
END:VEVENT
END:VCALENDAR"""


def test_utc_converted_to_user_tz(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(UTC_ICS, user_tz='America/Los_Angeles',
                             _today=date(2026, 1, 1))
    assert 'September 15, 2026 at 7:00 AM America/Los_Angeles' in out
    assert '7:00 AM UTC' not in out


TZID_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260915T093000
SUMMARY:Eastern Meeting
END:VEVENT
END:VCALENDAR"""


def test_tzid_converted_to_user_tz(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(TZID_ICS, user_tz='America/Los_Angeles',
                             _today=date(2026, 1, 1))
    assert 'September 15, 2026 at 6:30 AM America/Los_Angeles' in out


def test_tz_not_converted_when_flag_off(monkeypatch):
    monkeypatch.delenv('ICS_HARDENING_ENABLED', raising=False)
    out = parse_ics_to_prose(UTC_ICS, user_tz='America/Los_Angeles')
    assert 'September 15, 2026 at 2:00 PM UTC' in out


# ---- (4) All-day DTEND exclusive ----

ALLDAY_RANGE_ICS = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260703
DTEND;VALUE=DATE:20260705
SUMMARY:Family Camp Weekend
END:VEVENT
END:VCALENDAR"""


def test_allday_dtend_exclusive_when_flag_on(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    out = parse_ics_to_prose(ALLDAY_RANGE_ICS, _today=date(2026, 1, 1))
    # Fri (Jul 3) to exclusive Sun (Jul 5) -> reads Jul 3 to Jul 4 (Sat).
    assert 'July 3, 2026 (all day)' in out
    assert 'July 4, 2026 (all day)' in out
    assert 'July 5, 2026' not in out


def test_allday_dtend_exclusive_even_when_flag_off(monkeypatch):
    # Reading an exclusive all-day DTEND as the last day adds a day to every
    # imported camp, so it is a correctness fix, not hardening.
    monkeypatch.delenv('ICS_HARDENING_ENABLED', raising=False)
    out = parse_ics_to_prose(ALLDAY_RANGE_ICS)
    assert 'July 3, 2026 (all day) to July 4, 2026 (all day)' in out
    assert 'July 5, 2026' not in out


# ---- fail-open ----

def test_unknown_rrule_keeps_event_unchanged(monkeypatch):
    monkeypatch.setenv('ICS_HARDENING_ENABLED', '1')
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260105T090000
SUMMARY:Odd Recurrence
RRULE:FREQ=HOURLY;INTERVAL=2
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics, _today=date(2026, 6, 29))
    # Can't evaluate FREQ=HOURLY -> keep the event (fail open), don't drop.
    assert 'Odd Recurrence' in out
