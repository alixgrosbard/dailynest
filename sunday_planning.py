"""Grounded Sunday planning notes and one-copy week grouping.

The one-brain writer may attach a short planning note to a row. This module
only checks that the note is current and quotes the row's proven source. It
never invents, classifies, or persists a new task.

SUNDAY_PLANNING is default OFF, founder-only, and chained to SUNDAY_WEEK_VIEW.
SUNDAY_PLANNING_ACCOUNTS may narrow the founder allowlist. SUNSET: after two
clean founder Sundays, widen deliberately; delete both gates only when this is
the standard Sunday shape.
"""
import html as _html
import os
import re
from datetime import date, datetime, timedelta

from stored_clock import clock_hhmm
from week_view import WEEK_VIEW_ALLOWLIST, is_week_view_day, week_view_enabled_for


MARKER = '<!--dn-sunday-planning-->'
CATEGORIES = (
    ('different', "What's different this week"),
    ('ready', 'Get these ready'),
    ('coordinate', 'Worth coordinating'),
    ('easier', 'Do this now to make later easier'),
)
_CATEGORY_KEYS = frozenset(key for key, _label in CATEGORIES)
_MAX_NOTE_CHARS = 180
_MAX_QUOTE_CHARS = 500


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(value):
    return str(value or '').strip().lower()


def enabled_for(email, local_dt):
    """The new shape requires its own switch and the old week-view switch."""
    if not _truthy(os.environ.get('SUNDAY_PLANNING')):
        return False
    if not week_view_enabled_for(email) or not is_week_view_day(local_dt):
        return False
    addr = _norm_email(email)
    if addr not in WEEK_VIEW_ALLOWLIST:
        return False
    raw = str(os.environ.get('SUNDAY_PLANNING_ACCOUNTS') or '').strip()
    if not raw:
        return True
    wanted = {_norm_email(item) for item in raw.split(',') if _norm_email(item)}
    return addr in wanted


def writer_enabled_for(email, today_iso):
    """Prompt gate using the delivery date, including advance builds."""
    try:
        local_dt = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return False
    return enabled_for(email, local_dt)


