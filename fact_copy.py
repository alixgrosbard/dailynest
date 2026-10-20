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
import functools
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
STATUSES = ('open', 'cancelled', 'postponed', 'moved', 'done', 'no_action_needed')
# What an event's title says for a proven change. A move is never a
# cancellation.
STATUS_TITLE = {'cancelled': 'canceled', 'postponed': 'postponed', 'moved': 'moved'}

DEADLINE_UNCLEAR = 'deadline unclear'
# An event whose condition could not be confirmed is never printed as if
# it were for everyone.
CONDITION_CHECK = 'check: may be only for some families'
# Lines the path itself writes, never copied from an email.
_SYSTEM_LINES = {DEADLINE_UNCLEAR, CONDITION_CHECK, 'check: may be cancelled', 'check: may have moved',
                 'check: day not final', 'check: may already be done',
                 'check: may not be needed'}

# ----------------------------------------------------------------- sources


def _sent_date(raw, tz_name: str) -> Optional[date]:
    """The day the email was sent, as its writer saw it.

    A Date header carries the sender's own offset, and "tomorrow" means
    the day after the sender's today: a note written at 11:30pm Pacific
    on Monday means Tuesday even though it is already Tuesday in New
    York. A bare Gmail receipt clock, or a header in +0000 (which many
    mail systems write whatever the sender's own zone), is read in the
    family's own timezone."""
    if not raw:
        return None
    dt = None
    try:
        dt = parsedate_to_datetime(str(raw))
    except Exception:
        dt = None
    if dt is not None and dt.tzinfo is not None and dt.utcoffset() != timedelta(0):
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


# A forwarded or quoted part of an email carries its own send date, and a
# relative day inside it ("this Friday", "tomorrow") counts from that date,
# never from the day it was forwarded.
_Q = r'(?:[ \t]|>|&gt;)*'      # a quote prefix: "> ", "&gt; ", spaces
_FORWARD_MARK_RE = re.compile(
    r'^' + _Q + r'(?:-{2,}\s*(?:forwarded|original)\s+message\s*-{2,}|'
    r'begin\s+forwarded\s+message\s*:)[ \t]*$', re.I | re.M)
_DATE_HDR = r'(?:date|sent|gesendet|datum|envoy\u00e9|enviado|fecha)'
_HEADER_DATE_RE = re.compile(r'^' + _Q + _DATE_HDR + r'\s*:\s*(.+)$', re.I | re.M)
# Outlook: a "From:" line (or its German, French or Spanish word) with
# "Sent:" (or "Date:") a few header lines below it.
_OUTLOOK_RE = re.compile(
    r'^' + _Q + r'(?:from|von|de)\s*:[^\n]*\n(?:' + _Q
    + r'(?:to|cc|bcc|reply-to|an|\u00e0|para|objet|betreff|asunto)\s*:[^\n]*\n){0,4}'
    + _Q + _DATE_HDR + r'\s*:\s*([^\n]+)$', re.I | re.M)
# Gmail's "On <date>, <name> wrote:" (also French, German and Spanish),
# which a mail client may wrap.
_WROTE_RE = re.compile(
    r'^' + _Q + r'(?:on|le|am|el)\s+((?:[^\n]|\n(?![ \t>]*\n)){6,200}?)\s*'
    r'(?:wrote|a \u00e9crit|schrieb|escribi\u00f3)\s*:[ \t]*$', re.I | re.M)
_QUOTED_LINE_RE = re.compile(r'^(?:>|&gt;)', re.M)


def _header_day(value: str, outer: Optional[date], tz_name: str) -> Optional[date]:
    """The day a forwarded or quoted header names ("Thu, Oct 15, 2026 at
    9:00 AM", "Thu, 15 Oct 2026 09:00:00 -0400", "10/15/2026"). A header
    with no year takes the latest such day on or before the outer email.
    None when the header cannot be read: relative days there are blank."""
    value = (value or '').strip()
    d = _header_day_raw(value, outer, tz_name)
    # A part cannot have been sent after the email that carries it: a
    # later "Date:" is a field of the message (an event's date), not its
    # send day.
    if d is not None and outer is not None and d > outer:
        return None
    return d


def _header_day_raw(value: str, outer: Optional[date], tz_name: str) -> Optional[date]:
    d = _sent_date(value, tz_name)
    if d is not None:
        return d
    m = re.search(r'\b(' + _MONTH_ALT + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(\d{4}))?',
                  value, re.I)
    mo = dy = yr = None
    if m:
        mo, dy = _MONTHS[m.group(1).lower().rstrip('.')], int(m.group(2))
        yr = int(m.group(3)) if m.group(3) else None
    else:
        m = re.search(r'\b(\d{1,2})\s+(' + _MONTH_ALT + r')\.?(?:\s+(\d{4}))?\b', value, re.I)
        if m:
            mo, dy = _MONTHS[m.group(2).lower().rstrip('.')], int(m.group(1))
            yr = int(m.group(3)) if m.group(3) else None
        else:
            m = re.search(r'\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b', value)
            if m:
                mo, dy, yr = int(m.group(1)), int(m.group(2)), _num_year(m.group(3))
    if mo is None:
        return None
    try:
        if yr:
            return date(yr, mo, dy)
        if outer is None:
            return None
        cand = date(outer.year, mo, dy)
        return cand if cand <= outer else date(outer.year - 1, mo, dy)
    except ValueError:
        return None


def text_sections(text: str, outer: Optional[date], tz_name: str) -> List[Tuple[int, Optional[date]]]:
    """``[(start, sent_day)]``: where each part of an email begins and the
    day it was sent. The first part is the email itself; each forwarded
    block (from its "Forwarded message" line, dated by its own Date: line)
    and each quoted reply (after its "On ... wrote:" line) is a new part."""
    parts = [(0, outer)]
    for m in _FORWARD_MARK_RE.finditer(text):
        hdr = _HEADER_DATE_RE.search(text, m.end(), min(len(text), m.end() + 600))
        parts.append((m.start(), _header_day(hdr.group(1), outer, tz_name) if hdr else None))
    for m in _OUTLOOK_RE.finditer(text):
        if not any(abs(p - m.start()) < 600 and p <= m.start() for p, _ in parts[1:]):
            parts.append((m.start(), _header_day(m.group(1), outer, tz_name)))
    for m in _WROTE_RE.finditer(text):
        parts.append((m.start(), _header_day(m.group(1), outer, tz_name)))
    # Quoted lines with no header of their own: a part with no known day,
    # so a relative day in it is blank, never counted from the outer email.
    for m in _QUOTED_LINE_RE.finditer(text):
        if m.start() > 0 and text[m.start() - 1] != '\n':
            continue
        prev_line = text.rfind('\n', 0, max(0, m.start() - 1))
        if prev_line >= 0 and _QUOTED_LINE_RE.match(text, prev_line + 1):
            continue
        if not any(m.start() - 600 <= p <= m.start() for p, _ in parts[1:]):
            parts.append((m.start(), None))
    parts.sort(key=lambda p: p[0])
    return parts


def sent_at(src: dict, pos: int) -> Optional[date]:
    """The send day of the part of ``src`` that ``pos`` sits in."""
    day = src.get('sent')
    for start, d in src.get('sections') or []:
        if start <= pos:
            day = d
    return day


def build_sources(emails: List[dict], family_user_id: str,
                  tz_name: str, household_ids=None) -> Dict[str, dict]:
    """Every readable text the writer is shown, keyed by source id.

    An email's own words are ``<id>``; its extracted attachment text is
    ``<id>#attachment``. Each entry records the owning mailbox so a span
    from another account is caught, the send date the relative dates of
    that email are counted from, and the forwarded or quoted parts that
    carry their own send date (``sections``)."""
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
        out[gid] = dict(base, text=prose, kind='email',
                        sections=text_sections(prose, sent, tz_name))
        if attach.strip():
            out[gid + ATTACHMENT_SUFFIX] = dict(base, text=attach,
                                                kind='attachment',
                                                sections=[(0, sent)])
    return out


# ------------------------------------------------------------------- spans


def _norm_ws(s: str) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def _find_quote(text: str, quote: str) -> Optional[Tuple[int, int]]:
    """Where ``quote`` sits in ``text``, whitespace-insensitive, starting
    and ending on whole words: "October 2" is never found inside "October
    27", nor "$1" inside "$15". None when it is not there."""
    if not quote or not text:
        return None
    words = _norm_ws(quote).split(' ')
    if not words or not words[0]:
        return None
    pattern = r'\s+'.join(re.escape(w) for w in words)
    if re.match(r'[A-Za-z0-9]', words[0]):
        pattern = r'(?<![A-Za-z0-9])' + pattern
        if words[0][:1].isdigit():
            # A number is one token through its comma and decimal point:
            # "200" is never found inside "1,200".
            pattern = r'(?<!\d[,.])' + pattern
    if re.search(r'[0-9]$', words[-1]):
        # "$1" is never "$1,200" or "$1.50"; "Oct 23" finds "Oct 23rd".
        pattern = pattern + r'(?:st|nd|rd|th)?(?![A-Za-z0-9])(?![,.]\d)'
    elif re.search(r'[A-Za-z]$', words[-1]):
        pattern = pattern + r'(?![A-Za-z0-9])'
    for flags in (0, re.I):
        m = re.search(pattern, text, flags)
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
        on_words = not ((start > 0 and text[start - 1].isalnum() and piece[:1].isalnum())
                        or (end < len(text) and text[end].isalnum() and piece[-1:].isalnum())
                        or (piece[-1:].isdigit() and re.match(r'[,.]\d', text[end:end + 2]))
                        or (piece[:1].isdigit() and re.search(r'\d[,.]$', text[max(0, start - 2):start])))
        if on_words and (not quote or _norm_ws(piece) == _norm_ws(quote)):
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


# A weekday-only date resolves only in a plain shape. Any of these words
# beside it means the span is relative to something else, recurring,
# tentative, or about the past, and it gives no date.
_RELATIVE_FORBIDDEN = frozenset({
    'after', 'following', 'first', 'second', 'third', 'fourth', 'fifth', 'last',
    'past', 'previous', 'every', 'each', 'starting', 'beginning', 'from', 'ago',
    'thanks', 'thank', 'was', 'were', 'came', 'had', 'held', 'weeks', 'fortnight',
    'month', 'months', 'year', 'weekend', 'weekends', 'before', 'until', 'till',
    'through', 'thru', 'between', 'or', 'later', 'earlier', 'rain', 'backup',
    'makeup', 'make-up', 'tentative', 'tbd', 'maybe', 'possibly', 'week',
    'weekly', 'biweekly', 'alternate', 'instead', 'moved', 'rescheduled',
})


