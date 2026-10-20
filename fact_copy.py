"""The fact-copy letter path: a fact is a copy, never a sentence.

Slice 2 of the letter accuracy rebuild (docs/letter-accuracy-root-cause.md,
"Revised order of work (Oct 19)", rule 1). SHADOW ONLY. Nothing in a send
path imports this module; it is reached from the shadow admin route, the
shadow script and the letter facts check, and it never writes a customer
table or mails anyone.

How a letter is made here, in plain words:

1. The writer reads the family's emails and returns ROWS. Each row is an
   event or a to-do with a short framing label, and beside it a list of
   FACTS. Every fact is a span of one source: the message id (or the
   message id plus ``#attachment`` for an attachment's extracted text),
   a start and end position, and the exact words. Each fact also carries
   its role (event day, deadline, booking day, sent day, changed day,
   place, amount, condition, ask, kid, status).
2. Code finds each span in the source the family actually received. A span
   that is not there is not used.
3. Code COPIES the date, time, place, amount and condition out of the span.
   A relative date ("next Wednesday", "this Friday") is computed from that
   email's own send date in the family's timezone, then re-checked: a
   weekday named beside a date must agree with it, and an ambiguous phrase
   ("this week", a "next Wednesday" sent on a Monday) gives no date.
4. Only a span with the right role can set a field: an event's day comes
   from an ``event_day`` span, a to-do's deadline from a ``deadline`` span.
   A booking day, a sent day or a changed day is evidence, never the date.
5. The pre-send check (``presend_check``) reads every copied fact again
   from its span and blanks any fact it cannot reproduce. The row stays.
6. Missing evidence has three visible states. A confirmed ask (an ``ask``
   span with an ask in it) with no provable deadline stays in To do and
   says "deadline unclear". An obligation with no provable ask prints as a
   neutral note, never an imperative. A to-do a span proves done, or "no
   action needed", leaves the active list and is kept in history.
7. A row that cites a message from another account's mailbox stops the
   build (``ACCOUNT_ISOLATION_REFUSAL``). It is never hidden.

Nothing here deletes a row or rewrites a fact after it is copied. The
output is a ``parsed`` dict shaped like the one-brain letter, rendered by
the same renderer. The renderer still runs its own passes (past rows,
repeats); ``render_differences`` reports every row or fact the render did
not print as the path copied it, so a difference is a visible finding,
never a silent change.
"""
from __future__ import annotations

import copy
import json
import os
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import attachment_text
from account_boundary import ACCOUNT_ISOLATION_REFUSAL

PATH_VERSION = 1
ATTACHMENT_SUFFIX = '#attachment'

ROLES = ('event_day', 'deadline', 'booking_day', 'sent_day', 'changed_day',
         'place', 'amount', 'condition', 'ask', 'kid', 'status')
DATE_ROLES = ('event_day', 'deadline', 'booking_day', 'sent_day', 'changed_day')
STATUSES = ('open', 'cancelled', 'done', 'no_action_needed')

DEADLINE_UNCLEAR = 'deadline unclear'

# ----------------------------------------------------------------- sources


def _sent_date(raw, tz_name: str) -> Optional[date]:
    """The day the email was sent, as its writer saw it.

    A Date header carries the sender's own offset, and "tomorrow" means
    the day after the sender's today: a note written at 11:30pm Pacific
    on Monday means Tuesday even though it is already Tuesday in New
    York. Only a bare Gmail receipt clock (no offset) is read in the
    family's own timezone."""
    if not raw:
        return None
    dt = None
    try:
        dt = parsedate_to_datetime(str(raw))
    except Exception:
        dt = None
    if dt is not None and dt.tzinfo is not None:
        return dt.date()
    if dt is None:
        try:
            ms = int(str(raw))
            dt = datetime.fromtimestamp(ms / 1000.0, tz=ZoneInfo('UTC'))
        except Exception:
            return None
    try:
        zone = ZoneInfo(tz_name or 'America/New_York')
    except Exception:
        zone = ZoneInfo('America/New_York')
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo('UTC'))
    return dt.astimezone(zone).date()


def build_sources(emails: List[dict], family_user_id: str,
                  tz_name: str, household_ids=None) -> Dict[str, dict]:
    """Every readable text the writer is shown, keyed by source id.

    An email's own words are ``<id>``; its extracted attachment text is
    ``<id>#attachment``. Each entry records the owning mailbox so a span
    from another account is caught, and the send date the relative dates
    of that email are counted from."""
    out: Dict[str, dict] = {}
    own = {str(family_user_id or '')} | {str(h) for h in (household_ids or []) if h}
    for em in emails or []:
        if not isinstance(em, dict) or em.get('unreadable'):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '').strip()
        if not gid:
            continue
        body = em.get('writer_text')
        if body is None:
            body = em.get('body') or ''
        prose, attach = attachment_text.split_attachment(str(body))
        mailbox = str(em.get('source_mailbox_user_id') or '').strip()
        sent = _sent_date(em.get('date') or em.get('received_at'), tz_name)
        base = {
            'email_id': gid, 'mailbox': mailbox or str(family_user_id or ''),
            'foreign': bool(mailbox and family_user_id and mailbox not in own),
            'sent': sent, 'subject': str(em.get('subject') or ''),
            'sender': str(em.get('sender') or ''),
        }
        out[gid] = dict(base, text=prose, kind='email')
        if attach.strip():
            out[gid + ATTACHMENT_SUFFIX] = dict(base, text=attach,
                                                kind='attachment')
    return out


# ------------------------------------------------------------------- spans


def _norm_ws(s: str) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _find_quote(text: str, quote: str) -> Optional[Tuple[int, int]]:
    """Where ``quote`` sits in ``text``, whitespace-insensitive. None when
    it is not there."""
    if not quote or not text:
        return None
    i = text.find(quote)
    if i >= 0:
        return i, i + len(quote)
    words = _norm_ws(quote).split(' ')
    if not words or not words[0]:
        return None
    pattern = r'\s+'.join(re.escape(w) for w in words)
    m = re.search(pattern, text)
    if m:
        return m.start(), m.end()
    m = re.search(pattern, text, re.I)
    if m:
        return m.start(), m.end()
    return None


def resolve_span(fact: dict, sources: Dict[str, dict]):
    """``(span, reason)``. ``span`` is ``{source, start, end, text}`` when
    the fact's words are in the family's own source; else None and why.

    Offsets the writer gave are used only when the text at those offsets
    is the quote; otherwise the quote is located. A quote found nowhere is
    not a fact."""
    src_id = str(fact.get('source') or '').strip()
    quote = str(fact.get('quote') or '')
    if not src_id:
        return None, 'no_source'
    src = sources.get(src_id)
    if src is None:
        return None, 'unknown_source'
    text = src['text']
    start, end = fact.get('start'), fact.get('end')
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text):
        piece = text[start:end]
        if not quote or _norm_ws(piece) == _norm_ws(quote):
            return {'source': src_id, 'start': start, 'end': end,
                    'text': piece}, ''
    if not quote.strip():
        return None, 'no_quote'
    hit = _find_quote(text, quote)
    if hit is None:
        return None, 'quote_not_in_source'
    s, e = hit
    return {'source': src_id, 'start': s, 'end': e, 'text': text[s:e]}, ''


# ------------------------------------------------------------- date copying

_MONTHS = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3, 'mar': 3,
    'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8, 'september': 9, 'sept': 9, 'sep': 9,
    'october': 10, 'oct': 10, 'november': 11, 'nov': 11, 'december': 12,
    'dec': 12,
}
_MONTH_ALT = (r'(?:january|february|march|april|june|july|august|september|'
              r'october|november|december|jan|feb|mar|apr|may|jun|jul|aug|'
              r'sept|sep|oct|nov|dec)')
