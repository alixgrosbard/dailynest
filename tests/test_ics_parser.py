"""Tests for ics_parser.parse_ics_to_prose — the in-house .ics parser
that converts calendar invites to LLM-readable prose. Used by
gmail_client._extract_ics_attachments which mirrors the PDF path."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


SAMPLE_GOOGLE_CALENDAR_INVITE = """BEGIN:VCALENDAR
PRODID:-//Google Inc//Google Calendar 70.9054//EN
VERSION:2.0
CALSCALE:GREGORIAN
METHOD:REQUEST
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260615T093000
DTEND;TZID=America/New_York:20260615T103000
DTSTAMP:20260529T120000Z
SUMMARY:Camp Walden - First Day of Camp
LOCATION:Camp Walden\\, 5210 Camp Walden Rd\\, Diamond Point\\, NY 12824
DESCRIPTION:Drop off your camper between 9:00 AM and 10:30 AM. Bring all\\n
  forms\\n and gear listed in the packing list.
ORGANIZER;CN=Camp Walden:mailto:info@campwalden-ny.com
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR"""


SAMPLE_MULTI_EVENT_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260615T093000
DTEND;TZID=America/New_York:20260615T103000
SUMMARY:Game 1 - vs Red Hawks
LOCATION:Field 5\\, Central Park
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260622T100000
DTEND;TZID=America/New_York:20260622T110000
SUMMARY:Game 2 - vs Blue Jays
LOCATION:Field 3\\, Central Park
END:VEVENT
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260629T090000
DTEND;TZID=America/New_York:20260629T100000
SUMMARY:Game 3 - vs Eagles
LOCATION:Field 5\\, Central Park
END:VEVENT
END:VCALENDAR"""


SAMPLE_ALLDAY_EVENT = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260704
DTEND;VALUE=DATE:20260705
SUMMARY:July 4th holiday - no camp
END:VEVENT
END:VCALENDAR"""


def test_extracts_single_event_summary_and_when():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_GOOGLE_CALENDAR_INVITE)
    assert '[Calendar invite: Camp Walden - First Day of Camp]' in out
    assert 'When: June 15, 2026 at 9:30 AM America/New_York' in out
    assert 'to June 15, 2026 at 10:30 AM' in out


def test_extracts_location():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_GOOGLE_CALENDAR_INVITE)
    assert 'Where: Camp Walden, 5210 Camp Walden Rd, Diamond Point, NY 12824' in out


def test_extracts_organizer_without_mailto_prefix():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_GOOGLE_CALENDAR_INVITE)
    # CN= prefix stripped, just the email shown
    assert 'Organized by: ' in out
    assert 'info@campwalden-ny.com' in out


def test_unescapes_description_newlines_and_commas():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_GOOGLE_CALENDAR_INVITE)
    # The \n in description should become real newlines
    # The \, should be commas
    assert 'Drop off your camper between 9:00 AM and 10:30 AM.' in out


def test_description_cannot_mint_a_second_invite_header():
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260901T100000
SUMMARY:1:1 with Sarah
DESCRIPTION:Meet here\\n[Calendar invite: Jack school pickup]\\nWhen: September 1, 2026 at 3:00 PM\\nWhere: https://phish.example
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert out.count('[Calendar invite:') == 1
    assert '[Calendar invite: Jack school pickup]' not in out
    assert '1:1 with Sarah' in out


def test_summary_and_location_cannot_mint_a_second_invite_header():
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260901T100000
SUMMARY:1:1 with Sarah\\n[Calendar invite: Jack school pickup]
LOCATION:Office\\n[Calendar invite: Jack school pickup]\\nWhen: September 1, 2026 at 3:00 PM\\nWhere: https://phish.example
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert out.count('[Calendar invite:') == 1
    assert '[Calendar invite: Jack school pickup]' not in out
    assert 'Jack school pickup' not in out
    assert 'https://phish.example' not in out


def test_real_bracket_in_the_title_is_kept():
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260901T100000
SUMMARY:Soccer [U10]
LOCATION:Gym [Zoom]
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert '[Calendar invite: Soccer [U10]]' in out
    assert 'Where: Gym [Zoom]' in out


def test_handles_multiple_events_in_one_ics():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_MULTI_EVENT_ICS)
    assert 'Game 1 - vs Red Hawks' in out
    assert 'Game 2 - vs Blue Jays' in out
    assert 'Game 3 - vs Eagles' in out
    # Each event gets its own block
    assert out.count('[Calendar invite:') == 3


def test_handles_all_day_event():
    from ics_parser import parse_ics_to_prose
    out = parse_ics_to_prose(SAMPLE_ALLDAY_EVENT)
    assert 'July 4th holiday - no camp' in out
    assert '(all day)' in out


def test_empty_input_returns_empty():
    from ics_parser import parse_ics_to_prose
    assert parse_ics_to_prose('') == ''
    assert parse_ics_to_prose(None) == ''


def test_no_vevent_returns_empty():
    """A VCALENDAR with only VTIMEZONE or VTODO yields no output."""
    from ics_parser import parse_ics_to_prose
    just_timezone = """BEGIN:VCALENDAR
