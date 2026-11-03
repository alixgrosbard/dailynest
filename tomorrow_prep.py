"""One sentence in today's briefing with what tomorrow needs.

Codex's idea, Alix's approval (Oct 7, 2026): "Tomorrow needs a little prep.
Bring source-backed instructions for tomorrow together into one short
sentence in today's briefing, so the parent does not have to find and
remember them separately." Not another block: one line in the opening,
right under the weather, in the same band.

    Tomorrow needs a little prep: Lucie: wear a white shirt for the
    concert; Jack: permission slip (due tomorrow).

What counts, and only this:
  * a to-do that PRINTS in this letter, due tomorrow (a real ask says
    "(due tomorrow)"; a bring/wear/pack instruction stands as written);
  * a prep to-do folded into tomorrow's event as its gray line
    (`_prep_actions`, kept whole by the renderer for exactly this);
  * a prep to-do the writer tied to tomorrow's event (`related_event_date`).
Every one must be backed by one of her emails (a real Gmail id or a
forward to save@): a texted photo or an upload is not an email, and a
row with no source is not quoted. The words are the row's own words,
the kid is the row's own kid; nothing is combined, summarized or
invented. Three at most, then "and N more". Nothing to say, no line.
A morning letter only: an evening letter is already about tomorrow.

Scope: `ALLOWLIST` (founder only); `TOMORROW_PREP_ACCOUNTS` may only
narrow; `TOMORROW_PREP=0` turns it off. Defaults live here because Render
is at its env-var cap. OFF = byte-identical (pinned by test). Deterministic,
no model call, fail-open to no line.

SUNSET: widen after two clean founder weeks graded off delivered Resend
HTML (does it catch something she would otherwise forget, and is every
word hers); delete the switch when it is part of the default opener.
"""
from __future__ import annotations

import html as _html
import os
import re
from datetime import date, datetime, timedelta

FLAG = 'TOMORROW_PREP'
ACCOUNTS_ENV = 'TOMORROW_PREP_ACCOUNTS'
ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

MAX_ITEMS = 3
LEAD = 'Tomorrow needs a little prep'
MARKER = '<!--dn-tomorrow-prep-->'


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for(email) -> bool:
    addr = (email or '').strip().lower()
    if not addr or addr not in ALLOWLIST:
        return False
    switch = os.environ.get(FLAG)
    if switch is not None and str(switch).strip() and not _truthy(switch):
        return False
    raw = (os.environ.get(ACCOUNTS_ENV) or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        return addr in wanted
    return True


# ------------------------------------------------------------------ rows

def _text(value) -> str:
    return str(value or '').strip()


def _day(value):
    raw = _text(value)[:10]
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date() if raw else None
    except ValueError:
        return None


def _email_backed(item) -> bool:
    sid = _text((item or {}).get('source_email_id') or (item or {}).get('gmail_id'))
    if not sid:
        return False
    if sid.lower().startswith('fwd-'):
        return True
    if sid.lower().startswith(('sms-', 'upload-')):
        return False
    try:
        from source_email_links import native_gmail_id
        return bool(native_gmail_id(sid))
    except Exception:
        return not sid.lower().startswith(('sms-', 'upload-'))


def _canceled(item) -> bool:
    status = _text((item or {}).get('_state_status') or item.get('status')).lower()
    return bool(item.get('cancelled') or item.get('canceled')
                or status in ('canceled', 'cancelled'))


def _is_prep(action) -> bool:
    try:
        from clean_letter import is_prep
        return bool(is_prep(action, 'action'))
    except Exception:
        return False


def _is_real_ask(action) -> bool:
    try:
        from todo_cap import is_real_ask
        return bool(is_real_ask(action))
    except Exception:
        return True


def _norm(value) -> str:
    return re.sub(r'[^a-z0-9 ]+', ' ', _text(value).casefold()).strip()


def collect(rows, tomorrow):
    """(items, extra): the to-dos worth naming for `tomorrow`, in the order
    the letter prints them, capped at MAX_ITEMS; `extra` is how many more
    there were. Each item is (action, is_prep)."""
    tomorrow = tomorrow if isinstance(tomorrow, date) else _day(tomorrow)
    if not tomorrow:
        return [], 0
    found, seen = [], set()

    def add(action, prep):
        if not isinstance(action, dict) or _canceled(action):
            return
        task = _text(action.get('task'))
        if not task or not _email_backed(action):
            return
        key = _norm(task)
        if key in seen:
            return
        seen.add(key)
        found.append((action, prep))

    for kind, item in rows or []:
        if not isinstance(item, dict):
            continue
        if kind == 'event':
            if _day(item.get('date')) == tomorrow and not _canceled(item):
                for action in item.get('_prep_actions') or []:
                    add(action, True)
            continue
        if kind != 'action':
            continue
        due = _day(item.get('deadline'))
        if due == tomorrow:
            add(item, _is_prep(item) or not _is_real_ask(item))
        elif (_day(item.get('related_event_date')) == tomorrow
                and _is_prep(item)):
            add(item, True)
    return found[:MAX_ITEMS], max(0, len(found) - MAX_ITEMS)


# ------------------------------------------------------------------ words

def _kid(action) -> str:
    child = _text(action.get('child'))
    if child.casefold() in ('', 'unknown', 'none', 'family', '?'):
        return ''
    return child.replace(',', ' & ')


def _lower_first(task: str) -> str:
    # "Bring" -> "bring", but "RSVP" and a name stay as written.
    if len(task) > 1 and task[0].isupper() and task[1].islower():
        return task[0].lower() + task[1:]
    return task


def phrase(action, prep: bool) -> str:
    task = _lower_first(_text(action.get('task')).rstrip('.'))
    kid = _kid(action)
    out = f'{kid}: {task}' if kid else task
    if not prep:
        out += ' (due tomorrow)'
    return out


def sentence(items, extra: int = 0) -> str:
    if not items:
        return ''
    parts = [phrase(action, prep) for action, prep in items]
    if extra > 0:
        parts.append(f'and {extra} more')
    return f'{LEAD}: ' + '; '.join(parts) + '.'


def build(rows, tomorrow) -> str:
    """The sentence for these printing rows, or ''."""
    items, extra = collect(rows, tomorrow)
    return sentence(items, extra)


def render_html(text: str) -> str:
    if not text:
        return ''
    lead, _sep, rest = text.partition(': ')
    return (MARKER +
            '<div style="font-family:Nunito,Arial,sans-serif;font-size:15px;'
            'line-height:1.55;color:#1A1A1F;margin:10px 0 0 0;padding:12px 14px;'
            'background:#FDF8F3;border-left:3px solid #4A7AE5;'
            'border-radius:0 10px 10px 0;">'
            f'<strong style="font-weight:800;color:#4A7AE5;">{_html.escape(lead)}</strong>'
            f': {_html.escape(rest)}</div>')


def render_text(text: str) -> list:
    return [text, ''] if text else []


def tomorrow_of(letter_day):
    day = letter_day if isinstance(letter_day, date) else _day(letter_day)
    return (day + timedelta(days=1)) if day else None