_WEEKDAYS = {
    'monday': 0, 'mon': 0, 'tuesday': 1, 'tues': 1, 'tue': 1,
    'wednesday': 2, 'wed': 2, 'thursday': 3, 'thurs': 3, 'thur': 3,
    'thu': 3, 'friday': 4, 'fri': 4, 'saturday': 5, 'sat': 5, 'sunday': 6,
    'sun': 6,
}
_WEEKDAY_ALT = (r'(?:monday|tuesday|wednesday|thursday|friday|saturday|'
                r'sunday|tues|thurs|thur|mon|tue|wed|thu|fri|sat|sun)')
_DASH = r'(?:-|–|—|to|through|thru|until)'

# "October 18", "Oct. 21", "October 18, 2026", optionally a range to a
# second day of the same month ("Oct. 21-22") or of another month
# ("October 30 - November 2").
_NOT_A_CLOCK = r'(?!\s*(?::\d|[ap]\.?\s*m\b))'
# "October 18", "Oct. 21", "October 18, 2026", optionally a range to a
# second day of the same month ("Oct. 21-22") or of another month
# ("October 30 - November 2"). A number followed by a clock ("Oct 10 - 11
# am") is never a day.
_MONTH_DATE_RE = re.compile(
    r'\b(' + _MONTH_ALT + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?' + _NOT_A_CLOCK +
    r'(?:,?\s*(\d{4}))?'
    r'(?:\s*' + _DASH + r'\s*(?:(' + _MONTH_ALT + r')\.?\s+)?(\d{1,2})'
    r'(?:st|nd|rd|th)?' + _NOT_A_CLOCK + r'(?:,?\s*(\d{4}))?)?\b', re.I)
# A bare day after a month date joined by "or", "and", a comma or "&"
# ("Oct 19 or 20", "Oct 19 and 26"): a second date of the same month.
_LIST_TAIL_RE = re.compile(
    r'\s*(?:,|\band\b|\bor\b|&)\s*(?:(?:and|or)\s+)?(\d{1,2})(?:st|nd|rd|th)?\b'
    + _NOT_A_CLOCK + r'(?!\s*' + _MONTH_ALT + r'\b)(?!\s*/)'
    # "October 24, 9 to 1 pm": a clock range after the date, not a day.
    r'(?!\s*(?:-|\u2013|to|until|till)\s*\d)', re.I)
_NUM_DATE_RE = re.compile(
    r'\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b'
    r'(?:\s*(?:-|–|—|to|through|thru)\s*(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b)?',
    re.I)
_WEEKDAY_RE = re.compile(r'\b(' + _WEEKDAY_ALT + r')\b\.?', re.I)
_RELATIVE_RE = re.compile(
    r'\b(?:(this|next|coming|last|past)\s+)?(' + _WEEKDAY_ALT + r')\b', re.I)
_WEEKDAY_ORDINAL_RE = re.compile(
    r'\b(' + _WEEKDAY_ALT + r')\.?,?\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b'
    r'(?!\s*(?:of\s+)?' + _MONTH_ALT + r')', re.I)
_VAGUE_RE = re.compile(
    r'\b(this|next|last)\s+(week|weekend|month)\b|\bsoon\b|\bupcoming\b', re.I)


def _year_for(month: int, day: int, anchor: date) -> Optional[date]:
    """A year-less date is the one nearest the day the email was sent,
    leaning forward: a day already gone counts double, because school mail
    looks ahead. "August 30" in an October email is the August just gone,
    not next August; "June 12" in October is next June; "December 30" in
    a January email is the December just gone."""
    best = None
    for year in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            cand = date(year, month, day)
        except ValueError:
            continue
        gap = (cand - anchor).days
        cost = gap if gap >= 0 else -2 * gap
        if best is None or cost < best[0]:
            best = (cost, cand)
    return best[1] if best else None


def _num_year(raw) -> Optional[int]:
    if not raw:
        return None
    yy = int(raw)
    return 2000 + yy if yy < 100 else yy


def _end_after(start: date, mo: int, day: int, year: Optional[int]) -> Optional[date]:
    try:
        end = date(year or start.year, mo, day)
    except ValueError:
        return None
    if end < start and not year:
        try:
            end = date(end.year + 1, end.month, end.day)
        except ValueError:
            return None
    if end < start or (end - start).days > 120:
        return None
    return end


def _absolute_dates(text: str, anchor: date) -> List[Tuple[date, Optional[date], int]]:
    """Every written date in the span: (start, end or None, offset)."""
    out = []
    taken: List[Tuple[int, int]] = []
    for m in _MONTH_DATE_RE.finditer(text):
        mo = _MONTHS.get(m.group(1).lower().rstrip('.'))
        day = int(m.group(2))
        if m.group(3):
            try:
                start = date(int(m.group(3)), mo, day)
            except ValueError:
                continue
        else:
            start = _year_for(mo, day, anchor)
        if start is None:
            continue
        end = None
        if m.group(5):
            mo2 = _MONTHS.get((m.group(4) or m.group(1)).lower().rstrip('.'))
            year2 = int(m.group(6)) if m.group(6) else None
            end = _end_after(start, mo2, int(m.group(5)), year2)
        out.append((start, end, m.start()))
        taken.append((m.start(), m.end()))
        # "Oct 19 or 20", "Oct 19 and 26": more days of the same month.
        pos = m.end()
        while not end:
            t = _LIST_TAIL_RE.match(text, pos)
            if not t:
                break
            extra = _end_after(start, mo, int(t.group(1)), None) or _year_for(
                mo, int(t.group(1)), anchor)
            if extra is not None:
                out.append((extra, None, t.start(1)))
            taken.append((pos, t.end()))
            pos = t.end()
    for m in _NUM_DATE_RE.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        mo, day = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12 and 1 <= day <= 31):
            continue
        year = _num_year(m.group(3))
        if year:
            try:
                start = date(year, mo, day)
            except ValueError:
                continue
        else:
            start = _year_for(mo, day, anchor)
        if start is None:
            continue
        end = None
        if m.group(4):
            mo2, day2 = int(m.group(4)), int(m.group(5))
            if 1 <= mo2 <= 12:
                end = _end_after(start, mo2, day2, _num_year(m.group(6)))
        out.append((start, end, m.start()))
    out.sort(key=lambda h: h[2])
    return out


def _relative_date(text: str, anchor: date) -> Tuple[Optional[date], str]:
    """A day named only by its weekday, counted from the email's send day.

    ``this Friday`` / a bare ``Friday``: that weekday on or after the send
    day. ``next Wednesday``: the first Wednesday after the send day, but
    only when it falls in a later Monday-to-Sunday week; a "next
    Wednesday" sent earlier the same week could mean either and gives no
    date. ``last Friday`` is a day already gone and gives no date.
    "tomorrow" and "today" count from the send day, and only when the span
    names no other day. Anything vaguer ("this week", "soon") gives no
    date."""
    low = text.lower()
    hits = list(_RELATIVE_RE.finditer(text))
    days = {_WEEKDAYS[h.group(2).lower()] for h in hits}
    if re.search(r'\b(?:following|after next|week after|in two weeks)\b', low):
        # "the following Monday": following what? No date.
        return None, 'relative_to_unknown'
    if len(days) == 1:
        wd = next(iter(days))
        if re.search(r'\bnext\s+week\b|\bof\s+next\s+week\b', low):
            monday = anchor - timedelta(days=anchor.weekday()) + timedelta(days=7)
            return monday + timedelta(days=wd), ''
        if re.search(r'\bthis\s+week\b|\bof\s+this\s+week\b', low):
            day = anchor - timedelta(days=anchor.weekday()) + timedelta(days=wd)
            return (day, '') if day >= anchor else (None, 'past_reference')
        if re.search(r'\ba\s+week\s+from\b', low):
            return anchor + timedelta(days=(wd - anchor.weekday()) % 7 + 7), ''
    near = [d for w, d in (('tomorrow', 1), ('today', 0), ('tonight', 0))
            if re.search(r'\b' + w + r'\b', low)]
    if near:
        if hits or len(set(near)) > 1:
            return None, 'several_dates'
        return anchor + timedelta(days=near[0]), ''
    if len(days) != 1:
        if _VAGUE_RE.search(text):
            return None, 'vague'
        return None, 'no_date' if not hits else 'several_weekdays'
    wd = days.pop()
    which = {(h.group(1) or '').lower() for h in hits} - {''}
    if which & {'last', 'past'}:
        return None, 'past_reference'
    ahead = (wd - anchor.weekday()) % 7
    if 'next' in which:
        first = anchor + timedelta(days=ahead or 7)
        same_week = first.isocalendar()[:2] == anchor.isocalendar()[:2]
        if same_week:
            return None, 'ambiguous_next'
        return first, ''
    return anchor + timedelta(days=ahead), ''