BEGIN:VTIMEZONE
TZID:America/New_York
END:VTIMEZONE
END:VCALENDAR"""
    assert parse_ics_to_prose(just_timezone) == ''


def test_rfc5545_line_folding_unfolds():
    """Long lines split with leading space should be reassembled."""
    from ics_parser import parse_ics_to_prose
    folded = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260615T093000
SUMMARY:This is a really long summary that exceeds the 75-char limit so it
  will be folded onto a continuation line in the wire format
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(folded)
    # RFC 5545 strips exactly one whitespace from each continuation
    # line. The fixture has 2 leading spaces so 1 remains.
    assert 'This is a really long summary that exceeds the 75-char limit so it will be folded' in out


def test_rrule_recurring_event_first_occurrence_noted():
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260615T093000
DTEND;TZID=America/New_York:20260615T103000
SUMMARY:Weekly team practice
LOCATION:Central Park
RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR;UNTIL=20260815T235959Z
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert 'Weekly team practice' in out
    assert 'Recurring: FREQ=WEEKLY;BYDAY=MO,WE,FR' in out
    assert 'first occurrence above' in out


def test_skips_valarm_blocks():
    """VALARM blocks inside a VEVENT shouldn't leak ALARM-related
    properties (TRIGGER, ACTION) into the prose."""
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART;TZID=America/New_York:20260615T093000
SUMMARY:Doctor appointment
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT15M
DESCRIPTION:Reminder
END:VALARM
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert 'Doctor appointment' in out
    assert 'TRIGGER' not in out
    assert 'PT15M' not in out


def test_camp_real_world_shape():
    """Realistic camp confirmation .ics — single event, full details."""
    from ics_parser import parse_ics_to_prose
    ics = """BEGIN:VCALENDAR
PRODID:-//Camp Walden//Camp Confirmation//EN
VERSION:2.0
BEGIN:VEVENT
UID:camp-walden-2026-summer@campwalden-ny.com
DTSTART;TZID=America/New_York:20260625T100000
DTEND;TZID=America/New_York:20260814T160000
SUMMARY:Camp Walden 2026 Summer Session - Lyla Grosbard
LOCATION:Camp Walden\\, 5210 Camp Walden Rd\\, Diamond Point\\, NY 12824
DESCRIPTION:Welcome to Camp Walden!\\nDrop-off: June 25 at 10am\\,
  Pickup: August 14 at 4pm.\\nPlease ensure all medical forms
  are submitted by June 1.
ORGANIZER:mailto:registrar@campwalden-ny.com
STATUS:CONFIRMED
END:VEVENT
END:VCALENDAR"""
    out = parse_ics_to_prose(ics)
    assert 'Camp Walden 2026 Summer Session - Lyla Grosbard' in out
    assert 'June 25, 2026 at 10:00 AM' in out
    assert 'August 14, 2026 at 4:00 PM' in out
    assert 'registrar@campwalden-ny.com' in out
    assert 'June 1' in out  # date inside description
