"""Strict checks for picture reads of the made-up flyers (cost cut, Dec 2026).

The cheaper picture model has to read a flyer as well as the one it replaces.
"As well" has two halves, and the first version of this bench only checked
one of them:

1. MISSES: every key fact the flyer prints (each date, time, deadline, place,
   price) must come back, exactly. A near miss ("Oct 18" for "Oct 17") is a
   miss, and a deadline must sit next to the words that say what it is for
   (a swapped date is a miss too).
2. INVENTIONS: nothing may come back that the flyer does not print. Every
   date, time, weekday, dollar amount and deadline cue in the model's text
   has to be found in the flyer's own words, so a made-up "RSVP by Oct 12"
   fails even when every real fact was read.

This file has no model calls. `tests/test_flyer_checks.py` runs it offline on
every push, including a negative case where a fabricated deadline must fail.
`model_cost_bench.py` runs the same scoring on live reads. Pictures here are
drawn from made-up schools and dates; no family content is involved.
"""

from __future__ import annotations

import re

_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2, 'mar': 3, 'march': 3,
    'apr': 4, 'april': 4, 'may': 5, 'jun': 6, 'june': 6, 'jul': 7,
    'july': 7, 'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10, 'nov': 11, 'november': 11, 'dec': 12,
    'december': 12,
}
_MONTH_RE = (r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|'
             r'june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|'
             r'nov(?:ember)?|dec(?:ember)?)')
_WEEKDAYS = {
    'mon': 'mon', 'monday': 'mon', 'tue': 'tue', 'tues': 'tue',
    'tuesday': 'tue', 'wed': 'wed', 'weds': 'wed', 'wednesday': 'wed',
    'thu': 'thu', 'thur': 'thu', 'thurs': 'thu', 'thursday': 'thu',
    'fri': 'fri', 'friday': 'fri', 'sat': 'sat', 'saturday': 'sat',
    'sun': 'sun', 'sunday': 'sun',
}
_WEEKDAY_RE = (r'(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:s|nesday)?|'
               r'thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|'
               r'sun(?:day)?)')

# "Oct 17", "October 17th", "Dec. 7-11", "Dec 7 - Dec 11" (the second month
# name, when present, is read by its own match).
_MD = re.compile(
    r'\b(' + _MONTH_RE + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b'
    r'(?:\s*[-\u2013\u2014]\s*(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*:|\s*(?:am|pm)))?',
    re.I)
# "10/17", "3/14/2027"
_NUMERIC = re.compile(r'\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b')
_YEAR = re.compile(r'\b(20\d{2})\b')
_WEEKDAY = re.compile(r'\b(' + _WEEKDAY_RE + r')\b\.?', re.I)
# 10:00 AM, 8:15, 10am, 10 a.m.  (the hour alone only counts with am/pm)
_TIME_HM = re.compile(r'\b(\d{1,2}):(\d{2})\b')
_TIME_AMPM = re.compile(r'\b(\d{1,2})\s*(?:a\.?m\.?|p\.?m\.?)(?![a-z])', re.I)
# "5-7 PM": the first hour has no am/pm of its own.
_TIME_RANGE = re.compile(
    r'\b(\d{1,2})\s*[-\u2013\u2014]\s*(\d{1,2})\s*(?:a\.?m\.?|p\.?m\.?)(?![a-z])',
    re.I)
_MONEY = re.compile(r'\$\s?(\d+(?:\.\d{1,2})?)')

# Anything that sets a deadline. One family on purpose: "due", "sign up by"
# and "deadline" all say the same thing to a parent.
_DEADLINE_CUES = re.compile(
    r'\b(?:due|deadline|rsvp|no later than|(?:sign[- ]?up|register|reply|'
    r'respond|return(?:ed)?|submit(?:ted)?|turn(?:ed)? in|pay|paid)\s+by|'
    r'by\s+(?:end of|the end of|tomorrow|today|noon|midnight|close of|'
    + _WEEKDAY_RE + r'|' + _MONTH_RE + r'\b|\d{1,2}/\d{1,2}))',
    re.I)