def normalize_note(raw):
    """Whitelist the model field without deciding what its words mean."""
    if not isinstance(raw, dict):
        return None
    category = str(raw.get('category') or '').strip().lower()
    text = re.sub(r'\s+', ' ', str(raw.get('text') or '')).strip()
    needed_by = str(raw.get('needed_by') or '').strip()[:10]
    as_of = str(raw.get('as_of') or '').strip()[:10]
    quote = re.sub(r'\s+', ' ', str(raw.get('evidence_quote') or '')).strip()
    has_url = bool(re.search(
        r'(?:https?://|www\.|\b(?:[a-z0-9-]+\.)+[a-z]{2,24}(?:[/?:#]\S*)?\b)',
        text, re.IGNORECASE))
    if (category not in _CATEGORY_KEYS or not text or not quote
            or len(text) > _MAX_NOTE_CHARS or len(quote) > _MAX_QUOTE_CHARS
            or 'ask your kid about' in text.lower() or has_url):
        return None
    try:
        datetime.strptime(needed_by, '%Y-%m-%d')
        datetime.strptime(as_of, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    return {
        'category': category,
        'text': text,
        'needed_by': needed_by,
        'as_of': as_of,
        'evidence_quote': quote,
    }


def _norm_subject(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip().casefold()


def _norm_quote(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip().casefold()


def _quote_in_source(quote, source, body_filter=None):
    needle = _norm_quote(quote)
    if len(needle) < 8:
        return False
    body = source.get('body') or ''
    if body_filter:
        try:
            body = body_filter(body)
        except Exception:
            return False
    return any(needle in _norm_quote(value)
               for value in (source.get('subject'), body))


def _source_for(row, note, emails, body_filter=None):
    """Resolve within the exact writer input; an index is only a hint."""
    want = _norm_subject(row.get('source_subject'))
    if not want:
        return None
    candidates = []
    try:
        index = int(row.get('source_email_num')) - 1
    except (TypeError, ValueError):
        index = -1
    if 0 <= index < len(emails):
        candidate = emails[index]
        have = _norm_subject(candidate.get('subject'))
        if (have == want or (min(len(have), len(want)) >= 12
                             and (have in want or want in have))):
            candidates.append(candidate)
    for email in emails:
        if (_norm_subject(email.get('subject')) == want
                and email not in candidates):
            candidates.append(email)
    supported = [source for source in candidates
                 if _quote_in_source(
                     note['evidence_quote'], source, body_filter=body_filter)]
    if len(supported) != 1:
        return None
    return supported[0]


def validate_parsed_notes(parsed, emails, today_iso, body_filter=None):
    """Keep only current notes with an exact quote in one proven source.

    A rejected note is removed from its row. The row itself is never changed.
    The verified source identity is server-owned metadata used by the renderer;
    later row provenance repair cannot redirect the note's link.
    """
    parsed = parsed or {}
    sources = [item for item in (emails or []) if isinstance(item, dict)]
    try:
        today = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        today = None
    last_day = today + timedelta(days=7) if today else None
    for key in ('events', 'action_items'):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or 'sunday_planning' not in row:
                continue
            note = normalize_note(row.get('sunday_planning'))
            valid_dates = False
            if note and today:
                try:
                    needed = datetime.strptime(
                        note['needed_by'], '%Y-%m-%d').date()
                    valid_dates = (note['as_of'] == today.isoformat()
                                   and today <= needed <= last_day)
                except (TypeError, ValueError):
                    valid_dates = False
            source = (_source_for(row, note, sources, body_filter=body_filter)
                      if note and valid_dates else None)
            gid = str((source or {}).get('gmail_id')
                      or (source or {}).get('id') or '').strip()
            subject = str((source or {}).get('subject') or '').strip()
            if not source or not (gid or subject):
                row.pop('sunday_planning', None)
                continue
            note['_source_gmail_id'] = gid
            note['_source_subject'] = subject
            row['sunday_planning'] = note
    return parsed


def _day(value):
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _clock_rank(row):
    for field in ('date', 'deadline', 'time', 'start_time'):
        clock = clock_hhmm(row.get(field))
        if clock:
            hour, minute = clock.split(':')
            return int(hour) * 60 + int(minute)
    return 24 * 60


def group_sections(parsed, today, visible):
    """Regroup each original visible row exactly once for Sunday."""
    if isinstance(today, datetime):
        today = today.date()
    next_days = [today + timedelta(days=offset) for offset in range(1, 8)]
    by_day = {day: [] for day in next_days}
    earlier, today_rows, later, undated_events, undated_actions = [], [], [], [], []
    sequence = 0
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict) or not visible(row):
                continue
            when = _day(row.get('date' if kind == 'event' else 'deadline'))
            entry = (_clock_rank(row), sequence, kind, row)
            sequence += 1
            if when is None:
                (undated_actions if kind == 'action' else undated_events).append(entry)
            elif when < today:
                earlier.append((when, *entry))
            elif when == today:
                today_rows.append(entry)
            elif when in by_day:
                by_day[when].append(entry)
            else:
                later.append((when, *entry))

    def rows(entries):
        return [(kind, row) for _clock, _seq, kind, row
                in sorted(entries, key=lambda item: (item[0], item[1]))]

    if sequence == 0:
        return []
    sections = []
    if earlier:
        sections.append(('Earlier', [(kind, row)
                                     for _when, _clock, _seq, kind, row
                                     in sorted(earlier, key=lambda item: (
                                         item[0], item[1], item[2]))]))
    if today_rows:
        sections.append(('Today', rows(today_rows)))
    for day_value in next_days:
        sections.append((day_value.strftime('%A'), rows(by_day[day_value])))
    if later:
        sections.append(('Later', [(kind, row) for _when, _clock, _seq, kind, row
                                   in sorted(later, key=lambda item: (
                                       item[0], item[1], item[2]))]))
    if undated_events:
        sections.append(('Date to confirm', rows(undated_events)))
    if undated_actions:
        sections.append(('To do', rows(undated_actions)))
    return sections


def collect_notes(parsed, visible, today):
    """Collect only visible, non-terminal notes in category order."""
    if isinstance(today, datetime):
        today = today.date()
    by_category = {key: [] for key, _label in CATEGORIES}
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict) or not visible(row):
                continue
            status = str(row.get('_state_status') or row.get('status')
                         or '').strip().lower()
            if status in ('completed', 'canceled', 'cancelled'):
                continue
            note = row.get('sunday_planning')
            if not isinstance(note, dict) or note.get('category') not in by_category:
                continue
            try:
                needed = datetime.strptime(
                    str(note.get('needed_by') or '')[:10], '%Y-%m-%d').date()
                if (note.get('as_of') != today.isoformat()
                        or not today <= needed <= today + timedelta(days=7)):
                    continue
            except (TypeError, ValueError):
                continue
            if not (note.get('_source_gmail_id') or note.get('_source_subject')):
                continue
            by_category[note['category']].append({'kind': kind, 'row': row,
                                                  'note': note})
    return [(label, by_category[key]) for key, label in CATEGORIES
            if by_category[key]]


def render_notes_html(groups, source_url):
    if not groups:
        return ''
    parts = [
        MARKER,
        '<div class="dn-section-heading" style="font-family:Nunito,Arial,'
        'sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:'
        '2.4px;text-transform:uppercase;margin:26px 0 6px 0;">Plan the week</div>',
    ]
    for label, entries in groups:
        parts.append(
            '<div style="font-family:Nunito,Arial,sans-serif;font-size:14px;'
            'font-weight:800;color:#1A1A1F;margin:12px 0 4px 0;">'
            + _html.escape(label) + '</div>')
        for entry in entries:
            note = entry['note']
            link = source_url(note)
            link_html = (f' <a href="{_html.escape(link, quote=True)}" '
                         'style="color:#8A8A94;font-size:11px;'
                         'text-decoration:underline;">See email</a>' if link else '')
            parts.append(
                '<div style="font-family:Nunito,Arial,sans-serif;font-size:14px;'
                'line-height:1.45;color:#2A2A33;margin:0 0 6px 0;">'
                + _html.escape(note['text']) + link_html + '</div>')
    return ''.join(parts)


def render_notes_text(groups, source_url):
    if not groups:
        return []
    lines = ['PLAN THE WEEK', '']
    for label, entries in groups:
        lines.append(label.upper())
        for entry in entries:
            note = entry['note']
            lines.append(note['text'])
            link = source_url(note)
            if link:
                lines.append('  See email: ' + link)
        lines.append('')
    return lines