def copy_date(span_text: str, anchor: Optional[date]):
    """``(start_iso, end_iso, reason)`` copied from the span alone.

    One written date (or one written range) is the date. Several different
    written dates in one span, a weekday that disagrees with the written
    date, or no date at all, give nothing: the field is blank, the row
    stays."""
    if anchor is None:
        return '', '', 'no_send_date'
    hits = _absolute_dates(span_text, anchor)
    named = {_WEEKDAYS[m.group(1).lower()] for m in _WEEKDAY_RE.finditer(span_text)}
    if hits:
        starts = {h[0] for h in hits}
        if len(starts) > 1:
            # A list of dates is a series, not a day; the first and last
            # are copied only when the writer marks the span as a series.
            return '', '', 'several_dates'
        if re.search(r'\b(today|tomorrow|tonight)\b', span_text, re.I):
            return '', '', 'several_dates'
        start, end, _ = hits[0]
        if named:
            span_days = {(start + timedelta(days=i)).weekday()
                         for i in range(((end or start) - start).days + 1)}
            if not named <= span_days:
                return '', '', 'weekday_disagrees'
        return start.isoformat(), (end.isoformat() if end else ''), ''
    m = _WEEKDAY_ORDINAL_RE.search(span_text)
    if m:
        wd, num = _WEEKDAYS[m.group(1).lower()], int(m.group(2))
        for step in range(-7, 75):
            cand = anchor + timedelta(days=step)
            if cand.day == num and cand.weekday() == wd:
                return cand.isoformat(), '', ''
        return '', '', 'weekday_disagrees'
    if re.search(r'\bthe\s+\d{1,2}(?:st|nd|rd|th)\b', span_text, re.I):
        return '', '', 'day_number_without_month'
    rel, why = _relative_date(span_text, anchor)
    if rel is None:
        return '', '', why or 'no_date'
    return rel.isoformat(), '', ''


def copy_series(span_text: str, anchor: Optional[date]):
    """First and last day of a written list of dates ("October 21, October
    28, ... December 16"). Used for a ``event_day`` span the writer marks
    ``series``. Every date in it must be written."""
    if anchor is None:
        return '', '', 'no_send_date'
    hits = _absolute_dates(span_text, anchor)
    if len(hits) < 2:
        return '', '', 'not_a_series'
    days = sorted({h[0] for h in hits} | {h[1] for h in hits if h[1]})
    return days[0].isoformat(), days[-1].isoformat(), ''


# -------------------------------------------------------- other copied facts

_CLOCK_RE = re.compile(
    r'\b(\d{1,2})(?::(\d{2}))?\s*(?:(a|p)\.?\s*m\.?)?(?=\W|$)'
    r'(?:\s*' + _DASH + r'\s*(\d{1,2})(?::(\d{2}))?\s*(?:(a|p)\.?\s*m\.?))?',
    re.I)
_BETWEEN_RE = re.compile(
    r'\bbetween\s+(\d{1,2})(?::(\d{2}))?\s*(?:(a|p)\.?\s*m\.?)?\s+and\s+'
    r'(\d{1,2})(?::(\d{2}))?\s*(a|p)\.?\s*m\.?', re.I)
# A clock right after these words is when something ENDS, never a start.
_END_CUE_RE = re.compile(
    r'\b(?:until|till|til|ends?|ending|end(?:s)? at|closes?|closing|'
    r'through|thru)\s*(?:at\s*)?$', re.I)
_ZONE_AFTER_RE = re.compile(
    r'^\s*(Pacific|Mountain|Central|Eastern|PT|PST|PDT|MT|MST|MDT|CT|CST|CDT|'
    r'ET|EST|EDT)\b')


