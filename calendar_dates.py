"""One convention for the last day of an all-day item.

A stored end (pending_events.end_time, a letter row's end_date, a published
school-calendar row's end_date) is the INCLUSIVE last day: a camp that runs
Nov 2 to Nov 6 stores end 2026-11-06. Every outbound calendar format reads
the end of an all-day item as EXCLUSIVE: Google's template link and API, and
iCalendar's DTEND;VALUE=DATE. So every outbound path converts through
`allday_exclusive_end`, and nothing else adds or subtracts that day.

The one inbound direction (a published .ics, whose DTEND is exclusive) is
converted back to the inclusive last day when it is imported, in
school_calendar.parse_ics, so what is stored always follows this rule.

An end that is missing, unreadable, or on or before the start is a single
day. Timed events are not handled here: an explicit end datetime is used as
written and no end means one hour, in each caller.
"""
from datetime import date, datetime, timedelta
from typing import Optional


def parse_day(value) -> Optional[date]:
    """The YYYY-MM-DD day at the front of a stored date or datetime, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def allday_last_day(start, end=None) -> date:
    """Inclusive last day of an all-day item. Raises ValueError when the
    start is not a date; an unreadable end, or one before the start, is a
    single day."""
    first = parse_day(start)
    if first is None:
        raise ValueError(f'unreadable all-day start: {start!r}')
    last = parse_day(end)
    if last is None or last < first:
        return first
    return last


def allday_exclusive_end(start, end=None) -> date:
    """The exclusive end of an all-day item (the day after its last day),
    which is what Google Calendar and iCalendar both expect."""
    return allday_last_day(start, end) + timedelta(days=1)
