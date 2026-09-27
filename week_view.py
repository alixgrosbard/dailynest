"""The Sunday letter opens with the whole week at a glance.

Founder 2026-09-06, reviewing Astra's "Make the briefing parents can rely
on" plan: "I like the Sunday week view - let's test for me first."

On a Sunday, the one-brain Digest 2.0 letter opens with a Monday-to-Sunday
list: each day, what is on, who it is for, what time. It is built from the
SAME rows the letter already carries (the writer's events and to-dos after
every floor and fold), so nothing is invented and nothing is a second
opinion. Rows outside the coming seven days are not in the block; they
stay in the regular sections below, which are unchanged.

Scope: flag `SUNDAY_WEEK_VIEW` (default OFF) AND the founder allowlist.
`SUNDAY_WEEK_VIEW_ACCOUNTS` may only narrow the allowlist, never widen
it. OFF = byte-identical letter. Fail-open: any error means no block, and
the letter still sends.

Phone first. A seven-column grid is unreadable in Gmail on a phone, so the
"grid" is seven stacked day rows: the day on the left, the rows on the
right, an empty day says so in grey.

SUNSET: retire once ON two clean founder Sundays with no wrong-day row,
then widen off the frozenset; delete the flag when it is the default
Sunday shape for every 2.0 family.
"""
import html as _html
import os
from datetime import datetime, timedelta

from stored_clock import clock_hhmm

WEEK_VIEW_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# Rendered marker so tests and graders can find the block without parsing.
WEEK_VIEW_MARKER = '<!--dn-week-view-->'

_EYEBROW_STYLE = (
    'font-family:Nunito,Arial,sans-serif;font-size:12px;font-weight:800;'
    'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;'
    'margin:26px 0 6px 0;')
_HEADING_STYLE = (
    'font-family:Fraunces,Georgia,serif;font-size:22px;font-weight:600;'
    'color:#1A1A1F;margin:0 0 14px 0;line-height:1.2;')
_DAY_CELL_STYLE = (
    'width:56px;vertical-align:top;padding:12px 8px 12px 0;'
    'border-top:1px solid #E4DCD0;font-family:Nunito,Arial,sans-serif;')