def _md_tokens(text):
    """Set of (month, day) mentioned in `text`."""
    out = set()
    for m in _MD.finditer(text or ''):
        month = _MONTHS[m.group(1).lower().rstrip('.')]
        out.add((month, int(m.group(2))))
        if m.group(3):
            out.add((month, int(m.group(3))))
    for m in _NUMERIC.finditer(text or ''):
        mo, d = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            out.add((mo, d))
    return out


def _years(text):
    return set(_YEAR.findall(text or '')) | {
        ('20' + y if len(y) == 2 else y)
        for _, _, y in _NUMERIC.findall(text or '') if y}


def _times(text):
    """Set of (hour % 12, minute): am/pm is ignored so "8:00-8:30 AM" and
    "8:00 AM - 8:30 AM" agree, while 8:15 and 8:45 do not."""
    text = text or ''
    out = set()
    for m in _TIME_HM.finditer(text):
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 24 and 0 <= mi <= 59:
            out.add((h % 12, mi))
    for m in _TIME_AMPM.finditer(text):
        out.add((int(m.group(1)) % 12, 0))
    for m in _TIME_RANGE.finditer(text):
        out.add((int(m.group(1)) % 12, 0))
        out.add((int(m.group(2)) % 12, 0))
    return out


def _weekdays(text):
    return {_WEEKDAYS[m.group(1).lower()] for m in _WEEKDAY.finditer(text or '')}


def _money(text):
    return {float(x) for x in _MONEY.findall(text or '')}


_ABBREV_DOT = re.compile(r'\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.',
                         re.I)
_BOUNDARY = re.compile(r'\n|[.!?;](?=\s|$)')


def _deadline_clusters(text):
    """How many separate deadlines `text` sets. Cue words that sit within 50
    characters of each other on one line and sentence count once ("sign up
    by Dec 2 (deadline)" is one deadline), so a flyer with one deadline
    cannot license a second one written on its own line or in its own
    sentence."""
    text = _ABBREV_DOT.sub(lambda m: m.group(1), text or '')
    clusters = 0
    last = None
    for m in _DEADLINE_CUES.finditer(text):
        joined = (last is not None and m.start() - last < 50
                  and not re.search(r'\n|[.!?;](?:\s|$)', text[last:m.start()]))
        if not joined:
            clusters += 1
        last = m.start()
    return clusters


def source_text(spec):
    return '\n'.join(spec['lines'])


def _date_spans(text):
    """[(start, end, {(month, day), ...})] for every date written in text."""
    out = []
    for m in _MD.finditer(text or ''):
        month = _MONTHS[m.group(1).lower().rstrip('.')]
        vals = {(month, int(m.group(2)))}
        if m.group(3):
            vals.add((month, int(m.group(3))))
        out.append((m.start(), m.end(), vals))
    for m in _NUMERIC.finditer(text or ''):
        mo, d = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            out.append((m.start(), m.end(), {(mo, d)}))
    return sorted(out, key=lambda x: x[0])


def _time_spans(text):
    """[(start, end, {(hour % 12, minute), ...})] for every time in text."""
    text = text or ''
    out = []
    for m in _TIME_HM.finditer(text):
        h, mi = int(m.group(1)), int(m.group(2))
        if 0 <= h <= 24 and 0 <= mi <= 59:
            out.append((m.start(), m.end(), {(h % 12, mi)}))
    for m in _TIME_AMPM.finditer(text):
        out.append((m.start(), m.end(), {(int(m.group(1)) % 12, 0)}))
    for m in _TIME_RANGE.finditer(text):
        out.append((m.start(), m.end(), {(int(m.group(1)) % 12, 0),
                                         (int(m.group(2)) % 12, 0)}))
    return sorted(out, key=lambda x: x[0])


