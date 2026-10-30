"""ics_parser.py

Minimal RFC 5545 .ics parser. Mirrors how _extract_pdf_attachments
works: extracts VEVENT blocks from .ics attachments, converts each to
readable prose, returns the concatenation so the parser can append it
to the email body with a marker.

Why in-house instead of `icalendar` lib:
  - Avoid a new runtime dependency
  - .ics is line-oriented and the bits we care about (DTSTART, DTEND,
    SUMMARY, LOCATION, DESCRIPTION) are simple to extract
  - Edge cases we don't handle (RRULE recurrence, VALARM, nested
    VTODO/VJOURNAL) we explicitly punt and let the LLM figure out

What we handle:
  - Multiple VEVENT blocks in one file (camp schedules ship many at once)
  - RFC 5545 line folding (long lines split with leading whitespace)
  - Standard text escaping (\\, , \\; , \\n , \\\\)
  - DTSTART/DTEND with or without TZID parameter
  - VALUE=DATE (all-day events) vs VALUE=DATE-TIME (timed)

What we punt on (LLM can deal with the raw values):
  - Complex recurrence (RRULE) — output the first occurrence only,
    note the rule for the LLM
  - VALARM / VTIMEZONE blocks — skipped
  - Inline attachments within .ics — skipped

Anchor: Alix 2026-05-29 — camp planning will be heavily .ics-driven
(most camp confirmations include .ics). The PDF path handles school
newsletters; this is the parallel for calendar invites.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, date
from typing import List, Dict, Optional


def _ics_hardening_enabled() -> bool:
    """ICS hardening (camp readiness, 2026-06-27). DEFAULT OFF — flip on with
    ICS_HARDENING_ENABLED=1/true/yes/on. Read at call time so a Render env flip
    takes effect on the next scan with no redeploy. When on, parse_ics_to_prose
    drops CANCELLED + past one-off events, rolls RRULE rows forward to the next
    future occurrence, and converts UTC/TZID times into the user's timezone.
    All fail-open. (Reading an all-day DTEND as exclusive, RFC 5545, is a
    correctness fix and is NOT behind this flag.)"""
    return os.environ.get('ICS_HARDENING_ENABLED', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _unfold_lines(raw: str) -> List[str]:
    """RFC 5545 says lines longer than 75 chars are split with the
    continuation prefixed by a single whitespace char. Unfold so we
    can parse line-by-line."""
    if not raw:
        return []
    out: List[str] = []
    for line in raw.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        if line.startswith(' ') or line.startswith('\t'):
            if out:
                out[-1] += line[1:]
            continue
        out.append(line)
    return out


# Organizer text can contain newlines and the same header strings
# this module emits. Flatten every free-text field so a planted
# second event cannot look like another VEVENT block.
_PROSE_INVITE_HEADER = re.compile(r'\[Calendar invite:', re.I)


def _prose_safe_text(text: str, cap=500, cut_invite=False) -> str:
    """One line. Never a second [Calendar invite:] block.

    cut_invite: drop a planted header and everything after it (title
    and location). Description keeps the words as notes.
    """
    out = re.sub(r'[\r\n]+', ' ', text or '')
    out = re.sub(r'\s+', ' ', out).strip()
    if cut_invite:
        parts = _PROSE_INVITE_HEADER.split(out, 1)
        out = parts[0].strip()
        if len(parts) > 1:
            out = out.rstrip(']')
    else:
        out = _PROSE_INVITE_HEADER.sub('[invite notes:', out)
    out = out.replace('--- CALENDAR ATTACHMENT (.ics) ---', '')
    out = re.sub(r'\s+', ' ', out).strip()
    if cap and len(out) > cap:
        out = out[:cap] + ' [truncated]'
    return out


def _unescape(value: str) -> str:
    """RFC 5545 text values use these escape sequences:
       \\,  ->  ,
       \\;  ->  ;
       \\n  ->  newline (also \\N)
       \\\\ ->  backslash
    """
    if not value:
        return value
    return (value
            .replace('\\\\', '\x1f')   # placeholder for literal backslash
            .replace('\\n', '\n')
            .replace('\\N', '\n')
            .replace('\\,', ',')
            .replace('\\;', ';')
            .replace('\x1f', '\\'))


def _parse_property_line(line: str) -> Optional[tuple]:
    """Split 'NAME[;PARAM=VAL...]:VALUE' into (name, params_dict, value).

    Examples:
      'SUMMARY:Hello'           -> ('SUMMARY', {}, 'Hello')
      'DTSTART;TZID=America/New_York:20260530T140000'
                                -> ('DTSTART', {'TZID': 'America/New_York'},
                                    '20260530T140000')
    """
    if not line or ':' not in line:
        return None
    head, _, value = line.partition(':')
    parts = head.split(';')
    name = parts[0].strip().upper()
    params: Dict[str, str] = {}
    for p in parts[1:]:
        if '=' in p:
            k, v = p.split('=', 1)
            params[k.strip().upper()] = v.strip()
    return (name, params, value)


def _parse_ics_value(value: str, params: Dict[str, str]):
    """Parse an .ics DATE/DATE-TIME value into structured parts.

    Returns (dt, all_day, is_utc, tzid) on success, or None when the value is
    malformed (so callers fall back to returning the raw value, preserving the
    pre-hardening behavior exactly)."""
    v = value.strip()
    if not v:
        return None
    is_utc = v.endswith('Z')
    if is_utc:
        v = v[:-1]
    tzid = params.get('TZID', '')
    value_type = params.get('VALUE', '').upper()
    if value_type == 'DATE' or (len(v) == 8 and 'T' not in v):
        return (datetime.strptime(v[:8], '%Y%m%d'), True, False, '')
    date_part, _, time_part = v.partition('T')
    if not time_part:
        return None
    if len(time_part) >= 6:
        dt = datetime.strptime(date_part + time_part[:6], '%Y%m%d%H%M%S')
    elif len(time_part) >= 4:
        dt = datetime.strptime(date_part + time_part[:4] + '00', '%Y%m%d%H%M%S')
    else:
        return None
    return (dt, False, is_utc, tzid)


def _convert_to_user_tz(dt: datetime, is_utc: bool, tzid: str,
                        user_tz: Optional[str]):
    """Convert a naive datetime (interpreted in its source UTC/TZID zone) into
    user_tz, returned naive. None when conversion isn't possible/applicable —
    caller then keeps the original time + label (fail-open)."""
    if not user_tz or not (is_utc or tzid):
        return None
    try:
        from zoneinfo import ZoneInfo
        src = ZoneInfo('UTC') if is_utc else ZoneInfo(tzid)
        aware = dt.replace(tzinfo=src)
        return aware.astimezone(ZoneInfo(user_tz)).replace(tzinfo=None)
    except Exception:
        return None


def _format_dt_obj(dt: datetime, all_day: bool, is_utc: bool, tzid: str,
                   user_tz: Optional[str] = None, is_dtend: bool = False) -> str:
    """Format a parsed datetime to prose. user_tz (when set) converts UTC/TZID
    timed values into the user's zone. is_dtend makes an all-day DTEND
    exclusive per RFC 5545 by subtracting one day before formatting."""
    if all_day:
        d = dt
        if is_dtend:
            d = d - timedelta(days=1)
        return d.strftime('%B %-d, %Y') + ' (all day)'
    label = ' UTC' if is_utc else (f' {tzid}' if tzid else '')
    converted = _convert_to_user_tz(dt, is_utc, tzid, user_tz)
    if converted is not None:
        dt = converted
        label = f' {user_tz}'
    return dt.strftime('%B %-d, %Y at %-I:%M %p') + label


def _format_ics_datetime(value: str, params: Dict[str, str],
                         user_tz: Optional[str] = None,
                         is_dtend: bool = False) -> str:
    """Convert an .ics datetime value to human-readable prose so the
    LLM has clean dates to extract.

    Inputs we see in the wild:
      '20260530T140000'                 -> 'May 30, 2026 at 2:00 PM'
      '20260530T140000Z'                -> 'May 30, 2026 at 2:00 PM UTC'
      '20260530'                        -> 'May 30, 2026 (all day)'
      With TZID=America/New_York param  -> append ' America/New_York'

    user_tz is hardening-only (default None) and reproduces the pre-hardening
    output byte-for-byte when unset; is_dtend (default False, the DTSTART
    case) is passed True for every DTEND.
    """
    if not value:
        return ''
    try:
        parsed = _parse_ics_value(value, params)
        if parsed is None:
            return value
        dt, all_day, is_utc, tzid = parsed
        return _format_dt_obj(dt, all_day, is_utc, tzid, user_tz, is_dtend)
    except Exception:
        return value


_WEEKDAY_CODES = {'MO': 0, 'TU': 1, 'WE': 2, 'TH': 3, 'FR': 4, 'SA': 5, 'SU': 6}


def _parse_rrule(rule_str: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (rule_str or '').split(';'):
        if '=' in part:
            k, v = part.split('=', 1)
            out[k.strip().upper()] = v.strip()
    return out


def _add_months(dt: datetime, n: int) -> datetime:
    m = dt.month - 1 + n
    year = dt.year + m // 12
    month = m % 12 + 1
    # Clamp day to the last valid day of the target month.
    day = min(dt.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
                       else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return dt.replace(year=year, month=month, day=day)


def _next_rrule_occurrence(start_dt: datetime, rrule_str: str, today: date):
    """Walk an RRULE forward to the first occurrence on/after `today`.

    Returns a datetime (next future occurrence), the string 'ended' (the rule
    provably ran out — UNTIL/COUNT exhausted in the past), or None when the rule
    can't be evaluated (unknown FREQ, parse failure) so the caller fails open and
    keeps the event unchanged."""
    try:
        rule = _parse_rrule(rrule_str)
        freq = rule.get('FREQ', '').upper()
        if freq not in ('DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'):
            return None
        try:
            interval = max(1, int(rule.get('INTERVAL', '1') or '1'))
        except ValueError:
            interval = 1
        until_d = None
        if rule.get('UNTIL'):
            up = _parse_ics_value(rule['UNTIL'], {})
            if up is not None:
                until_d = up[0].date()
        count = None
        if rule.get('COUNT'):
            try:
                count = int(rule['COUNT'])
            except ValueError:
                count = None
        bydays = []
        if freq == 'WEEKLY' and rule.get('BYDAY'):
            for code in rule['BYDAY'].split(','):
                c = code.strip().upper()[-2:]
                if c in _WEEKDAY_CODES:
                    bydays.append(_WEEKDAY_CODES[c])

        def _gen():
            if freq == 'WEEKLY' and bydays:
                base_monday = start_dt - timedelta(days=start_dt.weekday())
                wk = 0
                while True:
                    monday = base_monday + timedelta(weeks=wk * interval)
                    for d in sorted(set(bydays)):
                        yield monday + timedelta(days=d)
                    wk += 1
            elif freq == 'WEEKLY':
                i = 0
                while True:
                    yield start_dt + timedelta(weeks=i * interval)
                    i += 1
            elif freq == 'DAILY':
                i = 0
                while True:
                    yield start_dt + timedelta(days=i * interval)
                    i += 1
            elif freq == 'MONTHLY':
                i = 0
                while True:
                    yield _add_months(start_dt, i * interval)
                    i += 1
            else:  # YEARLY
                i = 0
                while True:
                    yield _add_months(start_dt, i * interval * 12)
                    i += 1

        emitted = 0
        for occ in _gen():
            if occ < start_dt:
                continue
            emitted += 1
            if count is not None and emitted > count:
                return 'ended'
            if until_d is not None and occ.date() > until_d:
                return 'ended'
            if occ.date() >= today:
                return occ
            if emitted > 5000:
                return None
        return None
    except Exception:
        return None


def _future_filter_drops(ev: Dict, today: date, user_tz: Optional[str]) -> bool:
    """Decide whether a VEVENT is stale-past and should be dropped, mutating its
    pretty dates forward when an RRULE has a future occurrence. Returns True only
    to DROP. Fails open: any uncertainty keeps the event unchanged."""
    try:
        raw = ev.get('dtstart_raw')
        if not raw:
            return False
        parsed = _parse_ics_value(raw, ev.get('dtstart_params') or {})
        if parsed is None:
            return False
        start_dt, all_day, is_utc, tzid = parsed
        if start_dt.date() >= today:
            return False  # already future — keep as is
        rrule = ev.get('rrule')
        if not rrule:
            return True  # past one-off — drop
        nxt = _next_rrule_occurrence(start_dt, rrule, today)
        if nxt == 'ended':
            return True  # recurrence provably over — drop
        if not isinstance(nxt, datetime):
            return False  # couldn't evaluate — keep unchanged (fail open)
        # Roll the displayed dates forward to the next occurrence.
        ev['dtstart_pretty'] = _format_dt_obj(
            nxt, all_day, is_utc, tzid, user_tz, is_dtend=False)
        end_raw = ev.get('dtend_raw')
        if end_raw:
            ep = _parse_ics_value(end_raw, ev.get('dtend_params') or {})
            if ep is not None:
                end_dt, e_all, e_utc, e_tzid = ep
                new_end = end_dt + (nxt - start_dt)
                ev['dtend_pretty'] = _format_dt_obj(
                    new_end, e_all, e_utc, e_tzid, user_tz, is_dtend=True)
        return False
    except Exception:
        return False


def parse_ics_to_prose(raw: str, user_tz: Optional[str] = None,
                       _today: Optional[date] = None) -> str:
    """Main entry point — converts an entire .ics file (or concatenated
    set of them) into readable prose. Returns empty string if no
    VEVENT blocks found.

    user_tz (e.g. 'America/New_York') is used only when ICS_HARDENING_ENABLED
    is on, to convert UTC/TZID times into the parent's zone. _today is a test
    injection hook for the future-only filter (defaults to date.today()).

    Each VEVENT becomes a small block:

      [Calendar invite: <SUMMARY>]
      When: <DTSTART> to <DTEND>
      Where: <LOCATION>
      Organized by: <ORGANIZER>
      Description: <DESCRIPTION>
      [Recurring: <RRULE>]

    Multiple VEVENTs are separated by blank lines.
    """
    if not raw:
        return ''
    hardening = _ics_hardening_enabled()
    target_tz = user_tz if hardening else None
    today = _today or date.today()
    lines = _unfold_lines(raw)
    events: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None
    skip_until: Optional[str] = None

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if skip_until:
            if line == skip_until:
                skip_until = None
            continue
        if line in ('BEGIN:VALARM', 'BEGIN:VTIMEZONE',
                    'BEGIN:VTODO', 'BEGIN:VJOURNAL', 'BEGIN:VFREEBUSY'):
            skip_until = 'END:' + line[6:]
            continue
        if line == 'BEGIN:VEVENT':
            current = {}
            continue
        if line == 'END:VEVENT':
            if current is not None:
                events.append(current)
                current = None
            continue
        if current is None:
            continue
        parsed = _parse_property_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == 'SUMMARY':
            current['summary'] = _unescape(value)
        elif name == 'DESCRIPTION':
            current['description'] = _unescape(value)
        elif name == 'LOCATION':
            current['location'] = _unescape(value)
        elif name == 'DTSTART':
            current['dtstart_pretty'] = _format_ics_datetime(value, params, target_tz)
            current['dtstart_raw'] = value
            current['dtstart_params'] = params
        elif name == 'DTEND':
            # An all-day DTEND is exclusive (RFC 5545) whatever the hardening
            # flag says: reading it as the last day added a day to every
            # imported camp. Timed values still follow target_tz alone.
            current['dtend_pretty'] = _format_ics_datetime(
                value, params, target_tz, is_dtend=True)
            current['dtend_raw'] = value
            current['dtend_params'] = params
        elif name == 'ORGANIZER':
            # Often 'MAILTO:foo@bar.com' — strip the prefix
            m = re.match(r'(?:mailto:)?(.+)', value, re.IGNORECASE)
            current['organizer'] = (m.group(1).strip()
                                    if m else value.strip())
        elif name == 'RRULE':
            current['rrule'] = value
        elif name == 'STATUS':
            current['status'] = value.upper()

    if not events:
        return ''

    blocks: List[str] = []
    for ev in events:
        if hardening:
            # (1) Drop cancelled events entirely.
            if ev.get('status') == 'CANCELLED':
                continue
            # (2) Future-only: drop past one-offs; roll RRULE rows forward.
            if _future_filter_drops(ev, today, target_tz):
                continue
        title = _prose_safe_text(
            ev.get('summary', '(untitled event)'), cap=200, cut_invite=True
        ) or '(untitled event)'
        lines_out: List[str] = [f'[Calendar invite: {title}]']
        when = ev.get('dtstart_pretty', '')
        if (ev.get('dtend_pretty')
                and ev['dtend_pretty'] != ev.get('dtstart_pretty')):
            when = f"{when} to {ev['dtend_pretty']}".strip()
        if when:
            lines_out.append(f'When: {when}')
        if ev.get('location'):
            where = _prose_safe_text(
                ev['location'], cap=200, cut_invite=True)
            if where:
                lines_out.append(f'Where: {where}')
        if ev.get('organizer'):
            org = _prose_safe_text(
                ev['organizer'], cap=200, cut_invite=True)
            if org:
                lines_out.append(f'Organized by: {org}')
        if ev.get('description'):
            desc = _prose_safe_text(ev['description'])
            if desc:
                lines_out.append(f'Description: {desc}')
        if ev.get('rrule'):
            lines_out.append(f'Recurring: {ev["rrule"]} (first occurrence above)')
        if ev.get('status') and ev['status'] not in ('CONFIRMED', ''):
            lines_out.append(f'Status: {ev["status"]}')
        blocks.append('\n'.join(lines_out))
    return '\n\n'.join(blocks)
