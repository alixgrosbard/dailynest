"""The one thing + receipt line (2026-08-21).

Worth-$240 bets 1 and 2. Digest 2.0 only. Default OFF. The letter's
hero stays "Your daily briefing." Code picks the sentence from rows
that will actually render — never from a model guess.

  ONE_THING_ENABLED  — one grounded sentence under the hero.
  RECEIPT_LINE_ENABLED — "We read N emails. M need you." on busy and
                         quiet days (the quiet-only proof line already
                         exists; this is the busy-day version).

Allowlist is Alix + three friendlies (Jordan, Becky, Lauren). Env
ONE_THING_ACCOUNTS / RECEIPT_LINE_ACCOUNTS may only NARROW.

Sunset: retire once ON two clean test weeks on the allowlist with no
wrong "one thing" (a form due today beaten by a watch-for, or a quiet
sentence over a today deadline — Betty class). Then widen off the
frozenset, then make this the 2.0 opener. Flags stay independent so
the receipt can go wider while the one thing stays on the test list.
"""
import os
import re
from datetime import datetime

_WEEKDAYS = (
    'Monday', 'Tuesday', 'Wednesday', 'Thursday',
    'Friday', 'Saturday', 'Sunday',
)
_MONTHS = (
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
)

TEST_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
    'lcfreeman@gmail.com',
})

TITLE_CAP = 90

_PREP_RE = re.compile(
    r'(?i)\b('
    r'theme|pajama|picture day|spirit|costume|jersey|'
    r'bring|pack|wear|dress|'
    r'early (?:dismissal|pickup|release)|half[\s-]?day|late start|'
    r'permission|form due|rsvp'
    r')\b'
)

_WATCH_RE = re.compile(
    r'(?i)^(watch for|look for|look out|keep an eye)\b'
)

_URGENCY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def _truthy(val):
    return (str(val or '').strip().lower() in ('1', 'true', 'yes', 'on'))


def _norm_email(email):
    return (email or '').strip().lower()


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def one_thing_enabled():
    return _truthy(os.environ.get('ONE_THING_ENABLED'))


def receipt_line_enabled():
    return _truthy(os.environ.get('RECEIPT_LINE_ENABLED'))


def one_thing_enabled_for(email):
    if not one_thing_enabled():
        return False
    return _norm_email(email) in _narrow_allowlist(
        TEST_ALLOWLIST, 'ONE_THING_ACCOUNTS')


def receipt_line_enabled_for(email):
    if not receipt_line_enabled():
        return False
    return _norm_email(email) in _narrow_allowlist(
        TEST_ALLOWLIST, 'RECEIPT_LINE_ACCOUNTS')


def _item_date(item, key):
    return (item.get(key) or '')[:10]


def item_title(item):
    for key in ('task', 'title', 'change'):
        val = (item.get(key) or '').strip()
        if val:
            return val
    return ''


def shorten_title(title, cap=TITLE_CAP):
    """Word-boundary cut. A cut title looks cut (trailing ...)."""
    t = re.sub(r'\s+', ' ', (title or '').strip())
    t = t.rstrip('.')
    if not t:
        return ''
    if len(t) <= cap:
        return t
    cut = t[:cap].rsplit(' ', 1)[0].rstrip(' ,;:')
    if len(cut) < 12:
        cut = t[:cap].rstrip()
    return cut.rstrip('.') + '...'


def _is_watch(title):
    return bool(_WATCH_RE.match(title or ''))


def _is_prep(title):
    return bool(_PREP_RE.search(title or ''))


def _action_sort_key(item):
    title = item_title(item)
    urg = (item.get('urgency') or '').strip().lower()
    return (
        1 if _is_watch(title) else 0,
        _URGENCY_RANK.get(urg, 3),
        len(title),
    )


