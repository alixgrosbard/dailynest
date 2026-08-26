"""Keep a stated start time on a row after its email leaves the window.

Founder, 2026-08-26, on her own briefing: "these events should really
have times. they are very clearly labeled in the emails."

Anchor. Her Sep 9 row read "Ethical Culture Fieldston School: Pre-K
Orientation for Parents" with no time. The email it came from (Aug 19,
schooloffice-ethicalculture@ecfs.org) says "breakfast and coffee
available beginning at 9:00am" and "At 9:30am after a brief
introduction from members of our administrative team." Nineteen rows
in that letter, not one clock.

Why it went missing. Digest 2.0 reads a SHORT window of mail (two
days). An event three weeks out is described by an email that is
already older than the window, so on every later morning the model
does not see that email at all -- it sees the event as a line in the
MEMORY block, rebuilt from the stored row. That line was built as
day-only (`start_time` sliced to ten characters), so the clock the
first extraction saved was never shown back to the writer. Asked to
re-state an event it can only see as a bare date, and told (rightly)
never to invent one, the model returns no time. The renderer had a
time slot the whole way through and nothing to put in it.

So the clock is not lost in the database and not lost in the
renderer. It is lost in the one place the writer looks.

Two halves, both flagged together:
  1. the memory line carries the stored clock, so a row whose email
     has aged out can still be restated (`remember_clock_suffix`);
  2. a deterministic pass copies the stored clock back onto a row the
     writer returned without one (`clock_for_row` + the matcher in
     oneshot_digest.attach_clock_from_store), so a row is right even
     when the model skips the hint.

Not the prompt. The obvious other suspect was that the writer is
never told to carry a stated clock -- the only mention of a time in
the whole prompt is the schema's `"time": "e.g. 3:30 PM or ''"`, and
`or ''` reads as optional. Benched on her real 2026-08-11 window (58
emails, the real picnic and camp-barbecue bodies, gpt-4o, temp 0):
the writer already returns 5:00 PM and 4:30 PM without being asked,
6 runs out of 6. Adding a rule that insisted on it made things WORSE
-- 2 of 3 runs dropped the picnic row altogether -- so the rule was
taken back out. A 60-rule prompt does not get a 61st on a hunch.

Which leaves the picnic itself unfixed, and names its real cause: her
Sep 8 row is titled "Link Family Program picnic", a merge of the
picnic email with a Link-Family pairing email sent 3.5 hours earlier
that has no date and no clock. Rule 6 tells the writer to merge that
exact pair ("Welcome Picnic + Link Family picnic"). The merge kept the
pairing email's wording and the picnic's date, and dropped the
picnic's time. A merge that loses a stated fact is its own defect,
upstream of anything here, and no stored clock can give back a clock
that was never stored.

This never invents a time. The only clock it will ever print is one
already saved on that same event, which got there by being read out
of the family's own email. A row with no stored clock stays untimed,
which is the correct answer for an all-day event and for "school
closed."

Flag STORED_CLOCK_RESTORE, default OFF, read at call time. OFF is
byte-identical: the memory line keeps its day-only shape and no row
is touched. SUNSET: retire (make unconditional, delete the flag)
once ON two clean weeks with times appearing on dated rows and no
report of a WRONG time -- a wrong clock is worse than none, and one
would mean the stored value is untrustworthy, not that the flag is.
"""

from __future__ import annotations

import re
from datetime import datetime

from user_config import env_flag

_FMTS = ('%I:%M %p', '%I %p', '%H:%M:%S', '%H:%M')

# Midnight is not a kid event. Both backends store a date-only row as
# 'YYYY-MM-DD' but some 1.0-era rows carry a zero clock instead, and a
# parser that read "12:00 AM" out of an all-day notice lands here too.
# Printing "12 am" on school-closed day would be a new wrong answer,
# so a zero clock reads as "no clock stated".
_NO_CLOCK = frozenset({'00:00'})


def enabled() -> bool:
    return env_flag('STORED_CLOCK_RESTORE', default_on=False)


def clock_hhmm(raw) -> str:
    """24h 'HH:MM' from a stored start_time or a spoken time, else ''.

    Accepts '2026-09-09 09:00', '2026-09-09T09:00:00', '9:30 AM',
    '09:00'. A bare day, a zero clock, and anything unparseable all
    return '' -- the caller must treat that as "no time stated".
    """
    s = re.sub(r'\s+', ' ', str(raw or '').strip())
    if not s:
        return ''
    # A stored datetime: take the clock off the back, never the date.
    if re.match(r'^\d{4}-\d{2}-\d{2}', s):
        rest = s.replace('T', ' ')[10:].strip()
        if not rest:
            return ''
        s = rest
    s = s.replace('.', '')
    # Emails write it closed up ("beginning at 9:00am on our roof"), so
    # normalise to the one space strptime needs.
    s = re.sub(r'(\d)\s*(am|pm)$', r'\1 \2', s, flags=re.I)
    for fmt in _FMTS:
        try:
            sample = s.upper() if '%p' in fmt else s
            out = datetime.strptime(sample, fmt).strftime('%H:%M')
            return '' if out in _NO_CLOCK else out
        except ValueError:
            continue
    return ''


def spoken(hhmm: str) -> str:
    """'09:00' -> '9:00 AM'. For the memory line and the row's `time`
    field, both of which are read by a model or by the renderer's own
    clock formatter. '' in, '' out."""
    s = (hhmm or '').strip()
    if not s:
        return ''
    try:
        return datetime.strptime(s, '%H:%M').strftime('%-I:%M %p')
    except ValueError:
        return ''


def row_is_all_day(row) -> bool:
    return bool(isinstance(row, dict) and row.get('all_day'))


def row_has_clock(row) -> bool:
    """True when this row already shows a time, in either slot the
    engine uses (`time`, or a clock stitched onto `date`)."""
    if not isinstance(row, dict):
        return False
    if clock_hhmm(row.get('time')):
        return True
    return bool(clock_hhmm(row.get('date')))


def clock_for_row(stored_row) -> str:
    """The clock a STORED row can lend, as 'HH:MM'. '' when it has none
    or is marked all-day."""
    if not isinstance(stored_row, dict):
        return ''
    if row_is_all_day(stored_row):
        return ''
    for key in ('start_time', 'date', 'time'):
        got = clock_hhmm(stored_row.get(key))
        if got:
            return got
    return ''


def remember_clock_suffix(stored_row) -> str:
    """What the MEMORY line adds after the date: '9:00 AM' or ''.

    The writer is told elsewhere never to invent a date or a time. This
    hands it the one it already had, so restating the row is not
    inventing.
    """
    return spoken(clock_for_row(stored_row))
