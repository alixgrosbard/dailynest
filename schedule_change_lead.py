"""A cancellation or schedule change leads the letter (2026-10-01).

Jen Himmel, replying to her Oct 1 letter: "I missed the update on Ari not
having after school. Anything canceled or changes in schedule need to be
the subject line of the daily email and most important thing in the
briefing." The row ("Horace Mann: no Thursday ASP") was in that letter,
second under Today, while the subject led with a health form and the inbox
preview led with a class that WAS happening.

Rule: an event in the next week whose own words say it is canceled, moved,
postponed, not meeting, closed, or at a new time or place is a schedule
change, and so is an UNPLANNED school closure (weather, emergency, "closed
due to"). A PLANNED school day off is not a change and never leads
(Alix 2026-10-05: "You flagged Indigenous Peoples' Day school off as a
change but it's always been on the schedule"): a day from the school's
published calendar, or a named holiday, break, planning or conference day
(`is_planned_day_off`). Every change row moves into a "Schedule change"
section at the very top of the letter (soonest first; each row still shows
its own day), and the soonest one is the subject. Nothing is hidden, added
or reworded: the same row prints once, just first.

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

# A school day off. Planned ones (published calendar, named holiday or
# break) never lead (Alix 2026-10-05); this shape still decides what counts
# as a closure for break de-duplication and for an UNPLANNED closure ("School
# closed for snow"). A camp, party or concert that merely happens during a
# break is not the break.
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

# A day the school planned. Named holidays, breaks and structure days: the
# parent has had these on the calendar since August.
_PLANNED_RE = re.compile(
    r"\b(?:(?:indigenous\s+peoples?'?s?|columbus)"
    r"(?:\s*[/&-]\s*(?:indigenous\s+peoples?'?s?|columbus))?\s+day|"
    r"italian\s+heritage\s+day|yom\s+kippur|rosh\s+hashanah|sukkot|"
    r"simchat\s+torah|shemini\s+atzeret|passover|diwali|eid(?:\s+al-\w+)?|"
    r"good\s+friday|easter|thanksgiving|veterans'?\s+day|election\s+day|"
    r"labor\s+day|memorial\s+day|juneteenth|lunar\s+new\s+year|"
    r"martin\s+luther\s+king|mlk|presidents'?\s+day|christmas|"
    r"(?:fall|winter|spring|mid-?winter|february|october|november|april|"
    r"thanksgiving|holiday|teacher|presidents'?|mea|summer)\s+"
    r"(?:break|recess)|fall\s+weekend|long\s+weekend|"
    r"teacher\s+(?:planning|work\s*day|in-?service)|faculty\s+work|"
    r"professional\s+development|in-?service|staff\s+development|"
    r"parent[\s/&-]*(?:and\s+)?teacher\s+conferences?|conference\s+day|"
    r"conferences?\s*[(:\u2013\u2014-]\s*(?:no\s+school|schools?\s+closed)|"
    r"holidays?\s*[-:\u2013\u2014]?\s*(?:no\s+school|schools?\s+(?:are\s+)?closed))\b",
    re.I)

# An activity that is off ("no practice", "no Awana") is a change even on a
# holiday: the family planned to go.
_ACTIVITY_OFF_RE = re.compile(
    r"\bno\s+(?:\w+\s+)?(?:practice|game|lesson|lessons|session|sessions|"
    r"rehearsal|aftercare|after-?school|asp|pickup|pick-up|bus|hebrew|"
    r"sunday\s+school|awana)\b", re.I)

# Words that make a day off news again: someone changed it, or it was not
# on the calendar (weather, an emergency).
_UNPLANNED_RE = re.compile(
    r"\b(?:cancell?(?:ed|ation|ations)|canceling|cancelling|called\s+off|"
    r"postponed|rescheduled|moved|delayed|changed|new\s+(?:time|date|day|"
    r"location|place|venue)|unexpected|unplanned|emergency|weather|snow|"
    r"storm|flood\w*|ice|power\s+(?:outage|failure)|outage|water\s+main|"
    r"boiler|no\s+heat|closed\s+due\s+to(?!\s+(?:the\s+)?(?:holiday|"
    r"observance))|due\s+to\s+(?:the\s+)?(?:weather|snow|storm|an?\s+"
    r"emergency|flood\w*|power|a\s+water))\b", re.I)

# The description is looser prose than the title, so a bare weather noun in
# it ("weather permitting", "ice cream") does not turn a named holiday into
# news. Only a stated change, or a stated unplanned cause, does.
_DESC_UNPLANNED_RE = re.compile(
    r"\b(?:cancell?(?:ed|ation|ations)|canceling|cancelling|called\s+off|"
    r"postponed|rescheduled|moved|delayed|changed|new\s+(?:time|date|day|"
    r"location|place|venue)|unexpected|unplanned|emergency|"
    r"closed\s+due\s+to(?!\s+(?:the\s+)?(?:holiday|observance))|"
    r"due\s+to\s+(?:the\s+)?(?:weather|snow|storm|an?\s+emergency|"
    r"flood\w*|power|a\s+water)|power\s+(?:outage|failure)|water\s+main)"
    r"\b", re.I)

_QUOTE_TABLE = {ord(c): "'" for c in "\u2018\u2019\u02bc\u2032\u00b4`"}
_QUOTE_TABLE.update({ord(c): '-' for c in '\u2010\u2011\u2012'})
_QUOTE_TABLE[0xa0] = ' '


def _plain(text) -> str:
    """Curly apostrophes, non-breaking hyphens and spaces read as the ASCII
    ones the patterns are written with. Classification input only; the row's
    own words are never changed."""
    return str(text or '').translate(_QUOTE_TABLE)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7
                             + 7 * (n - 1))


def _is_named_holiday_date(day: date) -> bool:
    """A school-holiday date the calendar fixes by rule (second Monday of
    October is Indigenous Peoples' / Columbus Day, and so on). A closure
    phrase on one of these days is the holiday, even when the row never
    says the holiday's name ("Allen-Stevenson: no camp")."""
    y = day.year
    thanksgiving = _nth_weekday(y, 11, 3, 4)
    last_monday_may = _nth_weekday(y, 5, 0, 1)
    while (last_monday_may + timedelta(days=7)).month == 5:
        last_monday_may += timedelta(days=7)
    return day in {
        _nth_weekday(y, 9, 0, 1), _nth_weekday(y, 10, 0, 2),
        _nth_weekday(y, 1, 0, 3), _nth_weekday(y, 2, 0, 3),
        last_monday_may, thanksgiving, thanksgiving + timedelta(days=1),
        date(y, 11, 11), date(y, 6, 19), date(y, 12, 24),
        date(y, 12, 25), date(y, 1, 1)}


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


def _published_calendar_row(item) -> bool:
    """The row is a day off the school itself published. Markers: the
    calendar merge's `_school_calendar` / source 'school_calendar' /
    `_school_calendar_kind` (school_calendar.py), and the stock "Published
    school calendar" detail or subject that survives in delivered HTML."""
    if item.get('_school_calendar'):
        return True
    if str(item.get('source') or '').strip().lower() == 'school_calendar':
        return True
    if str(item.get('_school_calendar_kind') or '') in _CLOSURE_KINDS:
        return True
    for key in ('description', 'source_subject'):
        if str(item.get(key) or '').strip().lower() == 'published school calendar':
            return True
    return False


def is_planned_day_off(item) -> bool:
    """A school day off that was always on the schedule: a day from the
    published calendar or a named holiday / break / planning / conference
    day. Never news (Alix 2026-10-05). A row someone cancelled, moved or
    closed for weather or an emergency is not planned, and neither is an
    activity that is off."""
    try:
        if not isinstance(item, dict):
            return False
        for key in ('status', '_state_status'):
            if str(item.get(key) or '').strip().lower() in _STATUS_CHANGED:
                return False
        title = _plain(item.get('title'))
        desc = _plain(item.get('description'))
        if _UNPLANNED_RE.search(title) or _DESC_UNPLANNED_RE.search(desc):
            return False
        if _published_calendar_row(item):
            return True
        if _ACTIVITY_OFF_RE.search(title):
            return False
        if _PLANNED_RE.search(title):
            return True
        # The title is only a closure phrase ("Allen-Stevenson: no camp"):
        # the holiday is named in the detail, or it is the holiday's date.
        if _CLOSURE_RE.search(title):
            if _PLANNED_RE.search(desc):
                return True
            day = _day(item)
            if day is not None and _is_named_holiday_date(day):
                return True
        return False
    except Exception:
        return False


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
        if is_planned_day_off(item):
            return False
        detail = str(item.get('description') or '')
        if _TITLE_RE.search(title):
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
    """Today through the next week. A change already past is not news, and
    neither is one already under way: a two-week break leads in the week
    before it and on its first day, then keeps its own spot (Alix
    2026-10-02: "everyday for 2 weeks, the digest will have the subject
    line that there's no school tomorrow")."""
    day = _day(item)
    if day is None or day < today:
        return False
    return day <= today + timedelta(days=NEAR_DAYS)


def is_closure(item) -> bool:
    """A school day off: a closure, a break, no school, a half day."""
    try:
        if str(item.get('_school_calendar_kind') or '') in _CLOSURE_KINDS:
            return True
        return bool(_CLOSURE_RE.search(str(item.get('title') or '')))
    except Exception:
        return False


_TOPIC_STRIP_RE = re.compile(r"[^a-z ]+")
_TOPIC_NOISE = frozenset({
    'day', 'days', 'the', 'of', 'a', 'and', 'for', 'no', 'school', 'closed',
    'jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'sept',
    'oct', 'nov', 'dec', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun',
    'through', 'thru', 'to'})


def _closure_topic(item) -> str:
    """The words that name a break, dates and filler set aside, so a
    break written as one row per day is recognised as the same break."""
    words = _TOPIC_STRIP_RE.sub(' ', _after_prefix(
        str(item.get('title') or '')).lower()).split()
    return ' '.join(w for w in words if w not in _TOPIC_NOISE)


def heading_for(n: int) -> str:
    return HEADING if n == 1 else HEADING_PLURAL


def is_heading(title: str) -> bool:
    return title in (HEADING, HEADING_PLURAL)


def past_break_topics(items: Iterable, today: date) -> set:
    """Breaks already under way: a day-off row dated before today. Read off
    the writer's rows before render drops past days, so a break written as
    one row per day still leads only on its first day."""
    topics = set()
    try:
        for item in items or []:
            if not isinstance(item, dict):
                continue
            day = _day(item)
            if day is not None and day < today and is_closure(item):
                topics.add(_closure_topic(item))
    except Exception:
        pass
    topics.discard('')
    return topics


def pull_to_top(sections: List[Tuple[str, list]], today: date,
                clock_rank=None, past_topics=None) -> List[Tuple[str, list]]:
    """Move every schedule-change row of the next week out of its day group
    into one section at the top. Same rows, same objects, printed once."""
    if not enabled() or not sections:
        return sections
    try:
        changes = []
        out = []
        # A break already showing as an earlier day, or written once per
        # day, leads only on its first day (one row per break, not one a
        # day for two weeks).
        seen_breaks = set(past_topics or ()) | {
            _closure_topic(item)
            for title, rows in sections if title == 'Earlier'
            for kind, item in rows
            if kind == 'event' and is_closure(item)}
        seen_breaks.discard('')
        for title, rows in sections:
            if title in ('Earlier', 'Date to confirm', 'Also mentioned',
                         'To do'):
                out.append((title, rows))
                continue
            keep = []
            for kind, item in rows:
                lead = is_schedule_change(item, kind) and in_window(item, today)
                if lead and is_closure(item):
                    topic = _closure_topic(item)
                    if topic and topic in seen_breaks:
                        lead = False
                    elif topic:
                        seen_breaks.add(topic)
                if lead:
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
                 skip_today: bool = False, past_topics=None) -> str:
    """The title of the soonest schedule change in the next week, or ''."""
    if not enabled():
        return ''
    try:
        best = None
        items = list(items or [])
        # Same rule as the section: a break already under way never leads.
        seen_breaks = past_break_topics(items, today) | set(past_topics or ())
        for item in items:
            if not is_schedule_change(item, 'event') or not in_window(item, today):
                continue
            if is_closure(item) and _closure_topic(item) in seen_breaks:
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