_ITEMS_CELL_STYLE = (
    'vertical-align:top;padding:12px 0;border-top:1px solid #E4DCD0;'
    'font-family:Nunito,Arial,sans-serif;font-size:15px;line-height:1.5;'
    'color:#1A1A1F;')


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
    """Should this render open with the week block?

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


def _row_day(kind, item):
    value = str(item.get('date' if kind == 'event' else 'deadline')
                or item.get('start_time') or '').strip()
    try:
        return datetime.strptime(value[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _clock_label(hhmm):
    """'14:30' -> '2:30 pm', '09:00' -> '9 am'. Empty when unparseable."""
    try:
        parsed = datetime.strptime(hhmm, '%H:%M')
    except (TypeError, ValueError):
        return ''
    hour = parsed.hour % 12 or 12
    suffix = 'am' if parsed.hour < 12 else 'pm'
    if parsed.minute:
        return f'{hour}:{parsed.minute:02d} {suffix}'
    return f'{hour} {suffix}'


def _row_clock(kind, item):
    """(sort rank in minutes, label). All-day rows sort last with no label.

    The clock comes from `stored_clock.clock_hhmm`, imported by name so
    the week block and the rest of the engine agree on what counts as a
    stated time. That comparator reads midnight as "no time stated": a
    school-closed day stored with a zero clock prints no time here, the
    same way it prints none in the letter, instead of an invented
    "12 am" that would also sort it to the top of the day."""
    hhmm = ''
    for key in ('date' if kind == 'event' else 'deadline',
                'start_time', 'time'):
        hhmm = clock_hhmm(item.get(key))
        if hhmm:
            break
    if not hhmm:
        return 24 * 60, ''
    hour, minute = hhmm.split(':')
    return int(hour) * 60 + int(minute), _clock_label(hhmm)


def _kid_names(item):
    child = str(item.get('child') or item.get('child_name') or '').strip()
    if not child or child.lower() in ('unknown', 'none', '?', 'family',
                                      'both'):
        return []
    return [name.strip() for name in child.split(',') if name.strip()]


def build_week(rows, today, terminal_states=False):
    """Place the letter's visible rows onto the coming seven days.

    `rows` is a list of (kind, item) exactly as the one-brain renderer
    groups them. Returns a list of seven day dicts in order, each with
    `date`, `label`, `items` (sorted by clock, all-day last, then by the
    order the letter had them). Rows with no date or a date outside the
    window are left out - they are still in the letter below."""
    days = week_days(today)
    by_day = {day: [] for day in days}
    sequence = 0
    for kind, item in rows or []:
        if not isinstance(item, dict):
            continue
        day = _row_day(kind, item)
        if day is None or day not in by_day:
            continue
        title = str(item.get('title' if kind == 'event' else 'task')
                    or '').strip()
        if not title:
            continue
        rank, clock = _row_clock(kind, item)
        status = ''
        if terminal_states:
            status = str(item.get('_state_status') or '').strip().lower()
            if status == 'cancelled':
                status = 'canceled'
            if status not in ('canceled', 'completed'):
                status = ''
        by_day[day].append((rank, sequence, {
            'kind': kind, 'title': title, 'time': clock,
            'kids': _kid_names(item),
            'location': str(item.get('location') or '').strip(),
            'status': status,
        }))
        sequence += 1
    out = []
    for day in days:
        out.append({
            'date': day,
            'label': day.strftime('%a').upper(),
            'day_number': str(day.day),
            'items': [entry for _rank, _seq, entry in sorted(
                by_day[day], key=lambda t: (t[0], t[1]))],
        })
    return out


def week_has_rows(days):
    return any(day.get('items') for day in (days or []))


def _range_label(days):
    first, last = days[0]['date'], days[-1]['date']
    if first.month == last.month:
        return f'{first.strftime("%b")} {first.day} to {last.day}'
    return f'{first.strftime("%b")} {first.day} to {last.strftime("%b")} {last.day}'


def render_week_html(days, kid_colors=None):
    """Email-safe block. `kid_colors(name) -> {'bg','fg'}` paints the pill
    the same way the letter does; without it the pill is plain grey.
    Returns '' when the whole week is empty, so a bare letter never opens
    with seven 'nothing' rows."""
    if not days or not week_has_rows(days):
        return ''
    esc = _html.escape

    def _pill(name):
        colors = {'bg': '#EFEBE4', 'fg': '#4A4A52'}
        if kid_colors:
            try:
                colors = kid_colors(name) or colors
            except Exception:
                pass
        return (f'<span style="display:inline-block;padding:1px 8px;'
                f'border-radius:999px;font-size:12px;font-weight:700;'
                f'background:{colors["bg"]};color:{colors["fg"]};'
                f'margin-left:6px;vertical-align:middle;">{esc(name)}</span>')

    body_rows = []
    for day in days:
        is_weekend = day['date'].weekday() >= 5
        day_color = '#8A8A94' if is_weekend else '#1A1A1F'
        day_cell = (
            f'<td style="{_DAY_CELL_STYLE}">'
            f'<div style="font-size:11px;font-weight:800;letter-spacing:1.6px;'
            f'color:{day_color};">{esc(day["label"])}</div>'
            f'<div style="font-size:22px;font-weight:800;line-height:1.1;'
            f'color:{day_color};">{esc(day["day_number"])}</div></td>')
        if not day['items']:
            items_html = ('<div style="color:#8A8A94;font-size:14px;">'
                          'Nothing on the calendar</div>')
        else:
            lines = []
            for entry in day['items']:
                lead = ''
                if entry['kind'] == 'action' and entry.get('status') != 'completed':
                    lead = ('<span style="color:#4A7AE5;font-weight:800;'
                            'font-size:12px;letter-spacing:1px;'
                            'text-transform:uppercase;margin-right:6px;">'
                            'Due</span>')
                clock = (f'<span style="color:#8A8A94;font-size:13px;'
                         f'margin-right:6px;">{esc(entry["time"])}</span>'
                         if entry['time'] else '')
                pills = ''.join(_pill(name) for name in entry['kids'])
                status = entry.get('status') or ''
                status_html = (
                    f'<span style="color:#8A8A94;font-size:12px;'
                    f'font-weight:800;text-transform:uppercase;'
                    f'margin-right:6px;">{esc(status)}</span>'
                    if status else '')
                lines.append(
                    f'<div style="margin:0 0 6px 0;">{status_html}{lead}{clock}'
                    f'<span style="font-weight:700;">{esc(entry["title"])}'
                    f'</span>{pills}</div>')
            items_html = ''.join(lines)
        body_rows.append(
            f'<tr>{day_cell}<td style="{_ITEMS_CELL_STYLE}">{items_html}'
            f'</td></tr>')
    return (
        f'{WEEK_VIEW_MARKER}'
        f'<div class="dn-section-heading" style="{_EYEBROW_STYLE}">'
        f'The week ahead</div>'
        f'<div style="{_HEADING_STYLE}">{esc(_range_label(days))}</div>'
        '<table role="presentation" cellpadding="0" cellspacing="0" '
        'style="width:100%;border-collapse:collapse;margin:0 0 8px 0;">'
        + ''.join(body_rows) +
        '</table>')


def render_week_text(days):
    """Plain-text twin. Empty list when the week is empty."""
    if not days or not week_has_rows(days):
        return []
    lines = ['THE WEEK AHEAD', _range_label(days), '']
    for day in days:
        lines.append(f'{day["label"]} {day["day_number"]}')
        if not day['items']:
            lines.append('  Nothing on the calendar')
        for entry in day['items']:
            bits = []
            status = entry.get('status') or ''
            if status:
                bits.append(status.capitalize() + ':')
            elif entry['kind'] == 'action':
                bits.append('Due:')
            if entry['time']:
                bits.append(entry['time'])
            bits.append(entry['title'])
            if entry['kids']:
                bits.append('(' + ', '.join(entry['kids']) + ')')
            lines.append('  ' + ' '.join(bits))
        lines.append('')
    return lines


def store_rows_for_preview(open_events, open_actions):
    """Turn saved store rows into the (kind, item) pairs the grid reads.

    The admin preview has no letter to read from, so it looks at what the
    family has saved. Same field names the letter rows use; a store row
    keeps its own clock on `start_time` and its kid on `child_name`."""
    rows = []
    for row in open_events or []:
        if not isinstance(row, dict) or not str(row.get('title') or '').strip():
            continue
        rows.append(('event', {
            'title': row.get('title'),
            'date': str(row.get('start_time') or row.get('date') or '').strip(),
            'time': row.get('time') or '',
            'child': row.get('child_name') or row.get('child') or '',
            'location': row.get('location') or '',
        }))
    for row in open_actions or []:
        if not isinstance(row, dict) or not str(row.get('task') or '').strip():
            continue
        rows.append(('action', {
            'task': row.get('task'),
            'deadline': str(row.get('deadline') or '').strip(),
            'child': row.get('child_name') or row.get('child') or '',
        }))
    return rows
