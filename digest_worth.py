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

# Newsletter wrappers are not a thing to do. Anchor: Alix 2026-08-21
# "If you only do one thing today: Your Day Ahead 08/21/2026."
_SHELL_RE = re.compile(
    r'(?i)('
    r'\byour day ahead\b|'
    r'^day ahead\b|'
    r'\bdaily briefing\b|'
    r"^this week'?s\b|"
    r'^weekly (update|news|newsletter|roundup|digest)\b'
    r')'
)
_DATE_TOKEN_RE = re.compile(
    r'(?i)\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b'
    r'|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+'
    r'\d{1,2}(?:,?\s+\d{4})?\b'
)

# The letter arguing with itself is not a parent to-do. Anchor: Alix
# 2026-08-21 — "why would I need to confirm camp is in session on
# the last day of camp?"
_CONFUSED_RE = re.compile(
    r'(?i)('
    r'confirm whether|'
    r'\bis in session\b|'
    r'session[\s-]+vs[\s-]+closed|'
    r'given conflicting'
    r')'
)

_URGENCY_RANK = {'high': 0, 'medium': 1, 'low': 2}

# What actually matters (founder 2026-08-21: never crown something
# clearly unimportant). Money, health, and overdue/deadline rows
# outrank generic firm actions, which outrank everything else.
# Ambient rows (monitor / consider / playdates) rank last and are
# picked only when nothing firmer exists anywhere.
_MONEY_HEALTH_DUE_RE = re.compile(
    r'(?i)\b('
    r'pay|fee|fees|tip|refund|invoice|balance|deposit|'
    r'medication|immunization|immunisation|vaccine|health form|'
    r'physical(?:s)?|allergy|epipen|medical|'
    r'overdue|due|deadline|expires?|closes?|last (?:chance|day to)|'
    r'cancel (?:before|by)'
    r')\b|\$\d'
)
_FIRM_VERB_RE = re.compile(
    r'(?i)^(please\s+)?('
    r'sign|submit|upload|rsvp|register|return|complete|reply|'
    r'send|confirm|book|order|buy|pack|bring|pay|tip|schedule|'
    r'cancel|renew|fill'
    r')\b'
)
_AMBIENT_RE = re.compile(
    r'(?i)(^(monitor|consider|explore|look into|research|review|'
    r'think about|browse|keep an eye|check out)\b'
    r'|\bplaydate\b)'
)


def importance_tier(title):
    """0 = money/health/overdue, 1 = firm action, 2 = other,
    3 = ambient (never the one thing while anything firmer exists)."""
    t = (title or '').strip()
    if not t:
        return 3
    if _AMBIENT_RE.search(t):
        return 3
    if _MONEY_HEALTH_DUE_RE.search(t):
        return 0
    if _FIRM_VERB_RE.match(t):
        return 1
    return 2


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


def _action_date(item):
    """2.0 to-dos use deadline; some rows only stamp date."""
    return _item_date(item, 'deadline') or _item_date(item, 'date')


def is_shell_title(title):
    """True when the title is a newsletter wrapper, not a thing to do."""
    t = re.sub(r'\s+', ' ', (title or '').strip())
    if not t:
        return True
    if _SHELL_RE.search(t):
        return True
    leftover = _DATE_TOKEN_RE.sub('', t).strip(' ·.-–,')
    return len(leftover) < 6


def is_confused_title(title):
    """True when the row is the model settling its own conflict."""
    t = re.sub(r'\s+', ' ', (title or '').strip())
    return bool(t) and bool(_CONFUSED_RE.search(t))


