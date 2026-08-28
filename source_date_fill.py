"""Put a date back on a row when an original email already states it.

Mark Anfang's 2026-08-27 letter (Resend e17f0615, the HTML Gmail showed):

  Ongoing  Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)
  Ongoing  East River Medical Imaging Appointment · 10:45 am
  Sat Sep 19  Week 2 Game vs. John Jay East Fishkill
  Sat Oct 17  Game 6 at Yonkers Brave

Same team, same season. Game 1 and the appointment had no day; the
later games did. The opener named the days in prose ("Saturday is
Jay's preseason scrimmage … Thursday is the East River imaging
appointment") so the writer knew them and still left the date field
empty. A parent can act on Saturday September 19. She cannot act on a
football game with no day.

WHY THEY ARRIVE EMPTY

Two things, often stacked:

1. The model is told "never invent dates, use null." Near-term rows
   are the ones most often written as a weekday ("Thursday",
   "Saturday, September 12") instead of ISO. `_normalize_date` only
   accepts a handful of absolute formats, so that weekday string
   becomes None and the row renders Ongoing.
2. Rule 6 prefers the most recent email. This week's newsletter
   restates "Game 1 vs Yonkers Force" with no day, and that restatement
   wins over the season schedule that listed Saturday, September 12
   next to the same opponent.

Neither is a reason to invent. Both are a reason to READ.

WHAT THIS DOES

A flagged, deterministic pass after the writer returns. For each
undated event or to-do it looks at the original emails in this
letter's window (never a machine round-up — those are how the Sep 4
Ramapo date was minted) and asks: is there exactly one absolute date
sitting next to this row's own distinctive words?

  Yes → put that date on the row.
  No, or two dates tied → leave it undated.

It never overwrites a date the writer already gave. It never
resolves a bare weekday against the calendar strip. A wrong date
sends a mother to the wrong field; an undated row is only an
annoyance.

Flag ONESHOT_SOURCE_DATE_FILL, default OFF, read at call time.
OFF is byte-identical. SUNSET: retire (make unconditional, delete
the flag) once ON two clean weeks with undated near-term rows down
from the ~10/letter baseline and no parent sent to the wrong day.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

import date_reader
from roundup_corroboration import distinctive_words
from roundup_source import is_roundup
from user_config import env_flag

# Tight char window is a backup when the schedule is one long line.
# With newlines, the line the date sits on is what counts — 160 chars
# around "September 12" also covered Week 2, so Game 1 and Week 2
# tied and the fill refused both.
_WINDOW = 72

# Do not stamp a date that is already in the past (yesterday is the
# grace for a late-night send) or so far out that it is probably a
# different season's copy of the same title.
_PAST_GRACE_DAYS = 1
_FUTURE_HORIZON_DAYS = 90


def enabled():
    """ONESHOT_SOURCE_DATE_FILL (default OFF). Read at call time."""
    return env_flag('ONESHOT_SOURCE_DATE_FILL', default_on=False)


def parse_stated_date(raw, today_iso=None):
    """Absolute date the model already wrote in the date field, or None.

    "Saturday, September 12, 2026" and "Sep 12" count. "Thursday",
    "this Saturday", and a grade band like "9/10" do not. Bare numeric
    M/D is refused — that is how a 9th/10th-grade row would get a
    fake September 10. Year-less month-day needs the letter's day as
    the anchor; with no letter day we refuse rather than roll off the
    wall clock into next year.
    """
    text = str(raw or '').strip()
    if not text:
        return None
    today = _parse_day(today_iso)
    require_year = today is None
    if today is None:
        today = datetime.now().date()
    hits = []
    for hit in date_reader.find_dates(text, anchor=today):
        if not _stated_hit_ok(hit, require_year=require_year):
            continue
        hits.append(hit)
    if len(hits) != 1:
        return None
    iso = hits[0].get('date')
    if not iso or not _in_horizon(iso, today):
        return None
    return iso


def _hit_has_year(hit):
    raw = str((hit or {}).get('raw') or '')
    if re.search(r'\d{4}', raw):
        return True
    return ((hit or {}).get('kind') or '') == 'iso'


def _stated_hit_ok(hit, require_year=False):
    kind = (hit or {}).get('kind') or ''
    if kind == 'numeric' and not _hit_has_year(hit):
        return False
    if require_year and not _hit_has_year(hit):
        return False
    return True


def fill_missing_dates(parsed, emails, today_iso, self_email=''):
    """Mutate undated rows in place. No-op when the flag is off.

    Fail-open: any exception leaves parsed as it was from that point.
    """
    parsed = parsed or {}
    if not enabled():
        return parsed
    try:
        today = _parse_day(today_iso) or datetime.now().date()
        usable = [em for em in (emails or [])
                  if isinstance(em, dict) and not is_roundup(em, self_email)]
        filled = 0
        for item in (parsed.get('events') or []):
            if _fill_one(item, 'date', usable, today):
                filled += 1
        for item in (parsed.get('action_items') or []):
            if _fill_one(item, 'deadline', usable, today):
                filled += 1
        if filled:
            print(f'[source-date-fill] filled={filled}')
    except Exception as e:
        print(f'[source-date-fill] skipped (non-fatal): {e}')
    return parsed


def _fill_one(item, date_key, emails, today):
    if not isinstance(item, dict):
        return False
    if _has_date(item.get(date_key) or item.get('start_time')):
        return False
    title = (item.get('title') or item.get('task') or '').strip()
    if not title:
        return False
    # Only the date field — never the title. "9/10 Grade Orientation"
    # is a grade band, not September 10, and reading it here would
    # skip the source-mail lookup that has the real day.
    iso = parse_stated_date(item.get(date_key), today.isoformat())
    if not iso:
        iso = date_for_title(
            title, emails, today,
            clock=item.get('time') or '')
    if not iso or not _in_horizon(iso, today):
        return False
    if date_key == 'date':
        clock = (str(item.get('time') or '')).strip()
        item['date'] = f'{iso} {_to_hhmm(clock)}'.strip() if clock else iso
    else:
        item[date_key] = iso
    print(f'[source-date-fill] {title[:70]!r} -> {iso}')
    return True


def date_for_title(title, emails, today, clock=''):
    """The one absolute date next to this title's distinctive words.

    None when no original email states a date for this row, or when two
    dates score equally (a season schedule must not lend Game 6's day
    to Game 1).
    """
    words = distinctive_words(title)
    if not _identifying(words):
        return None
    scored = {}
    clock_key = _clock_key(clock)
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        text = '%s\n%s' % (em.get('subject') or '', em.get('body') or '')
        if not text.strip():
            continue
        low = text.lower()
        if not _mentions(words, low):
            continue
        anchor = _email_anchor(em, today)
        for hit in date_reader.find_dates(text, anchor=anchor):
            iso = hit.get('date')
            if not iso:
                continue
            start = int(hit.get('start') or 0)
            line = _date_context(low, start)
            line_hits = sum(1 for w in words if w in line)
            if line_hits < 1:
                continue
            window = low[max(0, start - _WINDOW): start + _WINDOW]
            near_hits = sum(1 for w in words if w in window)
            # Same-line words outrank a neighbour on the next row of a
            # schedule. Near-hits break ties when everything is one line.
            score = line_hits * 10 + near_hits
            if clock_key and clock_key in line.replace(' ', ''):
                score += 2
            scored[iso] = max(scored.get(iso, 0), score)
    if not scored:
        return None
    best = max(scored.values())
    winners = [iso for iso, score in scored.items() if score == best]
    if len(winners) != 1:
        return None
    return winners[0]


_DATE_LINE_SKIP = frozenset({
    'january', 'february', 'march', 'april', 'may', 'june', 'july',
    'august', 'september', 'october', 'november', 'december',
    'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept',
    'oct', 'nov', 'dec',
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday',
    'saturday', 'sunday', 'mon', 'tue', 'tues', 'wed', 'thu',
    'thur', 'thurs', 'fri', 'sat', 'sun',
    'am', 'pm', 'at', 'on', 'the', 'of', 'and', 'for', 'to', 'by',
})


def _containing_line(text, start):
    begin = text.rfind('\n', 0, start) + 1
    end = text.find('\n', start)
    if end < 0:
        end = len(text)
    return text[begin:end], begin


def _date_mostly_prefix(line, start_in_line):
    """True when nothing but date-furniture sits before the date on this
    line. That is the wrapped-prose case ('Thursday,\\nSeptember 3, 2026
    at 10:45 AM. Please pre-register.'). Ignore words after the date —
    those are times and the next sentence."""
    before = line[:max(0, start_in_line)]
    toks = re.findall(r'[a-z0-9]+', before)
    content = [t for t in toks
               if len(t) >= 3 and t not in _DATE_LINE_SKIP and not t.isdigit()]
    return len(content) <= 1


def _date_context(text, start):
    line, begin = _containing_line(text, start)
    start_in_line = start - begin
    if begin > 0 and _date_mostly_prefix(line, start_in_line):
        prev, _ = _containing_line(text, begin - 1)
        return (prev + ' ' + line).strip()
    return line


def _identifying(words):
    """Enough to say WHICH row, not just 'football game'."""
    if not words:
        return False
    if any(len(w) >= 5 for w in words):
        return True
    return len(words) >= 2


def _mentions(words, low_text):
    present = [w for w in words if w in low_text]
    if any(len(w) >= 5 for w in present):
        return True
    return len(present) >= min(2, len(words))


def _has_date(value):
    raw = str(value or '').strip()
    return bool(raw) and bool(_parse_day(raw[:10]))


def _in_horizon(iso, today):
    day = _parse_day(iso)
    if day is None:
        return False
    if day < today - timedelta(days=_PAST_GRACE_DAYS):
        return False
    if day > today + timedelta(days=_FUTURE_HORIZON_DAYS):
        return False
    return True


def _parse_day(value):
    raw = str(value or '').strip()[:10]
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except ValueError:
        return None


def _email_anchor(email, today):
    for key in ('date', 'internal_date', 'received'):
        day = _parse_day(email.get(key))
        if day is not None:
            return day
        raw = str(email.get(key) or '')
        hits = date_reader.find_dates(raw[:40], anchor=today) if raw else []
        if hits:
            parsed = _parse_day(hits[0].get('date'))
            if parsed is not None:
                return parsed
    return today


def _clock_key(raw):
    """'10:45 am' -> '10:45' so '10:45 AM' in the email still matches."""
    s = str(raw or '').strip().lower().replace(' ', '')
    if not s:
        return ''
    m = re.search(r'(\d{1,2}):(\d{2})', s)
    if not m:
        return ''
    return '%d:%02d' % (int(m.group(1)), int(m.group(2)))


def _to_hhmm(raw):
    s = str(raw or '').strip()
    if not s:
        return ''
    s = re.sub(r'\s+', ' ', s).replace('.', '')
    s = re.sub(r'\s+(am|pm)$', r' \1', s, flags=re.I)
    for fmt in ('%I:%M %p', '%I %p', '%H:%M:%S', '%H:%M'):
        try:
            sample = s.upper() if '%p' in fmt else s
            return datetime.strptime(sample, fmt).strftime('%H:%M')
        except ValueError:
            continue
    return ''
