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

import re
from datetime import datetime
from typing import List, Dict, Optional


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


def _format_ics_datetime(value: str, params: Dict[str, str]) -> str:
    """Convert an .ics datetime value to human-readable prose so the
    LLM has clean dates to extract.

    Inputs we see in the wild:
      '20260530T140000'                 -> 'May 30, 2026 at 2:00 PM'
      '20260530T140000Z'                -> 'May 30, 2026 at 2:00 PM UTC'
      '20260530'                        -> 'May 30, 2026 (all day)'
      With TZID=America/New_York param  -> append ' America/New_York'
    """
    if not value:
        return ''
    v = value.strip()
    is_utc = v.endswith('Z')
    if is_utc:
        v = v[:-1]
    tzid = params.get('TZID', '')
    value_type = params.get('VALUE', '').upper()
    try:
        if value_type == 'DATE' or (len(v) == 8 and 'T' not in v):
            dt = datetime.strptime(v[:8], '%Y%m%d')
            return dt.strftime('%B %-d, %Y') + ' (all day)'
        # Timed: YYYYMMDDTHHMMSS or YYYYMMDDTHHMM
        date_part, _, time_part = v.partition('T')
        if not time_part:
            return value
        if len(time_part) >= 6:
            dt = datetime.strptime(date_part + time_part[:6], '%Y%m%d%H%M%S')
        elif len(time_part) >= 4:
            dt = datetime.strptime(date_part + time_part[:4] + '00', '%Y%m%d%H%M%S')
        else:
            return value
        formatted = dt.strftime('%B %-d, %Y at %-I:%M %p')
        if is_utc:
            formatted += ' UTC'
        elif tzid:
            formatted += f' {tzid}'
        return formatted
    except Exception:
        return value


def parse_ics_to_prose(raw: str) -> str:
    """Main entry point — converts an entire .ics file (or concatenated
    set of them) into readable prose. Returns empty string if no
    VEVENT blocks found.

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
            current['dtstart_pretty'] = _format_ics_datetime(value, params)
            current['dtstart_raw'] = value
        elif name == 'DTEND':
            current['dtend_pretty'] = _format_ics_datetime(value, params)
            current['dtend_raw'] = value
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
        title = ev.get('summary', '(untitled event)')
        lines_out: List[str] = [f'[Calendar invite: {title}]']
        when = ev.get('dtstart_pretty', '')
        if ev.get('dtend_pretty'):
            when = f"{when} to {ev['dtend_pretty']}".strip()
        if when:
            lines_out.append(f'When: {when}')
        if ev.get('location'):
            lines_out.append(f'Where: {ev["location"]}')
        if ev.get('organizer'):
            lines_out.append(f'Organized by: {ev["organizer"]}')
        if ev.get('description'):
            desc = ev['description']
            if len(desc) > 500:
                desc = desc[:500] + ' [truncated]'
            lines_out.append(f'Description: {desc}')
        if ev.get('rrule'):
            lines_out.append(f'Recurring: {ev["rrule"]} (first occurrence above)')
        if ev.get('status') and ev['status'] not in ('CONFIRMED', ''):
            lines_out.append(f'Status: {ev["status"]}')
        blocks.append('\n'.join(lines_out))
    return '\n\n'.join(blocks)