def salvage_confused_title(title):
    """Keep the real half of a partly-confused row.

    Alix 2026-08-21: "Confirm Camp Ramapo is in session today and tip
    camp staff" — the confirm half is the letter arguing with itself,
    the tip half is a real parent action worth keeping. Returns the
    title unchanged when nothing is confused, the surviving clause(s)
    when some are, '' when every clause is confused (skip the row).
    Only ever REMOVES words that were in the row — never invents."""
    t = re.sub(r'\s+', ' ', (title or '').strip())
    if not t:
        return ''
    if not _CONFUSED_RE.search(t):
        return t
    parts = re.split(r'(?i)\s+and\s+|,\s*', t)
    keep = []
    for p in parts:
        p = p.strip(' .;:')
        if not p or _CONFUSED_RE.search(p) or is_shell_title(p):
            continue
        keep.append(p)
    if not keep:
        return ''
    out = ' and '.join(keep)
    return out[0].upper() + out[1:]


# A title that trails off mid-thought sounds silly in a headline slot.
# Anchor: a real Friday row ended "...given conflicting". Dangling
# connectors and half-sentences are rejected — the picker moves on to
# the next row, and if nothing clean remains the line says nothing.
_DANGLING_TAIL_RE = re.compile(
    r'(?i)[,;:]$|\b('
    r'and|or|but|the|a|an|to|for|with|of|at|by|from|about|'
    r'given|whether|if|before|after|until|unless|because|so that'
    r')$'
)


def reads_clean(title):
    """True when a title can stand alone under the hero without
    sounding broken. Deterministic; errs toward rejecting."""
    t = re.sub(r'\s+', ' ', (title or '').strip()).rstrip('.')
    if len(t) < 4:
        return False
    if not re.search(r'[a-zA-Z]{3}', t):
        return False
    if _DANGLING_TAIL_RE.search(t):
        return False
    if t.count('(') != t.count(')') or t.count('"') % 2:
        return False
    return True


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
        importance_tier(title),
        _URGENCY_RANK.get(urg, 3),
        len(title),
    )


def _actions_pool(actions, events):
    """Visible to-dos, including ones already nested under an event."""
    pool = []
    seen = set()
    for a in list(actions or []):
        if not a:
            continue
        pool.append(a)
        seen.add(id(a))
    for e in events or []:
        for a in (e.get('_attached_actions') or []):
            if not a or id(a) in seen:
                continue
            seen.add(id(a))
            if _action_date(a):
                pool.append(a)
            else:
                copied = dict(a)
                copied['deadline'] = _item_date(e, 'date')
                pool.append(copied)
    return pool


