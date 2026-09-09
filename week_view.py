"""The Sunday letter is the week ahead, one day at a time.

Founder 2026-09-06, reviewing Astra's "Make the briefing parents can rely
on" plan: "I like the Sunday week view - let's test for me first." Then,
on the first mock (2026-09-08): keep the letter's own look, do not repeat
a row under Tomorrow / Later that the week already showed, and name it so
nobody thinks the everyday format changed.

So on a Sunday the one-brain Digest 2.0 letter keeps its rows exactly as
they are and changes only how they are grouped: Today, then one section
per day Monday through Sunday (an empty day says "Nothing scheduled."),
then Later for anything past the week, then Date to confirm and To do as
always. Same rows, same row markup, same floors and folds upstream. The
hero reads "Your week ahead." and the subject leads with the same words.

Scope: flag `SUNDAY_WEEK_VIEW` (default OFF) AND the founder allowlist.
`SUNDAY_WEEK_VIEW_ACCOUNTS` may only narrow the allowlist, never widen
it. OFF = byte-identical letter. Fail-open: any error means the ordinary
grouping, and the letter still sends.

SUNSET: retire once ON two clean founder Sundays with no wrong-day row,
then widen off the frozenset; delete the flag when it is the default
Sunday shape for every 2.0 family.
"""
import os
from datetime import datetime, timedelta

from stored_clock import clock_hhmm

WEEK_VIEW_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# Rendered marker so tests and graders can find the shape without parsing.
WEEK_VIEW_MARKER = '<!--dn-week-view-->'

HERO = 'Your week ahead.'
SUBJECT_LEAD = 'Your week ahead'
EMPTY_DAY_NOTE = 'Nothing scheduled.'


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(email):
    return (email or '').strip().lower()


def week_view_enabled_for(email):
    """Flag on AND on the founder list; the env list can only narrow."""
    if not _truthy(os.environ.get('SUNDAY_WEEK_VIEW')):
        return False
    addr = _norm_email(email)
    if not addr or addr not in WEEK_VIEW_ALLOWLIST:
        return False
    raw = (os.environ.get('SUNDAY_WEEK_VIEW_ACCOUNTS') or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        return addr in wanted
    return True


def is_week_view_day(local_dt):
    """Sunday in the family's own clock."""
    try:
        return local_dt.weekday() == 6
    except Exception:
        return False


def week_view_active(email, local_dt, force=False):
    """Should this render take the week shape?

    `force` is the admin preview and a test hook; it never widens who
    receives a live letter because only the renderer reads it and only
    the preview sets it."""
    if force:
        return True
    return week_view_enabled_for(email) and is_week_view_day(local_dt)


def week_days(today):
    """The seven days after `today`: on a Sunday, Monday through Sunday."""
    if isinstance(today, datetime):
        today = today.date()
    return [today + timedelta(days=n) for n in range(1, 8)]


def day_heading(day):
    """'Monday, Sep 14' - the section heading for one day of the week."""
    return day.strftime('%A, %b %-d')


def week_headings(today):
    """Ordered (heading, date) pairs for the seven days after `today`."""
    return [(day_heading(day), day) for day in week_days(today)]


def store_rows_for_preview(open_events, open_actions):
    """Turn saved store rows into letter rows the renderer reads.

    The admin preview has no letter to read from, so it looks at what the
    family has saved. Same field names the letter rows use; a store row
    keeps its own clock on `start_time` and its kid on `child_name`. No
    ids are carried, so the preview renders no working Hide link.

    A stored midnight is no time stated (Cursor Bugbot on PR #351: 1.0-era
    rows and all-day notices carry '00:00' often enough that it is the
    common case). `stored_clock.clock_hhmm`, imported by name so the two
    paths cannot drift, returns '' for a zero clock; the row then carries
    the bare day and the letter prints no time, the same as it does
    everywhere else."""
    events, actions = [], []
    for row in open_events or []:
        if not isinstance(row, dict) or not str(row.get('title') or '').strip():
            continue
        raw_start = str(row.get('start_time') or row.get('date') or '').strip()
        hhmm = clock_hhmm(row.get('time') or raw_start)
        spoken = ''
        if hhmm:
            spoken = datetime.strptime(hhmm, '%H:%M').strftime('%-I:%M %p')
        events.append({
            'title': str(row.get('title') or '').strip(),
            'date': raw_start[:10],
            'time': spoken,
            'child': row.get('child_name') or row.get('child') or '',
            'location': row.get('location') or '',
            'description': row.get('description') or '',
        })
    for row in open_actions or []:
        if not isinstance(row, dict) or not str(row.get('task') or '').strip():
            continue
        actions.append({
            'task': str(row.get('task') or '').strip(),
            'deadline': str(row.get('deadline') or '').strip(),
            'child': row.get('child_name') or row.get('child') or '',
        })
    return events, actions
