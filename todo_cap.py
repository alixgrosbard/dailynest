"""The To do list at the bottom of a letter shows the five most urgent.

Founder 2026-09-28, after Ashley Deitch cancelled with "To do · 18 open"
at the bottom of every letter: "Show only the five most urgent, period.
No dashboard. Just to dos, and they stay at the bottom of the email."

This caps only the bottom list (undated to-dos). A dated to-do already sits
on its own day in the calendar above and is not touched. Nothing is hidden
or stored differently: a to-do that misses the cut today is still open and
comes back the morning it outranks the others. No "N more" line, no pointer
to the dashboard.

Most urgent first:
  1. the writer's urgency (high, medium, low),
  2. a must-know row before a worth-knowing one,
  3. a real ask (RSVP, pay, sign, form, reply, book, confirm) before a
     reminder,
  4. the writer's own order.

Kill switch TODO_CAP, unset = ON, `0` = the full list. The number is
TODO_CAP_COUNT (unset = 5, clamped 1-20). SUNSET: keep the rule; retire
the switch after two clean fleet weeks.
"""

import os
import re
from datetime import date, datetime, timedelta

DEFAULT_COUNT = 5

_REAL_ASK_RE = re.compile(
    r'\b(?:rsvp|pay|payment|deposit|sign|submit|form|waiver|permission|'
    r'register|registration|enroll|reply|respond|book|schedule|confirm|'
    r'return|complete|order|buy|purchase)\b',
    re.I)

_URGENCY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def enabled():
    raw = (os.environ.get('TODO_CAP') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def cap_count():
    raw = (os.environ.get('TODO_CAP_COUNT') or '').strip()
    if not raw:
        return DEFAULT_COUNT
    try:
        return max(1, min(int(raw), 20))
    except ValueError:
        return DEFAULT_COUNT


def urgency_key(item, position):
    item = item if isinstance(item, dict) else {}
    urgency = _URGENCY_RANK.get(
        str(item.get('urgency') or '').strip().lower(), 1)
    must_know = 0 if item.get('_editorial_layer') == 'must_know' else 1
    task = str(item.get('task') or item.get('title') or '')
    real_ask = 0 if _REAL_ASK_RE.search(task) else 1
    # Asked about again (reminder_memory, founder-only): the school
    # asking twice outranks the writer's own urgency guess.
    asked_again = (0 if item.get('_asked_again')
                   else 2 if item.get('_looks_done') else 1)
    return (asked_again, urgency, must_know, real_ask, position)


def most_urgent(rows, count=None):
    """Keep the `count` most urgent rows, shown in urgency order.

    `rows` is the renderer's list of (kind, item) pairs. Off = unchanged.
    """
    rows = list(rows or [])
    if not enabled():
        return rows
    count = cap_count() if count is None else count
    ranked = sorted(range(len(rows)),
                    key=lambda i: urgency_key(rows[i][1], i))
    return [rows[i] for i in ranked[:count]]


# ---- Layout v2 (founder 2026-09-29, preview first) ------------------------
# "The right context in small font under the event, plus 5 or less
# important to-dos under the events." A to-do that only prepares for an
# event (bring, wear, arrive, stay) becomes one small gray line under that
# event with no buttons. A real ask (pay, sign, RSVP, form, reply) goes to
# the To do list at the bottom, dated or not, soonest first. Five at most,
# except that anything due today or tomorrow always shows.
# Founder picked this layout off the side-by-side preview the same day:
# "the to dos are at the very bottom after all of the events. but there
# is still clear context in grey under each event." Kill switch, unset =
# ON, `0` = the old nested rows. SUNSET: retire the switch after two clean
# fleet weeks graded off delivered HTML; keep the layout.


def layout_v2_enabled():
    raw = (os.environ.get('TODO_LAYOUT_V2') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


_LEADING_TODO_RE = re.compile(r'^\s*to do:\s*', re.I)


def is_real_ask(item):
    # Asked about again (reminder_memory): always its own To do row, never
    # folded into an event's prep line where its tag would be lost.
    if (item or {}).get('_asked_again'):
        return True
    task = str((item or {}).get('task') or '')
    return bool(_REAL_ASK_RE.search(task))


def context_line(actions):
    """One small line from the prep to-dos under an event."""
    parts = []
    for action in actions or []:
        text = _LEADING_TODO_RE.sub('', str(action.get('task') or '')).strip()
        text = text.rstrip('.')
        if text and text not in parts:
            parts.append(text)
    return ' · '.join(parts)


def _day(value):
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _due_for_ranking(item):
    """The day a to-do is due, for ranking and for the never-cut rule.

    A deadline the date check erased ("date to confirm") is a deadline we
    could not PROVE, not one that does not exist. A to-do that was due
    tomorrow must not drop out of the list the moment its date is erased
    (the check erased about 70 real dates, 2026-09-30 to 10-04), so it ranks
    and is protected by the date it had."""
    due = _day(item.get('deadline'))
    if due is None and not str(item.get('deadline') or '').strip():
        due = _day(item.get('_date_proof_was'))
    return due


def most_urgent_v2(rows, today, count=None):
    """Soonest due first, then undated by urgency. Five at most, but a
    to-do due today or tomorrow (or overdue) is never cut."""
    rows = list(rows or [])
    count = cap_count() if count is None else count
    today = today if isinstance(today, date) else date.today()
    tomorrow = today + timedelta(days=1)

    def key(i):
        item = rows[i][1]
        due = _due_for_ranking(item)
        # Asked about again leads the list, ahead of the due-date order.
        # A to-do that looks done goes last.
        asked_again = (0 if item.get('_asked_again')
                       else 2 if item.get('_looks_done') else 1)
        return ((asked_again, 0, due) if due
                else (asked_again, 1, date.max),) + urgency_key(item, i)

    ranked = sorted(range(len(rows)), key=key)
    keep = []
    for rank, i in enumerate(ranked):
        due = _due_for_ranking(rows[i][1])
        if rank < count or (due is not None and due <= tomorrow):
            keep.append(rows[i])
    return keep
