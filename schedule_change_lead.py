"""A cancellation or schedule change leads the letter (2026-10-01).

Jen Himmel, replying to her Oct 1 letter: "I missed the update on Ari not
having after school. Anything canceled or changes in schedule need to be
the subject line of the daily email and most important thing in the
briefing." The row ("Horace Mann: no Thursday ASP") was in that letter,
second under Today, while the subject led with a health form and the inbox
preview led with a class that WAS happening.

Rule: an event in the next week whose own words say it is canceled, moved,
postponed, not meeting, closed, or at a new time or place is a schedule
change, and so is a school day off: a closure, a break, a half day or an
early dismissal, planned or not (Alix 2026-10-02). Every one of those rows
moves into a "Schedule change" section at the very top of the letter
(soonest first; each row still shows its own day), and the soonest one is
the subject. Nothing is hidden, added or
reworded: the same row prints once, just first.

Kill switch ``SCHEDULE_CHANGE_FIRST`` (unset = ON, ``0`` = the old letter).
SUNSET: permanent product rule; retire the switch after two clean fleet
weeks graded off delivered HTML.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from typing import Iterable, List, Optional, Tuple

HEADING = 'Schedule change'
HEADING_PLURAL = 'Schedule changes'
NEAR_DAYS = 7

_STATUS_CHANGED = frozenset({
    'canceled', 'cancelled', 'cancellation', 'postponed', 'rescheduled',
    'moved', 'revoked'})

# The row's TITLE saying it changed. Title only for the loose shapes, so a
# description that merely mentions a cancellation policy never counts.
_TITLE_RE = re.compile(
    r"\b(?:"
    r"cancell?(?:ed|ation|ations)|canceling|cancelling|called\s+off|"
    r"postponed|postponement|rescheduled|rain(?:ed)?[\s-]?out|"
    r"moved|delayed|delay(?:ed)?\s+(?:opening|start)|"
    r"late\s+start|early\s+(?:dismissal|release|pick-?up)|"
    r"no\s+longer|not\s+meeting|will\s+not\s+(?:meet|run|take\s+place)|"
    r"won'?t\s+(?:meet|run)|unavailable|"
    r"new\s+(?:time|date|day|location|place|venue|room|field)|"
    r"(?:time|date|day|location|venue|room|field)\s+change[sd]?|"
    r"schedule\s+change[sd]?|changed|"
    r"no\s+(?:practice|game|lesson|lessons|session|"
    r"rehearsal|aftercare|after-?school|asp|pickup|pick-up|bus)"
    r")\b", re.I)

# A school day off is a schedule change too (Alix 2026-10-02: "yes" to
# planned closures leading the letter, not only surprise ones). A day off,
# a half day or an early dismissal on the school's published calendar, or a
# title that says the school is closed or on break. A camp, party or concert
# that merely happens during a break is not the break.
_CLOSURE_RE = re.compile(
    r"\b(?:no\s+(?:school|class(?:es)?|camp)|school\s+(?:is\s+)?closed|"
    r"closed(?!-toe)|closure|day\s+off|school\s+holiday|half[\s-]day|"
    r"(?:fall|winter|spring|mid-?winter|thanksgiving|holiday|february|mea|"
    r"teacher|presidents'?|summer|october|november|april)\s+"
    r"(?:break|recess)"
    r"(?!\s+(?:camp|program|club|clinic|class(?:es)?|party|fair|activit\w*)))"
    r"\b", re.I)
_CLOSURE_KINDS = frozenset({'no_school', 'half_day', 'pd_day'})

# A title that, once any "Org:" prefix is set aside, opens with "No ..."
# ("Horace Mann: no Thursday ASP", "No Hebrew school this week").
_LEADING_NO_RE = re.compile(r"^\s*no\s+\w", re.I)

# Strong phrases only, for the detail line.
_DETAIL_RE = re.compile(
    r"\b(?:"
    r"(?:is|are|has\s+been|have\s+been|was|were|been)\s+"
    r"(?:cancell?ed|called\s+off|postponed|rescheduled|moved)|"
    r"will\s+not\s+(?:meet|run|take\s+place|happen|be\s+held)|"
    r"won'?t\s+(?:meet|run|be\s+held)|not\s+meeting|"
    r"(?:can\s?not|can'?t)\s+be\s+used|"
    r"(?:location|venue|time)\s+(?:has\s+)?changed|"
    r"no\s+(?:practice|after-?school)\s+(?:today|tomorrow|"
    r"this|on|next)"
    r")\b", re.I)

# "Cancellation policy", "if cancelled", "cancel anytime": talking about
# cancelling is not a cancellation.
_POLICY_RE = re.compile(
    r"\b(?:cancell?ation\s+(?:policy|fee|deadline|window)|"
    r"if\s+(?:it\s+is\s+|we\s+|you\s+)?cancell?(?:ed)?|cancel\s+anytime|"
    r"to\s+cancel|cancel\s+(?:your|my|the)\s+(?:order|membership|subscription))",
    re.I)


def enabled() -> bool:
    return os.environ.get('SCHEDULE_CHANGE_FIRST', '').strip().lower() not in (
        '0', 'false', 'no', 'off')


def _after_prefix(title: str) -> str:
    head, sep, tail = (title or '').partition(':')
    if sep and tail.strip() and len(head) <= 60:
        return tail.strip()
    return (title or '').strip()


def is_schedule_change(item, kind: str = 'event') -> bool:
    """True when this event row's own words say it was canceled, moved or
    changed. To-dos never count: a to-do is something to do, and the change
    it reacts to is its own row."""
    if kind != 'event' or not isinstance(item, dict):
        return False
    try:
        for key in ('status', '_state_status'):
            if str(item.get(key) or '').strip().lower() in _STATUS_CHANGED:
                return True
        title = str(item.get('title') or '').strip()
        if not title:
            return False
        if _POLICY_RE.search(title):
            return False
        detail = str(item.get('description') or '')
        if _TITLE_RE.search(title):
            return True
        if str(item.get('_school_calendar_kind') or '') in _CLOSURE_KINDS:
            return True
        if _CLOSURE_RE.search(title):
            return True
        if _LEADING_NO_RE.match(_after_prefix(title)):
            return True
        return bool(_DETAIL_RE.search(detail)) and not _POLICY_RE.search(detail)
    except Exception:
        return False


def _day(item) -> Optional[date]:
    try:
        return datetime.strptime(str(item.get('date') or '')[:10],
                                 '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def in_window(item, today: date) -> bool:
    """Today through the next week. A change already past is not news; a
    break that started earlier and runs through today still is."""
    day = _day(item)
    if day is None:
        return False
    if day < today:
        try:
            end = datetime.strptime(str(item.get('end_date') or '')[:10],
                                    '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return False
        return end >= today
    return day <= today + timedelta(days=NEAR_DAYS)


def heading_for(n: int) -> str:
    return HEADING if n == 1 else HEADING_PLURAL


def is_heading(title: str) -> bool:
    return title in (HEADING, HEADING_PLURAL)


def pull_to_top(sections: List[Tuple[str, list]], today: date,
                clock_rank=None) -> List[Tuple[str, list]]:
    """Move every schedule-change row of the next week out of its day group
    into one section at the top. Same rows, same objects, printed once."""
    if not enabled() or not sections:
        return sections
    try:
        changes = []
        out = []
        for title, rows in sections:
            if title in ('Earlier', 'Date to confirm', 'To do'):
                out.append((title, rows))
                continue
            keep = []
            for kind, item in rows:
                if is_schedule_change(item, kind) and in_window(item, today):
                    changes.append((kind, item))
                else:
                    keep.append((kind, item))
            if keep:
                out.append((title, keep))
        if not changes:
            return sections

        def _key(pair):
            item = pair[1]
            day = _day(item) or today
            day = max(day, today)
            rank = clock_rank(item) if clock_rank else 0
            return (day, rank)

        changes.sort(key=_key)
        for _kind, item in changes:
            # Never shrink a change to a one-line glance.
            if item.get('_fit_mode') == 'compact':
                item['_fit_mode'] = 'full'
        return [(heading_for(len(changes)), changes)] + out
    except Exception as e:
        print(f'[schedule-change] pull to top skipped (non-fatal): {e}')
        return sections


def subject_lead(items: Iterable, today: date,
                 skip_today: bool = False) -> str:
    """The title of the soonest schedule change in the next week, or ''."""
    if not enabled():
        return ''
    try:
        best = None
        for item in items or []:
            if not is_schedule_change(item, 'event') or not in_window(item, today):
                continue
            day = max(_day(item) or today, today)
            # An evening letter is about tonight and tomorrow: an all-day
            # change for today has already happened.
            if (skip_today and day == today
                    and not str(item.get('time') or '').strip()):
                continue
            title = str(item.get('title') or '').strip()
            if not title:
                continue
            if best is None or day < best[0]:
                best = (day, title)
        return best[1] if best else ''
    except Exception as e:
        print(f'[schedule-change] subject lead skipped (non-fatal): {e}')
        return ''
