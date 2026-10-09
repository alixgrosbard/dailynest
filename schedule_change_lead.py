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

import json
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
    r"closed(?!-toe)|closure|day\s+off|(?:school|student)\s+holiday|"
    r"half[\s-]day|"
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
    r"professional\s+development|pd\s+days?|in-?service|staff\s+development|"
    r"parent[\s/&-]*(?:and\s+)?teacher\s+(?:conferences?|check-?\s?ins?)|"
    r"conference\s+day|"
    # A teacher / staff institute day: planned, but only with "no school"
    # or "day" beside it ("Madison County Institute (no school)", "Teacher
    # institute day"). A bare "Institute" names too many real places.
    r"(?:teachers?'?|staff|faculty)\s+institute(?:\s+day)?|institute\s+day|"
    r"institute\s*[(:\u2013\u2014-]?\s*(?:no\s+school|schools?\s+closed)|"
    r"no\s+school\s*[(:\u2013\u2014-]\s*(?:[\w']+\s+){0,3}institute\b|"
    r"conferences?\s*[(:\u2013\u2014-]\s*(?:no\s+school|schools?\s+closed)|"
    r"(?:school|student)\s+holiday|"
    # The title says the holiday IS why it is closed ("Little Acres:
    # Holiday - closed", "Donald Elementary: holiday (no school)").
    r"holidays?\s*[-:(\u2013\u2014]?\s*(?:no\s+(?:school|childcare|care|"
    r"classes?|camp)|(?:schools?\s+|(?:are\s+)?)closed)|"
    r"closed\s+for\s+(?:the\s+)?holiday)\b",
    re.I)

# An activity that is off ("no practice", "no Awana") is a change even on a
# holiday: the family planned to go.
_ACTIVITY_OFF_RE = re.compile(
    r"\bno\s+(?:\w+\s+)?(?:practice|game|lesson|lessons|session|sessions|"
    r"rehearsal|aftercare|after-?school|asp|pickup|pick-up|bus|hebrew|"
    r"sunday\s+school|awana)\b", re.I)

# An EXTRA or make-up class on a holiday is an activity the family signed
# up for, not a day off (Allison Grant, Oct 2026: "Momentum Sports: extra
# Indigenous Peoples Day class" was cancelled for low enrollment and was
# read as the holiday itself).
_EXTRA_ACTIVITY_RE = re.compile(
    r"\b(?:extra|bonus|make-?up)\s+(?:[\w'\u2019]+\s+){0,5}?"
    r"(?:class|classes|session|sessions|practice|practices|clinic|clinics|"
    r"lesson|lessons|camp)\b", re.I)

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
    r"flood\w*|power|a\s+water)|power\s+(?:outage|failure)|water\s+main|"
    # A stated cause, however it is phrased. Bare "weather" is not one
    # ("weather permitting"); a named hazard is.
    # "Closed today / tomorrow" alone is not a cause: a holiday notice says
    # it too ("School is closed today for Columbus Day").
    r"outages?|broke|broken|burst|leak\w*|boiler|no\s+heat|no\s+power|"
    r"no\s+water|snow\s*(?:day|storm|emergency)|heavy\s+snow|"
    r"(?:due\s+to|because\s+of)\s+(?:the\s+)?(?:snow|ice|storm)|"
    r"ice\s+storm|icy\s+(?:roads|conditions)|storms?|hurricane|"
    r"tornado|flood\w*|unsafe|hazard\w*|lockdown|threat|outbreak|"
    r"illness|closed\s+unexpectedly|until\s+further\s+notice|"
    # Not enough people signed up: someone called it off.
    r"(?:will\s+)?not\s+be\s+held|"
    r"not\s+enough\s+(?:participants|players|registrations|registrants|"
    r"sign-?ups|kids|students|enrollment)|"
    r"(?:low|insufficient)\s+(?:enrollment|registration|sign-?ups))\b", re.I)

_QUOTE_TABLE = {ord(c): "'" for c in "\u2018\u2019\u02bc\u2032\u00b4`"}
_QUOTE_TABLE.update({ord(c): '-' for c in '\u2010\u2011\u2012'})
_QUOTE_TABLE[0xa0] = ' '


def _plain(text) -> str:
    """Curly apostrophes, non-breaking hyphens and spaces read as the ASCII
    ones the patterns are written with. Classification input only; the row's
    own words are never changed."""
    return str(text or '').translate(_QUOTE_TABLE)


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