def pick_one_thing(actions=None, this_week=None, schedule_changes=None,
                   coming_up=None, today_iso=''):
    """Return {title, date, today} from rows that will render, or None.

    Never invents a row. Prefers a today action (Betty: money due today
    always wins). Quiet days name the next real dated thing.
    Newsletter wrappers (Your Day Ahead) are not a thing to do.
    """
    today = (today_iso or '')[:10]
    if not today:
        return None

    actions = _actions_pool(actions, this_week)

    def titled(items, date_key, date_fn=None):
        out = []
        for it in items or []:
            # CHECK_UNCERTAIN_CLASS (oneshot_digest): a row the second
            # reader could not place stays in the letter but may not be
            # the opening line either — same rule as the subject
            # pickers. Marker only exists when that flag was on at
            # check time, so absence is the OFF state.
            if isinstance(it, dict) and it.get('_check_uncertain'):
                continue
            title = item_title(it)
            if not title or is_shell_title(title):
                continue
            title = salvage_confused_title(title)
            if not title or not reads_clean(title):
                continue
            try:
                from oneshot_digest import _adult_errand_hit
                if _adult_errand_hit(title):
                    continue
            except Exception:
                pass
            try:
                from subject_voice import should_use_neutral_subject
                if should_use_neutral_subject(title, it):
                    continue
            except Exception:
                pass
            if date_fn:
                date = date_fn(it)
            else:
                date = _item_date(it, date_key)
            out.append({
                'title': title,
                'date': date,
                'urgency': it.get('urgency'),
                '_raw': it,
            })
        return out

    all_actions = titled(actions, 'deadline', _action_date)
    today_events_all = [e for e in titled(this_week, 'date')
                        if e['date'] == today]

    # An undated urgent to-do that is ABOUT a today event is due today.
    # Anchor (Frances 2026-08-16): "Pick up auction winnings" matched a
    # today event whose window closed that afternoon, but as an undated
    # row it lost to "Book hotel." Token overlap with a today event
    # promotes it to the top rung.
    _tok_stop = {'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of',
                 'in', 'is', 'on', 'at', 'up', 'by', 'this', 'that'}

    def _sig(text):
        return set(re.findall(r'[a-z0-9]+', (text or '').lower())) - _tok_stop

    today_event_tokens = [_sig(e['title']) for e in today_events_all]
    for act in all_actions:
        if act['date']:
            continue
        if (act.get('urgency') or '').strip().lower() != 'high':
            continue
        aw = _sig(act['title'])
        for ew in today_event_tokens:
            if len(aw & ew) >= 2:
                act['date'] = today
                break

    today_actions = [a for a in all_actions if a['date'] == today]
    if today_actions:
        today_actions.sort(key=_action_sort_key)
        pick = today_actions[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    today_changes = [s for s in titled(schedule_changes, 'date')
                     if s['date'] == today]
    if today_changes:
        pick = today_changes[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    today_events = today_events_all
    prep = [e for e in today_events if _is_prep(e['title'])]
    if prep:
        return {'title': prep[0]['title'], 'date': today, 'today': True}

    # Undated Need-you rows. They lost to Your Day Ahead on Alix's
    # 2026-08-21 letter because the picker only looked at deadline.
    # An URGENT undated to-do beats a plain today event (founder:
    # "Tip camp staff" is the one thing on last day of camp, not the
    # last-day event itself — the event still leads the Today card).
    # A prep event still wins (Green Out morning says wear green).
    undated_actions = [a for a in titled(actions, 'deadline', _action_date)
                       if not a['date']]
    undated_actions.sort(key=_action_sort_key)
    urgent_undated = [
        a for a in undated_actions
        if (a.get('urgency') or '').strip().lower() == 'high'
        and not _is_watch(a['title'])
        and importance_tier(a['title']) < 3
    ]
    if urgent_undated:
        pick = urgent_undated[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    if today_events:
        return {'title': today_events[0]['title'], 'date': today, 'today': True}

    if undated_actions:
        pick = undated_actions[0]
        return {'title': pick['title'], 'date': today, 'today': True}

    tomorrow_actions = []
    for a in titled(actions, 'deadline', _action_date):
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


def strip_relative_day_tail(title):
    """A today sentence must not carry the row's own 'tomorrow or
    Monday' scheduling tail ('One thing today: Pick up auction
    winnings ... tomorrow (2-5 PM) or Monday'). Removal-only: drop
    parentheticals, then cut a trailing relative-day phrase. Keeps
    the original title whenever the trimmed version reads broken."""
    t = re.sub(r'\s*\([^)]*\)', '', title or '').strip()
    t = re.sub(r'\s+', ' ', t)
    cut = re.split(
        r'(?i)\s+(?:by\s+)?(?:tomorrow|today|tonight|this\s+\w+day|'
        r'on\s+(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b',
        t, maxsplit=1)[0].strip(' ,;:-')
    if len(cut) >= 12 and reads_clean(cut):
        return cut
    if len(t) >= 12 and reads_clean(t):
        return t
    return (title or '').strip()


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
    next real day. We never pad with 'nothing needs you'.

    Founder 2026-08-21: 'why do we have to start with one thing to do
    today' — we don't. The old 35-char preamble ('If you only do one
    thing today:') buried the part she cares about. Lead with the
    thing; keep just enough frame ('One thing') to carry the claim
    that we prioritized for her."""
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
        title = shorten_title(strip_relative_day_tail(title))
        if not title:
            return None
        return f'One thing today: {title}.'
    when = coming_when(today_iso, pick.get('date'))
    if when == 'tomorrow':
        return f'One thing tomorrow: {title}.'
    if when in _WEEKDAYS:
        return f'One thing {when}: {title}.'
    if when:
        return f'One thing coming {when}: {title}.'
    return f'One thing coming: {title}.'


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
