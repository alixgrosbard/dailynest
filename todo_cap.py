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
    return (urgency, must_know, real_ask, position)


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