def pick_one_thing(actions=None, this_week=None, schedule_changes=None,
                   coming_up=None, today_iso=''):
    """Return {title, date, today} from rows that will render, or None.

    Never invents a row. Prefers a today action (Betty: money due today
    always wins). Quiet days name the next real dated thing.
    """
    today = (today_iso or '')[:10]
    if not today:
        return None

    def titled(items, date_key):
        out = []
        for it in items or []:
            title = item_title(it)
            if not title:
                continue
            out.append({
                'title': title,
                'date': _item_date(it, date_key),
                'urgency': it.get('urgency'),
                '_raw': it,
            })
        return out

    today_actions = [a for a in titled(actions, 'deadline')
                     if a['date'] == today]
    if today_actions:
        today_actions.sort(key=_action_sort_key)
        pick = today_actions[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    today_changes = [s for s in titled(schedule_changes, 'date')
                     if s['date'] == today]
    if today_changes:
        pick = today_changes[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    today_events = [e for e in titled(this_week, 'date') if e['date'] == today]
    prep = [e for e in today_events if _is_prep(e['title'])]
    if prep:
        return {'title': prep[0]['title'], 'date': today, 'today': True}
    if today_events:
        return {'title': today_events[0]['title'], 'date': today, 'today': True}

    tomorrow_actions = []
    for a in titled(actions, 'deadline'):
        if a['date'] > today:
            tomorrow_actions.append(a)
    tomorrow_actions.sort(key=lambda a: (a['date'], _action_sort_key(a)))
    if tomorrow_actions:
        pick = tomorrow_actions[0]
        return {'title': pick['title'], 'date': pick['date'], 'today': False}

    later = []
    for e in titled(this_week, 'date') + titled(coming_up, 'date'):
        if e['date'] > today:
            later.append(e)
    later.sort(key=lambda e: e['date'])
    if later:
        pick = later[0]
        return {'title': pick['title'], 'date': pick['date'], 'today': False}
    return None


def _parse_iso(iso):
    try:
        return datetime.strptime((iso or '')[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def coming_when(today_iso, date_iso):
    """Name a future day the way a person would. Tomorrow stays
    tomorrow. This week is the weekday. Farther out is the date, so
    'Saturday' never means next week."""
    today = _parse_iso(today_iso)
    day = _parse_iso(date_iso)
    if not today or not day or day <= today:
        return None
    delta = (day - today).days
    if delta == 1:
        return 'tomorrow'
    if delta <= 6:
        return _WEEKDAYS[day.weekday()]
    return f'{_MONTHS[day.month - 1]} {day.day}'


def one_thing_sentence(actions=None, this_week=None, schedule_changes=None,
                       coming_up=None, today_iso=''):
    """Plain customer sentence, or None. No em-dashes. No quiet claim
    over a today row (by construction: today rows use the first template).
    A morning with nothing due still gets THE one thing, pointed at the
    next real day. We never pad with 'nothing needs you'."""
    pick = pick_one_thing(
        actions=actions, this_week=this_week,
        schedule_changes=schedule_changes, coming_up=coming_up,
        today_iso=today_iso)
    if not pick:
        return None
    title = shorten_title(pick['title'])
    if not title:
        return None
    if pick.get('today'):
        return f'If you only do one thing today: {title}.'
    when = coming_when(today_iso, pick.get('date'))
    if when == 'tomorrow':
        return f"Tomorrow's one thing: {title}."
    if when in _WEEKDAYS:
        return f"{when}'s one thing: {title}."
    if when:
        return f'The one thing coming: {title}, {when}.'
    return f'The one thing coming: {title}.'


def receipt_sentence(email_count, need_you_count):
    """Plain customer sentence, or None when we cannot be honest.

    N is emails the 2.0 engine actually read. M is visible to-dos
    (the Need-you list). Zero emails → omit (do not invent a count).
    Quiet days: count only, no stacked "nothing needs you."
    """
    try:
        n = int(email_count or 0)
    except (TypeError, ValueError):
        n = 0
    try:
        m = int(need_you_count or 0)
    except (TypeError, ValueError):
        m = 0
    if n <= 0:
        return None
    emails = 'email' if n == 1 else 'emails'
    if m <= 0:
        return f'We read {n} {emails}.'
    need = 'needs you' if m == 1 else 'need you'
    return f'We read {n} {emails}. {m} {need}.'