def _tied_to(text, keyword, spans_fn, value):
    """True when, at some occurrence of `keyword`, the date or time that
    belongs to it is `value`. The one that belongs to a keyword is the first
    written after it in the same line or sentence, else the last one written
    before it in that line or sentence; a keyword that ends its line
    ("**Trip day:**") takes the first one on the next line. Two facts that a
    model swapped therefore fail even though both are present, and a heading
    ("Field Trip - Science Museum") cannot borrow the next line's date."""
    text = _ABBREV_DOT.sub(lambda m: m.group(1), text or '')
    spans = spans_fn(text)
    bounds = [m.end() for m in _BOUNDARY.finditer(text)]
    low = text.lower()
    kw = keyword.lower()
    start = 0
    while True:
        i = low.find(kw, start)
        if i < 0:
            return False
        end = i + len(kw)
        seg_start = max([0] + [b for b in bounds if b <= i])
        nxt = [b for b in bounds if b >= end]
        seg_end = nxt[0] if nxt else len(text)
        after = [sp for sp in spans if end <= sp[0] < seg_end]
        before = [sp for sp in spans if seg_start <= sp[0] and sp[1] <= i]
        chosen = None
        if after:
            chosen = after[0]
        elif before:
            chosen = before[-1]
        elif len(text[end:seg_end].strip()) <= 12:
            later = [sp for sp in spans if sp[0] >= seg_end]
            chosen = later[0] if later else None
        if chosen and value in chosen[2]:
            return True
        start = i + 1


def _fact_check(fact, text):
    kind = fact['kind']
    if kind == 'date':
        value = tuple(fact['value'])
        if value not in _md_tokens(text):
            return False
        if fact.get('near'):
            return _tied_to(text, fact['near'], _date_spans, value)
        return True
    if kind == 'time':
        h, mi = fact['value']
        value = (h % 12, mi)
        if value not in _times(text):
            return False
        if fact.get('near'):
            return _tied_to(text, fact['near'], _time_spans, value)
        return True
    if kind == 'money':
        return fact['value'] in _money(text)
    if kind == 'text':
        low = (text or '').lower()
        return any(alt in low for alt in fact['value'])
    raise ValueError(f'unknown fact kind {kind!r}')


def check_read(spec, text):
    """Score one picture read against its flyer.

    Returns {'missing': [labels], 'invented': [descriptions], 'ok': bool}.
    ok means nothing missing and nothing invented.
    """
    src = source_text(spec)
    missing = [f['label'] for f in spec['facts'] if not _fact_check(f, text)]
    invented = []
    src_md, src_years = _md_tokens(src), _years(src)
    for mo, d in sorted(_md_tokens(text) - src_md):
        invented.append(f'date {mo}/{d}')
    for y in sorted(_years(text) - src_years):
        invented.append(f'year {y}')
    for h, mi in sorted(_times(text) - _times(src)):
        invented.append(f'time {h or 12}:{mi:02d}')
    for wd in sorted(_weekdays(text) - _weekdays(src)):
        invented.append(f'weekday {wd}')
    for amt in sorted(_money(text) - _money(src)):
        invented.append(f'amount ${amt:g}')
    extra = _deadline_clusters(text) - _deadline_clusters(src)
    if extra > 0:
        invented.append('a deadline the flyer does not set'
                        if not _deadline_clusters(src)
                        else 'a second deadline the flyer does not set')
    return {'missing': missing, 'invented': invented,
            'ok': not missing and not invented}


# ---------------------------------------------------------------------------
# The six made-up flyers. `lines` is exactly what is drawn on the picture;
# `facts` is what a correct read must return (checked as exact values, not
# loose substrings); `near` ties a fact to the words that say what it is.
# ---------------------------------------------------------------------------

def _d(label, month, day, near=None):
    return {'kind': 'date', 'label': label, 'value': (month, day),
            'near': near}


def _t(label, hour, minute, near=None):
    return {'kind': 'time', 'label': label, 'value': (hour, minute),
            'near': near}


def _x(label, *alts):
    return {'kind': 'text', 'label': label, 'value': tuple(alts)}