def copy_time(span_text: str):
    """``(clock, reason)``: the start clock written in the span, as
    ``H:MM AM``. A clock needs its a.m./p.m. (or "noon"); a range gives its
    start, taking the end's a.m./p.m. when only the end carries one ("5:30
    to 7:00 p.m.", "between 3 and 4 p.m."). A clock after "until" or
    "ends" is an end, never a start. Two different start clocks give
    nothing. A zone written right after the clock ("1:00 PM Pacific") is
    kept so it is never shown as the family's own; a zone anywhere else in
    the span ("Greenwich, CT") is not a clock's zone."""
    low = span_text.lower()
    found = []
    taken: List[Tuple[int, int]] = []

    def _start_meridiem(start_h, end_h, end_ap):
        """'9 to 1 pm' starts at 9 a.m.; '5:30 to 7 pm' at 5:30 p.m.;
        '11 to 12 pm' at 11 a.m. None when it cannot be told."""
        start_h, end_h, end_ap = int(start_h), int(end_h), end_ap.lower()
        if end_ap == 'p':
            if end_h == 12:
                return 'p' if start_h == 12 else 'a'
            return 'a' if start_h > end_h else 'p'
        return 'a' if start_h < end_h or start_h == 12 else None

    def _add(h, mn, ap, end_at):
        hour, minute = int(h), int(mn or 0)
        if not (1 <= hour <= 12 and 0 <= minute <= 59):
            return
        clock = f'{hour}:{minute:02d} {ap.upper()}M'
        zone = _ZONE_AFTER_RE.match(span_text[end_at:])
        if zone:
            clock += ' ' + zone.group(1)
        found.append(clock)

    for m in _BETWEEN_RE.finditer(span_text):
        ap = m.group(3) or _start_meridiem(m.group(1), m.group(4), m.group(6))
        if ap:
            _add(m.group(1), m.group(2), ap, m.end())
        taken.append((m.start(), m.end()))
    for m in _CLOCK_RE.finditer(span_text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        h, mn, ap = m.group(1), m.group(2), m.group(3)
        if not ap and m.group(6) and m.group(4):
            ap = _start_meridiem(h, m.group(4), m.group(6))
        if not ap:
            continue
        if _END_CUE_RE.search(span_text[max(0, m.start() - 16):m.start()]):
            continue
        _add(h, mn, ap, m.end())
    if not found and re.search(r'\bnoon\b', low) and not re.search(
            r'\b(?:until|till|by)\s+noon\b', low):
        found = ['12:00 PM']
    if not found:
        return '', 'no_clock'
    if len(set(found)) > 1:
        return '', 'several_clocks'
    return found[0], ''


_FOOTER_RE = re.compile(
    r'unsubscribe|manage (?:your )?preferences|you are receiving|'
    r'privacy policy|mailing address|update your preferences|©|'
    r'^\s*--\s*$', re.I | re.M)


def in_footer(text: str, start: int) -> bool:
    """True when the span starts after the email's footer begins: the
    last stretch with a sign-off line, an unsubscribe link or a mailing
    address. A place never comes from there."""
    m = None
    for m in _FOOTER_RE.finditer(text):
        pass
    if m is None:
        return False
    # The footer begins at the first footer marker in the last 600 chars.
    tail_from = max(0, len(text) - 600)
    first = _FOOTER_RE.search(text, tail_from)
    return bool(first and start >= first.start())


def copy_place(span: dict, sources: Dict[str, dict]):
    text = _norm_ws(span['text']).strip(' .,;:')
    if not text:
        return '', 'empty'
    if in_footer(sources[span['source']]['text'], span['start']):
        return '', 'footer'
    if len(text) > 120:
        return '', 'too_long'
    return text, ''


_AMOUNT_RE = re.compile(r'\$\s?\d[\d,]*(?:\.\d{2})?')


def copy_amount(span_text: str):
    found = _AMOUNT_RE.findall(span_text)
    if not found:
        return '', 'no_amount'
    return ', '.join(dict.fromkeys(a.replace(' ', '') for a in found)), ''


def copy_condition(span_text: str):
    text = _norm_ws(span_text)
    if not text:
        return '', 'empty'
    if len(text) > 240:
        return '', 'too_long'
    return text, ''


_ASK_RE = re.compile(
    r'\b(please|must|need to|needs to|required|due|sign|return|submit|bring|'
    r'register|rsvp|pay|complete|fill out|send|turn in|order|buy|reply|'
    r'wear|pack|drop off|pick up|deadline)\b', re.I)
_QUESTION_RE = re.compile(r'\?\s*$')


_NOT_ASKED_RE = re.compile(
    r"\b(?:do|does|did)\s+not\s+(?:need|have)\b|\b(?:don't|doesn't|didn't)\s+"
    r"(?:need|have)\b|\bno need\b|\bnot (?:required|necessary|needed|mandatory)\b|"
    r"\bneed not\b|\bno action\b|\bnothing (?:to do|you need)\b|\balready (?:paid|"
    r"registered|signed|submitted|returned)\b", re.I)
_OPTIONAL_RE = re.compile(
    r"\bif you(?:'d| would)? (?:like|want|wish|are interested|prefer)\b|"
    r"\bif interested\b|\boptional\b|\bonly if\b|\bfeel free\b|"
    r"\b(?:you are|you're) welcome to\b|\bif you can\b", re.I)


def is_ask(span_text: str) -> bool:
    """A span asks the family to do something: it carries an ask word, is
    not a question, is not negated ("you do not need to sign"), and is not
    optional ("if you would like ... please register"). A negated or
    optional ask becomes a neutral note, never an imperative."""
    text = _norm_ws(span_text)
    if not _ASK_RE.search(text) or _QUESTION_RE.search(text):
        return False
    return not (_NOT_ASKED_RE.search(text) or _OPTIONAL_RE.search(text))


_STATUS_PROOF = {
    'cancelled': re.compile(
        r'\b(cancel+ed|cancel+ing|called off|postponed|'
        r'will not (?:be held|take place|meet)|'
        r'no (?:class|school|practice|game)(?=\s*(?:[.,;:!)]|$|\b(?:on|today|'
        r'tomorrow|this|next|that|for)\b)))', re.I),
    'done': re.compile(r'\b(confirmed|received|is complete|has been '
                       r'(?:received|submitted|processed)|thank you for '
                       r'(?:registering|your (?:payment|order|rsvp|purchase))|'
                       r'purchased|registered)\b', re.I),
    'no_action_needed': re.compile(r'\b(no action (?:is )?needed|no need to|'
                                   r'nothing (?:to do|you need to do)|'
                                   r'otherwise no action)\b', re.I),
}
# "Not yet confirmed", "you have not registered", "isn't cancelled":
# a negated proof is no proof.
_NEGATION_RE = re.compile(
    r"\b(?:not|never|no longer|yet to|pending|awaiting)\b|n't\b", re.I)
_CONDITIONAL_RE = re.compile(
    r"\?|\b(?:if|unless|in case|whether|should|in the event)\b|"
    r"\b(?:have|did|has) (?:you|your)\b|\bdisregard\b", re.I)
_STILL_ON_RE = re.compile(r'\b(?:is|will be|remains?|stays?) open\b|\bas usual\b',
                          re.I)


def status_proven(status: str, span_text: str) -> bool:
    """A span proves a status only when it says so plainly: no negation,
    and for a cancellation nothing saying it is still on."""
    rx = _STATUS_PROOF.get(status)
    text = span_text or ''
    if not rx or not rx.search(text):
        return False
    if _CONDITIONAL_RE.search(text):
        # "If you have already registered, please disregard", "Have you
        # registered yet?", "If the game is cancelled due to rain": a
        # condition or a question is not a fact.
        return False
    if status in ('done', 'cancelled') and _NEGATION_RE.search(text):
        return False
    if status == 'cancelled' and _STILL_ON_RE.search(text):
        return False
    return True


_ORDINALS = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5,
             'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10,
             'eleventh': 11, 'twelfth': 12}
_GRADE_RE = re.compile(
    r'\b(?:grade\s*(\d{1,2})|(\d{1,2}|first|second|third|fourth|fifth|sixth|'
    r'seventh|eighth|ninth|tenth|eleventh|twelfth)(?:st|nd|rd|th)?[\s-]+grade(?:rs?)?|'
    r'(kindergarten|pre-?k))\b', re.I)


_WORD_NAMES = frozenset({
    'will', 'bill', 'mark', 'max', 'pat', 'sue', 'bob', 'rob', 'art', 'grant',
    'chase', 'hunter', 'major', 'ever', 'sage', 'reed', 'wade', 'drew',
    'may', 'june', 'july', 'august', 'april', 'summer', 'autumn', 'winter',
    'grace', 'hope', 'faith', 'joy', 'rose', 'lily', 'sky', 'river', 'sunny',
    'angel', 'dawn', 'faye', 'eve', 'paige', 'page', 'brook', 'bay',
})


def _names_kid(name: str, text: str) -> bool:
    """The name appears as a name: capitalised exactly as typed, and, for a
    name that is also an ordinary word or a month (Will, May, August), in
    a name-shaped way ("Will's", "Dear Will", "Will and Ava")."""
    if not re.search(r'\b' + re.escape(name) + r"(?:'s)?\b", text):
        return False
    if name.casefold() not in _WORD_NAMES:
        return True
    try:
        from oneshot_digest import name_shaped_mention
        return bool(name_shaped_mention(text, name))
    except Exception:  # noqa: BLE001
        return False


def kid_proven(kid: str, span_text: str, children: List[dict]) -> str:
    """The kid or kids the span names, or ''.

    A registered first name (or typed nickname) in the span, or a grade
    that fits exactly one registered kid. When the span names more than
    one kid, the answer is all of them ("Jack,Lucie") and only when the
    writer said the same set; it is never narrowed to one child."""
    text = span_text or ''
    names = [c for c in children or [] if str(c.get('name') or '').strip()]
    found: List[str] = []
    for c in names:
        options = {str(c.get('name')).strip()}
        if c.get('nickname'):
            options.add(str(c.get('nickname')).strip())
        if any(_names_kid(o, text) for o in options if o):
            found.append(str(c.get('name')).strip())
    grade_ambiguous = False
    for m in _GRADE_RE.finditer(text):
        g = (m.group(1) or m.group(2) or '').lower()
        word = (m.group(3) or '').lower()
        grade = 0 if word.startswith('kind') else (-1 if word else None)
        if g:
            grade = _ORDINALS.get(g) or int(g)
        fits = [c for c in names if _grade_of(c) == grade]
        if len(fits) == 1:
            name = str(fits[0]['name']).strip()
            if name not in found:
                found.append(name)
        else:
            # A grade that fits no registered kid, or several: the span
            # also speaks to children we cannot name.
            grade_ambiguous = True
    if not found or grade_ambiguous:
        return ''
    order = [str(c.get('name')).strip() for c in names]
    found.sort(key=order.index)
    want = [w.strip().casefold() for w in str(kid or '').split(',') if w.strip()]
    if len(found) == 1:
        if not want or want == [found[0].casefold()]:
            return found[0]
        return ''
    if not want or sorted(want) == sorted(f.casefold() for f in found):
        return ','.join(found)
    return ''


def _grade_of(child: dict):
    raw = str(child.get('grade') if child.get('grade') is not None else '').strip().lower()
    if raw in ('k', 'kindergarten', '0'):
        return 0
    if raw in ('pre-k', 'prek', 'pk', '-1'):
        return -1
    m = re.match(r'(\d{1,2})', raw)
    return int(m.group(1)) if m else None


