"""Strict checks for picture reads of the made-up flyers (cost cut, Dec 2026).

The cheaper picture model has to read a flyer as well as the one it replaces.
"As well" has two halves, and the first version of this bench only checked
one of them:

1. MISSES: every key fact the flyer prints (each date, time, deadline, place,
   price) must come back, exactly. A near miss ("Oct 18" for "Oct 17") is a
   miss, and a deadline must sit next to the words that say what it is for
   (a swapped date is a miss too). A weekday must sit with its own label or
   its own date ("Thursday" written on the trip day, not the slip day), and
   a start time must be written before its end time ("2:00 PM - 10:00 AM"
   is a miss, even though both times are there).
2. INVENTIONS: nothing may come back that the flyer does not print. Every
   date, time, weekday, dollar amount and deadline cue in the model's text
   has to be found in the flyer's own words, so a made-up "RSVP by Oct 12"
   fails even when every real fact was read.
3. DOUBT: a read that says it is unsure ("[unclear]", "I cannot read the
   last line"), that ran out before the end (cut off at the token limit,
   "..."), or that says it left something out ("partial", "[...]") fails
   even when every fact is present. The same goes for a read whose typed
   outcome is uncertain, cut off or incomplete: only a finished, complete
   transcription counts.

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
# A clock time is a number that has a colon or an AM/PM after it: "8:15",
# "10 am", "3 p.m.". A bare number ("Dec 7", "Grade 3", "$5") is not a time.
# AM and PM matter: 3:00 PM and 3:00 AM are different facts. A time written
# with no AM/PM ("3:00") is ambiguous, so it never satisfies a fact.
_ATOM = re.compile(
    r'(?<![\d/:.$\w])(\d{1,2})(?::(\d{2}))?(?:\s*([ap])\.?m\b\.?)?(?![\d/])',
    re.I)
_RANGE_SEP = re.compile(r'^\s*(?:-|\u2013|\u2014|to)\s*$', re.I)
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


def _minutes(h, m, mer):
    """Minutes after midnight for a clock time with a known AM/PM, or for a
    24 hour time ("15:00"); None when the hour makes no sense."""
    if mer:
        if not 1 <= h <= 12:
            return None
        return (h % 12 + (12 if mer == 'p' else 0)) * 60 + m
    if 13 <= h <= 23:
        return h * 60 + m
    return None


def _time_spans_ordered(text):
    """[(start, end, values)] for every clock time written in text. `values`
    is a list in written order: minutes after midnight (an int) for a time
    with an AM/PM (or a 24 hour time), or ('bare', hour % 12, minute) for
    "3:00" with no AM/PM. "8:00-8:30 AM" gives both ends the AM; "5-7 PM"
    gives 5 PM and 7 PM; "10-2 PM" starts at 10 AM because 10 PM is after
    the end."""
    text = text or ''
    atoms = []
    for m in _ATOM.finditer(text):
        h = int(m.group(1))
        mi = int(m.group(2)) if m.group(2) else 0
        mer = (m.group(3) or '').lower() or None
        if mi > 59 or h > 24:
            continue
        atoms.append({'s': m.start(), 'e': m.end(), 'h': h, 'm': mi,
                      'mer': mer, 'colon': m.group(2) is not None})
    out = []
    i = 0
    while i < len(atoms):
        a = atoms[i]
        b = atoms[i + 1] if i + 1 < len(atoms) else None
        if (b is not None and _RANGE_SEP.match(text[a['e']:b['s']])
                and (a['colon'] or a['mer'] or b['colon'] or b['mer'])):
            ma, mb = a['mer'] or b['mer'], b['mer'] or a['mer']
            if ma and mb:
                lo, hi = _minutes(a['h'], a['m'], ma), _minutes(b['h'], b['m'], mb)
                if (lo is not None and hi is not None and lo > hi
                        and not a['mer'] and ma == 'p'):
                    lo = _minutes(a['h'], a['m'], 'a')
                if (lo is not None and hi is not None and lo > hi
                        and not b['mer'] and mb == 'a'):
                    hi = _minutes(b['h'], b['m'], 'p')
                vals = [v for v in (lo, hi) if v is not None]
            else:
                vals = []
                for x in (a, b):
                    if x['colon'] and 1 <= x['h'] <= 12:
                        vals.append(('bare', x['h'] % 12, x['m']))
                    elif x['colon']:
                        mn = _minutes(x['h'], x['m'], None)
                        if mn is not None:
                            vals.append(mn)
            if vals:
                out.append((a['s'], b['e'], vals))
            i += 2
            continue
        if a['mer']:
            mn = _minutes(a['h'], a['m'], a['mer'])
            if mn is not None:
                out.append((a['s'], a['e'], [mn]))
        elif a['colon']:
            mn = _minutes(a['h'], a['m'], None)
            if mn is not None:
                out.append((a['s'], a['e'], [mn]))
            elif 0 <= a['h'] <= 12:
                out.append((a['s'], a['e'], [('bare', a['h'] % 12, a['m'])]))
        i += 1
    return out


def _time_spans(text):
    """The same spans as _time_spans_ordered, with each span's values as a
    set (what every date and time check wants: which times, not in what
    order)."""
    return [(s, e, set(vals)) for s, e, vals in _time_spans_ordered(text)]


def _time_sequence(text):
    """Every time written in text, in the order written (a range gives its
    start, then its end)."""
    return [v for _, _, vals in _time_spans_ordered(text) for v in vals]


def _written_in_order(text, first, second):
    """True when `first` is written and the very next time written after it
    is `second`. Any layout counts ("10 AM - 2 PM", "10 AM to 2 PM", "Starts
    10 AM. Ends 2 PM."); only the order matters."""
    seq = _time_sequence(text)
    return any(a == first and b == second for a, b in zip(seq, seq[1:]))


def _times(text):
    """Set of minutes-after-midnight for every time that states AM/PM."""
    return {v for _, _, vals in _time_spans(text) for v in vals
            if isinstance(v, int)}


def _bare_times(text):
    """Set of (hour % 12, minute) for times written with no AM/PM."""
    return {(v[1], v[2]) for _, _, vals in _time_spans(text) for v in vals
            if isinstance(v, tuple)}


def _fmt_time(minutes):
    h, m = divmod(minutes, 60)
    return '%d:%02d %s' % (h % 12 or 12, m, 'PM' if h >= 12 else 'AM')


def _weekdays(text):
    return {_WEEKDAYS[m.group(1).lower()] for m in _WEEKDAY.finditer(text or '')}


def _money(text):
    return {float(x) for x in _MONEY.findall(text or '')}


_ABBREV_DOT = re.compile(r'\b(jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.',
                         re.I)
_ABBREV_WEEKDAY_DOT = re.compile(
    r'\b(mon|tue|tues|wed|weds|thu|thur|thurs|fri|sat|sun)\.', re.I)
_BOUNDARY = re.compile(r'\n|[.!?;](?=\s|$)')


def _no_abbrev_dots(text):
    """`text` without the dot after an abbreviated month or weekday, so
    "Mon. Nov. 9" is not cut into sentences between the day and its date."""
    text = _ABBREV_DOT.sub(lambda m: m.group(1), text or '')
    return _ABBREV_WEEKDAY_DOT.sub(lambda m: m.group(1), text)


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


def _weekday_spans(text):
    """[(start, end, {weekday})] for every weekday written in text."""
    return [(m.start(), m.end(), {_WEEKDAYS[m.group(1).lower()]})
            for m in _WEEKDAY.finditer(text or '')]


def _tied_to(text, keyword, spans_fn, value):
    """True when, at some occurrence of `keyword`, the date or time that
    belongs to it is `value`. The one that belongs to a keyword is the first
    written after it in the same line or sentence, else the last one written
    before it in that line or sentence; a keyword that ends its line
    ("**Trip day:**") takes the first one on the next line. Two facts that a
    model swapped therefore fail even though both are present, and a heading
    ("Field Trip - Science Museum") cannot borrow the next line's date."""
    text = _no_abbrev_dots(text)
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


def _weekday_on(text, date, value):
    """True when a `value` weekday is the one written with `date`. A weekday
    belongs to the date written nearest to it in the same line or sentence
    (a tie goes to the date after it), and to no date when its line has none.
    "Mon-Fri, Dec 7-11" gives its one date to both days; "Fri Dec 7 - Mon
    Dec 11" gives each date to the wrong day."""
    text = _no_abbrev_dots(text)
    bounds = [m.end() for m in _BOUNDARY.finditer(text)]

    def segment(pos):
        return sum(1 for b in bounds if b <= pos)

    dates = _date_spans(text)
    for ws, we, wvals in _weekday_spans(text):
        if value not in wvals:
            continue
        near = [(max(ds - we, ws - de, 0), 1 if de <= ws else 0, vals)
                for ds, de, vals in dates if segment(ds) == segment(ws)]
        if near and date in min(near, key=lambda x: x[:2])[2]:
            return True
    return False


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
        value = fact['value']  # minutes after midnight
        present = _times(text)
        if value not in present:
            return False
        if fact.get('near') and not _tied_to(text, fact['near'], _time_spans,
                                             value):
            return False
        # A partner that is missing is reported as its own miss, not here.
        end = fact.get('before')
        if end in present and not _written_in_order(text, value, end):
            return False
        start = fact.get('after')
        if start in present and not _written_in_order(text, start, value):
            return False
        return True
    if kind == 'weekday':
        value = fact['value']
        if value not in _weekdays(text):
            return False
        if fact.get('near') and not _tied_to(text, fact['near'],
                                             _weekday_spans, value):
            return False
        if fact.get('on') and not _weekday_on(text, tuple(fact['on']), value):
            return False
        return True
    if kind == 'money':
        return fact['value'] in _money(text)
    if kind == 'text':
        # Whitespace-insensitive: a read that keeps the picture's line
        # breaks may split "side doors" over two lines.
        low = ' '.join((text or '').lower().split())
        return any(alt in low for alt in fact['value'])
    raise ValueError(f'unknown fact kind {kind!r}')


# A doubt marker only counts when the flyer does not print it itself: a
# flyer that says "Questions?" or "maybe" must not fail its own words. Each
# entry is checked on its own, against the read and against the flyer.
_B = r"['\u2019]?"


def _each(*patterns):
    return [re.compile(p, re.I) for p in patterns]


def _words(*words):
    return _each(*(r'\b' + w + r'\b' for w in words))


_UNCERTAIN = (
    _each(r'[\[(]\s*(?:unclear|illegible|unreadable|blurry|\?)\s*[\])]')
    + _words('unclear', 'illegible', 'unreadable', 'indecipherable',
             'blurry', 'blurred', 'smudged', 'obscured')
    + _each(
        r'\b(?:can' + _B + r't|cannot|can not|could not|couldn' + _B +
        r't|unable to)\s+(?:read|make out|tell|determine|decipher)\b',
        r'\b(?:hard|difficult) to read\b',
        r'\btoo (?:small|faint|blurry|dark|light) to read\b',
        r'\bnot legible\b',
        r'\bnot\s+(?:(?:entirely|completely|fully|quite)\s+)?'
        r'(?:sure|certain|clear|confident)\b')
    + _words('unsure', 'uncertain', 'low confidence', 'best guess',
             'my guess', 'i think', 'i believe', 'possibly', 'probably',
             'perhaps', 'maybe', 'likely', 'might be', 'may be', 'could be',
             'looks like')
    + _each(r'\b(?:appears|seems) to (?:be|say|read)\b'))
_TRUNCATED = _each(r'\btruncated\b', r'\bcuts? off\b', r'\btext continues\b',
                   r'\bcontinues below\b')
_INCOMPLETE = (
    _each(r'[\[(]\s*(?:\.\.\.|\u2026)\s*[\])]')
    + _words('partial(?:ly)?', 'incomplete', 'omitted', 'remaining text',
             'rest of the (?:text|flyer|image|page|picture)',
             'not (?:shown|visible)', 'and so on'))
_ENDS_ELLIPSIS = re.compile(r'(?:\.\.\.|\u2026)$')


def _doubts_in(patterns, prefix, text, src):
    found, spans, seen = [], [], set()
    for rx in patterns:
        if rx.search(src):
            continue
        for m in rx.finditer(text):
            key = ' '.join(m.group(0).lower().split())
            if key in seen or any(m.start() < e and s < m.end()
                                  for s, e in spans):
                continue
            seen.add(key)
            spans.append((m.start(), m.end()))
            found.append(f'{prefix}"{" ".join(m.group(0).split())}"')
    return found


def read_doubts(spec, text):
    """Doubt markers in the words of a read, each worded with one of the
    prefixes 'uncertain: ', 'truncated: ' or 'incomplete: '. A marker the
    flyer prints itself does not count, so a flyer that says "Questions?"
    passes its own words. Looks only at the text, never at the typed
    outcome (see outcome_problems)."""
    text = (text or '').replace('\u2019', "'")
    src = source_text(spec).replace('\u2019', "'")
    out = _doubts_in(_UNCERTAIN, 'uncertain: ', text, src)
    if text.count('?') > src.count('?'):
        out.append('uncertain: a question mark the flyer does not print')
    out += _doubts_in(_TRUNCATED, 'truncated: ', text, src)
    if (_ENDS_ELLIPSIS.search(text.strip())
            and not _ENDS_ELLIPSIS.search(src.strip())):
        out.append('truncated: the read ends with an ellipsis')
    out += _doubts_in(_INCOMPLETE, 'incomplete: ', text, src)
    return out


STATUS_TEXT = 'text'  # mirrors sms_media.STATUS_TEXT; a test checks they match
FINISHED_STOP_REASONS = frozenset({'end_turn', 'stop', 'stop_sequence'})
CUT_OFF_STOP_REASONS = frozenset(
    {'max_tokens', 'length', 'model_context_window_exceeded'})


def outcome_problems(status, stop_reason, reason=''):
    """Why a typed read outcome is not a complete, finished transcription
    (empty list = it is). Judges only the outcome, never the words."""
    if status == STATUS_TEXT and stop_reason in FINISHED_STOP_REASONS:
        return []
    if stop_reason in CUT_OFF_STOP_REASONS or reason == 'truncated':
        return [f'truncated: the reply was cut off (stop reason '
                f'{stop_reason or "unknown"})']
    if status == 'uncertain':
        return [f'uncertain: the read came back uncertain '
                f'({reason or "no reason given"})']
    if status != STATUS_TEXT:
        return [f'incomplete: the read did not complete (status {status}, '
                f'{reason or "no reason given"})']
    return [f'incomplete: the provider did not say the reply finished '
            f'(stop reason {stop_reason!r})']


def check_read(spec, text):
    """Score one picture read against its flyer.

    Returns {'missing': [labels], 'invented': [descriptions],
    'rejected': [doubts], 'ok': bool}. ok means nothing missing, nothing
    invented and no doubt marker in the words (read_doubts), so a read that
    carries every fact but says "[unclear]" or trails off with "..." fails.
    """
    if not spec.get('facts'):
        raise ValueError(f"flyer {spec.get('name')!r} lists no expected facts")
    text = text or ''
    src = source_text(spec)
    # Every expected fact must be present: a read that leaves one out fails.
    missing = [f['label'] for f in spec['facts'] if not _fact_check(f, text)]
    invented = []
    src_md, src_years = _md_tokens(src), _years(src)
    for mo, d in sorted(_md_tokens(text) - src_md):
        invented.append(f'date {mo}/{d}')
    for y in sorted(_years(text) - src_years):
        invented.append(f'year {y}')
    src_clock = {(mn // 60 % 12, mn % 60) for mn in _times(src)} | _bare_times(src)
    for mn in sorted(_times(text) - _times(src)):
        invented.append(f'time {_fmt_time(mn)}')
    for h, mi in sorted(_bare_times(text) - src_clock):
        invented.append(f'time {h or 12}:{mi:02d} (no AM/PM)')
    for wd in sorted(_weekdays(text) - _weekdays(src)):
        invented.append(f'weekday {wd}')
    for amt in sorted(_money(text) - _money(src)):
        invented.append(f'amount ${amt:g}')
    extra = _deadline_clusters(text) - _deadline_clusters(src)
    if extra > 0:
        invented.append('a deadline the flyer does not set'
                        if not _deadline_clusters(src)
                        else 'a second deadline the flyer does not set')
    rejected = read_doubts(spec, text)
    return {'missing': missing, 'invented': invented, 'rejected': rejected,
            'ok': not missing and not invented and not rejected}


def check_outcome(spec, text, status, stop_reason, reason=''):
    """Score a read together with how it ended. A read is accepted only when
    it is a complete, finished transcription with no doubt markers, every
    fact present and nothing invented; so an uncertain, cut-off or
    incomplete outcome fails even when every expected fact is in the text."""
    res = check_read(spec, text)
    res['rejected'] = outcome_problems(status, stop_reason, reason) + res['rejected']
    res['ok'] = not res['missing'] and not res['invented'] and not res['rejected']
    return res


# ---------------------------------------------------------------------------
# The six made-up flyers. `lines` is exactly what is drawn on the picture;
# `facts` is what a correct read must return (checked as exact values, not
# loose substrings); `near` ties a fact to the words that say what it is. A
# weekday is tied to its label (`near`) or to the date written with it
# (`on`), and a start time must be written before its end time.
# ---------------------------------------------------------------------------

def _d(label, month, day, near=None):
    return {'kind': 'date', 'label': label, 'value': (month, day),
            'near': near}


def _clock(hm):
    return None if hm is None else hm[0] * 60 + hm[1]


def _t(label, hour24, minute, near=None, before=None, after=None):
    """A time fact, in 24 hour clock: _t('doors', 18, 0) is 6:00 PM.
    `before=(14, 0)` says this is a start time, written right before 2:00 PM;
    `after=(10, 0)` says it is an end time, written right after 10:00 AM."""
    return {'kind': 'time', 'label': label, 'value': hour24 * 60 + minute,
            'near': near, 'before': _clock(before), 'after': _clock(after)}


def _w(label, day, near=None, on=None):
    """A weekday fact. `near` ties it to the words it belongs to, like a
    date's; `on=(month, day)` ties it to the date written with it."""
    return {'kind': 'weekday', 'label': label, 'value': day, 'near': near,
            'on': on}


def _x(label, *alts):
    return {'kind': 'text', 'label': label, 'value': tuple(alts)}


FLYERS = [
    {'name': 'clean_typed',
     'lines': ['MAPLEWOOD ELEMENTARY PTA', 'Fall Carnival',
               'Saturday, October 17, 2026', '10:00 AM - 2:00 PM',
               'Back field behind the gym', 'Tickets $5 at the door'],
     'facts': [_x('host: Maplewood', 'maplewood'),
               _x('event: fall carnival', 'fall carnival'),
               _d('carnival date Oct 17', 10, 17),
               _w('weekday Saturday', 'sat'),
               _t('start 10:00 AM', 10, 0, before=(14, 0)),
               _t('end 2:00 PM', 14, 0, after=(10, 0)),
               _x('place: back field', 'back field'),
               {'kind': 'money', 'label': 'ticket $5', 'value': 5.0},
               _x('tickets at the door', 'at the door')]},
    {'name': 'two_dates',
     'lines': ['Grade 3 Field Trip - Science Museum',
               'Permission slip due Monday, Nov 9',
               'Trip day: Thursday, November 12, 2026',
               'Bus leaves 8:15 AM sharp', 'Pack a lunch'],
     'facts': [_x('grade 3', 'grade 3', '3rd grade', 'third grade'),
               _x('science museum', 'science museum'),
               _d('slip deadline Nov 9 (next to "slip")', 11, 9,
                  near='slip'),
               _w('slip day Monday (next to "slip")', 'mon', near='slip'),
               _d('trip day Nov 12 (next to "trip")', 11, 12, near='trip'),
               _w('trip weekday Thursday (next to "trip")', 'thu',
                  near='trip'),
               _t('bus 8:15 AM (next to "bus")', 8, 15, near='bus'),
               _x('pack a lunch', 'lunch')]},
    {'name': 'small_font_with_logo',
     'small': True, 'logo': True,
     'lines': ['Riverbend Youth Soccer', 'Picture Day: Sat 3/14/2027',
               'U8 teams 9:30 AM, U10 teams 11:00 AM',
               'Field 4, Riverbend Park', 'Wear full uniform'],
     'facts': [_x('club: Riverbend Youth Soccer', 'riverbend youth soccer'),
               _d('picture day Mar 14', 3, 14),
               _w('weekday Saturday', 'sat'),
               _t('U8 at 9:30 AM', 9, 30, near='u8'),
               _t('U10 at 11:00 AM', 11, 0, near='u10'),
               _x('place: field 4', 'field 4'),
               _x('place: Riverbend Park', 'riverbend park'),
               _x('wear full uniform', 'full uniform')]},
    {'name': 'low_contrast_rotated',
     'rotate': 4, 'faint': True,
     'lines': ['Spring Concert', 'Wednesday, April 22, 2026 at 6:30 PM',
               'Oak Hall auditorium', 'Doors open 6:00 PM'],
     'facts': [_x('event: spring concert', 'spring concert'),
               _d('concert date Apr 22', 4, 22),
               _w('weekday Wednesday', 'wed'),
               _t('concert 6:30 PM', 18, 30),
               _t('doors 6:00 PM (next to "doors")', 18, 0, near='doors'),
               _x('place: Oak Hall', 'oak hall')]},
    {'name': 'busy_photo_jpeg',
     'busy': True, 'jpeg': True,
     'lines': ['WINTER BOOK FAIR', 'Mon Dec 7 - Fri Dec 11',
               'Library, 8:00-8:30 AM and 2:45-3:30 PM',
               'Family night Thursday Dec 10, 5-7 PM',
               'Volunteers sign up by Dec 2'],
     'facts': [_x('event: winter book fair', 'winter book fair', 'book fair'),
               _d('fair starts Dec 7', 12, 7), _d('fair ends Dec 11', 12, 11),
               _w('fair starts Monday', 'mon', on=(12, 7)),
               _w('fair ends Friday', 'fri', on=(12, 11)),
               _x('place: library', 'library'),
               _t('morning 8:00 AM', 8, 0, before=(8, 30)),
               _t('morning 8:30 AM', 8, 30, after=(8, 0)),
               _t('afternoon 2:45 PM', 14, 45, before=(15, 30)),
               _t('afternoon 3:30 PM', 15, 30, after=(14, 45)),
               _d('family night Dec 10 (next to "family")', 12, 10,
                  near='family'),
               _w('family night Thursday', 'thu', near='family'),
               _t('family night from 5:00 PM (next to "family")', 17, 0,
                  near='family', before=(19, 0)),
               _t('family night to 7:00 PM', 19, 0, after=(17, 0)),
               _d('volunteer deadline Dec 2 (next to "volunteer")', 12, 2,
                  near='volunteer')]},
    {'name': 'no_date_on_purpose',
     'lines': ['Lost and Found', 'Please check the bin by the office',
               'Unclaimed items are donated'],
     # No date, time or deadline is printed, so a correct read has none.
     'facts': [_x('lost and found', 'lost and found'),
               _x('place: office', 'office'),
               _x('donated', 'donated')]},
]


def uncovered(spec):
    """Things printed on the flyer that no expected fact covers (empty list =
    the fact list is complete, so a read cannot skip a printed date, time,
    weekday or price and still pass)."""
    src = source_text(spec)
    have = {k: set() for k in ('date', 'time', 'weekday', 'money')}
    for f in spec['facts']:
        if f['kind'] in have:
            have[f['kind']].add(f['value'])
    gaps = []
    for v in sorted(_md_tokens(src) - have['date']):
        gaps.append(f'date {v[0]}/{v[1]}')
    for v in sorted(_times(src) - have['time']):
        gaps.append(f'time {_fmt_time(v)}')
    for v in sorted(_weekdays(src) - have['weekday']):
        gaps.append(f'weekday {v}')
    for v in sorted(_money(src) - have['money']):
        gaps.append(f'amount ${v:g}')
    for v in _bare_times(src):
        gaps.append(f'time {v[0] or 12}:{v[1]:02d} printed without AM/PM')
    return gaps


def swapped_weekday_reads(spec):
    """The flyer's own words with two weekdays that differ trading places
    (each keeps the other's printed form), one read per such pair."""
    src = source_text(spec)
    found = [(m.start(1), m.end(1), m.group(1), _WEEKDAYS[m.group(1).lower()])
             for m in _WEEKDAY.finditer(src)]
    for i, (s1, e1, w1, v1) in enumerate(found):
        for s2, e2, w2, v2 in found[i + 1:]:
            if v1 != v2:
                yield (src[:s1] + w2 + src[e1:s2] + w1 + src[e2:])


def reversed_range_reads(spec):
    """The flyer's own words with one time range turned around ("10:00 AM -
    2:00 PM" becomes "2:00 PM - 10:00 AM"), one read per range."""
    src = source_text(spec)
    for s, e, vals in _time_spans_ordered(src):
        if (len(vals) == 2 and all(isinstance(v, int) for v in vals)
                and vals[0] != vals[1]):
            yield (src[:s] + f'{_fmt_time(vals[1])} - {_fmt_time(vals[0])}'
                   + src[e:])


def self_test(flyers=None):
    """Offline sanity check the bench runs before spending anything. The
    scorer must pass each flyer's own words, must fail an empty read, must
    fail a fabricated deadline appended to the words, must fail when the
    AM/PM of every printed time is flipped, must fail two weekdays traded
    places and a start and end time written the wrong way round, must fail a
    doubt marker or a trailing ellipsis appended to the words, must fail an
    uncertain or unfinished outcome and pass a finished one, and every
    flyer's fact list must cover everything printed on it. Returns a list of
    problems (empty = fine)."""
    problems = []
    for spec in (FLYERS if flyers is None else flyers):
        name = spec['name']
        src = source_text(spec)
        good = check_read(spec, src)
        if not good['ok']:
            problems.append(f"{name}: own text scored {good}")
        if check_read(spec, '')['ok']:
            problems.append(f'{name}: an empty read passed')
        if check_read(spec, src + '\nRSVP by October 12')['ok']:
            problems.append(f'{name}: a made-up deadline passed')
        flipped = re.sub(
            r'\b([AaPp])\.?[Mm]\b',
            lambda m: 'PM' if m.group(1) in 'Aa' else 'AM', src)
        if flipped != src and check_read(spec, flipped)['ok']:
            problems.append(f'{name}: flipped AM/PM passed')
        if any(check_read(spec, r)['ok'] for r in swapped_weekday_reads(spec)):
            problems.append(f'{name}: swapped weekdays passed')
        if any(check_read(spec, r)['ok'] for r in reversed_range_reads(spec)):
            problems.append(f'{name}: a start and end time written the wrong '
                            f'way round passed')
        if check_read(spec, src + '\n[unclear]')['ok']:
            problems.append(f'{name}: an [unclear] read passed')
        if check_read(spec, src + ' ...')['ok']:
            problems.append(f'{name}: a read trailing off with ... passed')
        if check_outcome(spec, src, 'uncertain', 'max_tokens',
                         'truncated')['ok']:
            problems.append(f'{name}: a cut-off outcome passed')
        if not check_outcome(spec, src, 'text', 'end_turn')['ok']:
            problems.append(f'{name}: a finished read of its own words failed')
        if check_outcome(spec, src, 'text', '')['ok']:
            problems.append(f'{name}: a read with no stop reason passed')
        gaps = uncovered(spec)
        if gaps:
            problems.append(f'{name}: facts do not cover {gaps}')
    return problems