def _relative_date(text: str, anchor: date) -> Tuple[Optional[date], str]:
    """A day named only by its weekday, counted from the email's send day.

    Only plain shapes resolve: "Friday", "this Friday", "on Friday", "by
    Friday", "next Friday" (only when it lands in a later week),
    "next week Friday" / "Friday of next week", "a week from Friday",
    "today", "tomorrow". Anything else beside the weekday ("the following
    Monday", "two weeks from Friday", "Friday week", "the first Friday",
    "thanks for coming Friday") gives no date: a blank, never a guess."""
    low = text.lower()
    hits = list(_RELATIVE_RE.finditer(text))
    days = {_WEEKDAYS[h.group(2).lower()] for h in hits}
    rest = low
    form = ''
    for name, rx in (('next_week', r'\b(?:of\s+)?next\s+week\b'),
                     ('this_week', r'\b(?:of\s+)?this\s+week\b'),
                     ('week_from', r'\ba\s+week\s+from\b')):
        if re.search(rx, rest):
            if form:
                return None, 'unclear_relative'
            form = name
            rest = re.sub(rx, ' ', rest)
    words = set(re.findall(r"[a-z][a-z'-]*", rest))
    if words & _RELATIVE_FORBIDDEN:
        return None, 'unclear_relative'
    near = [d for w, d in (('tomorrow', 1), ('today', 0), ('tonight', 0))
            if re.search(r'\b' + w + r'\b', low)]
    if near:
        if hits or form or len(set(near)) > 1:
            return None, 'several_dates'
        return anchor + timedelta(days=near[0]), ''
    if len(days) != 1:
        return None, 'no_date' if not hits else 'several_weekdays'
    wd = next(iter(days))
    ahead = (wd - anchor.weekday()) % 7
    if form == 'next_week':
        monday = anchor - timedelta(days=anchor.weekday()) + timedelta(days=7)
        return monday + timedelta(days=wd), ''
    if form == 'this_week':
        day = anchor - timedelta(days=anchor.weekday()) + timedelta(days=wd)
        return (day, '') if day >= anchor else (None, 'past_reference')
    if form == 'week_from':
        return anchor + timedelta(days=ahead + 7), ''
    which = {(h.group(1) or '').lower() for h in hits} - {''}
    if 'next' in which:
        first = anchor + timedelta(days=ahead or 7)
        if first.isocalendar()[:2] == anchor.isocalendar()[:2]:
            return None, 'ambiguous_next'
        return first, ''
    return anchor + timedelta(days=ahead), ''


# A written date is still not the item's day when the words around it say
# it changed, is a rain or backup date, is a week, or recurs.
_UNCLEAR_WRITTEN_RE = re.compile(
    r'\b(?:rescheduled|moved|changed|switched|pushed|postponed|shifted)\b|'
    r'\brain\s+date\b|\b(?:make-?up|backup|alternate|tentative)\b|\btbd\b|'
    r'\bweek\s+of\b|\bevery\b|\beach\b|\bstarting\b|\bbeginning\b|\bor\b', re.I)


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
    if hits and _UNCLEAR_WRITTEN_RE.search(span_text):
        return '', '', 'unclear_written'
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


_SERIES_UNCLEAR_RE = re.compile(
    r'\b(?:or|rescheduled|moved|changed|postponed|rain\s+date|make-?up|backup|'
    r'alternate|tentative|tbd)\b', re.I)
_WEEKDAY_PLURAL_RE = re.compile(r'\b(' + _WEEKDAY_ALT + r')s?\b\.?', re.I)


def copy_series(span_text: str, anchor: Optional[date]):
    """First and last day of a written list of dates ("October 21, October
    28, ... December 16"). Used for an ``event_day`` span the writer marks
    ``series``. Every date in it must be written, and the series flag
    skips no check: a weekday it names ("Wednesdays") must fit every date,
    and a change, a rain date, an "or" or a "today" gives nothing."""
    if anchor is None:
        return '', '', 'no_send_date'
    hits = _absolute_dates(span_text, anchor)
    if len(hits) < 2:
        return '', '', 'not_a_series'
    if _SERIES_UNCLEAR_RE.search(span_text):
        return '', '', 'unclear_written'
    if re.search(r'\b(today|tomorrow|tonight)\b', span_text, re.I):
        return '', '', 'several_dates'
    named = {_WEEKDAYS[m.group(1).lower()] for m in _WEEKDAY_PLURAL_RE.finditer(span_text)}
    if named:
        for start, end, _ in hits:
            for i in range(((end or start) - start).days + 1):
                if (start + timedelta(days=i)).weekday() not in named:
                    return '', '', 'weekday_disagrees'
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
    r'through|thru|no later than|wraps? up|wrapping up|finish(?:es)?|done by|'
    r'over by)\s*(?:at\s*)?$', re.I)
# The text before a quoted clock that makes it the end of a range: "9 a.m.
# - ", "from 9 to ".
_RANGE_END_BEFORE_RE = re.compile(
    r'\d(?::\d{2})?\s*(?:[ap]\.?\s*m\.?)?\s*(?:-|\u2013|\u2014|to|until|till)\s*$', re.I)
