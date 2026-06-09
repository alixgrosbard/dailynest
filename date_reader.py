"""date_reader.py — read all kinds of dates, the way a person does.

The parser historically only reliably read month-name dates ("June 4") and
dropped everything else — numeric ("6/4"), ordinal ("June 4th"), weekday +
numeric ("this Thursday 6/4"), relative ("tomorrow", "next Monday"), and
ranges ("July 1-August 15") — to a dateless to-do or skipped it entirely.

This module is the one place that turns any human date expression into ISO.
Design principle: GENEROUS about format, STRICT about never inventing a date.
If there is no resolvable date in the text, every function returns None /
empty — it never guesses.

All resolution of bare/relative dates is anchored to `anchor` (a
datetime.date), which callers pass as the email's own received date so
"this Thursday" and a year-less "6/4" resolve correctly for old mail too.
"""
import re
import datetime
from typing import Optional, Tuple, Dict

_MONTHS = {
    'january': 1, 'jan': 1, 'february': 2, 'feb': 2, 'march': 3, 'mar': 3,
    'april': 4, 'apr': 4, 'may': 5, 'june': 6, 'jun': 6, 'july': 7, 'jul': 7,
    'august': 8, 'aug': 8, 'september': 9, 'sept': 9, 'sep': 9,
    'october': 10, 'oct': 10, 'november': 11, 'nov': 11, 'december': 12, 'dec': 12,
}

# Longest-first so "september" wins over "sep", "thursday" over "thu".
_MONTH_ALT = (r'(?:january|february|march|april|june|july|august|september|'
              r'october|november|december|jan|feb|mar|apr|may|jun|jul|aug|'
              r'sept|sep|oct|nov|dec)')

_WEEKDAYS = {
    'monday': 0, 'mon': 0, 'tuesday': 1, 'tues': 1, 'tue': 1, 'wednesday': 2,
    'wed': 2, 'thursday': 3, 'thurs': 3, 'thur': 3, 'thu': 3, 'friday': 4,
    'fri': 4, 'saturday': 5, 'sat': 5, 'sunday': 6, 'sun': 6,
}
_WEEKDAY_ALT = (r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
                r'mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)')