_FAMILY_RE = re.compile(r'\b(all (?:families|students|grades)|every(?:one| family)|'
                        r'school-?wide|whole school|all-school)\b', re.I)

# --------------------------------------------------------- framing (labels)

_LABEL_STRIP_RE = re.compile(
    r'\b' + _MONTH_ALT + r'\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*' + _DASH +
    r'\s*\d{1,2})?(?:,?\s*\d{4})?\b'
    r'|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b'
    r'|\b\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?(?=\W|$)'
    r'|\$\s?\d[\d,]*(?:\.\d{2})?'
    r'|\b(?:(?:on|this|next|by)\s+)?(?:monday|tuesday|wednesday|thursday|friday|'
    r'saturday|sunday)s?\b'
    # An abbreviation only as a day ("Sat.", "Fri, Oct"), never "SAT prep"
    # or "Sun safety".
    r'|\b(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:\.|,|(?=\s+\d))', re.I)


def framing_only(label: str) -> Tuple[str, bool]:
    """The writer's label with every date, weekday, clock and amount taken
    out: those come only from spans. Returns (label, whether anything was
    removed)."""
    raw = _norm_ws(label)
    cleaned = _LABEL_STRIP_RE.sub(' ', raw)
    cleaned = re.sub(r'[(\[]\s*[)\]]', ' ', cleaned)
    cleaned = re.sub(r'\s+([,.;:])', r'\1', cleaned)
    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _norm_ws(cleaned).strip(' -,:;–—')
        cleaned = re.sub(r'\b(?:at|on|by|from|until|for|and|to)$', '', cleaned,
                         flags=re.I)
    return cleaned, cleaned != raw.strip(' -,:;–—')


# ------------------------------------------------------------- build a row


_ABBREV_BEFORE_DOT = frozenset({
    'mr', 'ms', 'mrs', 'dr', 'st', 'no', 'jan', 'feb', 'mar', 'apr', 'jun',
    'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec', 'mon', 'tue', 'tues',
    'wed', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun', 'a.m', 'p.m', 'm',
    'a', 'p', 'e.g', 'i.e', 'etc', 'vs'})


def sentence_bounds(text: str, start: int, end: int) -> Tuple[int, int]:
    """The sentence (or line) a span sits in: from just after the last
    sentence end before it to the first one after it. A period after a
    month, weekday, title or a.m./p.m. does not end a sentence."""
    def _is_end(i):
        ch = text[i]
        if ch == '\n':
            return True
        if ch not in '.!?':
            return False
        if i + 1 < len(text) and not text[i + 1].isspace():
            return False
        if ch == '.':
            word = re.search(r'([A-Za-z.]+)$', text[max(0, i - 6):i])
            if word and word.group(1).lower().strip('.') in _ABBREV_BEFORE_DOT:
                return False
        return True
    lo = start
    while lo > 0 and not _is_end(lo - 1):
        lo -= 1
    hi = max(end, start)
    while hi < len(text) and not _is_end(hi):
        hi += 1
    return lo, min(len(text), hi + 1)


class AccountIsolation(Exception):
    """A row cites a message from another account's mailbox."""


def _counter(counts: dict, key: str, n: int = 1):
    counts[key] = int(counts.get(key, 0)) + n


def _sender_org(sender: str) -> str:
    name = re.sub(r'<[^>]*>', '', sender or '').strip().strip('"')
    return name or 'an email'


_KID_ANCHOR_ROLES = ('event_day', 'deadline', 'ask', 'time', 'condition')


def _kid_tie(kid_fact: dict, resolved: List[dict], sources: Dict[str, dict]):
    """The sentence of the row's own words that the kid span sits inside:
    the same source, the same sentence as one of the row's day, deadline,
    ask, clock or condition spans. None when there is no such sentence."""
    src_id = kid_fact['span']['source']
    text = (sources.get(src_id) or {}).get('text') or ''
    ks, ke = kid_fact['span']['start'], kid_fact['span']['end']
    for r in resolved:
        if r is kid_fact or r['role'] not in _KID_ANCHOR_ROLES:
            continue
        if r['span']['source'] != src_id:
            continue
        lo, hi = sentence_bounds(text, r['span']['start'], r['span']['end'])
        if lo <= ks and ke <= hi:
            return (lo, hi)
    return None