_ZONE_AFTER_RE = re.compile(
    r'^\s*,?\s*((?i:pacific|mountain|central|eastern)|PT|PST|PDT|MT|MST|MDT|CT|CST|CDT|'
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
            if start_h == 12:
                return 'p'          # "12-1 pm" starts at noon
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
            clock += ' ' + _zone_name(zone.group(1))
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


_ZONE_WORD = r'(?:pacific|mountain|central|eastern|alaska|hawaii)'
_ZONE_ABBR = r'(?:PST|PDT|PT|MST|MDT|CST|CDT|EST|EDT|ET|AKST|AKDT|HST|GMT|UTC|BST|CET)'
# A zone written somewhere in the item's own sentence. A full zone name
# counts with "time" after it, in brackets, or right after a clock;
# "Central Park" and "Eastern Parkway" are places. A short form counts
# only as one of the unambiguous ones (never "CT" or "MT", which are
# also states, unless right after the clock).
_ZONE_IN_UNIT_RE = re.compile(
    r'\(\s*(' + _ZONE_WORD + r'|' + _ZONE_ABBR + r'|CT|MT)(?:\s+(?:standard|daylight))?(?:\s+time)?\s*\)'
    r'|\b(' + _ZONE_WORD + r')(?:\s+(?:standard|daylight))?\s+time\b'
    r'|(?<![A-Za-z\'])(' + _ZONE_ABBR + r')(?![A-Za-z])(?![\'’]s\b)'
    # "(California time)": a named zone in brackets, kept as written.
    r'|\(\s*((?-i:[A-Z][a-z]+)(?:\s+(?-i:[A-Z][a-z]+))?\s+time)\s*\)', re.I)
_ALL_TIMES_RE = re.compile(
    r'\ball\s+(?:the\s+)?(?:[a-z]+\s+){0,2}times\b[^.\n]{0,40}?\b(?:are|in|listed in|shown in)\s+'
    r'(?:the\s+)?(' + _ZONE_WORD + r'|' + _ZONE_ABBR + r')\b', re.I)


def _zone_name(raw: str) -> str:
    raw = re.sub(r'\s+time$', '', raw.strip(), flags=re.I)
    return raw.upper() if raw.upper() == raw and len(raw) <= 4 else raw.capitalize()


def zone_for(text: str, lo: int, hi: int, at: Optional[int] = None,
             part_lo: int = 0) -> str:
    """The time zone the item's sentence (``text[lo:hi]``) states for the
    clock that ends at ``at``, or the zone an earlier "All times are
    Pacific" line sets for the email. With two zones in one line ("1:00 PM
    PT / 4:00 PM ET") the zone nearest the clock wins, one written after
    it first. '' when nothing states one: the clock is the family's own."""
    if at is not None:
        right = _ZONE_AFTER_RE.match(text[at:hi])
        if right:
            return _zone_name(right.group(1))
    unit = text[lo:hi]
    found = []
    for m in _ZONE_IN_UNIT_RE.finditer(unit):
        raw = next(g for g in m.groups() if g)
        if m.group(1) and m.group(1).upper() in ('CT', 'MT') and m.group(1) != m.group(1).upper():
            continue      # "(ct)" in lower case is not a zone
        if m.group(3) and m.group(3) != m.group(3).upper():
            continue      # "et" or "pt" in lower case is a word, not a zone
        name = raw.strip() if m.group(4) else _zone_name(raw)
        found.append((lo + m.start(), lo + m.end(), name))
    if found:
        if at is None:
            return found[0][2]
        after = [f for f in found if f[0] >= at]
        before = [f for f in found if f[1] <= at]
        if after and (not before or after[0][0] - at <= at - before[-1][1]):
            return after[0][2]
        return before[-1][2] if before else found[0][2]
    # An "All times are Pacific" line counts only inside its own email
    # part: never across a forwarded or quoted header.
    last = ''
    for m in _ALL_TIMES_RE.finditer(text, part_lo, hi):
        last = _zone_name(m.group(1))
    return last


def part_start(src: dict, pos: int) -> int:
    """Where the forwarded or quoted part holding ``pos`` begins."""
    start = 0
    for p, _d in src.get('sections') or []:
        if p <= pos:
            start = p
    return start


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


# A dollar amount ends where its number ends: "$20, due Monday" is $20.
AMOUNT_PATTERN = r'\$\s?\d+(?:,\d{3})*(?:\.\d{1,2})?(?!\d|[,.]\d)'
_AMOUNT_RE = re.compile(AMOUNT_PATTERN)
_UNIT_WORDS = (r'(?:child|student|kid|family|person|player|camper|ticket|term|session|'
               r'class|lesson|week|month|day|night|event|hour|game|visit|meal|item|book)')
# The unit phrase is copied whole and may repeat: "per student per
# session", "per hour", "a week", "/child", "each".
_AMOUNT_UNIT_RE = re.compile(
    r'(?:\s*(?:/\s*|per\s+)[A-Za-z][A-Za-z-]*|\s+an?\s+' + _UNIT_WORDS + r'\b|\s+' + _UNIT_WORDS + r'\b)'
    r'(?:\s*(?:/\s*|per\s+)[A-Za-z][A-Za-z-]*)*|\s*each\b', re.I)


def copy_amount(span_text: str):
    """One amount is copied as written, with the unit the span gives it
    ("$20 per child", "$5 each"). Several amounts keep the span's own words
    ("$15 per child, $40 max per family"), so what each one is for is never
    lost."""
    found = _AMOUNT_RE.findall(span_text)
    if not found:
        return '', 'no_amount'
    if len(set(found)) == 1:
        m = _AMOUNT_RE.search(span_text)
        unit = _AMOUNT_UNIT_RE.match(span_text, m.end())
        value = found[0].replace(' ', '')
        if unit:
            words = re.sub(r'\s*/\s*', ' per ', ' ' + _norm_ws(unit.group(0))).strip()
            value += ' ' + words.strip(' ,.;:')
        return value, ''
    text = _norm_ws(span_text)
    return (text, '') if len(text) <= 160 else ('', 'too_long')


def copy_condition(span_text: str):
    text = _norm_ws(span_text)
    if not text:
        return '', 'empty'
    if len(text) > 240:
        return '', 'too_long'
    return text, ''


# An ask is an obligation stated plainly: "please <verb>", "must", "need
# to", "is due", "is required", or a clause that starts with the verb
# ("Sign the form", "Return the slip"). Anything else ("should", "who wish
# to", a question, a condition, a negation) is not an ask; the row becomes
# a neutral note in the email's own words.
_ASK_VERBS = (r'sign|return|submit|bring|register|rsvp|pay|complete|fill out|send|'
              r'turn in|order|buy|reply|wear|pack|drop off|pick up|upload|email|'
              r'call|label|donate|volunteer|enroll|book')
_ASK_FORM_RE = re.compile(
    r'\bplease\s+(?:also\s+|kindly\s+|just\s+)?(?:remember to\s+|be sure to\s+|make sure (?:to\s+)?)?(?:' + _ASK_VERBS + r')\b|'
    r'\b(?:must|need to|needs to|have to|has to)\s+(?:be\s+)?\w+|'
    r'\b(?:is|are)\s+(?:due|required)\b|\bdue\s+(?:by|on|before)\b|'
    r'\bdue\s+(?:' + _WEEKDAY_ALT + r'|' + _MONTH_ALT + r'|\d)|'
    r'(?:^|[.;:!]\s+|\n\s*)(?:' + _ASK_VERBS + r')\b', re.I)
_NOT_ASKED_RE = re.compile(
    r"\bnot\b|n't\b|\bno need\b|\bneed not\b|\bno action\b|\bnothing\b|"
    r"\balready\b|\bnever\b", re.I)
_CONDITIONAL_RE = re.compile(
    r"\?|\b(?:if|unless|in case|whether|in the event|otherwise|once|when|"
    r"who (?:wish|want|would like)|wishing|optional|feel free|welcome to|"
    r"should|may|might|could|would|can)\b", re.I)
# What makes an ask optional, a maybe or a question: never a to-do.
_OPTIONAL_RE = re.compile(
    r"\?|\b(?:whether|otherwise|who (?:wish|want|would like)|wishing|optional|"
    r"feel free|welcome to|would like|if you(?:'d| would)? like|if you wish|if you want|"
    r"should|may|might|could|would|can)\b", re.I)
# A condition on a plain obligation: the obligation stays, with its words.
_CONDITION_CLAUSE_RE = re.compile(
    r"\b(?:only if|if|unless|in case|as long as|provided that|once)\b[^.;!?]*", re.I)


def is_ask(span_text: str) -> bool:
    """A span asks the family to do something only when the obligation is
    stated plainly: no negation, nothing optional, no modal, no question.
    A condition ("only if your payment remains outstanding") does not undo
    an ask; ``ask_condition`` keeps its words. Default: not an ask."""
    text = _norm_ws(span_text)
    if not _ASK_FORM_RE.search(text):
        return False
    return not (_NOT_ASKED_RE.search(text) or _OPTIONAL_RE.search(text))


def ask_condition(span_text: str) -> str:
    """The condition an ask carries, in the email's own words, or ''."""
    m = _CONDITION_CLAUSE_RE.search(_norm_ws(span_text))
    return m.group(0).strip(' ,') if m else ''


# A status moves a row only on a plain, unconditional statement, in the
# present or past, about the item itself: "Soccer practice on Tuesday is
# cancelled", "your registration is confirmed", "no action is needed".
# There is no inference. A modal, a condition, a question, a reference to
# another time ("last year", "from last week", "will be made up"), or a
# negation disqualifies it, and the row stays open.
_BE = r'(?:is|are|has been|have been|was|were)\s+(?:now\s+)?'
_STATED = {
    'cancelled': re.compile(
        r'\b' + _BE + r'(?:cancel+ed|called off)\b|'
        r'\bwill not (?:be held|take place|meet)\b', re.I),
    'postponed': re.compile(
        r'\b' + _BE + r'(?:postponed|rescheduled|pushed back|delayed)\b', re.I),
    'moved': re.compile(
        r'\b' + _BE + r'(?:moved|relocated)\b', re.I),
    'done': re.compile(
        r'\b' + _BE + r'(?:confirmed|received|complete|completed)\b|'
        r'\b(?:has been|have been|was|were)\s+processed\b|'
        r'\byou(?:\'re| are) (?:registered|confirmed|all set)\b|'
        r'\bthank you for (?:registering|your (?:payment|order|rsvp))\b', re.I),
    'no_action_needed': re.compile(
        r'\bno (?:further )?action (?:is )?(?:needed|required)\b|'
        r'\bnothing (?:else )?(?:is )?(?:needed|required)\b', re.I),
}
# Words elsewhere in the item's sentence that take a status back: "it is
# back on", "reinstated", "on again". A status said about another year
# proves nothing about this one.
_STATUS_REVERSED_RE = re.compile(
    r"\b(?:is|are|it's|it is)\s+back\b|\bback on\b|\breinstated\b|\bon again\b|"
    r"\bun-?cancel+ed\b|\bwill (?:still )?(?:go on|happen|take place)\b", re.I)
_STATUS_DISQUALIFY_RE = re.compile(
    r"\?|\b(?:if|unless|in case|whether|in the event|otherwise|once|when|until|"
    r"may|might|could|would|should|can|must|need|needs|will be|"
    r"last (?:year|week|month|time)|from last|made up|make-up|makeup|"
    r"not|never|no longer|yet|pending|awaiting|disregard|have you|did you)\b|n't\b",
    re.I)
_STOP = frozenset({'the', 'a', 'an', 'and', 'or', 'for', 'of', 'on', 'in', 'at', 'to',
                   'is', 'are', 'be', 'by', 'with', 'this', 'that', 'your', 'our', 'will'})


def _clause_of(text: str, start: int, end: int) -> Tuple[int, int]:
    """The clause around ``start``: its unit (see ``text_units``) cut
    further at ';', ', and', ', so' and at ' but ' / ' while ' /
    ' whereas ' joining two statements."""
    lo, hi = sentence_bounds(text, start, end)
    piece = text[lo:hi]
    cuts = [0] + [m.end() for m in re.finditer(
        r';|,\s*(?:and|so)\b|\bbut\b|\bwhile\b|\bwhereas\b', piece)] + [len(piece)]
    for a, b in zip(cuts, cuts[1:]):
        if lo + a <= start < lo + b:
            return lo + a, lo + b
    return lo, hi


def status_stated(status: str, span_text: str, clause_text: str = '',
                  label: str = '', anchor_text: str = '', unit_text: str = '',
                  sent_year: Optional[int] = None) -> bool:
    """True only for a plain statement of that status about this item.

    ``clause_text`` is the clause of the item's own words (the anchor),
    and the status span must sit in it; ``unit_text`` is the anchor's
    whole sentence. The status span says it in one of the narrow forms
    above; the anchor's whole sentence carries no disqualifying word (a
    modal, a condition, a question, another time, a negation), nothing
    that takes the status back ("it is back on"), and no earlier year; and
    the clause names the item: one of the label's or anchor's own words."""
    rx = _STATED.get(status)
    text = span_text or ''
    clause = clause_text or text
    unit = unit_text or clause
    if not rx or not rx.search(text) or not rx.search(clause):
        return False
    if _STATUS_DISQUALIFY_RE.search(unit) or _STATUS_REVERSED_RE.search(unit):
        return False
    if sent_year and any(int(y) < sent_year for y in re.findall(r'\b((?:19|20)\d{2})\b', unit)):
        return False
    words = {w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", f'{label} {anchor_text}')
             if w.casefold() not in _STOP}
    said = {w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", clause)}
    return bool(words & said)


def status_proven(status: str, span_text: str) -> bool:
    """The status rule on the span alone (used by the pre-send check,
    which also re-checks the span still sits in the anchor's clause)."""
    rx = _STATED.get(status)
    text = span_text or ''
    return bool(rx and rx.search(text) and not _STATUS_DISQUALIFY_RE.search(text)
                and not _STATUS_REVERSED_RE.search(text))


_ORDINALS = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5,
             'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10,
             'eleventh': 11, 'twelfth': 12}
_GRADE_TOKEN = (r'(?:\d{1,2}(?:st|nd|rd|th)?|k|kindergarten|pre-?k|first|second|third|'
                r'fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)')
# "Grade 1-3", "grades 2 and 4", "1st and 3rd graders", "K-2 families",
# "3rd grade". The whole list or range is read, never just its last part.
_GRADE_SEP = r'(?:,\s*(?:and|or|&)|-|\u2013|\u2014|/|to|through|thru|and|&|,|or)'
_GRADE_RANGE_SEPS = ('-', '\u2013', '\u2014', '/', 'to', 'through', 'thru')
_GRADE_RE = re.compile(
    r'\bgrades?\s+(' + _GRADE_TOKEN + r'(?:\s*' + _GRADE_SEP + r'\s*'
    + _GRADE_TOKEN + r')*)\b'
    r'|\b(' + _GRADE_TOKEN + r'(?:\s*' + _GRADE_SEP + r'\s*'
    + _GRADE_TOKEN + r')*)[\s-]+grade(?:rs|s)?\b'
    r'|\b(k\s*(?:-|\u2013|\u2014|/|to|through|thru)\s*\d{1,2})\b(?=\s+(?:students|families|classes|kids))'
    r'|\b(kindergarten(?:ers)?|pre-?k)\b', re.I)
# "grades 3 and up", "3rd grade and older", "grades 3+": to the top.
_AND_UP_RE = re.compile(r'^\s*(?:\+|(?:and|&|or)\s+(?:up|older|above|higher)\b)', re.I)
TOP_GRADE = 12


def _grade_value(tok: str):
    t = tok.strip().lower().rstrip('.')
    if t in ('k', 'kindergarten', 'kindergarteners', 'kindergartener'):
        return 0
    if t.replace('-', '') == 'prek':
        return -1
    if t in _ORDINALS:
        return _ORDINALS[t]
    m = re.match(r'(\d{1,2})', t)
    return int(m.group(1)) if m else None


def _grades_in(text: str) -> set:
    """Every grade a span speaks to, ranges expanded."""
    out = set()
    for m in _GRADE_RE.finditer(text or ''):
        phrase = next(g for g in m.groups() if g)
        parts = re.split(r'(\s*' + _GRADE_SEP + r'\s*)', phrase, flags=re.I)
        toks = [p for p in parts[::2] if p.strip()]
        seps = [p.strip().lower() for p in parts[1::2]]
        vals = [_grade_value(t) for t in toks]
        for i, v in enumerate(vals):
            if v is None:
                continue
            out.add(v)
            if i < len(seps) and seps[i] in _GRADE_RANGE_SEPS and \
                    i + 1 < len(vals) and vals[i + 1] is not None:
                out.update(range(v, vals[i + 1] + 1))
        known = [v for v in vals if v is not None]
        if known and _AND_UP_RE.match((text or '')[m.end():]):
            out.update(range(max(known), TOP_GRADE + 1))
    return out


_WORD_NAMES = frozenset({
    'will', 'bill', 'mark', 'max', 'pat', 'sue', 'bob', 'rob', 'art', 'grant',
    'chase', 'hunter', 'major', 'ever', 'sage', 'reed', 'wade', 'drew',
    'may', 'june', 'july', 'august', 'april', 'summer', 'autumn', 'winter',
    'grace', 'hope', 'faith', 'joy', 'rose', 'lily', 'sky', 'river', 'sunny',
    'angel', 'dawn', 'faye', 'eve', 'paige', 'page', 'brook', 'bay', 'ivy',
    'violet', 'olive', 'pearl', 'ruby', 'scout', 'birdie', 'royal', 'king',
})


_GREETING_BEFORE_RE = re.compile(r'\b(?:dear|hi|hello|hey|attention|attn)\s*,?\s*$', re.I)


def _names_kid(name: str, text: str) -> bool:
    """The name appears as the child's name.

    Always capitalised as typed and never part of a hyphenated word
    ("Jack-o-lantern"). Never inside a longer proper name: a capitalised
    word right before or right after it ("Union Jack day", "Lincoln
    Center", "Grace Church") makes it a place or a title. Never in a
    greeting ("Dear Will,", "Hi Maya"): a greeting names the reader. A
    name that is also an ordinary word or a month (Will, May, Grace)
    counts only as a possessive ("Will's")."""
    pat = r'(?<![\w-])' + re.escape(name) + r"(?![\w-])"
    for m in re.finditer(pat, text):
        before = text[max(0, m.start() - 24):m.start()]
        after = text[m.end():m.end() + 24]
        if _GREETING_BEFORE_RE.search(before):
            continue
        prev = re.search(r"([A-Za-z][\w'-]*)[ \t]+$", before)
        if prev and prev.group(1)[0].isupper():
            continue
        nxt = re.match(r"[ \t]+([A-Za-z][\w'-]*)", after)
        if nxt and nxt.group(1)[0].isupper() and nxt.group(1) not in ('I',):
            continue
        possessive = after.startswith("'s") or after.startswith('\u2019s')
        if name.casefold() in _WORD_NAMES and not possessive:
            continue
        return True
    return False


def kid_proven(kid: str, span_text: str, children: List[dict]) -> str:
    """The kid or kids the span names, or ''.

    Registered names (or typed nicknames) written as names, and every
    registered kid in every grade the span speaks to (a range or a list
    gives every matching kid, never just one). The answer stands only
    when the writer named exactly the same kids."""
    text = span_text or ''
    names = [c for c in children or [] if str(c.get('name') or '').strip()]
    found: List[str] = []
    for c in names:
        options = {str(c.get('name')).strip()}
        if c.get('nickname'):
            options.add(str(c.get('nickname')).strip())
        if any(_names_kid(o, text) for o in options if o):
            found.append(str(c.get('name')).strip())
    grades = _grades_in(text)
    for c in names:
        g = _grade_of(c)
        name = str(c.get('name')).strip()
        if g is not None and g in grades and name not in found:
            found.append(name)
    if not found:
        return ''
    order = [str(c.get('name')).strip() for c in names]
    found.sort(key=order.index)
    want = [w.strip().casefold() for w in str(kid or '').split(',') if w.strip()]
    if want and sorted(want) != sorted(f.casefold() for f in found):
        return ''
    return ','.join(found)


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
    out (those come only from spans), and with anything in brackets or
    after a semicolon or a dash dropped: a title says what the item is,
    never a claim ("Pay trip fee (required for everyone, cash only)" is
    "Pay trip fee"). Returns (label, whether anything was removed)."""
    raw = _norm_ws(label)
    cleaned = re.sub(r'\([^)]*\)?|\[[^\]]*\]?', ' ', raw)
    cleaned = re.split(r';|\s[-\u2013\u2014]\s', cleaned)[0]
    cleaned = _LABEL_STRIP_RE.sub(' ', cleaned)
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

_BULLET_RE = re.compile(r'^\s*(?:[-*\u2022\u25cf>]+\s|\d{1,2}[.)]\s)')
_FIELD_LINE_RE = re.compile(
    r'^\s*(?:date|dates|when|time|times|where|place|location|cost|price|fee|'
    r'who|for|ages|grades?|what)\s*:', re.I)
_DATE_MENTION_RE = re.compile(
    r'\b(?:' + _MONTH_ALT + r')\.?\s+\d{1,2}\b|\b\d{1,2}/\d{1,2}\b', re.I)


def _ends_sentence(text: str, i: int) -> bool:
    """A '.', '!' or '?' at ``i`` ends a sentence: it is followed by space
    or the end, and a period is not the end of a month, weekday, title or
    a.m./p.m."""
    ch = text[i]
    if ch not in '.!?':
        return False
    if i + 1 < len(text) and not text[i + 1].isspace():
        return False
    if ch == '.':
        word = re.search(r'([A-Za-z.]+)$', text[max(0, i - 6):i])
        if word and word.group(1).lower().strip('.') in _ABBREV_BEFORE_DOT:
            return False
    return True


def _line_ends_sentence(line: str) -> bool:
    t = line.rstrip()
    return bool(t) and (t[-1] in '!?:' or (t[-1] == '.' and _ends_sentence(t, len(t) - 1)))


def _flyer_block(lines: List[str]) -> bool:
    """A block of short lines that is one notice: a heading with its date,
    time and place lines, or a flyer ("FALL CARNIVAL / Saturday, October 24
    / 12:00 p.m. to 3:00 p.m. / Back field"). Every line short, no line a
    bullet, no line ending a sentence, and at most one written date in the
    block (a list of dated items is several notices, never one)."""
    body = [ln for ln in lines if ln.strip()]
    if len(body) < 2:
        return False
    if any(len(ln.strip()) > 80 or _BULLET_RE.match(ln) for ln in body):
        return False
    if any(_line_ends_sentence(ln) and not ln.rstrip().endswith(':') for ln in body):
        return False
    headings = [ln for ln in body if re.fullmatch(r"[A-Z][A-Z '&!-]{2,}", ln.strip())]
    if len(headings) >= 2:
        return False      # two headings: two notices, never one
    return len(_DATE_MENTION_RE.findall('\n'.join(body))) <= 1


@functools.lru_cache(maxsize=256)
def text_units(text: str) -> Tuple[Tuple[int, int], ...]:
    """The units a fact must share with its row: sentences, read with the
    layout in mind.

    - A blank line always ends a unit.
    - A flyer block (see ``_flyer_block``) is one unit.
    - In a prose paragraph a single line break inside a sentence is a hard
      wrap, not an end ("is Thursday,\nOctober 22 at 6:30 p.m. in Harmon\n
      Hall."). A line break ends a unit after a line that ends a sentence,
      before a bullet or a "Date:"-style field line, and in a paragraph
      with no sentence punctuation at all (a list: one line, one unit).
    - Inside a joined paragraph a sentence ends at '.', '!' or '?'."""
    units: List[Tuple[int, int]] = []
    # A divider line ("--- IMAGE ATTACHMENT (OCR) ---", "-- Forwarded
    # message --") separates like a blank line; offsets are kept.
    masked = re.sub(r'(?m)^[ \t>]*-{2,}[^\n]*-{2,}[ \t]*$', lambda m: ' ' * len(m.group(0)), text)
    for blk in re.finditer(r'(?:[^\n]|\n(?![ \t]*\n))+', masked):
        b0, block = blk.start(), blk.group(0)
        if not block.strip():
            continue
        lines, pos = [], 0
        for ln in block.split('\n'):
            lines.append((pos, ln))
            pos += len(ln) + 1
        if _flyer_block([ln for _, ln in lines]):
            units.append((b0, b0 + len(block)))
            continue
        prose = any(_ends_sentence(block, i) for i in range(len(block)))
        breaks = set()
        for (p0, ln), (p1, nxt) in zip(lines, lines[1:]):
            if (not prose or _line_ends_sentence(ln) or _BULLET_RE.match(nxt)
                    or _FIELD_LINE_RE.match(nxt) or _FIELD_LINE_RE.match(ln)):
                breaks.add(p0 + len(ln))
        lo = 0
        for i, ch in enumerate(block):
            if i in breaks or _ends_sentence(block, i):
                hi = i if i in breaks else i + 1
                if block[lo:hi].strip():
                    units.append((b0 + lo, b0 + hi))
                lo = i + 1
        if block[lo:].strip():
            units.append((b0 + lo, b0 + len(block)))
    return tuple(units)


def sentence_bounds(text: str, start: int, end: int = None) -> Tuple[int, int]:
    """The unit (see ``text_units``) the position ``start`` sits in. A span
    longer than its first unit is capped there: an anchor quote that runs
    into the next sentence does not pull that sentence in."""
    for lo, hi in text_units(text):
        if lo <= start < hi:
            return lo, hi
    return start, max(start + 1, end or start)


def paragraph_bounds(text: str, start: int) -> Tuple[int, int]:
    """The blank-line paragraph around ``start``."""
    lo = text.rfind('\n\n', 0, start)
    lo = 0 if lo < 0 else lo + 2
    hi = text.find('\n\n', start)
    return lo, (len(text) if hi < 0 else hi)


class AccountIsolation(Exception):
    """A row cites a message from another account's mailbox."""


def _counter(counts: dict, key: str, n: int = 1):
    counts[key] = int(counts.get(key, 0)) + n


def _sender_org(sender: str) -> str:
    name = re.sub(r'<[^>]*>', '', sender or '').strip().strip('"')
    return name or 'an email'


ANCHOR_ROLE = 'item'
_ROLE_FIELD = {'event_day': 'date', 'deadline': 'date', 'booking_day': 'date',
               'sent_day': 'date', 'changed_day': 'date', 'place': 'location',
               'kid': 'child'}


def _anchor_of(kind: str, resolved: List[dict]):
    """The span that names the item: an ``item`` span if the writer gave
    one, else the event's day span or the to-do's ask span, else the first
    span. Every other fact must sit in this span's sentence."""
    for r in resolved:
        if r['role'] == ANCHOR_ROLE:
            return r
    want = 'ask' if kind == 'action' else 'event_day'
    for r in resolved:
        if r['role'] == want:
            return r
    return resolved[0] if resolved else None


def _within(sources: Dict[str, dict], anchor: dict, r: dict):
    """``(lo, hi)`` of the anchor's sentence when ``r`` sits inside it, in
    the same source; else None."""
    if anchor is None or r['span']['source'] != anchor['span']['source']:
        return None
    text = (sources.get(anchor['span']['source']) or {}).get('text') or ''
    lo, hi = sentence_bounds(text, anchor['span']['start'], anchor['span']['end'])
    if lo <= r['span']['start'] and r['span']['end'] <= hi:
        return (lo, hi)
    return None


def _same_clock(a: str, b: str) -> bool:
    """Two readings of one clock agree. The zone is not part of the
    comparison: it is copied from the email's words, never read."""
    def _n(x):
        x = re.sub(r'\s+', ' ', str(x or '')).strip().upper().replace('.', '')
        x = re.sub(r'^(\d{1,2})\s*(AM|PM)', r'\1:00 \2', x)
        x = re.sub(r'^0(\d):', r'\1:', x)
        m = re.match(r'^(\d{1,2}:\d{2} [AP]M)', x)
        return m.group(1) if m else x
    return bool(a) and _n(a) == _n(b)


def writer_agrees(field: str, copied, writer_value, end_copied='', end_writer='') -> bool:
    """The second reading: the writer's own resolved value for this fact
    must equal the code's copy. They are produced by two different readers
    (the model reading the email, the code reading the span); a fact either
    has both agreeing or it is blank. No writer value is no agreement."""
    if writer_value in (None, ''):
        return False
    w = str(writer_value).strip()
    if field == 'date':
        if w[:10] != str(copied)[:10]:
            return False
        return str(end_writer or '')[:10] == str(end_copied or '')[:10]
    if field == 'time':
        return _same_clock(copied, w)
    if field == 'amount':
        return all(a in str(copied) for a in re.findall(AMOUNT_PATTERN, w)) \
            and bool(re.findall(r'\$', w))
    if field == 'child':
        return sorted(x.strip().casefold() for x in w.split(',') if x.strip()) == \
            sorted(x.strip().casefold() for x in str(copied).split(',') if x.strip())
    return _norm_ws(w).casefold() == _norm_ws(copied).casefold()


_CHANGE_WORD_RE = re.compile(
    r'\b(?:rescheduled|moved|changed|switched|pushed(?:\s+back)?|postponed|shifted|'
    r'delayed|tbd|tentative)\b', re.I)
# Words right before a written date that make it some other day: a rain or
# make-up day, the old day of a change, a day it is not on.
_OTHER_DAY_BEFORE_RE = re.compile(
    r'(?:\b(?:rain|snow|make-?up|backup|back-up|alternate|alternative)\s+(?:date|day)s?'
    r'|\bfrom|\binstead\s+of|\bnot|\boriginally|\bformerly|\bpreviously|\bwas)'
    r'\s*(?:is|:|of|will be|on)?\s*(?:on\s+)?$', re.I)


def date_vetoed(text: str, start: int, lo: int, hi: int) -> str:
    """Why a copied date is not the item's day, read over the item's whole
    sentence (``text[lo:hi]``), not just the quote: '' when it stands.

    A date right after a rain-date, make-up, "from", "not" or "was" word
    is another day. In a sentence that says something changed, a date
    stands only when it is named right after the change ("postponed to
    Friday, November 6", "moved from Tuesday to Thursday"'s Thursday);
    every other date in that sentence is unclear."""
    before = text[lo:start][-45:]
    if _OTHER_DAY_BEFORE_RE.search(before):
        return 'another_day'
    unit = text[lo:hi]
    changes = list(_CHANGE_WORD_RE.finditer(unit))
    if changes and all(re.match(r'\s+to\s+\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\b', unit[m.end():], re.I)
                       for m in changes):
        # "has moved to 2:00 p.m.": the clock changed, not the day.
        return ''
    if changes:
        lead = text[lo:start]
        if (_CHANGE_WORD_RE.search(lead)
                and re.search(r'\b(?:to|until|till|now(?:\s+on)?|for)\s*$', lead, re.I)):
            return ''
        return 'unclear_written'
    return ''


_KIND_RE = {
    'time': re.compile(r'\b\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\b\.?|\bnoon\b', re.I),
    'date': re.compile(r'\b(?:' + _MONTH_ALT + r')\.?\s+\d{1,2}(?:st|nd|rd|th)?\b|'
                       r'\b\d{1,2}/\d{1,2}\b', re.I),
    'amount': _AMOUNT_RE,
}
_ROLE_KIND = {'time': 'time', 'amount': 'amount', 'event_day': 'date', 'deadline': 'date'}


# What joins two mentions of one thing: a range ("9 AM to 3 PM",
# "Oct 26 - 29"), one moment in two zones ("1:00 PM PT / 4:00 PM ET").
_ONE_THING_GAP_RE = re.compile(
    r'^\s*(?:\(?[A-Z]{1,4}T\)?\s*)?(?:/|-|\u2013|\u2014|to|through|thru|until|till)\s*$', re.I)
PAIRED_ROLES = DATE_ROLES + ('time', 'amount', 'place', 'condition', 'kid')


def _clusters(text: str, lo: int, hi: int, kind: str) -> int:
    hits = [(lo + m.start(), lo + m.end()) for m in _KIND_RE[kind].finditer(text[lo:hi])]
    n = 0
    prev = None
    for h in hits:
        if prev is None or not _ONE_THING_GAP_RE.match(text[prev[1]:h[0]]):
            n += 1
        prev = h
    return n


def _covers_its_list(text: str, lo: int, hi: int, r: dict) -> bool:
    """A day, clock or amount span that holds every one of its kind in its
    sentence, two or more of them, pairs nothing by position: its own
    words are copied whole ("$15 per family and $7 for extra trunk
    spots", a series of dates), or it copies nothing."""
    kind = _ROLE_KIND.get(r['role'])
    if not kind:
        return False
    hits = [(lo + m.start(), lo + m.end()) for m in _KIND_RE[kind].finditer(text[lo:hi])]
    return len(hits) >= 2 and all(r['span']['start'] <= a and b <= r['span']['end'] for a, b in hits)


def multi_item_unit(text: str, lo: int, hi: int) -> bool:
    """The sentence (or list line) ``text[lo:hi]`` holds two or more
    separate days, clocks or amounts: it may be about two or more items,
    so nothing in it is paired with an item by where it sits. Only the
    second reader's own span for an item can pair a fact there
    (``fact_reader``); without it the fact is blanked and counted."""
    return any(_clusters(text, lo, hi, k) >= 2 for k in ('date', 'time', 'amount'))


_BODY_CORRECTION_RE = re.compile(
    r'\b(?:correction|corrected|update[ds]?|changed?|wrong (?:day|date|time)|'
    r'now (?:on )?(?:' + _WEEKDAY_ALT + r'|' + _MONTH_ALT + r')|moved|rescheduled|postponed|'
    r'cancel+ed|instead)\b', re.I)


_CORRECTION_RE = re.compile(
    r'\b(?:correction|corrected|wrong|mistake|typo|error|incorrect|changed?|moved|'
    r'rescheduled|postponed|cancel+ed|instead|is now|now (?:on|at|in))\b', re.I)
_ATTACHMENT_WORD_RE = re.compile(r'\b(?:flyer|flier|attach\w*|poster|image|picture|graphic|'
                                 r'invitation|invite)\b', re.I)
_CORR_DATE_RE = re.compile(r'\b(?:day|date|weekday|reschedul\w*|postpon\w*|' + _WEEKDAY_ALT +
                           r'|' + _MONTH_ALT + r')\b', re.I)
_CORR_TIME_RE = re.compile(r'\b(?:time|clock|starts? at|\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m)\b', re.I)
_CORR_PLACE_RE = re.compile(r'\b(?:place|location|room|venue|where|(?:it is|it\'s|is now|now|moved|will be)'
                            r'\s+(?:in|at|to)\s+the)\b', re.I)
_CORR_PLACE_VALUE_RE = re.compile(
    r"\b(?:it is|it's|is now|now|will be|moved|instead)\s+(?:in|at|to)\s+(?:the\s+)?"
    r"([A-Za-z][A-Za-z0-9' -]{1,40}?)\s*(?=[.;,!?]|$)", re.I)


def body_corrections(body: str, label: str, attachment: str, sent=None) -> List[dict]:
    """Corrections in a message's body that apply to an item read from its
    attachment: ``[{kinds, values, unit}]``. A correction sentence applies
    only when it names this item by its own words, or names the attachment
    when the attachment is about one item. It applies only to the kind of
    fact it names (day, time, place); a sentence that names none changes
    the day. "Update" alone is never a correction. The corrected value is
    copied from the sentence when it holds exactly one; else the fact is
    blanked."""
    out = []
    if not body:
        return out
    has_own_words = bool([w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", label or '')
                          if w.casefold() not in _STOP and w.casefold() not in _GENERIC_LABEL_WORDS])
    one_item = not multi_item_unit(attachment, 0, len(attachment))
    for lo, hi in text_units(body):
        sentence = body[lo:hi]
        if not _CORRECTION_RE.search(sentence):
            continue
        names = has_own_words and _label_in(label, sentence)
        if not names and not (one_item and _ATTACHMENT_WORD_RE.search(sentence)):
            continue
        kinds = []
        if _CORR_PLACE_RE.search(sentence):
            kinds.append('location')
        if _CORR_TIME_RE.search(sentence):
            kinds.append('time')
        if _CORR_DATE_RE.search(sentence) or not kinds:
            kinds.append('date')
        values = {}
        if 'location' in kinds:
            ms = list(_CORR_PLACE_VALUE_RE.finditer(sentence))
            if len(ms) == 1:
                values['location'] = (ms[0].group(1).strip(), (lo + ms[0].start(1), lo + ms[0].end(1)))
        if 'date' in kinds and _clusters(body, lo, hi, 'date') == 1:
            m = _KIND_RE['date'].search(sentence)
            v, e, _why = copy_date(sentence, sent)
            if v and not e:
                values['date'] = (v, (lo + m.start(), lo + m.end()))
        # A corrected clock has no second reader of its own: it is blanked.
        out.append({'kinds': kinds, 'values': values, 'unit': (lo, hi)})
    return out


_GENERIC_LABEL_WORDS = frozenset({'event', 'note', 'reminder', 'update', 'info', 'day',
                                  'school', 'class', 'families', 'family'})


def _label_in(label: str, text: str) -> bool:
    """One of the label's own words (its first five letters, so "register"
    finds "registration") is in ``text``. A label with no words of its own
    names nothing, so it passes."""
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", label or '')
             if w.casefold() not in _STOP and w.casefold() not in _GENERIC_LABEL_WORDS]
    if not words:
        return True
    have = [w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", text or '')]
    if any(t.startswith(w.casefold()[:5]) for w in words for t in have):
        return True
    # "Early pickup" names "pick up": a long label word written as two.
    joined = re.sub(r"[^a-z]", '', (text or '').casefold())
    return any(len(w) >= 6 and w.casefold() in joined for w in words)


def _label_in_one_item_paragraph(label: str, text: str, start: int, u_lo: int, u_hi: int) -> bool:
    """The label is named in the anchor's paragraph, and that paragraph is
    about one item: no day is written in it outside the anchor's sentence
    ("Tickets are $15 ... Buy online by October 28")."""
    lo, hi = paragraph_bounds(text, start)
    rest = text[lo:u_lo] + ' ' + text[u_hi:hi]
    if _DATE_MENTION_RE.search(rest) or re.search(r'\b(?:today|tomorrow|tonight)\b', rest, re.I) \
            or re.search(r'\b(?:' + _WEEKDAY_ALT + r')s?\b', rest, re.I):
        return False
    return _label_in(label, text[lo:hi])


def _plain_clause(sources: Dict[str, dict], fact: dict) -> bool:
    """The fact sits in a clause with no maybe, condition or negation."""
    text = (sources.get(fact.get('source')) or {}).get('text') or ''
    lo, hi = _clause_of(text, fact['start'], fact['end'])
    clause = text[lo:hi]
    return not (_CONDITIONAL_RE.search(clause) or _NOT_ASKED_RE.search(clause))


def _content_words(text: str) -> set:
    return {w.casefold() for w in re.findall(r"[A-Za-z][A-Za-z'-]{3,}", text or '')
            if w.casefold() not in _STOP}


def _paragraph_tie(sources: Dict[str, dict], anchor: dict, r: dict, unit_text: str,
                   label: str = ''):
    """``(lo, hi)`` of the anchor's paragraph when ``r`` is in it and its
    own sentence names the item (shares two of the anchor sentence's own
    words); else None."""
    if r['span']['source'] != anchor['span']['source']:
        return None
    text = (sources.get(anchor['span']['source']) or {}).get('text') or ''
    lo, hi = paragraph_bounds(text, anchor['span']['start'])
    if not (lo <= r['span']['start'] and r['span']['end'] <= hi):
        return None
    s_lo, s_hi = sentence_bounds(text, r['span']['start'])
    if r['span']['end'] > s_hi:
        return None
    sentence = text[s_lo:s_hi]
    if len(_content_words(sentence) & _content_words(unit_text)) >= 2:
        return (lo, hi)
    # Or the paragraph is about this item alone (no other day is written
    # anywhere in it outside the item's own sentence) and the sentence is
    # this item's: it names the item, or it is a command or an everyone-
    # sentence ("Bring the blue book.", "Students should wear school
    # colors."). A sentence about something else never lends ("Chess club
    # costs $40 per term.").
    u_lo, u_hi = sentence_bounds(text, anchor['span']['start'])
    rest = text[lo:u_lo] + ' ' + text[u_hi:hi]
    if _DATE_MENTION_RE.search(rest) or _WEEKDAY_PLURAL_RE.search(rest) or \
            re.search(r'\b(?:today|tomorrow|tonight)\b', rest, re.I):
        return None
    import fact_reader
    if (_label_in(label, sentence) and _content_words(label)) or \
            fact_reader._GENERIC_SUBJECT_RE.match(sentence) or fact_reader._IMPERATIVE_RE.match(sentence):
        return (lo, hi)
    return None


def build_row(raw: dict, sources: Dict[str, dict], children: List[dict],
              family_user_id: str, counts: dict) -> Optional[dict]:
    """One writer row turned into a letter row whose every fact is a copy.

    The defaults are strict on purpose (independent review, Oct 19):
    - every fact must sit in the same sentence of the same email as the
      row's anchor span (the words that name the item), or it is blank;
    - a fact the code cannot resolve to exactly one value is blank, never
      a best guess;
    - a fact is kept only when the writer's own resolved value agrees with
      the code's copy (two readers, or nothing);
    - a status is never inferred: only a plain, unconditional statement in
      the anchor's own clause moves a row; otherwise it stays open.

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
                             series=bool(f.get('series')), span=span,
                             value=f.get('value'), end_value=f.get('end_value'),
                             time_value=f.get('time_value')))

    row: dict = {'_fact_copy': True, '_facts': [], '_blanked': blanked,
                 '_fact_copy_kind': kind, '_label': label,
                 '_writer_status': str(raw.get('status') or 'open').strip().lower()}
    anchor = _anchor_of(kind, resolved)
    if anchor is not None:
        row['_anchor'] = {'source': anchor['span']['source'], 'start': anchor['span']['start'],
                          'end': anchor['span']['end'], 'quote': anchor['span']['text'],
                          'role': anchor['role']}
    src0 = sources.get(anchor['span']['source']) if anchor else {}
    src0 = src0 or {}
    row['gmail_id'] = src0.get('email_id', '')
    row['source_email_id'] = ''
    row['source_subject'] = src0.get('subject', '')
    row['source_sender'] = src0.get('sender', '')
    row['source_mailbox_user_id'] = str(family_user_id or '')
    for key in ('account_id', 'user_id', 'owner_id'):
        row[key] = str(family_user_id or '')

    def _blank(field, role, reason):
        row['_blanked'].append({'field': field, 'role': role, 'reason': reason})
        _counter(counts, f'blanked_{field}')

    anchor_full = ((sources.get(anchor['span']['source']) or {}).get('text') or '') if anchor else ''
    if anchor:
        a_start = anchor['span']['start']
        u_lo, u_hi = sentence_bounds(anchor_full, a_start)
        c_lo, c_hi = _clause_of(anchor_full, a_start, a_start + 1)
    else:
        u_lo = u_hi = c_lo = c_hi = 0
    unit_text = anchor_full[u_lo:u_hi]
    clause_text = anchor_full[c_lo:c_hi]
    # The anchor is capped at its own sentence: a quote that runs into the
    # next sentence does not pull that sentence's words in.
    anchor_text = (anchor_full[max(anchor['span']['start'], u_lo):
                               min(anchor['span']['end'], u_hi)] if anchor else '')

    # With no item span, the label must be named in the sentence the row's
    # facts come from: a "Book fair" row dated by "Picture day is Friday"
    # is the wrong item, so none of that sentence's facts are its own.
    label_named = (anchor is None or _label_in(label, unit_text)
                   # An ask ("Buy online by October 28") has no subject of
                   # its own, so its one-item paragraph may name the item.
                   # A sentence that dates an event names its own subject
                   # ("Picture day is Friday"), so it must name this one.
                   or (anchor['role'] == 'ask'
                       and _label_in_one_item_paragraph(label, anchor_full, a_start, u_lo, u_hi)))
    if not label_named:
        _counter(counts, 'label_not_in_sentence')

    tied = []
    for r in resolved:
        if not label_named and r['role'] in DATE_ROLES + ('time', 'place', 'kid', 'amount'):
            _blank(_ROLE_FIELD.get(r['role'], r['role']), r['role'], 'label_not_in_sentence')
            continue
        tie = _within(sources, anchor, r)
        if tie is None and r['role'] in ('condition', 'amount') and anchor is not None:
            # A condition is printed in the email's own words, so a
            # sentence of the same paragraph may carry it when it names
            # the item itself (two of the item's own words): "Our trip is
            # Friday. Pick-up is at the science center, NOT at school."
            tie = _paragraph_tie(sources, anchor, r, unit_text, label)
        if tie is None:
            # A fact from another sentence, or another email, is not this
            # row's fact (the Oct 14 class: a clock or a place borrowed
            # from the next item in a newsletter).
            _blank(_ROLE_FIELD.get(r['role'], r['role']), r['role'], 'not_in_row_sentence')
            continue
        if r['role'] in PAIRED_ROLES:
            # Structural rule (review round 8): a sentence with two or more
            # days, clocks or amounts may be about two or more items, so a
            # fact in it is never paired with this item by where it sits.
            # It is kept only if the second reader's own span for this item
            # holds it (``fact_reader``); with no reader it is blanked.
            ftext = (sources.get(r['span']['source']) or {}).get('text') or ''
            f_lo, f_hi = sentence_bounds(ftext, r['span']['start'])
            if multi_item_unit(ftext, f_lo, f_hi) and not _covers_its_list(ftext, f_lo, f_hi, r):
                r['needs_entry'] = True
                _counter(counts, 'paired_by_reader_only')
        r['tie'] = tie
        tied.append(r)

    def _anchor_date(r):
        return (sources.get(r['span']['source']) or {})

    def _record(field, value, r, extra=None):
        entry = {'field': field, 'value': value, 'role': r['role'],
                 'source': r['span']['source'], 'start': r['span']['start'],
                 'end': r['span']['end'], 'quote': r['span']['text'],
                 'series': r.get('series', False), 'tie': list(r['tie']),
                 'writer_value': r.get('value'),
                 'writer_end_value': r.get('end_value')}
        if r.get('needs_entry'):
            entry['needs_entry'] = True
        if extra:
            entry.update(extra)
        row['_facts'].append(entry)

    def _keep(field, copied, r, end_copied=''):
        if writer_agrees(field, copied, r.get('value'), end_copied, r.get('end_value')):
            return True
        _blank(field, r['role'], 'writer_disagrees' if r.get('value') not in (None, '')
               else 'no_second_reading')
        return False

    # The status comes first: a proven move tells which written day is
    # the new one. A status counts only when it sits in the item's own
    # clause, and every veto reads the item's whole sentence.
    status = 'open'
    want = str(raw.get('status') or '').strip().lower()
    for r in tied:
        if r['role'] != 'status':
            continue
        in_clause = (anchor is not None and r['span']['source'] == anchor['span']['source']
                     and c_lo <= r['span']['start'] and r['span']['end'] <= c_hi)
        sent = sent_at(_anchor_date(r), r['span']['start'])
        if (want in STATUSES and want != 'open' and status == 'open' and in_clause
                and status_stated(want, r['span']['text'], clause_text, label,
                                  anchor_text, unit_text, sent.year if sent else None)):
            status = want
            _record('status', want, r, {'clause': [c_lo, c_hi]})
        elif want and want != 'open':
            _blank('status', r['role'], 'status_not_stated' if in_clause
                   else 'status_not_in_item_clause')
    # A status the writer claims from words outside the item's own sentence
    # (a reply above a quoted original) cannot be proven here, so the row
    # carries a check line instead of printing as on.
    if want in ('cancelled', 'postponed', 'moved', 'done', 'no_action_needed') and status == 'open':
        # Only when those words plainly say it: "If the game is cancelled"
        # says nothing, so it leaves no line.
        outside = [r for r in resolved if r['role'] == 'status' and r not in tied
                   and status_proven(want, r['span']['text'])]
        if outside:
            row['_status_unproven'] = want
    if kind == 'action' and status in ('cancelled', 'postponed', 'moved'):
        status = 'open'

    date_role = 'deadline' if kind == 'action' else 'event_day'
    day = end_day = ''
    for r in tied:
        if r['role'] not in DATE_ROLES:
            continue
        if r['role'] != date_role:
            _counter(counts, f'date_role_{r["role"]}_not_used')
            continue
        if day:
            _blank('date', r['role'], 'second_date_span')
            continue
        src = _anchor_date(r)
        sent = sent_at(src, r['span']['start'])
        if r.get('series'):
            s, e, why = copy_series(r['span']['text'], sent)
        else:
            s, e, why = copy_date(r['span']['text'], sent)
        if s:
            why = date_vetoed(src.get('text') or '', r['span']['start'], *r['tie'])
            if why:
                s = e = ''
        if not s:
            _blank('date', r['role'], why)
            continue
        if not _keep('date', s, r, e):
            continue
        day, end_day = s, e
        _record('date', s, r, {'end_value': e} if e else None)

    clock = place = amount = ''
    conditions: List[str] = []
    kid = ''
    ask_span = None
    for r in tied:
        role, text = r['role'], r['span']['text']
        if role == 'place':
            v, why = copy_place(r['span'], sources)
            if not v:
                _blank('location', role, why)
            elif not place and (r.get('value') in (None, '') or writer_agrees('location', v, r.get('value'))):
                place = v
                _record('location', v, r)
        elif role in (date_role, 'time') and not clock:
            # The clock comes from the day span or its own span, and the
            # writer's own reading of it ("time_value", or "value" on a
            # time span) must agree.
            v, _why = copy_time(text)
            full = (sources.get(r['span']['source']) or {}).get('text') or ''
            before = full[max(0, r['span']['start'] - 20):r['span']['start']]
            if v and (_END_CUE_RE.search(before) or _RANGE_END_BEFORE_RE.search(before)):
                # "open until 3:00 p.m.", quoted as just "3:00 p.m.".
                v, _why = '', 'end_clock'
            if not v:
                if role == 'time':
                    _blank('time', role, _why)
                continue
            tv = r.get('value') if role == 'time' else r.get('time_value')
            if writer_agrees('time', v, tv):
                if not re.search(r'[AP]M\s+\S', v):
                    clocks = list(re.finditer(r'\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?', text, re.I))
                    at = r['span']['start'] + clocks[-1].end() if clocks else r['span']['end']
                    zsrc = sources.get(r['span']['source']) or {}
                    zone = zone_for(zsrc.get('text') or '', *r['tie'], at=at,
                                    part_lo=part_start(zsrc, r['span']['start']))
                    if zone:
                        v = f'{v} {zone}'
                clock = v
                _record('time', v, r, {'writer_value': tv})
            else:
                _blank('time', role, 'writer_disagrees' if tv not in (None, '')
                       else 'no_second_reading')
        elif role == 'amount':
            v, why = copy_amount(text)
            if v and _keep('amount', v, r):
                amount = v if not amount else amount
                _record('amount', v, r)
            elif not v:
                _blank('amount', role, why)
        elif role == 'condition':
            v, why = copy_condition(text)
            if v:
                conditions.append(v)
                _record('condition', v, r)
            else:
                _blank('condition', role, why)
        elif role == 'ask':
            full = (sources.get(r['span']['source']) or {}).get('text') or ''
            k_lo, k_hi = _clause_of(full, r['span']['start'], r['span']['end'])
            clause = full[k_lo:k_hi]
            if is_ask(text) and not (_NOT_ASKED_RE.search(clause) or _OPTIONAL_RE.search(clause)):
                ask_span = r
                _record('ask', _norm_ws(text), r)
                # The ask's condition, read from its whole sentence, kept as
                # its own span ("... only if your payment remains outstanding").
                s_lo, s_hi = sentence_bounds(full, r['span']['start'])
                cm = _CONDITION_CLAUSE_RE.search(full, s_lo, s_hi)
                if cm:
                    cond = _norm_ws(cm.group(0)).strip(' ,.')
                    if cond and cond not in conditions:
                        conditions.append(cond)
                        _record('condition', cond, dict(r, role='condition_of_ask',
                                                        needs_entry=multi_item_unit(full, s_lo, s_hi), span={
                            'source': r['span']['source'], 'start': cm.start(),
                            'end': cm.start() + len(cm.group(0).rstrip(' ,.')),
                            'text': full[cm.start():cm.start() + len(cm.group(0).rstrip(' ,.'))]}))
            else:
                _blank('ask', role, 'not_an_ask')
        elif role == 'kid':
            v = kid_proven(raw.get('kid'), text, children)
            if not v and _FAMILY_RE.search(text) and str(raw.get('kid') or '') == 'Family':
                v = 'Family'
            if v and not kid and writer_agrees('child', v, raw.get('kid')):
                kid = v
                _record('child', v, r, {'claim': str(raw.get('kid') or ''),
                                        'writer_value': raw.get('kid')})
            elif not v:
                _blank('child', role, 'kid_not_named')

    # A message's body and its attachments are one source: a correction in
    # the body outranks a fact read from the attachment, but only for the
    # item the correction names and only the kind of fact it names.
    if anchor is not None and anchor['span']['source'].endswith(ATTACHMENT_SUFFIX):
        body_id = anchor['span']['source'][:-len(ATTACHMENT_SUFFIX)]
        body = (sources.get(body_id) or {}).get('text') or ''
        for c in body_corrections(body, label, anchor_full, sent_at(sources.get(body_id) or {}, 0)):
            for field in c['kinds']:
                old_facts = [f for f in row['_facts'] if f['field'] == field]
                row['_facts'] = [f for f in row['_facts'] if f['field'] != field]
                new = c['values'].get(field)
                if field == 'date':
                    day = end_day = ''
                elif field == 'time':
                    clock = ''
                elif field == 'location':
                    place = ''
                if new is None:
                    if old_facts or field == 'date':
                        _blank(field, 'correction', 'body_corrects_attachment')
                    if field == 'date':
                        row['_status_unproven'] = 'moved'
                    continue
                value, (cs, ce) = new
                if field == 'date':
                    day = value
                elif field == 'time':
                    clock = value
                else:
                    place = value
                row['_facts'].append({'field': field, 'value': value, 'role': 'correction',
                                      'source': body_id, 'start': cs, 'end': ce,
                                      'quote': body[cs:ce], 'series': False, 'tie': list(c['unit']),
                                      'writer_value': None, 'writer_end_value': None})
                _counter(counts, f'corrected_{field}')

    desc_parts = []
    if amount:
        desc_parts.append(amount)
    for cond in conditions:
        # One condition is printed once, however many spans carried it.
        if not any(_norm_ws(cond).strip(' .').casefold() in _norm_ws(p).casefold() for p in desc_parts):
            desc_parts = [p for p in desc_parts
                          if _norm_ws(p).strip(' .').casefold() not in _norm_ws(cond).casefold()]
            desc_parts.append(cond)

    if kind == 'action':
        if status in ('done', 'no_action_needed'):
            row.update({'task': label or 'To-do', 'deadline': day or None,
                        'child': kid, 'time': clock, 'location': place,
                        'description': '; '.join(desc_parts),
                        'urgency': 'medium', 'parent_actionable': 1,
                        '_fact_copy_state': status})
            _counter(counts, f'todo_{status}')
            return row
        if ask_span is None:
            # An obligation nobody can show was asked: a neutral note, in
            # the source's own words, never an imperative.
            note = conditions[0] if conditions else ''
            quote = note or anchor_text
            # A day the note states in a plain clause of its own ("and
            # orders are due Friday, October 30") stays; a day inside a
            # maybe, an if or a not does not.
            # A day in the same clause as the obligation itself ("is
            # collecting canned food through Friday") would read as the
            # note's own day, so it is dropped too.
            dropped = [f for f in row['_facts'] if f['field'] in ('date', 'time')
                       and (not _plain_clause(sources, f)
                            or (anchor is not None and f['source'] == anchor['span']['source']
                                and c_lo <= f['start'] < c_hi))]
            if dropped:
                row['_facts'] = [f for f in row['_facts'] if f not in dropped]
                _counter(counts, 'note_deadline_not_shown')
            kept = {f['field'] for f in row['_facts']}
            row.update({
                'title': f'Note from {_sender_org(src0.get("sender", ""))}',
                'date': day if 'date' in kept else '',
                'end_date': end_day if 'date' in kept else '',
                'time': clock if 'time' in kept else '',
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
    row['_title_framing'] = title
    if status in STATUS_TITLE:
        title = f'{title}: {STATUS_TITLE[status]}'
        _counter(counts, f'{status}_event')
    row.update({'title': title, 'date': day, 'end_date': end_day,
                'time': clock, 'location': place, 'child': kid,
                'description': '; '.join(desc_parts),
                '_fact_copy_state': status})
    if not day:
        _counter(counts, 'event_undated')
    return row


# --------------------------------------------------------- the whole letter


def _to_note(row: dict, sources: Dict[str, dict], counts: dict) -> None:
    """A to-do whose condition could not be confirmed is never printed as a
    bare instruction: it becomes a neutral note in the email's own words
    (the ask's whole sentence), with no day."""
    a = row.get('_anchor') or {}
    src = sources.get(a.get('source')) or {}
    text = src.get('text') or ''
    words = ''
    if text and 'start' in a:
        lo, hi = sentence_bounds(text, a['start'])
        words = _norm_ws(text[lo:hi])
    row['_facts'] = [f for f in row.get('_facts') or [] if f['field'] not in ('date', 'time', 'ask')]
    row.update({'title': f'Note from {_sender_org(src.get("sender", ""))}',
                'date': '', 'end_date': '', 'time': '', 'deadline': None,
                'description': words[:240] or str(row.get('task') or ''),
                '_fact_copy_kind': 'note', '_fact_copy_state': 'condition_unconfirmed'})
    row.pop('task', None)
    _counter(counts, 'note_condition_unconfirmed')


def _settle_missing_evidence(rows: List[dict], counts: dict, sources=None) -> None:
    """Applied after every reader has run, so a deadline a reader blanked
    still says "deadline unclear", a to-do whose condition was not
    confirmed becomes a neutral note, and the counts are the final ones."""
    unclear = undated = 0
    for row in rows:
        if row.get('_fact_copy_kind') == 'action' and row.get('_fact_copy_state') == 'open' and any(
                b.get('field') == 'condition' for b in row.get('_blanked') or []):
            _to_note(row, sources or {}, counts)
            continue
        kind = row.get('_fact_copy_kind')
        if kind == 'event' and any(b.get('field') == 'condition' for b in row.get('_blanked') or []):
            desc = str(row.get('description') or '')
            if CONDITION_CHECK not in desc:
                row['description'] = (desc + '; ' if desc else '') + CONDITION_CHECK
                _counter(counts, 'event_condition_unconfirmed')
        if kind == 'action' and row.get('_fact_copy_state') == 'open' and not row.get('deadline') \
                and any(f['field'] == 'ask' and not f.get('blanked') for f in row.get('_facts') or []):
            desc = str(row.get('description') or '')
            if DEADLINE_UNCLEAR not in desc:
                row['description'] = (desc + '; ' if desc else '') + DEADLINE_UNCLEAR
            unclear += 1
        elif kind == 'event' and not row.get('date'):
            undated += 1
    counts['deadline_unclear'] = unclear
    counts['event_undated'] = undated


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
                 household_ids=None, reader=None) -> dict:
    """The fact-copy letter: a parsed dict shaped like the one-brain
    letter. ``{'error': ..., 'error_code': ACCOUNT_ISOLATION_REFUSAL}`` with
    no rows when any row cites another account's message.

    ``reader`` is the independent second reader (``fact_reader``): off
    unless a caller passes one. With it, a copied fact prints only when
    that reader read the same value."""
    sources = build_sources(emails, family_user_id, tz_name, household_ids)
    counts: dict = {}
    events: List[dict] = []
    actions: List[dict] = []
    history: List[dict] = []
    try:
        built = []
        for i, raw in enumerate((writer_payload or {}).get('rows') or []):
            row = build_row(raw, sources, children, family_user_id, counts)
            if row is None:
                _counter(counts, 'row_without_content')
                continue
            row['_row_index'] = i
            built.append(row)
        import fact_reader
        left_out: List[dict] = []
        if reader is not None:
            left_out = fact_reader.apply(built, sources, children, reader, counts) or []
            usage = getattr(reader, 'usage', None)
            if usage:
                counts['reader_usage'] = dict(usage)
        else:
            # No second reader: a copied change or a copied done is never
            # printed on the copier's word alone (hiding contract).
            fact_reader.no_reader(built, counts)
        _settle_missing_evidence(built, counts, sources)
        for row in built:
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
        '_reader_left_out': left_out,
        '_fact_copy_counts': counts,
        '_fact_copy_version': PATH_VERSION,
        '_fact_copy_children': [{'name': c.get('name'), 'grade': c.get('grade'),
                                 'nickname': c.get('nickname')}
                                for c in children or [] if c.get('name')],
        '_email_count': len(emails or []),
        '_letter_day': letter_day,
    }
    parsed['_fact_copy_reader'] = getattr(reader, 'vendor', '') if reader is not None else ''
    extra = []
    if reader is not None:
        import fact_reader
        extra = [fact_reader.reader_agrees]
    return presend_check(parsed, sources, family_user_id, readers=extra)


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
    tie = fact.get('tie') or []
    if len(tie) != 2 or not (tie[0] <= s and e <= tie[1]):
        return None
    field = fact['field']
    if field == 'date':
        sent = sent_at(src, s)
        if fact.get('series'):
            v, end, _ = copy_series(piece, sent)
        else:
            v, end, _ = copy_date(piece, sent)
        if v and date_vetoed(text, s, tie[0], tie[1]):
            return ('', '')
        return (v, end)
    if field == 'time':
        v = copy_time(piece)[0]
        if v and not re.search(r'[AP]M\s+\S', v):
            clocks = list(re.finditer(r'\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?', piece, re.I))
            zone = zone_for(text, tie[0], tie[1], at=s + clocks[-1].end() if clocks else e,
                            part_lo=part_start(src, s))
            if zone:
                v = f'{v} {zone}'
        return v
    if field == 'location':
        return copy_place({'source': fact['source'], 'start': s, 'end': e,
                           'text': piece}, sources)[0]
    if field == 'amount':
        return copy_amount(piece)[0]
    if field == 'condition':
        if fact.get('role') == 'condition_of_ask':
            return _norm_ws(piece).strip(' ,.') if _CONDITION_CLAUSE_RE.match(piece) else ''
        return copy_condition(piece)[0]
    if field == 'ask':
        return _norm_ws(piece) if is_ask(piece) else ''
    if field == 'status':
        clause = fact.get('clause') or []
        if len(clause) != 2 or not (clause[0] <= s and e <= clause[1]):
            return ''
        return fact.get('value') if status_proven(fact.get('value'), piece) else ''
    if field == 'child':
        value = fact.get('value')
        if value == 'Family':
            return value if _FAMILY_RE.search(piece) else ''
        return kid_proven(fact.get('claim') or value, piece, children or [])
    return None


# More readers for the second reading, each ``(fact, piece, anchor) ->
# bool`` and each required to agree. Empty today; the slot is where a
# reader from another model vendor goes, so the check never depends on the
# writer and the copier alone.
EXTRA_SECOND_READERS: List = []


def second_reading(fact: dict, piece: str, anchor: Optional[date], readers=None) -> bool:
    """The second reading, sharing no code with the copier.

    Two readers must agree or the fact is blank: the writer's own resolved
    value for the fact (``writer_value``, what the model read in the email)
    against the code's copy. A written date is also read by ``date_reader``,
    a separate parser; it must find the same day. The copier's own rules
    are not run again here."""
    field = fact.get('field')
    value = fact.get('value')
    # A value copied from a body correction was never the writer's
    # reading: the separate date parser below is its second reader.
    if field in ('date', 'time', 'amount', 'child') and fact.get('role') != 'correction':
        if not writer_agrees(field, value, fact.get('writer_value'),
                             fact.get('end_value') or '', fact.get('writer_end_value') or ''):
            return False
    if field == 'date' and re.search(_MONTH_ALT + r'\.?\s+\d|\b\d{1,2}/\d{1,2}\b',
                                     piece, re.I):
        import date_reader
        seen = {h['date'] for h in date_reader.find_dates(piece, anchor=anchor)}
        if str(value) not in seen:
            return False
    for reader in list(EXTRA_SECOND_READERS) + list(readers or []):
        try:
            if not reader(fact, piece, anchor):
                return False
        except Exception:
            return False      # a reader that cannot answer does not agree
    return True


def presend_check(parsed: dict, sources: Dict[str, dict],
                  family_user_id: str, readers=None) -> dict:
    """Check every copied fact once more before the letter goes out, and
    blank any fact that fails. Rows always stay. A row citing another
    account's message stops the build. Counts what it blanked.

    Two separate checks. First, the copy still holds: the quote is at its
    offsets, still inside the row's anchor sentence, the code's rule gives
    the same value, and the row still says it (catches a fact changed or
    moved after the copy). Second, an independent reading agrees
    (``second_reading``): the writer's own resolved value matches, and a
    written date is found by ``date_reader`` too. A wrong copying rule
    cannot certify itself, because the writer and ``date_reader`` never
    run the copier's code."""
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
                    if not second_reading(fact, piece, sent_at(src, fact['start']), readers):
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
            # The title is the label's framing, plus a change both readers
            # agreed on: nothing a later step added.
            tkey = 'task' if row.get('_fact_copy_kind') == 'action' else 'title'
            framing = row.get('_title_framing') or row.get('_label')
            if framing and row.get('_fact_copy_kind') != 'note':
                suffix = STATUS_TITLE.get(row.get('_fact_copy_state') or '')
                want_title = f'{framing}: {suffix}' if suffix else framing
                if row.get(tkey) != want_title:
                    row[tkey] = want_title
                    _counter(counts, 'presend_title_rebuilt')
            # The description is rebuilt from what passed: an amount or a
            # condition with no surviving fact never prints ("$150; required
            # for everyone" added after the copy).
            if row.get('_fact_copy_kind') != 'note':
                allowed = {str(f.get('value')) for f in row.get('_facts') or []
                           if f['field'] in ('amount', 'condition') and not f.get('blanked')}
                allowed |= _SYSTEM_LINES
                parts = [p for p in str(row.get('description') or '').split('; ') if p]
                kept = [p for p in parts if p in allowed]
                if kept != parts:
                    row['description'] = '; '.join(kept)
                    _counter(counts, 'presend_description_rebuilt')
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
        # Each forwarded or quoted part is shown with its OWN Sent: line,
        # so the writer counts its relative days from its own date, never
        # from the outer email's.
        text = src['text']
        sections = src.get('sections') or [(0, src.get('sent'))]
        pieces = []
        for k, (start, day) in enumerate(sections):
            end = sections[k + 1][0] if k + 1 < len(sections) else len(text)
            label = day.isoformat() if day else 'unknown (no relative days here)'
            head = 'Sent' if k == 0 else 'Forwarded or quoted part. Sent'
            pieces.append(f'{head}: {label}\nText:\n{text[start:end]}')
        blocks.append(
            f'--- SOURCE {sid} ({src["kind"]}) ---\n'
            f'From: {src["sender"]}\nSubject: {src["subject"]}\n'
            + '\n'.join(pieces))
    return f"""You help a parent run the week for these kids. Today is {letter_day}.
Kids on file:
{chr(10).join(kid_lines) or '- (none)'}

Read the SOURCES and list what the parent needs this week and soon: events
the kids go to, and things the parent must do. Leave out marketing, adult
errands, and anything for a child who is not on file.

YOU NEVER WRITE A FACT INTO THE LETTER. You write a short label (a few
words: what it is, never when, where or how much) and you POINT at the
words that state each fact. For every fact give the SOURCE id exactly as
written above, and a "quote" copied exactly from that source's text (the
shortest phrase that holds the whole fact, e.g. "Saturday and Sunday,
October 18-19"). Give "start" and "end" character offsets if you can.

Every row has one "item" fact: the words that name the thing itself
("The fall concert is Thursday, November 12 at 7:00 p.m."). Every other
fact of the row must come from that SAME sentence of that SAME email;
anything said elsewhere will be dropped, so leave it out.

Each fact has a role:
- item: the words that name the thing.
- event_day: the day (or days) the event happens. Mark "series": true when
  the quote is a written list of dates.
- deadline: the day a to-do is due. Never the event's own day unless the
  source says the to-do is due that day.
- booking_day, sent_day, changed_day: dates that are NOT the event or the
  deadline. Label them so; they are never copied as the date.
- time, place, amount, condition (an "only if", an "optional", a color, a
  must-bring), ask (the words that ask the parent to do the to-do), kid
  (words that say which child or grade), status (words that say it IS
  cancelled, done, or that no action is needed; never a maybe, an if, or
  a past year).

Also give YOUR OWN READING of each fact, so it can be checked:
- event_day / deadline: "value" as YYYY-MM-DD (and "end_value" for the
  last day of a range or series), worked out from the Sent: date of the
  part the words sit in (each forwarded or quoted part has its own Sent:
  line); if a clock is in the quote, "time_value" like "9:00 AM".
- time: "value" like "9:00 AM". amount: "value" exactly as written.
If you cannot tell one exact value, leave that fact out. A fact whose
reading does not match the code's copy is left blank.

A to-do needs an "ask" fact stated plainly (please, must, is due, or a
command). "Should", "if you would like", "you do not need to" are not
asks.

Return STRICT JSON only:
{{"rows": [{{"kind": "event|todo", "label": str, "kid": "registered name(s) comma-separated, Family, or ''",
  "status": "open|cancelled|done|no_action_needed",
  "facts": [{{"role": str, "source": str, "quote": str, "start": int, "end": int,
             "value": str, "end_value": str, "time_value": str, "series": false}}]}}]}}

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
    used: Dict[int, List[str]] = {}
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
            used.setdefault(id(r), []).append(str(row.get(tkey) or ''))
            if want and (r.get('date') or '') != want:
                diffs.append({'title': row.get(tkey),
                              'what': f'date printed {r.get("date") or "none"}, copied {want}'})
            end = str(row.get('end_date') or '')[:10]
            if end and (r.get('end_date') or '') != end:
                diffs.append({'title': row.get(tkey),
                              'what': f'last day printed {r.get("end_date") or "none"}, copied {end}'})
            clock = str(row.get('time') or '')
            def _clock_key(x):
                m = re.search(r'(\d{1,2}):(\d{2})\s*([ap])\.?\s*m', str(x or ''), re.I)
                return (int(m.group(1)), m.group(2), m.group(3).lower()) if m else None
            if clock and _clock_key(clock) != _clock_key(r.get('time')):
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
    # Several copied rows matched to one printed row: the renderer merged
    # them (two practices with no sport named became one).
    for titles in used.values():
        if len(titles) > 1:
            for t in titles:
                diffs.append({'title': t, 'what': f'merged with {len(titles) - 1} other '
                                                  f'copied row(s) into one printed row'})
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
        'check_lines': sum(1 for r in rows if r.get('_reader_note')),
        'reader': parsed.get('_fact_copy_reader') or 'off',
        'reader_calls': int(counts.get('reader_calls', 0)),
        'reader_failed_calls': int(counts.get('reader_failed_calls', 0)),
        'reader_skipped_parts': int(counts.get('reader_skipped_parts', 0)),
        'reader_failures': list(counts.get('reader_failures') or []),
        'reader_skip_reasons': list(counts.get('reader_skip_reasons') or []),
        'reader_usage': dict(counts.get('reader_usage') or {}),
        'counts': counts,
    }


def dump(parsed: dict) -> str:
    return json.dumps(parsed, default=str, indent=1)