ISO_DT_RE = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2}))?\b')
MONTHNAME_RE = re.compile(
    r'\b(' + _MONTH_ALT + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?\b', re.I)
DAYMONTH_RE = re.compile(
    r'\b(\d{1,2})(?:st|nd|rd|th)?\s+(' + _MONTH_ALT + r')(?:,?\s*(\d{4}))?\b', re.I)
# Numeric M/D[/Y] — slash or dash, optional 2-4 digit year.
NUM_RE = re.compile(r'\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b')
_TIME_RE = re.compile(r'\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?\b', re.I)


def _norm_year(yy: int) -> int:
    return 2000 + yy if yy < 100 else yy


def _build_date(year: Optional[int], month: Optional[int], day: int,
                anchor: datetime.date) -> Optional[datetime.date]:
    """Make a date; when year is missing, infer it from the anchor so the
    result lands in a sensible window (roughly a month back to ~11 months
    ahead) — school/camp dates skew future."""
    if not month or not (1 <= month <= 12) or not (1 <= day <= 31):
        return None
    try:
        if year:
            return datetime.date(year, month, day)
        cand = datetime.date(anchor.year, month, day)
        if cand < anchor - datetime.timedelta(days=31):
            cand = datetime.date(anchor.year + 1, month, day)
        elif cand > anchor + datetime.timedelta(days=334):
            cand = datetime.date(anchor.year - 1, month, day)
        return cand
    except ValueError:
        return None


def _find_time(s: str) -> Optional[str]:
    sl = s.lower()
    if re.search(r'\bnoon\b', sl):
        return '12:00'
    if re.search(r'\bmidnight\b', sl):
        return '00:00'
    m = _TIME_RE.search(sl)
    if m:
        h = int(m.group(1))
        mn = int(m.group(2) or 0)
        ap = m.group(3).lower()
        if ap == 'p' and h != 12:
            h += 12
        if ap == 'a' and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mn <= 59:
            return f"{h:02d}:{mn:02d}"
    return None


def _parse_absolute(s: str, anchor: datetime.date):
    """Return (date, time_str_or_None) for the first absolute date token, or
    (None, None)."""
    m = ISO_DT_RE.search(s)
    if m:
        try:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None, None
        t = None
        if m.group(4):
            t = f"{int(m.group(4)):02d}:{int(m.group(5)):02d}"
        return d, t
    m = MONTHNAME_RE.search(s)
    if m:
        mo = _MONTHS.get(m.group(1).lower().rstrip('.'))
        y = int(m.group(3)) if m.group(3) else None
        return _build_date(y, mo, int(m.group(2)), anchor), None
    m = DAYMONTH_RE.search(s)
    if m:
        mo = _MONTHS.get(m.group(2).lower().rstrip('.'))
        y = int(m.group(3)) if m.group(3) else None
        return _build_date(y, mo, int(m.group(1)), anchor), None
    m = NUM_RE.search(s)
    if m:
        mo, day = int(m.group(1)), int(m.group(2))
        if not (1 <= mo <= 12 and 1 <= day <= 31):
            return None, None
        y = _norm_year(int(m.group(3))) if m.group(3) else None
        return _build_date(y, mo, day, anchor), None
    return None, None


def _parse_relative(s: str, anchor: datetime.date) -> Optional[datetime.date]:
    sl = s.lower()
    if re.search(r'\b(today|tonight)\b', sl):
        return anchor
    if re.search(r'\btomorrow\b', sl):
        return anchor + datetime.timedelta(days=1)
    if re.search(r'\byesterday\b', sl):
        return anchor - datetime.timedelta(days=1)
    if re.search(r'\bthis\s+weekend\b', sl):
        return anchor + datetime.timedelta(days=(5 - anchor.weekday()) % 7)
    m = re.search(r'\b(this|next|coming)\s+(' + _WEEKDAY_ALT + r')\b', sl)
    if m:
        which, wd = m.group(1), _WEEKDAYS[m.group(2)]
        days = (wd - anchor.weekday()) % 7
        if which == 'next':
            days += 7
        return anchor + datetime.timedelta(days=days)
    # Bare weekday name ("on Monday, send the form back") -> the NEXT occurrence on
    # or after the anchor (the email's send date). This was the Sarah Shugar "1S
    # Update" miss: a Thursday class email's "Monday" item resolved to no date and
    # rendered nowhere. Same-day if the anchor itself is that weekday.
    m = re.search(r'\b(' + _WEEKDAY_ALT + r')\b', sl)
    if m:
        wd = _WEEKDAYS[m.group(1)]
        return anchor + datetime.timedelta(days=(wd - anchor.weekday()) % 7)
    return None


def to_iso(text: Optional[str], anchor: Optional[datetime.date] = None) -> Optional[str]:
    """Normalize a single date expression to 'YYYY-MM-DD' (or
    'YYYY-MM-DD HH:MM' when a time is present). None when no date resolves."""
    if not text or not isinstance(text, str):
        return None
    s = text.strip()
    if not s:
        return None
    anchor = anchor or datetime.date.today()
    d, t = _parse_absolute(s, anchor)
    if d is None:
        d = _parse_relative(s, anchor)
    if d is None:
        return None
    iso = d.strftime('%Y-%m-%d')
    t = t or _find_time(s)
    return f"{iso} {t}" if t else iso


# Numeric N/N tokens that are NOT dates: apartment/suite/order/room numbers
# ("Apt 4/2", "Order #6/4", "Suite 12/5") and ratios/counts ("1/2 off",
# "8/10 kids"). Guarding these stops bogus events from unit/order numbers.
_NUM_PRE_SKIP_RE = re.compile(
    r'(#|\bapt\b|\bste\b|\bsuite\b|\bunit\b|\broom\b|\brm\b|\bno\.?|\border\b)\s*$', re.I)
_NUM_POST_SKIP_RE = re.compile(
    r'^\s*(%|off\b|price|pts?\b|kids?\b|students?\b|people\b|guests?\b|ppl\b)', re.I)


def _find_time_near(text: str, start: int, raw: str, window: int = 18) -> Optional[str]:
    """A time token only if it sits TIGHT against this date (parties read
    'June 13 at 2pm') and never across a sentence boundary — so a time in a
    following clause ('Drop-off 6/13. Pickup at 5pm.') can't bind to this
    date, and a pickup/end/call time is not mistaken for a start. None
    otherwise."""
    after = text[start + len(raw): start + len(raw) + window]
    after = re.split(r'[.!?\n;]', after, 1)[0]
    # A pickup/end/call time is not the start time — drop it and what follows.
    after = re.sub(r'(pick[\s-]?up|ends?|call)\b.*', '', after, flags=re.I)
    before = text[max(0, start - 14): start]
    before = re.split(r'[.!?\n;]', before)[-1]
    return _find_time(f"{before} {raw} {after}")


def find_dates(text: Optional[str], anchor: Optional[datetime.date] = None) -> list:
    """Every resolvable date in `text`, in document order. Each item:
    {date, time, raw, start, kind} where kind in iso/month/daymonth/numeric.
    Time is attached only when a time token is NEAR the date. Numeric N/N
    tokens that are clearly not dates (apt/suite/#/order, % off, counts) are
    skipped. Never invents a date."""
    if not text or not isinstance(text, str):
        return []
    anchor = anchor or datetime.date.today()
    raw_hits = []
    for kind, rx in (('iso', ISO_DT_RE), ('month', MONTHNAME_RE), ('daymonth', DAYMONTH_RE)):
        for m in rx.finditer(text):
            raw_hits.append((m.start(), m.group(0), kind))
    for m in NUM_RE.finditer(text):
        pre = text[max(0, m.start() - 8):m.start()]
        post = text[m.end():m.end() + 8]
        if _NUM_PRE_SKIP_RE.search(pre) or _NUM_POST_SKIP_RE.search(post):
            continue
        # A DASH-separated pair with NO year ("2-4", "9-5", "6-13") is a time
        # range / score / ratio, NOT a date — only a slash ("6/13") or a
        # dash WITH a year ("6-4-2026") is a numeric date. This stops a time
        # range like "from 2-4" being read as a 2027-02-04 event.
        if '/' not in m.group(0) and not m.group(3):
            continue
        raw_hits.append((m.start(), m.group(0), 'numeric'))
    raw_hits.sort(key=lambda h: h[0])
    out, seen_spans = [], []
    for start, raw, kind in raw_hits:
        end = start + len(raw)
        if any(s < end and start < e for s, e in seen_spans):
            continue  # overlaps an already-claimed span
        iso = to_iso(raw, anchor=anchor)
        if not iso:
            continue
        seen_spans.append((start, end))
        if len(iso) > 10:
            out.append({'date': iso[:10], 'time': iso[11:], 'raw': raw, 'start': start, 'kind': kind})
        else:
            out.append({'date': iso, 'time': _find_time_near(text, start, raw),
                        'raw': raw, 'start': start, 'kind': kind})
    out.sort(key=lambda h: h['start'])
    return out


def find_first_date(text: Optional[str], anchor: Optional[datetime.date] = None
                    ) -> Optional[Dict]:
    """First resolvable date in free text: {'date','time','raw'} or None.
    Time is co-located (only attached if near the date)."""
    hits = find_dates(text, anchor=anchor)
    if not hits:
        return None
    h = hits[0]
    return {'date': h['date'], 'time': h['time'], 'raw': h['raw']}


def parse_range(text: Optional[str], anchor: Optional[datetime.date] = None
               ) -> Optional[Tuple[str, str]]:
    """Detect a start-end date range (camp sessions etc.) and return
    (start_iso, end_iso) — date-only. None when there's no two-date range."""
    if not text or not isinstance(text, str):
        return None
    anchor = anchor or datetime.date.today()
    sep = r'(?:[-–—]|to|through)'
    one = _MONTH_ALT + r'\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s*\d{4})?'
    # (a) month-name ... month-name
    m = re.search(r'(' + one + r')\s*' + sep + r'\s*(' + one + r')', text, re.I)
    if m:
        s1, e1 = to_iso(m.group(1), anchor), to_iso(m.group(2), anchor)
        if s1 and e1 and s1[:10] != e1[:10]:
            return (s1[:10], e1[:10])
    # (b) same-month day range: "June 7 to 9", "June 7-9"
    m = re.search(r'(' + _MONTH_ALT + r')\s+(\d{1,2})(?:st|nd|rd|th)?\s*'
                  + sep + r'\s*(\d{1,2})(?:st|nd|rd|th)?\b', text, re.I)
    if m:
        s1 = to_iso(f"{m.group(1)} {m.group(2)}", anchor)
        e1 = to_iso(f"{m.group(1)} {m.group(3)}", anchor)
        if s1 and e1 and s1[:10] != e1[:10]:
            return (s1[:10], e1[:10])
    # (c) numeric: "6/7-6/9"
    m = re.search(r'(\d{1,2}/\d{1,2})\s*[-–—]\s*(\d{1,2}/\d{1,2})', text)
    if m:
        s1, e1 = to_iso(m.group(1), anchor), to_iso(m.group(2), anchor)
        if s1 and e1 and s1[:10] != e1[:10]:
            return (s1[:10], e1[:10])
    return None