def build_row(raw: dict, sources: Dict[str, dict], children: List[dict],
              family_user_id: str, counts: dict) -> Optional[dict]:
    """One writer row turned into a letter row whose every fact is a copy.

    Returns the row, or None only when the writer gave nothing usable (no
    label and no fact). Raises ``AccountIsolation`` for a foreign source."""
    if not isinstance(raw, dict):
        return None
    kind = 'action' if str(raw.get('kind') or '').lower() in (
        'todo', 'to-do', 'action', 'task') else 'event'
    label, stripped = framing_only(str(raw.get('label') or raw.get('title') or ''))
    if stripped:
        _counter(counts, 'label_facts_stripped')
    facts_in = [f for f in (raw.get('facts') or []) if isinstance(f, dict)]
    if not label and not facts_in:
        return None
    resolved = []
    blanked = []
    for f in facts_in:
        src_id = str(f.get('source') or '').strip()
        src = sources.get(src_id)
        if src is not None and src.get('foreign'):
            raise AccountIsolation(src_id)
        role = str(f.get('role') or '').strip().lower()
        span, why = resolve_span(f, sources)
        if span is None:
            blanked.append({'role': role, 'reason': why})
            _counter(counts, 'span_not_found')
            continue
        resolved.append(dict(role=role, field=str(f.get('field') or '').lower(),
                             series=bool(f.get('series')), span=span))

    row: dict = {'_fact_copy': True, '_facts': [], '_blanked': blanked,
                 '_fact_copy_kind': kind}
    primary = next((r['span']['source'] for r in resolved), '')
    src0 = sources.get(primary) or {}
    email_id = src0.get('email_id', '')
    row['gmail_id'] = email_id
    row['source_email_id'] = ''
    row['source_subject'] = src0.get('subject', '')
    row['source_sender'] = src0.get('sender', '')
    row['source_mailbox_user_id'] = str(family_user_id or '')
    for key in ('account_id', 'user_id', 'owner_id'):
        row[key] = str(family_user_id or '')

    def _anchor(r):
        return (sources.get(r['span']['source']) or {}).get('sent')

    def _record(field, value, r, extra=None):
        entry = {'field': field, 'value': value, 'role': r['role'],
                 'source': r['span']['source'], 'start': r['span']['start'],
                 'end': r['span']['end'], 'quote': r['span']['text'],
                 'series': r.get('series', False)}
        if extra:
            entry.update(extra)
        row['_facts'].append(entry)

    def _blank(field, role, reason):
        row['_blanked'].append({'field': field, 'role': role, 'reason': reason})
        _counter(counts, f'blanked_{field}')

    date_role = 'deadline' if kind == 'action' else 'event_day'
    day = end_day = ''
    for r in resolved:
        if r['role'] not in DATE_ROLES:
            continue
        if r['role'] != date_role:
            # A booking day, a sent day, a changed day: evidence, not the date.
            _counter(counts, f'date_role_{r["role"]}_not_used')
            continue
        if day:
            _blank('date', r['role'], 'second_date_span')
            continue
        if r.get('series'):
            s, e, why = copy_series(r['span']['text'], _anchor(r))
        else:
            s, e, why = copy_date(r['span']['text'], _anchor(r))
        if not s:
            _blank('date', r['role'], why)
            continue
        day, end_day = s, e
        _record('date', s, r)
        if e:
            row['_facts'][-1]['end_value'] = e

    clock = place = amount = ''
    conditions: List[str] = []
    kid = ''
    ask_span = None
    status = 'open'
    for r in resolved:
        role, text = r['role'], r['span']['text']
        if role == 'place':
            v, why = copy_place(r['span'], sources)
            if v and not place:
                place = v
                _record('location', v, r)
            elif not v:
                _blank('location', role, why)
        elif role in ('event_day', 'deadline') and not clock:
            v, _why = copy_time(text)
            if v:
                clock = v
                _record('time', v, r)
        elif role == 'amount':
            v, why = copy_amount(text)
            if v:
                amount = v if not amount else amount
                _record('amount', v, r)
            else:
                _blank('amount', role, why)
        elif role == 'condition':
            v, why = copy_condition(text)
            if v:
                conditions.append(v)
                _record('condition', v, r)
            else:
                _blank('condition', role, why)
        elif role == 'ask':
            if is_ask(text):
                ask_span = r
                _record('ask', _norm_ws(text), r)
            else:
                _blank('ask', role, 'not_an_ask')
        elif role == 'kid':
            tie = _kid_tie(r, resolved, sources)
            if tie is None:
                # A kid named in another email or another sentence is not
                # this row's kid.
                _blank('child', role, 'kid_not_in_row_sentence')
                continue
            v = kid_proven(raw.get('kid'), text, children)
            if not v and _FAMILY_RE.search(text):
                v = 'Family'
            if v and not kid:
                kid = v
                _record('child', v, r, {'claim': str(raw.get('kid') or ''),
                                        'tie': list(tie)})
            elif not v:
                _blank('child', role, 'kid_not_named')
        elif role == 'status':
            want = str(raw.get('status') or '').strip().lower()
            if want in STATUSES and want != 'open' and status_proven(want, text):
                status = want
                _record('status', want, r)
            elif want and want != 'open':
                _blank('status', role, 'status_not_proven')
    # A clock may also sit in its own span ("Games open at 11:00 a.m.").
    if not clock:
        for r in resolved:
            if r['role'] == 'time' or r['field'] == 'time':
                v, _why = copy_time(r['span']['text'])
                if v:
                    clock = v
                    _record('time', v, r)
                    break

    desc_parts = []
    if amount:
        desc_parts.append(amount)
    desc_parts.extend(conditions)

    if kind == 'action':
        if status in ('done', 'no_action_needed'):
            row.update({'task': label or 'To-do', 'deadline': day or None,
                        'child': kid, 'time': clock, 'location': place, 'description': '; '.join(desc_parts),
                        'urgency': 'medium', 'parent_actionable': 1,
                        '_fact_copy_state': status})
            _counter(counts, f'todo_{status}')
            return row
        if ask_span is None:
            # An obligation nobody can show was asked: a neutral note, in
            # the source's own words, never an imperative.
            note = conditions[0] if conditions else ''
            quote = note or next((r['span']['text'] for r in resolved
                                  if r['role'] not in DATE_ROLES), '')
            # A deadline's day is not the day of anything: the note
            # carries no date, and the dropped fact is counted.
            dropped = [f for f in row['_facts'] if f['field'] in ('date', 'time')]
            if dropped:
                row['_facts'] = [f for f in row['_facts'] if f not in dropped]
                _counter(counts, 'note_deadline_not_shown')
            row.update({
                'title': f'Note from {_sender_org(src0.get("sender", ""))}',
                'date': '', 'end_date': '', 'time': '',
                'location': place, 'child': kid,
                'description': _norm_ws(quote)[:240] or label,
                '_fact_copy_kind': 'note', '_fact_copy_state': 'unproven_obligation',
            })
            _counter(counts, 'neutral_note')
            return row
        if not day:
            desc_parts.append(DEADLINE_UNCLEAR)
            _counter(counts, 'deadline_unclear')
        row.update({'task': label or _norm_ws(ask_span['span']['text'])[:120],
                    'deadline': day or None, 'child': kid, 'time': clock,
                    'location': place,
                    'description': '; '.join(desc_parts), 'urgency': 'medium',
                    'parent_actionable': 1, '_fact_copy_state': 'open'})
        return row

    title = label or 'Event'
    if status == 'cancelled':
        title = f'{title}: canceled'
        _counter(counts, 'cancelled_event')
    row.update({'title': title, 'date': day, 'end_date': end_day,
                'time': clock, 'location': place, 'child': kid,
                'description': '; '.join(desc_parts),
                '_fact_copy_state': status})
    if not day:
        _counter(counts, 'event_undated')
    return row


# --------------------------------------------------------- the whole letter


def _expired(row: dict, letter_day: str) -> bool:
    """An event whose copied last day is before the letter day. Only a
    copied date can prove this; an undated row never expires. To-dos stay:
    a form still owed after its day is still owed."""
    if row.get('_fact_copy_kind') == 'action':
        return False
    last = str(row.get('end_date') or row.get('date') or '')[:10]
    return bool(re.match(r'^\d{4}-\d{2}-\d{2}$', last) and last < str(letter_day)[:10])


def build_letter(writer_payload: dict, emails: List[dict], children: List[dict],
                 family_user_id: str, tz_name: str, letter_day: str,
                 household_ids=None) -> dict:
    """The fact-copy letter: a parsed dict shaped like the one-brain
    letter. ``{'error': ..., 'error_code': ACCOUNT_ISOLATION_REFUSAL}`` with
    no rows when any row cites another account's message."""
    sources = build_sources(emails, family_user_id, tz_name, household_ids)
    counts: dict = {}
    events: List[dict] = []
    actions: List[dict] = []
    history: List[dict] = []
    try:
        for raw in (writer_payload or {}).get('rows') or []:
            row = build_row(raw, sources, children, family_user_id, counts)
            if row is None:
                _counter(counts, 'row_without_content')
                continue
            if _expired(row, letter_day):
                # The copied day itself proves it is over: history, not hidden.
                row['_fact_copy_state'] = 'expired'
                history.append(row)
                _counter(counts, 'event_expired')
                continue
            if row.get('_fact_copy_kind') == 'action':
                if row.get('_fact_copy_state') in ('done', 'no_action_needed'):
                    history.append(row)
                else:
                    actions.append(row)
            else:
                events.append(row)
    except AccountIsolation as exc:
        print(f'[fact-copy] refused: a row cites another account\'s message '
              f'(source={str(exc)[:40]})')
        return {'error': 'a row cites a message from another account',
                'error_code': ACCOUNT_ISOLATION_REFUSAL}
    parsed = {
        'summary': '', 'events': events, 'action_items': actions,
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_fact_copy_history': history,
        '_fact_copy_counts': counts,
        '_fact_copy_version': PATH_VERSION,
        '_fact_copy_children': [{'name': c.get('name'), 'grade': c.get('grade'),
                                 'nickname': c.get('nickname')}
                                for c in children or [] if c.get('name')],
        '_email_count': len(emails or []),
        '_letter_day': letter_day,
    }
    return presend_check(parsed, sources, family_user_id)


# ---------------------------------------------------------- pre-send check

_FIELD_KEYS = {
    ('event', 'date'): 'date', ('action', 'date'): 'deadline',
    ('event', 'time'): 'time', ('action', 'time'): 'time',
    ('event', 'location'): 'location', ('action', 'location'): 'location',
    ('event', 'child'): 'child', ('action', 'child'): 'child',
}


def _recopy(fact: dict, sources: Dict[str, dict], children=None):
    src = sources.get(fact.get('source'))
    if src is None:
        return None
    text = src['text']
    s, e = fact.get('start'), fact.get('end')
    if not (isinstance(s, int) and isinstance(e, int) and 0 <= s < e <= len(text)):
        return None
    piece = text[s:e]
    if _norm_ws(piece) != _norm_ws(fact.get('quote')):
        return None
    field = fact['field']
    if field == 'date':
        if fact.get('series'):
            v, end, _ = copy_series(piece, src.get('sent'))
        else:
            v, end, _ = copy_date(piece, src.get('sent'))
        return (v, end)
    if field == 'time':
        return copy_time(piece)[0]
    if field == 'location':
        return copy_place({'source': fact['source'], 'start': s, 'end': e,
                           'text': piece}, sources)[0]
    if field == 'amount':
        return copy_amount(piece)[0]
    if field == 'condition':
        return copy_condition(piece)[0]
    if field == 'ask':
        return _norm_ws(piece) if is_ask(piece) else ''
    if field == 'status':
        return fact.get('value') if status_proven(fact.get('value'), piece) else ''
    if field == 'child':
        tie = fact.get('tie') or []
        if len(tie) != 2 or not (tie[0] <= s and e <= tie[1]):
            return ''
        lo, hi = sentence_bounds(text, s, e)
        if not (tie[0] <= lo and hi <= tie[1]):
            return ''
        value = fact.get('value')
        if value == 'Family':
            return value if _FAMILY_RE.search(piece) else ''
        return kid_proven(fact.get('claim') or value, piece, children or [])
    return None