# An activity that is off BECAUSE of a holiday the row names (Alix
# 2026-10-09, asked about "PYA intramurals canceled Columbus Day weekend":
# "Planned, if it says holiday"). The holiday has to be the stated reason:
# "for / due to / because of / over / during" the holiday, the holiday in
# brackets, or "<holiday> weekend". A row whose subject IS the holiday
# ("Columbus Day parade canceled") is news, and so is any other stated cause
# (weather, low enrollment, postponed, moved) or an extra class held on the
# holiday.
_HOLIDAY_ALT = r"(?:%s|holidays?)" % _PLANNED_RE.pattern
_HOLIDAY_REASON_RE = re.compile(
    r"(?:\b(?:for|due\s+to|because\s+of|over|during|in\s+observance\s+of|"
    r"observing|in\s+honou?r\s+of)\s+(?:the\s+)?" + _HOLIDAY_ALT
    + r"|\(\s*(?:\w+\s+){0,2}?" + _HOLIDAY_ALT + r"[^)]*\))", re.I)
# "<holiday> weekend" is the reason only AFTER the off words ("intramurals
# canceled Columbus Day weekend"); before them it names the event ("Columbus
# Day Weekend Tournament canceled").
_HOLIDAY_WEEKEND_RE = re.compile(_HOLIDAY_ALT + r"\s+weekend\b", re.I)
_ACTIVITY_CANCEL_RE = re.compile(
    r"\b(?:cancell?ed|canceling|cancelling|called\s+off|not\s+meeting|"
    r"will\s+not\s+(?:meet|run|be\s+held|take\s+place)|"
    r"won'?t\s+(?:meet|run|be\s+held)|no\s+\w+)\b", re.I)
_OTHER_CAUSE_RE = re.compile(
    r"\b(?:postponed|rescheduled|moved|delayed|changed|new\s+(?:time|date|"
    r"day|location|place|venue)|unexpected|unplanned|emergency|weather|snow|"
    r"storms?|rain(?:ed|ing|out|s)?|thunder\w*|lightning|"
    r"(?:extreme\s+)?heat\s+(?:wave|advisory|index)|flood\w*|"
    r"ice\s+(?:storm|conditions)|icy|power|"
    r"outages?|water\s+main|boiler|no\s+heat|field\s+(?:conditions|closed)|"
    r"illness|sick|lockdown|threat|hazard\w*|unsafe|"
    r"not\s+enough|low\s+(?:enrollment|registration|turnout|sign-?ups)|"
    r"insufficient|(?:will\s+)?not\s+be\s+held\s+(?:due|because))\b", re.I)


def holiday_activity_off(item) -> bool:
    """An activity off because of a holiday the row itself names: planned,
    never news (Alix 2026-10-09)."""
    try:
        if not isinstance(item, dict):
            return False
        title = _plain(item.get('title'))
        desc = _plain(item.get('description'))
        if not title:
            return False
        if _EXTRA_ACTIVITY_RE.search(title):
            return False
        off_title = (_ACTIVITY_OFF_RE.search(title)
                     or _ACTIVITY_CANCEL_RE.search(title))
        off_desc = _DETAIL_RE.search(desc) and not _POLICY_RE.search(desc)
        if not off_title and not off_desc:
            return False
        text = title + ' . ' + desc
        reason = bool(_HOLIDAY_REASON_RE.search(text))
        if not reason and off_title:
            weekend = _HOLIDAY_WEEKEND_RE.search(title)
            reason = bool(weekend and weekend.start() >= off_title.end())
        if not reason and desc:
            reason = bool(_HOLIDAY_WEEKEND_RE.search(desc))
        if not reason:
            return False
        return not _OTHER_CAUSE_RE.search(text)
    except Exception:
        return False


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
        text = str(item.get(key) or '').strip().lower()
        # "Published school calendar" is our own stock detail; delivered
        # rows sometimes carry more after it ("Published school calendar;
        # no school.").
        if text == 'published school calendar' or re.match(
                r'published school calendar\b[;:,.]', text):
            return True
    return False