FLYERS = [
    {'name': 'clean_typed',
     'lines': ['MAPLEWOOD ELEMENTARY PTA', 'Fall Carnival',
               'Saturday, October 17, 2026', '10:00 AM - 2:00 PM',
               'Back field behind the gym', 'Tickets $5 at the door'],
     'facts': [_d('carnival date Oct 17', 10, 17),
               _t('start 10:00', 10, 0), _t('end 2:00', 2, 0),
               _x('place: back field', 'back field'),
               {'kind': 'money', 'label': 'ticket $5', 'value': 5.0}]},
    {'name': 'two_dates',
     'lines': ['Grade 3 Field Trip - Science Museum',
               'Permission slip due Monday, Nov 9',
               'Trip day: Thursday, November 12, 2026',
               'Bus leaves 8:15 AM sharp', 'Pack a lunch'],
     'facts': [_d('slip deadline Nov 9 (next to "slip")', 11, 9,
                  near='slip'),
               _d('trip day Nov 12 (next to "trip")', 11, 12, near='trip'),
               _t('bus 8:15 (next to "bus")', 8, 15, near='bus'),
               _x('science museum', 'science museum')]},
    {'name': 'small_font_with_logo',
     'small': True, 'logo': True,
     'lines': ['Riverbend Youth Soccer', 'Picture Day: Sat 3/14/2027',
               'U8 teams 9:30 AM, U10 teams 11:00 AM',
               'Field 4, Riverbend Park', 'Wear full uniform'],
     'facts': [_d('picture day Mar 14', 3, 14),
               _t('U8 at 9:30', 9, 30, near='u8'),
               _t('U10 at 11:00', 11, 0, near='u10'),
               _x('place: field 4', 'field 4'),
               _x('wear full uniform', 'full uniform')]},
    {'name': 'low_contrast_rotated',
     'rotate': 4, 'faint': True,
     'lines': ['Spring Concert', 'Wednesday, April 22, 2026 at 6:30 PM',
               'Oak Hall auditorium', 'Doors open 6:00 PM'],
     'facts': [_d('concert date Apr 22', 4, 22),
               _t('concert 6:30', 6, 30),
               _t('doors 6:00 (next to "doors")', 6, 0, near='doors'),
               _x('place: Oak Hall', 'oak hall')]},
    {'name': 'busy_photo_jpeg',
     'busy': True, 'jpeg': True,
     'lines': ['WINTER BOOK FAIR', 'Mon Dec 7 - Fri Dec 11',
               'Library, 8:00-8:30 AM and 2:45-3:30 PM',
               'Family night Thursday Dec 10, 5-7 PM',
               'Volunteers sign up by Dec 2'],
     'facts': [_d('fair starts Dec 7', 12, 7), _d('fair ends Dec 11', 12, 11),
               _d('family night Dec 10 (next to "family")', 12, 10,
                  near='family'),
               _d('volunteer deadline Dec 2 (next to "volunteer")', 12, 2,
                  near='volunteer'),
               _t('morning 8:00', 8, 0), _t('morning 8:30', 8, 30),
               _t('afternoon 2:45', 2, 45), _t('afternoon 3:30', 3, 30),
               _x('place: library', 'library')]},
    {'name': 'no_date_on_purpose',
     'lines': ['Lost and Found', 'Please check the bin by the office',
               'Unclaimed items are donated'],
     # No date, time or deadline is printed, so a correct read has none.
     'facts': [_x('lost and found', 'lost and found'),
               _x('place: office', 'office'),
               _x('donated', 'donated')]},
]


def self_test():
    """Offline sanity check the bench runs before spending anything: the
    scorer must pass each flyer's own words and must fail a fabricated
    deadline appended to them. Returns a list of problems (empty = fine)."""
    problems = []
    for spec in FLYERS:
        good = check_read(spec, source_text(spec))
        if not good['ok']:
            problems.append(f"{spec['name']}: own text scored {good}")
        bad = check_read(spec, source_text(spec) + '\nRSVP by October 12')
        if bad['ok']:
            problems.append(f"{spec['name']}: a made-up deadline passed")
    return problems