def second_reading(fact: dict, piece: str, anchor: Optional[date]) -> bool:
    """A second, separately written reading of one copied fact.

    The copy rules above read the span one way; this checks the result
    another way, so a wrong copying rule cannot certify itself. Dates with
    a written month or a slash are read again by ``date_reader`` (a
    different parser); a weekday-only date must fall on the weekday the
    span names, within two weeks after the send day, and in a later week
    when the span says "next"; a last day must be written in the span. A
    clock's hour must be written with an a.m./p.m. somewhere after it. A
    kid's name must be written with its capital. A disagreement blanks
    the fact; the row stays."""
    field = fact.get('field')
    value = fact.get('value')
    if field == 'date':
        try:
            start = date.fromisoformat(str(value))
        except ValueError:
            return False
        import date_reader
        written = bool(re.search(_MONTH_ALT + r'\.?\s+\d|\b\d{1,2}/\d{1,2}\b',
                                 piece, re.I))
        if written:
            seen = {h['date'] for h in date_reader.find_dates(piece, anchor=anchor)}
            if start.isoformat() not in seen:
                return False
        else:
            if anchor is None:
                return False
            gap = (start - anchor).days
            m = _WEEKDAY_ORDINAL_RE.search(piece)
            if m:
                if start.day != int(m.group(2)):
                    return False
            elif not (0 <= gap <= 13):
                return False
            named = {_WEEKDAYS[w.group(1).lower()] for w in _WEEKDAY_RE.finditer(piece)}
            if named and start.weekday() not in named:
                return False
            if not named and not re.search(r'\b(today|tonight|tomorrow)\b', piece, re.I):
                return False
            if re.search(r'\bnext\b', piece, re.I) and \
                    start.isocalendar()[:2] == anchor.isocalendar()[:2]:
                return False
        end = fact.get('end_value')
        if end:
            try:
                last = date.fromisoformat(str(end))
            except ValueError:
                return False
            if last <= start or (last - start).days > (366 if fact.get('series') else 120):
                return False
            if not re.search(r'\b0?' + str(last.day) + r'(?:st|nd|rd|th)?\b', piece):
                return False
        return True
    if field == 'time':
        if str(value).startswith('12:00 PM') and re.search(r'\bnoon\b', piece, re.I):
            return True
        hour = str(value).split(':')[0]
        return bool(re.search(r'\b' + hour + r'(?::\d{2})?\b[^\n]*?\b[ap]\.?\s*m\b',
                              piece, re.I))
    if field == 'amount':
        return all(a.replace(' ', '') in piece.replace(' ', '')
                   for a in str(value).split(', '))
    if field == 'child':
        if value == 'Family':
            return bool(_FAMILY_RE.search(piece))
        return all(re.search(r'\b' + re.escape(n), piece) or _GRADE_RE.search(piece)
                   for n in str(value).split(','))
    return True


def presend_check(parsed: dict, sources: Dict[str, dict],
                  family_user_id: str) -> dict:
    """Read every copied fact again from its span, with the same copying
    rules, and blank any fact that cannot be reproduced or that the row no
    longer says. Rows always stay. A row citing another account's message
    stops the build. Counts what it blanked.

    What this catches: offsets that moved, a quote that is no longer in
    the source, a row field changed after the copy, a value with no span
    at all. Each fact is then read a second time by ``second_reading``,
    written separately from the copy rules, so a wrong copying rule
    cannot certify itself; when the two readings disagree the fact is
    blanked. The fixture cases and an independent reviewer remain the
    check on both."""
    counts = parsed.setdefault('_fact_copy_counts', {})
    children = parsed.get('_fact_copy_children') or []
    checked = 0
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in parsed.get(key) or []:
            if not row.get('_fact_copy'):
                continue
            for fact in row.get('_facts') or []:
                src = sources.get(fact.get('source'))
                if src is not None and src.get('foreign'):
                    return {'error': 'a row cites a message from another account',
                            'error_code': ACCOUNT_ISOLATION_REFUSAL}
            fkind = ('event' if row.get('_fact_copy_kind') in ('event', 'note')
                     else 'action')
            for fact in list(row.get('_facts') or []):
                checked += 1
                again = _recopy(fact, sources, children)
                field = fact['field']
                ok = (again == (fact['value'], fact.get('end_value') or '')
                      if field == 'date' else again == fact['value'])
                if ok:
                    src = sources.get(fact.get('source')) or {}
                    piece = src.get('text', '')[fact['start']:fact['end']]
                    if not second_reading(fact, piece, src.get('sent')):
                        ok = False
                        _counter(counts, f'second_reading_disagreed_{field}')
                # The row must still say what was copied: a later step that
                # changed the row's own field broke the copy.
                rkey = _FIELD_KEYS.get((fkind, field))
                if ok and rkey and fact.get('value') and row.get(rkey) != fact['value']:
                    ok = False
                if (ok and field == 'date' and fact.get('end_value')
                        and str(row.get('end_date') or '') != fact['end_value']):
                    ok = False
                if ok:
                    continue
                _counter(counts, f'presend_blanked_{field}')
                row.setdefault('_blanked', []).append(
                    {'field': field, 'role': fact.get('role'),
                     'reason': 'presend_could_not_reproduce'})
                rkey = _FIELD_KEYS.get((kind if row.get('_fact_copy_kind') != 'note'
                                        else 'event', field))
                if rkey:
                    row[rkey] = None if rkey == 'deadline' else ''
                    if rkey in ('date', 'deadline'):
                        row['end_date'] = ''
                        row.pop('end_time', None)
                fact['blanked'] = True
            # A copied value that came from no span is blanked too.
            have = {f['field'] for f in row.get('_facts') or []
                    if not f.get('blanked')}
            for field in ('date', 'time', 'location'):
                rkey = _FIELD_KEYS.get(('action' if row.get('_fact_copy_kind') == 'action'
                                        else 'event', field))
                if rkey and row.get(rkey) and field not in have:
                    row[rkey] = None if rkey == 'deadline' else ''
                    _counter(counts, f'presend_blanked_{field}_no_span')
    counts['facts_checked'] = checked
    return parsed


# ------------------------------------------------------ the writer prompt


