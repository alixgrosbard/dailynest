"""The letter opens with what is new or changed since the last one.

Founder 2026-10-07/08, reviewing her own Oct 6 and Oct 7 letters: parents
read the briefing, they do not tap it ("that is proven"), so the one thing
a read-only letter can add is to say what moved since yesterday without her
having to compare the two. Two kinds of line earn a place, and nothing else:

  CHANGED  a row the last letter already carried, whose date, time,
           place (an event) or deadline (a to-do) is different today
           BECAUSE A NEWER EMAIL SAID SO: the row's source email is not
           the one it had yesterday AND Gmail received that email after
           the last letter went out. A date our own date check moved, a
           row our own fold reworded, a to-do we dropped: never. Those
           are our mistakes to fix, not news to report (Alix: "why would
           we flag it that way? ... your explanation is that we're
           flagging our own mistake").
  NEW      a row that arrived from a school or program since the last
           letter: an email the last letter did not know (not its row,
           not its source email) AND that Gmail received after the last
           letter went out, from a real sender, dated today or in the
           next NEW_HORIZON_DAYS, or an undated real ask. A row the store
           carried back, a published-calendar day, a hand-curated row and
           a parent's own forward or text are not news: she already knows
           about her own trip to Austin.

The arrival proof is Gmail's own receipt clock (`internalDate`), stamped on
the row as `_source_received_at` when its source email is resolved
(`oneshot_digest.attach_source_from_emails`). A different email id is not
proof of freshness: an older email the writer only picked up today would
read as "new", and an older amendment as a "change" (Codex review,
2026-10-08). A row with no receipt clock is never news.

Rendered as one block under the weather line, after a schedule-change
lead (a cancellation still comes first), before the day highlights. At
most MAX_LINES lines, changes first, then the soonest new rows. Heading
"Since yesterday" when the last letter went out the day before in the
family's own clock, "Since your last briefing" otherwise. A morning with
nothing to say renders no block at all. The plain-text twin carries the
same lines.

How it knows: the stored copy of every one-brain letter carries one
invisible comment, `<!--dn-since:...-->`, listing each rendered row's
identity, source email, date, time and place. `letter_fit.mailed_html`
strips it, so it never rides to the inbox; `digest_history` keeps it, and
the next morning reads the last letter delivered before today
(`carry_forward.last_letter`, the same read memory uses). The first
letter after this ships has no note to compare against and shows no
block. Deterministic, no model call, fail-open: any error is no block.

Scope: `ALLOWLIST` (founder first, then Becky and Jordan); env
`SINCE_YESTERDAY_ACCOUNTS` may only narrow it; `SINCE_YESTERDAY=0` turns
it off for everyone. Defaults live here because Render's web service is
at its 300 env-var cap. OFF = byte-identical (pinned by test).

SUNSET: widen to the fleet after two clean founder weeks graded off
delivered Resend HTML with no line a parent would call "not news" or
"not true"; delete the switch when it is the default opener.
"""
from __future__ import annotations

import base64
import html as _html
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

FLAG = 'SINCE_YESTERDAY'
ACCOUNTS_ENV = 'SINCE_YESTERDAY_ACCOUNTS'

# Founder first (2026-10-08: "lets test it on my account tomorrow, then
# we'll start with becky and jordan kafenbaum").
ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

MAX_LINES = 3
NEW_HORIZON_DAYS = 60
HEADING_YESTERDAY = 'Since yesterday'
HEADING_LAST = 'Since your last briefing'
MARKER = 'dn-since:'
_MARKER_RE = re.compile(r'<!--dn-since:([A-Za-z0-9_-]+)-->')
_BLOCK_RE = re.compile(
    r'<!--dn-since-yesterday--><div data-dn-since-yesterday="1".*?'
    r'<!--dn-since-yesterday-end-->', re.DOTALL)

_EVENT_ID_KEYS = ('event_id', '_event_id', '_state_item_id', 'item_id', 'id')
_ACTION_ID_KEYS = ('action_id', '_action_id', '_state_item_id', 'item_id', 'id')


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for(email) -> bool:
    """On for the allowlist unless switched off; the env list only narrows."""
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
    if value is None:
        return ''
    if isinstance(value, (list, tuple)):
        return ', '.join(str(p).strip() for p in value if str(p).strip())
    return str(value).strip()


def row_id(kind, item) -> str:
    keys = _EVENT_ID_KEYS if kind == 'event' else _ACTION_ID_KEYS
    for key in keys:
        value = _text((item or {}).get(key))
        if value:
            return value
    return ''


def source_id(item) -> str:
    return _text((item or {}).get('source_email_id') or (item or {}).get('gmail_id'))