def is_planned_day_off(item, letter_rows=None) -> bool:
    """A school day off that was always on the schedule: a day from the
    published calendar or a named holiday / break / planning / conference
    day. Never news (Alix 2026-10-05). A row someone cancelled, moved or
    closed for weather or an emergency is not planned, and neither is an
    activity that is off.

    ``letter_rows`` (optional) are the other rows of the same letter. A
    BARE closure ("Wildwood Schoolmates closed", nothing else said) is
    planned when another row of that letter on the same day names the
    holiday or is the school's published calendar day: source evidence
    from the letter itself, never the date alone. Without ``letter_rows``
    the answer is the same as before."""
    try:
        if not isinstance(item, dict):
            return False
        if holiday_activity_off(item):
            return True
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
        # An extra class on the holiday is the family's activity, not the
        # school's day off.
        if _EXTRA_ACTIVITY_RE.search(title):
            return False
        if _PLANNED_RE.search(title):
            return True
        # The title is only a closure phrase ("Allen-Stevenson: no camp"):
        # planned only when the detail names the holiday. A date that merely
        # falls on a holiday proves nothing; a boiler can break on Columbus
        # Day, and an unexpected closure must still lead.
        if _CLOSURE_RE.search(title) and _PLANNED_RE.search(desc):
            return True
        if letter_rows and _bare_closure(item) and _letter_names_day_off(
                item, letter_rows):
            return True
        return False
    except Exception:
        return False


# Words that say nothing about WHY a day is off: dates, weekdays, filler.
_FILLER_WORDS = frozenset({
    'the', 'is', 'are', 'will', 'be', 'for', 'all', 'on', 'this', 'next',
    'day', 'today', 'tomorrow', 'and', 'observed', 'monday', 'tuesday',
    'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'mon', 'tue',
    'tues', 'wed', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun', 'january',
    'february', 'march', 'april', 'may', 'june', 'july', 'august',
    'september', 'october', 'november', 'december', 'jan', 'feb', 'mar',
    'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec',
    'holiday', 'holidays', 'observance'})
_WORD_RE = re.compile(r"[a-z][a-z'\-]*")


def _residual_words(text: str, pattern) -> list:
    """The words of ``text`` left once every ``pattern`` match and the
    filler are set aside."""
    rest = pattern.sub(' ', _plain(text).lower())
    return [w for w in _WORD_RE.findall(rest) if w.strip("'-")
            and w.strip("'-") not in _FILLER_WORDS]


def _bare_closure(item) -> bool:
    """The row says only that something is closed: a closure phrase plus at
    most the place's own name ("Wildwood Schoolmates closed", "School
    closed"), no clock time, no activity, and no detail beyond a short line
    that only restates the closure (`_quiet_detail`)."""
    title = _plain(item.get('title'))
    if not _CLOSURE_RE.search(title):
        return False
    if _ACTIVITY_OFF_RE.search(title) or _EXTRA_ACTIVITY_RE.search(title):
        return False
    if str(item.get('time') or '').strip():
        return False
    desc = _plain(item.get('description')).strip()
    if desc and not _quiet_detail(desc):
        return False
    return len(_residual_words(_after_prefix(title), _CLOSURE_RE)) <= 3


# A detail line that gives a reason, a clock, a reopening or an apology is
# saying WHY or HOW it is closed, so the row is not bare: the letter's other
# rows cannot speak for it.
_DETAIL_SAYS_WHY_RE = re.compile(
    r"\b(?:because|due|since|owing|result|reason|sorry|apolog\w*|notice|"
    r"until|reopen\w*|repair\w*|maintenance|construction|renovat\w*|"
    r"shortage|staff(?:ing)?|issue|problem|instead|last[\s-]minute|"
    r"inspection|cleaning|sanitiz\w*|gas|smoke|fire|pest|mold|"
    r"\d{1,2}(?::\d{2})?\s*[ap]\.?m\b|noon|early|late)\b", re.I)


def _quiet_detail(desc: str) -> bool:
    """A short detail that only restates the closure ("No Schoolmates that
    day during the October service period."): one sentence, under 20
    words, no reason, clock, reopening or apology. Stated unplanned causes
    were already ruled out by `is_planned_day_off`."""
    sentences = [x for x in re.split(r'[.!?;]+\s*', desc) if x.strip()]
    if len(sentences) > 1 or len(desc.split()) >= 20:
        return False
    return not _DETAIL_SAYS_WHY_RE.search(desc)


def _covers(row, day: date) -> bool:
    start = _day(row)
    if start is None:
        return False
    try:
        end = datetime.strptime(str(row.get('end_date') or '')[:10],
                                '%Y-%m-%d').date()
    except (TypeError, ValueError):
        end = start
    return start <= day <= max(start, end)


_PLACE_GENERIC = frozenset({
    'school', 'schools', 'closed', 'closure', 'closing', 'class', 'classes',
    'camp', 'day', 'days', 'no', 'the', 'for', 'and', 'of', 'in', 'at', 'off',
    'elementary', 'middle', 'high', 'academy', 'primary', 'junior', 'senior',
    'public', 'private', 'district', 'program', 'programs', 'care', 'break',
    'holiday', 'family', 'unknown', 'both',
    # Place words many organisations share: "Montgomery County Public
    # Schools" and "Montgomery County Rec Center" are two places.
    'county', 'city', 'town', 'township', 'village', 'borough', 'new',
    'north', 'south', 'east', 'west', 'upper', 'lower', 'side', 'saint',
    'st', 'center', 'centre'})
