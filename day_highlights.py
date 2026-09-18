"""Source-proven, delivery-day rows for the optional Digest opening.

The writer may classify an existing row. This module only validates that
metadata and selects already-rendered rows; it never writes new parent copy.

SUNSET: remove the three-account pilot gate after a deliberate fleet rollout decision.
"""
import os
import re
from datetime import datetime


DAY_HIGHLIGHTS_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
})
_CATEGORIES = frozenset({'one_time_event', 'temporary_change', 'deadline'})
_MAX_QUOTE_CHARS = 500


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(value):
    return str(value or '').strip().lower()


def pilot_enabled_for(email):
    """Three-account pilot gate shared by pilot-only presentation changes."""
    return bool(_truthy(os.environ.get('DAY_HIGHLIGHTS_ENABLED'))
                and _norm_email(email) in DAY_HIGHLIGHTS_ALLOWLIST)


def enabled_for(email, local_dt):
    """Hard-narrowed pilot, never active on Sunday planning."""
    return bool(
        pilot_enabled_for(email)
        and getattr(local_dt, 'weekday', lambda: 6)() != 6)


def writer_enabled_for(email, today_iso):
    """Prompt gate based on the target delivery date, including advance runs."""
    from datetime import datetime
    try:
        local_dt = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return False
    return enabled_for(email, local_dt)


def _clean(value):
    return re.sub(r'\s+', ' ', str(value or '')).strip()


def _norm(value):
    return _clean(value).casefold()


def normalize_highlight(raw):
    """Whitelist model metadata without deriving any editorial content."""
    if not isinstance(raw, dict):
        return None
    category = _clean(raw.get('category')).lower()
    as_of = _clean(raw.get('as_of'))[:10]
    confidence = _clean(raw.get('confidence')).lower()
    quote = _clean(raw.get('evidence_quote'))
    if (category not in _CATEGORIES or confidence != 'high' or not quote
            or len(quote) > _MAX_QUOTE_CHARS):
        return None
    try:
        datetime.strptime(as_of, '%Y-%m-%d')
    except (TypeError, ValueError):
        return None
    return {'category': category, 'as_of': as_of, 'confidence': 'high',
            'evidence_quote': quote}


def _source_for(row, note, emails, mailbox_user_id=''):
    """Resolve exactly one source whose subject and body prove the tag."""
    want_subject = _norm(row.get('source_subject'))
    if not want_subject:
        return None
    candidates = [source for source in (emails or [])
                  if isinstance(source, dict)
                  and _norm(source.get('subject')) == want_subject
                  and (not _clean(row.get('source_mailbox_user_id'))
                       or _clean(source.get('source_mailbox_user_id') or mailbox_user_id)
                       == _clean(row.get('source_mailbox_user_id')))]
    quote = _norm(note.get('evidence_quote'))
    supported = []
    for source in candidates:
        parts = [source] + [part for part in (source.get('source_parts') or [])
                            if isinstance(part, dict)]
        if quote and any(quote in _norm('\n'.join((
                str(part.get('subject') or source.get('subject') or ''),
                str(part.get('body') or '')))) for part in parts):
            supported.append(source)
    if len(supported) != 1:
        return None
    source = supported[0]
    bound_id = _clean(row.get('source_email_id'))
    source_id = _clean(source.get('gmail_id') or source.get('id'))
    if not _clean(row.get('_source_binding_ref')) or not bound_id or not source_id:
        return None
    if bound_id != source_id:
        return None
    return source


def validate_parsed_highlights(parsed, emails, today_iso, mailbox_user_id=''):
    """Drop only invalid tags; all normal Digest rows remain untouched."""
    parsed = parsed or {}
    try:
        target_day = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        target_day = None
    for key, day_field in (('events', 'date'), ('action_items', 'deadline')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or 'day_highlight' not in row:
                continue
            note = normalize_highlight(row.get('day_highlight'))
            try:
                row_day = datetime.strptime(
                    str(row.get(day_field) or '')[:10], '%Y-%m-%d').date()
            except (TypeError, ValueError):
                row_day = None
            source = (_source_for(row, note, emails, mailbox_user_id=mailbox_user_id)
                      if note and target_day and row_day == target_day
                      and note.get('as_of') == target_day.isoformat() else None)
            source_id = _clean((source or {}).get('gmail_id')
                               or (source or {}).get('id'))
            subject = _clean((source or {}).get('subject'))
            if not source or not (source_id or subject):
                row.pop('day_highlight', None)
                continue
            note['_source_gmail_id'] = source_id
            note['_source_subject'] = subject
            note['_validated_row_signature'] = _row_signature(row, day_field)
            row['day_highlight'] = note
    return parsed


def _clock_signature(value):
    """Match the renderer's accepted clock formats for signature stability."""
    text = _clean(value).replace('.', '')
    stamped = re.match(r'^\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2})', text)
    if stamped:
        return stamped.group(1)
    for fmt in ('%I:%M %p', '%I %p', '%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(text.upper(), fmt).strftime('%H:%M')
        except ValueError:
            continue
    return ''


def _event_day_signature(row):
    """Treat a renderer-added matching clock as the same event fact."""
    raw = _clean(row.get('date'))
    day = raw[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', raw) else raw
    stamped_clock = _clock_signature(raw)
    time_clock = _clock_signature(row.get('time'))
    if stamped_clock and time_clock and stamped_clock != time_clock:
        return f'{day}|{stamped_clock}!{time_clock}'
    return f'{day}|{stamped_clock or time_clock}'


def _row_signature(row, day_field):
    """A later repair invalidates a pre-repair tag instead of retargeting it."""
    day_value = (_event_day_signature(row) if day_field == 'date'
                 else _clean(row.get(day_field)))
    title_key = 'title' if day_field == 'date' else 'task'
    return [_clean(row.get(title_key)), day_value] + [
        _clean(row.get(field)) for field in (
            'time', 'end_time', 'child', 'location', 'description', 'urgency',
            'gmail_id', 'source_email_id', 'source_subject',
            'source_mailbox_user_id', '_source_binding_ref')]


def collect_highlights(parsed, visible, today_iso):
    """Return at most three validated, final visible delivery-day rows."""
    ranked = []
    order = {'one_time_event': 0, 'temporary_change': 1, 'deadline': 2}
    for kind, key, day_field in (('event', 'events', 'date'),
                                 ('action', 'action_items', 'deadline')):
        for index, row in enumerate((parsed or {}).get(key) or []):
            if not isinstance(row, dict) or not visible(row):
                continue
            note = row.get('day_highlight')
            if not isinstance(note, dict):
                continue
            category = note.get('category')
            if (category not in order or note.get('as_of') != str(today_iso)[:10]
                    or _clean(row.get(day_field))[:10] != str(today_iso)[:10]
                    or note.get('_validated_row_signature')
                    != _row_signature(row, day_field)):
                continue
            if (_clean(note.get('_source_gmail_id'))
                    and _clean(note.get('_source_gmail_id'))
                    != _clean(row.get('source_email_id') or row.get('gmail_id'))):
                continue
            ranked.append((order[category], index, kind, row, note))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [(kind, row, note) for _rank, _index, kind, row, note in ranked[:3]]