def build_prompt(children: List[dict], emails: List[dict], letter_day: str,
                 tz_name: str, family_user_id: str = '') -> str:
    """The writer prompt for this path. The writer picks and frames; it
    never writes a date, a time, a place or an amount of its own: it
    points at the words."""
    sources = build_sources(emails, family_user_id, tz_name)
    kid_lines = []
    for c in children or []:
        if c.get('name'):
            bits = [str(c['name'])]
            if c.get('grade') not in (None, ''):
                bits.append(f'grade {c["grade"]}')
            if c.get('school'):
                bits.append(str(c['school']))
            kid_lines.append('- ' + ', '.join(bits))
    blocks = []
    for sid, src in sources.items():
        blocks.append(
            f'--- SOURCE {sid} ({src["kind"]}) ---\n'
            f'From: {src["sender"]}\nSubject: {src["subject"]}\n'
            f'Sent: {src["sent"].isoformat() if src["sent"] else "unknown"}\n'
            f'Text:\n{src["text"]}')
    return f"""You help a parent run the week for these kids. Today is {letter_day}.
Kids on file:
{chr(10).join(kid_lines) or '- (none)'}

Read the SOURCES and list what the parent needs this week and soon: events
the kids go to, and things the parent must do. Leave out marketing, adult
errands, and anything for a child who is not on file.

YOU NEVER WRITE A FACT. You write a short label (a few words: what it is,
never when, where or how much) and you POINT at the words that state each
fact. For every fact give the SOURCE id exactly as written above, and a
"quote" copied exactly from that source's text (the shortest phrase that
holds the whole fact, e.g. "Saturday and Sunday, October 18-19"). Give
"start" and "end" character offsets into that source's text if you can.

Each fact has a role:
- event_day: the day (or days) the event happens. Mark "series": true when
  the quote is a written list of dates.
- deadline: the day a to-do is due. Never the event's own day unless the
  source says the to-do is due that day.
- booking_day, sent_day, changed_day: dates that are NOT the event or the
  deadline (when a booking opens, when the email was sent, when something
  changed). Label them so; they are never copied as the date.
- place, amount, condition (an "only if", an "optional", a color, a
  must-bring), ask (the words that ask the parent to do the to-do), kid
  (words that say which child or grade), status (words that say it is
  cancelled, done, or that no action is needed).

A to-do needs an "ask" fact. If a clock time is stated, include it inside
the event_day or deadline quote or as its own "time" fact.

Return STRICT JSON only:
{{"rows": [{{"kind": "event|todo", "label": str, "kid": "registered name, Family, or ''",
  "status": "open|cancelled|done|no_action_needed",
  "facts": [{{"role": str, "source": str, "quote": str, "start": int, "end": int,
             "series": false}}]}}]}}

SOURCES:

{chr(10).join(blocks) or '(none)'}
"""


def run_writer(children, emails, letter_day, tz_name, family_user_id='',
               client=None, model=None) -> dict:
    """One real writer call for this path. Raises on no reply or bad JSON;
    the caller records the failure and nothing is sent anywhere."""
    import oneshot_digest as od
    model = od._oneshot_model(model)
    client = client or od._oneshot_client(model)
    prompt = build_prompt(children, emails, letter_day, tz_name, family_user_id)
    kw = od._oneshot_create_kwargs(model, prompt, max_tokens=16000)
    resp = od._messages_create(client, **kw)
    text = od._response_text(resp)
    data = od._extract_json(text)
    if not isinstance(data, dict):
        raise ValueError('the writer did not return an object')
    data['_writer'] = {'model': str(model)}
    return data


# --------------------------------------------------------------- rendering


def render_letter(parsed: dict, children: List[dict], letter_day: str,
                  tz_name: str = 'America/New_York',
                  email: str = 'fact-copy-shadow@example.com',
                  db=None, user_id=None) -> str:
    """Render with the same one-brain renderer the letters use, in its own
    temporary database (no customer table is read or written) unless a
    caller hands in its own test database."""
    import tempfile
    from digest_sender import DigestSender
    day = date.fromisoformat(letter_day)
    tmp = None
    if db is None:
        from database import Database
        tmp = tempfile.TemporaryDirectory(prefix='fact-copy-')
        db = Database(os.path.join(tmp.name, 'shadow.db'))
        user_id = db.create_user(email, f'google-{email}', display_name='Shadow')
        db.update_user(user_id, timezone=tz_name, is_active=1, digest_time='07:00')
        for k in children or []:
            if k.get('name'):
                db.add_child(user_id, k['name'], school=k.get('school'),
                             grade=k.get('grade'))
        parsed = _reown(parsed, user_id)
    try:
        sender = DigestSender(None, 'https://dailynest.io', db, user_id)
        sender._v2_local_now_cache = datetime(day.year, day.month, day.day, 7, 0)
        sender._evening_letter_active_cache = False
        sender._cached_user_email = email
        return sender._generate_html_v2_one_brain(
            parsed, int(parsed.get('_email_count') or 0))
    finally:
        if tmp is not None:
            try:
                from database import Database as _Db
                _Db._initialized_dbs.discard(str(db.db_path.resolve()))
            except Exception:
                pass
            tmp.cleanup()


def _reown(parsed: dict, user_id: str) -> dict:
    """The same rows, owned by the temporary render account (the owner
    check in the renderer must see one account)."""
    out = copy.deepcopy(parsed)
    for key in ('events', 'action_items'):
        for row in out.get(key) or []:
            for k in ('account_id', 'user_id', 'owner_id', 'source_mailbox_user_id'):
                row[k] = str(user_id)
    return out


def render_differences(parsed: dict, html: str, letter_day: str) -> List[dict]:
    """Every row or fact the render did not print as the path copied it.

    The renderer still runs its own passes (rows already past, repeats);
    this lists each difference so it is a finding, never a silent change.
    A row is matched to ONE printed row: the same title, then the same
    title on the same day; a row that matches several printed rows, or
    only by part of its title, is reported as not matched rather than
    compared against the wrong one."""
    import letter_standard
    day = date.fromisoformat(letter_day)
    shown = letter_standard.parse(html, letter_day=day)['rows']

    def _norm(s):
        return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()

    diffs = []
    for key, tkey, dkey, kind in (('events', 'title', 'date', 'event'),
                                  ('action_items', 'task', 'deadline', 'action')):
        for row in parsed.get(key) or []:
            title = _norm(row.get(tkey))
            want = str(row.get(dkey) or '')[:10]
            same = [r for r in shown if _norm(r.get('title')) == title]
            if len(same) > 1 and want:
                same = [r for r in same if (r.get('date') or '') == want] or same
            if not same:
                part = [r for r in shown if title and title in _norm(r.get('title'))]
                diffs.append({'title': row.get(tkey), 'what': (
                    'not printed' if not part else
                    'printed only under a different title')})
                continue
            if len(same) > 1:
                diffs.append({'title': row.get(tkey),
                              'what': f'printed {len(same)} times'})
                continue
            r = same[0]
            if want and (r.get('date') or '') != want:
                diffs.append({'title': row.get(tkey),
                              'what': f'date printed {r.get("date") or "none"}, copied {want}'})
            end = str(row.get('end_date') or '')[:10]
            if end and (r.get('end_date') or '') != end:
                diffs.append({'title': row.get(tkey),
                              'what': f'last day printed {r.get("end_date") or "none"}, copied {end}'})
            clock = str(row.get('time') or '')
            if clock and _norm(clock.split(' ')[0]) not in _norm(r.get('time')):
                diffs.append({'title': row.get(tkey),
                              'what': f'clock printed {r.get("time") or "none"}, copied {clock}'})
            place = str(row.get('location') or '')
            printed = ' '.join(list(r.get('details') or []) + [str(r.get('description') or '')])
            if place and _norm(place) not in _norm(printed):
                diffs.append({'title': row.get(tkey), 'what': 'place not printed'})
            kids = [k for k in str(row.get('child') or '').split(',') if k and k != 'Family']
            got = [k for k in (r.get('kids') or [])]
            if sorted(kids) != sorted(got) and (kids or got):
                diffs.append({'title': row.get(tkey),
                              'what': f'kid printed {",".join(got) or "none"}, '
                                      f'copied {",".join(kids) or "none"}'})
    return diffs


def facts_report(parsed: dict) -> dict:
    """The scoreboard numbers for one letter: what was copied, blanked,
    left unclear, or turned into a note."""
    counts = dict(parsed.get('_fact_copy_counts') or {})
    rows = list(parsed.get('events') or []) + list(parsed.get('action_items') or [])
    return {
        'rows': len(rows),
        'history': len(parsed.get('_fact_copy_history') or []),
        'facts_copied': sum(len([f for f in r.get('_facts') or []
                                 if not f.get('blanked')]) for r in rows),
        'facts_blanked': sum(len(r.get('_blanked') or []) for r in rows),
        'deadline_unclear': int(counts.get('deadline_unclear', 0)),
        'neutral_notes': int(counts.get('neutral_note', 0)),
        'counts': counts,
    }


def dump(parsed: dict) -> str:
    return json.dumps(parsed, default=str, indent=1)