_NO_KID = frozenset({'', 'family', 'unknown', 'both', 'all', 'everyone',
                     'none', 'blank', 'kids'})
_TOKEN_RE = re.compile(r'[a-z0-9]+')


def _place_tokens(text) -> frozenset:
    """The words of a name that can tell one school from another: no
    filler, no generic school words, no one-letter or two-letter scraps.
    A number counts only with two digits ("267", not "5")."""
    out = set()
    for tok in _TOKEN_RE.findall(_plain(text).lower()):
        if tok in _PLACE_GENERIC or tok in _FILLER_WORDS:
            continue
        if any(ch.isdigit() for ch in tok):
            if len(tok) >= 2:
                out.add(tok)
        elif len(tok) >= 3:
            out.add(tok)
    return frozenset(out)


def _row_key(row) -> str:
    return str(row.get('_school_calendar_key')
               or row.get('school_calendar_key') or '').strip().lower()


def _row_kids(row, with_audience=False) -> frozenset:
    names = set()
    raw = str(row.get('child') or '')
    for part in re.split(r',|&|\+|/|\band\b', raw, flags=re.I):
        words = part.strip().lower().split()
        if words and words[0] not in _NO_KID:
            names.add(words[0])
    if with_audience:
        audience = row.get('_school_calendar_children')
        if not isinstance(audience, list):
            try:
                audience = json.loads(row.get('school_calendar_audience')
                                      or '[]')
            except (TypeError, ValueError):
                audience = []
        for name in audience if isinstance(audience, list) else ():
            words = str(name or '').strip().lower().split()
            if words and words[0] not in _NO_KID:
                names.add(words[0])
    return frozenset(names)


def _ordered_place_tokens(text) -> list:
    keep = _place_tokens(text)
    return [t for t in _TOKEN_RE.findall(_plain(text).lower()) if t in keep]


def _row_name(row) -> str:
    """The organisation a row names, as text: the words before the colon,
    else what is left of the title once the closure / holiday phrase is
    set aside, else (when the title names nothing) the row's location."""
    from row_hygiene import org_prefix
    title = _plain(row.get('title'))
    name = org_prefix(title) or _PLANNED_RE.sub(
        ' ', _CLOSURE_RE.sub(' ', title))
    if not _place_tokens(name):
        name = _plain(row.get('location'))
    return re.sub(r'\s+', ' ', name).strip()


def _key_of(name: str) -> str:
    try:
        from school_calendar import school_key
        return school_key(name) if _place_tokens(name) else ''
    except Exception:
        return ''


def _names_match(bare, other) -> bool:
    """The two rows name provably the SAME school or organisation. One
    shared word is never proof: "Brooklyn Friends" is not "Brooklyn Tech",
    "Saint Ann's" is not "Saint Paul's", "Rye Country Day" is not
    "Greenwich Country Day". Proof is the same name (or the same known
    alias, "ECFS" for "Ethical Culture Fieldston School"), a name of two
    distinctive words or more wholly inside the other, or one side's
    initials before the colon."""
    from row_hygiene import _same_org_proven
    name_a, name_b = _row_name(bare), _row_name(other)
    words_a, words_b = _place_tokens(name_a), _place_tokens(name_b)
    if not words_a or not words_b:
        return False
    nums_a = {w for w in words_a if any(c.isdigit() for c in w)}
    nums_b = {w for w in words_b if any(c.isdigit() for c in w)}
    if nums_a != nums_b:
        return False
    key_a, key_b = _key_of(name_a), _key_of(name_b)
    if key_a and key_a == key_b:
        return True
    if words_a == words_b:
        return True
    small, big = sorted((words_a, words_b), key=len)
    if len(small) >= 2 and small <= big:
        return True
    # A school's short name before the colon ("Wildwood: Fall break") is
    # the first word of its full name ("Wildwood Schoolmates closed"). One
    # word counts only there: written by itself as the organisation, and
    # leading the other name, never a word in the middle of it.
    from row_hygiene import org_prefix
    for row, name, other_name in ((bare, name_a, name_b),
                                  (other, name_b, name_a)):
        prefix = org_prefix(_plain(row.get('title')))
        lead = _ordered_place_tokens(prefix)
        if len(prefix.split()) == 1 and len(lead) == 1 and _ordered_place_tokens(other_name)[:1] == lead:
            return True
    return _same_org_proven(_plain(bare.get('title')),
                            _plain(other.get('title')))