def _day(value) -> str:
    raw = _text(value)
    m = re.match(r'^(\d{4}-\d{2}-\d{2})', raw)
    return m.group(1) if m else ''


def _clock(item, kind) -> str:
    """The clock a row shows, normalized to `h:mm AM`, or ''."""
    raw = _text((item or {}).get('time'))
    if not raw and kind == 'event':
        m = re.search(r'(?:T|\s)(\d{1,2}):(\d{2})', _text(item.get('date')))
        if m:
            raw = f'{m.group(1)}:{m.group(2)}'
    raw = raw.upper().replace('.', '')
    for fmt in ('%I:%M %p', '%I %p', '%I:%M%p', '%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(raw, fmt).strftime('%-I:%M %p')
        except ValueError:
            continue
    return raw


def _canceled(item) -> bool:
    status = _text((item or {}).get('_state_status') or item.get('status')
                   or item.get('event_status')).lower()
    return bool(item.get('cancelled') or item.get('canceled')
                or status in ('canceled', 'cancelled'))


def _is_email_source(sid: str) -> bool:
    """A real email from somebody else: not a text, a forward, an upload,
    a published calendar, or a placeholder."""
    try:
        from source_email_links import native_gmail_id
        if not native_gmail_id(sid):
            return False
    except Exception:
        if not sid or sid.lower().startswith(('sms-', 'fwd-', 'upload-')):
            return False
    return not sid.lower().startswith(('upload-', 'sms-', 'fwd-', 'cal-'))


def _from_us(item) -> bool:
    """Rows nobody mailed this morning: the store, the calendar, a hand."""
    if not isinstance(item, dict):
        return True
    for key in ('_from_store', '_carried', '_empty_fill', '_school_calendar',
                '_curated', '_check_hidden'):
        if item.get(key):
            return True
    if _text(item.get('source_kind')).lower() in ('school_calendar', 'calendar'):
        return True
    if _text(item.get('source_sender')).lower() == 'admin manual add':
        return True
    try:
        from curated_events import is_curated_row
        if is_curated_row(item):
            return True
    except Exception:
        pass
    return False


def parse_sent_at(value):
    """A digest_history sent_at ('YYYY-MM-DD HH:MM:SS', UTC) or an ISO
    stamp, as an aware UTC datetime; None when unreadable."""
    raw = _text(value).replace('Z', '+00:00')
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        try:
            parsed = datetime.strptime(raw[:19], '%Y-%m-%d %H:%M:%S')
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def received_at(item):
    """When Gmail received the row's source email, as an aware UTC
    datetime: `_source_received_at` is Gmail's internalDate (ms since the
    epoch) or an ISO stamp. None when the row carries no clock."""
    raw = _text((item or {}).get('_source_received_at'))
    if not raw:
        return None
    if raw.isdigit():
        try:
            value = int(raw)
            if value > 10 ** 11:  # milliseconds
                value = value / 1000.0
            return datetime.fromtimestamp(value, tz=timezone.utc)
        except (ValueError, OverflowError, OSError):
            return None
    return parse_sent_at(raw)


def is_fresh(item, since) -> bool:
    """True only when the row's source email provably arrived after the
    last letter went out. No clock on either side is NOT fresh."""
    if since is None:
        return False
    got = received_at(item)
    return bool(got and got > since)


def _own_mail(item, own_emails) -> bool:
    sender = _text((item or {}).get('source_sender')).lower()
    if not sender:
        return False
    return any(addr and addr in sender for addr in own_emails)


def snapshot_rows(rendered_items) -> list:
    """What the next letter needs to remember about each row shown."""
    rows = []
    for kind, item in rendered_items or []:
        if kind not in ('event', 'action') or not isinstance(item, dict):
            continue
        rid = row_id(kind, item)
        if not rid:
            continue
        rows.append({
            'k': kind, 'id': rid, 'src': source_id(item),
            'd': _day(item.get('date' if kind == 'event' else 'deadline')),
            't': _clock(item, kind) if kind == 'event' else '',
            'loc': _text(item.get('location')) if kind == 'event' else '',
            'title': _text(item.get('title' if kind == 'event' else 'task')),
            'child': _text(item.get('child')),
        })
    return rows


def embed(html: str, rows: list, sent_local_iso: str) -> str:
    """Write the invisible note into the stored letter (never mailed)."""
    html = strip_marker(html or '')
    payload = {'v': 1, 'at': _text(sent_local_iso), 'rows': rows or []}
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()
    token = base64.urlsafe_b64encode(raw).decode().rstrip('=')
    marker = f'<!--{MARKER}{token}-->'
    low = html.lower()
    if '</body>' in low:
        pos = low.rfind('</body>')
        return html[:pos] + marker + html[pos:]
    return html + marker


def strip_marker(html: str) -> str:
    return _MARKER_RE.sub('', html or '')


def strip_block(html: str) -> str:
    return _BLOCK_RE.sub('', html or '', count=1)


def extract(html: str):
    """The note a stored letter carries, or None."""
    found = _MARKER_RE.findall(html or '')
    if not found:
        return None
    try:
        token = found[-1]
        raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
        value = json.loads(raw.decode())
        if value.get('v') != 1 or not isinstance(value.get('rows'), list):
            return None
        return value
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def baseline(db, user_id, today_iso):
    """(sent_at, note) of the last letter delivered before today, or
    ('', None) when there is none or it carries no note."""
    try:
        from carry_forward import last_letter
        sent_at, html = last_letter(db, user_id, today_iso)
    except Exception as exc:
        print(f'[since-yesterday] baseline read failed (non-fatal): {exc}')
        return '', None
    if not html:
        return '', None
    return sent_at, extract(html)


# ------------------------------------------------------------------ compare

def compare(note, current_items, today, own_emails=(), since=None):
    """The lines worth printing, changes first then the soonest new rows.

    `note` is the previous letter's extracted note; `current_items` the
    (kind, item) pairs about to print; `today` the letter's own day;
    `since` the UTC moment the previous letter went out (its
    digest_history sent_at). Without `since` nothing can be proven fresh
    and nothing prints."""
    if not note or not isinstance(note, dict):
        return []
    since = since if isinstance(since, datetime) else parse_sent_at(since)
    if since is None:
        return []
    prev_rows = [r for r in note.get('rows') or [] if isinstance(r, dict)]
    prev_by_id = {(r.get('k'), r.get('id')): r for r in prev_rows}
    prev_sources = {r.get('src') for r in prev_rows if r.get('src')}
    today_d = today if isinstance(today, date) else _parse_day(today)
    if not today_d:
        return []
    horizon = today_d + timedelta(days=NEW_HORIZON_DAYS)
    own = {_text(e).lower() for e in own_emails or () if _text(e)}

    changed, new = [], []
    seen = set()
    for kind, item in current_items or []:
        if kind not in ('event', 'action') or not isinstance(item, dict):
            continue
        rid = row_id(kind, item)
        if not rid or (kind, rid) in seen:
            continue
        seen.add((kind, rid))
        if _canceled(item):
            continue  # the schedule-change lead already says so
        sid = source_id(item)
        if not _is_email_source(sid) or _own_mail(item, own):
            continue
        # The one proof that matters: Gmail received this email after
        # the last letter went out. An older email the writer only
        # noticed today is not news, and nothing without a clock is.
        if not is_fresh(item, since):
            continue
        day = _day(item.get('date' if kind == 'event' else 'deadline'))
        day_d = _parse_day(day)
        if day_d and day_d < today_d:
            continue
        old = prev_by_id.get((kind, rid))
        if old is not None:
            if not old.get('src') or old.get('src') == sid:
                continue  # same email as yesterday: any difference is ours
            diffs = []
            if kind == 'event':
                if old.get('d') and day and old.get('d') != day:
                    diffs.append(('date', old.get('d'), day))
                now_t = _clock(item, kind)
                if old.get('t') and now_t and old.get('t') != now_t:
                    diffs.append(('time', old.get('t'), now_t))
                loc = _text(item.get('location'))
                if old.get('loc') and loc and _norm(old.get('loc')) != _norm(loc):
                    diffs.append(('place', old.get('loc'), loc))
            else:
                # A moved RSVP, payment or form deadline is news too.
                if old.get('d') and day and old.get('d') != day:
                    diffs.append(('deadline', old.get('d'), day))
            if diffs:
                changed.append({'kind': 'changed', 'row_kind': kind,
                                'item': item, 'diffs': diffs, 'day': day})
            continue
        # Not in the last letter. New only if its email is new too.
        if sid in prev_sources or _from_us(item):
            continue
        if kind == 'event':
            if not day_d or day_d > horizon:
                continue
        else:
            if day_d and day_d > horizon:
                continue
            try:
                from todo_cap import is_real_ask
                if not is_real_ask(item):
                    continue
            except Exception:
                pass
        new.append({'kind': 'new', 'row_kind': kind, 'item': item, 'day': day})

    changed.sort(key=lambda c: c['day'] or '9999')
    new.sort(key=lambda n: (n['day'] or '9999', n['row_kind'] != 'event'))
    return (changed + new)[:MAX_LINES]


def heading(note, today) -> str:
    """"Since yesterday" when the last letter went out the previous day."""
    sent = _parse_day(_text((note or {}).get('at')))
    today_d = today if isinstance(today, date) else _parse_day(today)
    if sent and today_d and sent == today_d - timedelta(days=1):
        return HEADING_YESTERDAY
    return HEADING_LAST


# ------------------------------------------------------------------ words

def _parse_day(value):
    raw = _day(value)
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date() if raw else None
    except ValueError:
        return None


def _norm(value) -> str:
    return re.sub(r'\s+', ' ', _text(value)).casefold()


def _say_day(day, today) -> str:
    d = _parse_day(day)
    if not d:
        return ''
    today_d = today if isinstance(today, date) else _parse_day(today)
    if today_d:
        if d == today_d:
            return 'today'
        if d == today_d + timedelta(days=1):
            return 'tomorrow'
    return d.strftime('%a, %b %-d')


def _title(line) -> str:
    item = line['item']
    return _text(item.get('title' if line['row_kind'] == 'event' else 'task'))


def _sentence(line, today) -> str:
    """One plain sentence after the title."""
    if line['kind'] == 'changed':
        parts = []
        for field, old, now in line['diffs']:
            if field == 'date':
                parts.append(f'now {_say_day(now, today)}, was {_say_day(old, today)}')
            elif field == 'deadline':
                parts.append(f'now due {_say_day(now, today)}, was {_say_day(old, today)}')
            elif field == 'time':
                parts.append(f'now {now}, was {old}')
            else:
                parts.append(f'now at {now}, was {old}')
        return '; '.join(parts) + '.'
    item = line['item']
    if line['row_kind'] == 'event':
        when = _say_day(line['day'], today)
        clock = _clock(item, 'event')
        bits = [when] if when else []
        if clock:
            bits.append(clock)
        loc = _text(item.get('location'))
        if loc:
            bits.append(loc)
        return ('New: ' + ', '.join(bits) + '.') if bits else 'New.'
    due = _say_day(line['day'], today)
    return f'New to-do, due {due}.' if due else 'New to-do.'


def _kid(line) -> str:
    child = _text(line['item'].get('child'))
    if child.casefold() in ('', 'unknown', 'none', 'family', '?'):
        return ''
    return child.replace(',', ' & ')


def render_text(lines, note, today) -> list:
    if not lines:
        return []
    out = [heading(note, today).upper() + '.', '']
    for line in lines:
        kid = _kid(line)
        out.append(f'{_title(line)}{(" (" + kid + ")") if kid else ""}: '
                   f'{_sentence(line, today)}')
    return out + ['']


def render_html(lines, note, today, source_url_for=None, kid_pill=None) -> str:
    """The block. `source_url_for(item)` and `kid_pill(child)` come from
    the renderer so links and pills match every other row."""
    if not lines:
        return ''
    rows = []
    for line in lines:
        item = line['item']
        kid = _kid(line)
        pill = ''
        if kid and kid_pill:
            try:
                pill = kid_pill(_text(item.get('child')))
            except Exception:
                pill = ''
        if kid and not pill:
            pill = (f'<span style="color:#8A8A94;font-weight:600;"> &middot; '
                    f'{_html.escape(kid)}</span>')
        link = ''
        if source_url_for:
            try:
                url = source_url_for(item) or ''
            except Exception:
                url = ''
            if url:
                link = (f' <a href="{_html.escape(url, quote=True)}" '
                        'style="color:#4A7AE5;text-decoration:none;'
                        'font-weight:700;">See email</a>')
        rows.append(
            '<div style="margin:8px 0 0;font-family:Nunito,Arial,sans-serif;'
            'font-size:15px;line-height:1.5;color:#1A1A1F;">'
            f'<strong style="font-weight:800;">{_html.escape(_title(line))}</strong>'
            f'{pill} {_html.escape(_sentence(line, today))}{link}</div>')
    return (
        '<!--dn-since-yesterday-->'
        '<div data-dn-since-yesterday="1" style="margin:22px 0 0;'
        'padding:14px 16px 14px 18px;background:#FBEDEB;'
        'border-left:3px solid #E8726A;border-radius:0 10px 10px 0;">'
        '<div style="font-family:Nunito,Arial,sans-serif;font-size:12px;'
        'font-weight:800;color:#E8726A;letter-spacing:2.4px;'
        f'text-transform:uppercase;">{_html.escape(heading(note, today))}</div>'
        + ''.join(rows) + '</div><!--dn-since-yesterday-end-->')
