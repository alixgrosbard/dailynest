"""One convention for the last day of an all-day item.

A stored end (pending_events.end_time, a letter row's end_date, a published
school-calendar row's end_date) is the INCLUSIVE last day: a camp that runs
Nov 2 to Nov 6 stores end 2026-11-06. Every outbound calendar format reads
the end of an all-day item as EXCLUSIVE: Google's template link and API, and
iCalendar's DTEND;VALUE=DATE. So every outbound path converts through
`allday_exclusive_end`, and nothing else adds or subtracts that day.

The inbound direction (an .ics, whose all-day DTEND is exclusive) is
converted back to the inclusive last day when it is imported: in
school_calendar.parse_ics for a published calendar and in
ics_parser._format_ics_datetime (always, not only with hardening) for an
attached invite, so what is stored and what the writer reads follows this
rule.

An end that is missing, unreadable, or on or before the start is a single
day.

`calendar_interval` is the ONE decision every outbound path uses for the
same stored row (the +Calendar button, the /track redirect, the
subscription feed, the direct add):

  * an all-day row, or a start with no clock, is an all-day span from the
    start through the exclusive end above;
  * a start with a clock and an end that is only a DATE on a later day (a
    camp "9:00 AM, last day Nov 6") is the same all-day span. The clock stays
    on the letter row; no path invents an end clock, and no path drops the
    remaining days;
  * a start with a clock and an end that has a clock is a timed interval
    from the start to that end exactly as written, including across
    midnight (an overnight trip keeps both clocks);
  * a start with a clock and no usable end (missing, or a date on or before
    the start day) is a timed start with no end; each caller applies its own
    one-hour default.
"""
from datetime import date, datetime, timedelta
from typing import NamedTuple, Optional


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


def has_clock(value) -> bool:
    """True when a stored date/datetime string carries a time of day."""
    if value is None:
        return False
    if isinstance(value, datetime):
        return True
    if isinstance(value, date):
        return False
    return ':' in str(value).strip()


class CalendarInterval(NamedTuple):
    """all_day: start/end are YYYY-MM-DD with end EXCLUSIVE (never None).
    Timed: start is the stored start as written; end is the stored end as
    written when it has a clock, else None (the caller defaults it)."""
    all_day: bool
    start: str
    end: Optional[str]


def calendar_interval(start, end=None, all_day=False) -> CalendarInterval:
    """The one interval a stored start/end becomes on every calendar path.
    Raises ValueError only when an all-day interval has an unreadable start.
    """
    start_s = str(start or '').strip()
    end_s = str(end or '').strip()
    first = parse_day(start_s)
    last = parse_day(end_s)
    clock_start = has_clock(start_s)
    date_only_span = (clock_start and not has_clock(end_s)
                      and first is not None and last is not None
                      and last > first)
    if all_day or not clock_start or date_only_span:
        exclusive = allday_exclusive_end(start_s, end_s)  # ValueError if unreadable
        return CalendarInterval(True, first.isoformat(), exclusive.isoformat())
    return CalendarInterval(False, start_s,
                            end_s if has_clock(end_s) else None)