def _same_place(bare, other) -> bool:
    """``other`` belongs to the same school or organisation as the bare
    closure ``bare``. A holiday row that names no school, no location and
    no shared kid proves nothing: another school in the same letter can
    be off while this one is closed for a real reason. Provable two ways:
    the same organisation (by name, alias or location, ``_names_match``);
    or the same kid's school day when the two rows do not name two
    different organisations."""
    key_a, key_b = _row_key(bare), _row_key(other)
    if (key_a and key_b and key_a != key_b
            and key_a not in key_b and key_b not in key_a):
        return False
    if _names_match(bare, other):
        return True
    named_a = bool(_place_tokens(_row_name(bare)))
    named_b = bool(_place_tokens(_row_name(other)))
    if named_a and named_b:
        # Two named organisations that are not provably one.
        return False
    shared = _row_kids(bare) & _row_kids(other, with_audience=True)
    return bool(shared)


def _letter_names_day_off(item, letter_rows) -> bool:
    """Another row of the same letter, on the same day, is itself a planned
    day off that says so, AND it is the same school or organisation as
    ``item`` (same name, same location, or the same kid's school day). A
    holiday at a different school proves nothing."""
    day = _day(item)
    if day is None:
        return False
    for other in letter_rows or ():
        if isinstance(other, tuple) and len(other) == 2:
            other = other[1]
        if not isinstance(other, dict) or other is item:
            continue
        if not _covers(other, day):
            continue
        if not is_planned_day_off(other):
            continue
        if not _same_place(item, other):
            continue
        title = _plain(other.get('title'))
        if _published_calendar_row(other) and (
                is_closure(other) or _PLANNED_RE.search(title)):
            return True
        if is_closure(other):
            return True
        # The row is the holiday itself ("Indigenous Peoples' Day"), not
        # a parade or a class that happens on it.
        if (_PLANNED_RE.search(title)
                and not _residual_words(_after_prefix(title),
                                        _PLANNED_RE)):
            return True
    return False


def is_planned_day_off_subject(item, letter_rows=None) -> bool:
    """True when the row is a planned day OFF (a closure, a break, or the
    holiday itself) and so should not be the letter's subject while any
    other row could be (2026-10-09: six of twelve letters led with "Packer:
    No school (PD Day)", "Bright Horizons: closed for Columbus/Indigenous
    People's Day" and the like). An event that merely happens on a holiday
    ("Columbus Day parade") is not a day off and stays eligible."""
    try:
        if not isinstance(item, dict):
            return False
        if not is_planned_day_off(item, letter_rows):
            return False
        if holiday_activity_off(item):
            return True
        if is_closure(item):
            return True
        if _published_calendar_row(item) and str(
                item.get('_school_calendar_kind') or '') in _CLOSURE_KINDS:
            return True
        title = _plain(item.get('title'))
        return bool(_PLANNED_RE.search(title)) and not _residual_words(
            _after_prefix(title), _PLANNED_RE)
    except Exception:
        return False


def _after_prefix(title: str) -> str:
    head, sep, tail = (title or '').partition(':')
    if sep and tail.strip() and len(head) <= 60:
        return tail.strip()
    return (title or '').strip()


def is_schedule_change(item, kind: str = 'event', letter_rows=None) -> bool:
    """True when this event row's own words say it was canceled, moved or
    changed. To-dos never count: a to-do is something to do, and the change
    it reacts to is its own row. ``letter_rows``: the letter's other rows,
    read only by `is_planned_day_off`."""
    if kind != 'event' or not isinstance(item, dict):
        return False
    try:
        if holiday_activity_off(item):
            return False
        for key in ('status', '_state_status'):
            if str(item.get(key) or '').strip().lower() in _STATUS_CHANGED:
                return True
        title = str(item.get('title') or '').strip()
        if not title:
            return False
        if _POLICY_RE.search(title):
            return False
        if is_planned_day_off(item, letter_rows):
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
        letter_rows = [item for _title, rows in sections
                       for kind, item in rows if kind == 'event']
        for title, rows in sections:
            if title in ('Earlier', 'Date to confirm', 'Also mentioned',
                         'To do'):
                out.append((title, rows))
                continue
            keep = []
            for kind, item in rows:
                lead = (is_schedule_change(item, kind, letter_rows)
                        and in_window(item, today))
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
            if (not is_schedule_change(item, 'event', items)
                    or not in_window(item, today)):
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
