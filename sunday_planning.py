"""Grounded Sunday planning notes for the top of the regular digest.

The one-brain writer may attach a short planning note to a row. This module
only checks that the note is current and quotes the row's proven source. It
never invents, classifies, or persists a new task.

SUNDAY_PLANNING is default ON for every valid Digest 2.0 account and can be
set to 0 for fleet rollback. SUNDAY_PLANNING_ACCOUNTS may narrow the fleet.
SUNSET: delete the flag after the fleet shape has been stable for two Sundays.
"""
import html as _html
import os
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from week_view import is_week_view_day


MARKER = '<!--dn-sunday-planning-->'
CATEGORIES = (
    ('different', "What's different"),
    ('ready', 'Get these ready'),
    ('coordinate', 'Worth coordinating'),
    ('easier', 'Make later easier'),
)
_CATEGORY_KEYS = frozenset(key for key, _label in CATEGORIES)
_MAX_NOTE_CHARS = 180
_MAX_QUOTE_CHARS = 500
MAX_TOP_NOTES = 4
MAX_HANDLED_RECEIPTS = 3
_RECEIPT_STATUSES = frozenset({
    'confirmed', 'pending', 'waitlist', 'declined', 'canceled', 'revoked',
})
_URL_RE = re.compile(
    r'(?:https?://|www\.|\b(?:[a-z0-9-]+\.)+[a-z]{2,24}(?:[/?:#]\S*)?\b)',
    re.IGNORECASE)
_CONFIRMED_RE = re.compile(
    r'\b(?:rsvp.{0,24}(?:confirmed|received|complet(?:e|ed))|'
    r'registration.{0,24}(?:confirmed|complet(?:e|ed)|successful(?:ly)?)|'
    r'(?:successfully|is now)\s+registered|'
    r'form.{0,24}(?:submitted|received|complet(?:e|ed))|'
    r'submission.{0,24}(?:confirmed|received|complet(?:e|ed))|'
    r'successfully\s+submitted|(?:have|has)\s+reserved\s+(?:your|the)\s+spot)\b',
    re.IGNORECASE)
_CONFIRMED_NEGATIVE_RE = re.compile(
    r'\b(?:not|never|no|pending|waitlist(?:ed)?|declined|cancell?ed|revoked)\b',
    re.IGNORECASE)
_STATUS_EVIDENCE_RE = {
    'pending': re.compile(r'\bpending\b', re.IGNORECASE),
    'waitlist': re.compile(r'\bwaitlist(?:ed)?\b', re.IGNORECASE),
    'declined': re.compile(r'\bdeclined\b|\brsvp.{0,12}\bno\b', re.IGNORECASE),
    'canceled': re.compile(r'\bcancell?ed\b', re.IGNORECASE),
    'revoked': re.compile(r'\brevoked\b', re.IGNORECASE),
}
_REQUEST_CONTEXT_RE = re.compile(
    r'\b(?:to|get|once|after|before|must|please|need to|have to)\b.{0,50}'
    r'\b(?:confirm(?:ed|ation)?|complet(?:e|ed)|submitted|received)\b|'
    r'\b(?:confirm(?:ed|ation)?|complet(?:e|ed)|submitted|received)\b.{0,50}'
    r'\b(?:submit|complete|finish|required|needed)\b', re.IGNORECASE)
_QUALIFIED_SUCCESS_RE = re.compile(
    r'\b(?:provisional|conditional|pending|waitlist(?:ed)?|subject\s+to|'
    r'still\s+requires?|requires?\s+(?:payment|paying|completion|submission)|'
    r'payment\s+(?:is\s+)?(?:due|required|outstanding))\b', re.IGNORECASE)
_GENERIC_IDENTITY_WORDS = frozenset({
    'a', 'an', 'and', 'confirmation', 'event', 'form', 'for', 'is', 'of',
    'our', 'registration', 'rsvp', 'submission', 'the', 'this', 'to', 'your',
})


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(value):
    return str(value or '').strip().lower()


def enabled_for(email, local_dt):
    """Default-on fleet gate, narrowed by account list and local Sunday."""
    raw_flag = os.environ.get('SUNDAY_PLANNING')
    if (raw_flag is not None
            and raw_flag.strip().lower() in ('0', 'false', 'no', 'off')):
        return False
    if not is_week_view_day(local_dt):
        return False
    addr = _norm_email(email)
    if not addr:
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
    confidence = str(raw.get('confidence') or '').strip().lower()
    has_url = bool(re.search(
        r'(?:https?://|www\.|\b(?:[a-z0-9-]+\.)+[a-z]{2,24}(?:[/?:#]\S*)?\b)',
        text, re.IGNORECASE))
    if (category not in _CATEGORY_KEYS or confidence != 'high'
            or not text or not quote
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
        'confidence': 'high',
        'evidence_quote': quote,
    }


def normalize_receipt(raw):
    """Whitelist one model receipt; source identity is resolved later."""
    if not isinstance(raw, dict):
        return None
    status = str(raw.get('status') or '').strip().lower()
    identity = re.sub(r'\s+', ' ', str(raw.get('identity_quote') or '')).strip()
    evidence = re.sub(r'\s+', ' ', str(raw.get('evidence_quote') or '')).strip()
    subject = re.sub(r'\s+', ' ', str(raw.get('source_subject') or '')).strip()
    confidence = str(raw.get('confidence') or '').strip().lower()
    if (status not in _RECEIPT_STATUSES
            or (status == 'confirmed' and confidence != 'high')
            or not identity or not evidence
            or not subject or len(identity) > _MAX_QUOTE_CHARS
            or len(evidence) > _MAX_QUOTE_CHARS
            or _URL_RE.search(identity) or _URL_RE.search(evidence)):
        return None
    words = [word.casefold() for word in re.findall(r"[A-Za-z0-9']+", identity)]
    if len([word for word in words if word not in _GENERIC_IDENTITY_WORDS]) < 2:
        return None
    if status == 'confirmed':
        if (not _CONFIRMED_RE.search(evidence)
                or _CONFIRMED_NEGATIVE_RE.search(evidence)):
            return None
    elif not _STATUS_EVIDENCE_RE[status].search(evidence):
        return None
    return {
        'status': status,
        'confidence': confidence,
        'identity_quote': identity,
        'evidence_quote': evidence,
        'source_subject': subject,
        'source_email_num': raw.get('source_email_num'),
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


def _source_clock(source, timezone_name=None):
    raw = str((source or {}).get('received_at') or '').strip()
    if not raw:
        return None
    zone = None
    try:
        zone = ZoneInfo(str(timezone_name or 'America/New_York'))
    except Exception:
        zone = ZoneInfo('America/New_York')
    try:
        if raw.isdigit():
            parsed = datetime.fromtimestamp(int(raw) / 1000, tz=ZoneInfo('UTC'))
        else:
            parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
            if parsed.tzinfo is None:
                return None
        if zone is not None:
            parsed = parsed.astimezone(zone)
        return parsed
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _receipt_source(record, emails, body_filter=None):
    supported = []
    want = _norm_subject(record.get('source_subject'))
    try:
        index = int(record.get('source_email_num')) - 1
    except (TypeError, ValueError):
        index = -1
    candidates = []
    if 0 <= index < len(emails):
        candidate = emails[index]
        if _norm_subject(candidate.get('subject')) == want:
            candidates.append(candidate)
    for source in emails:
        if (_norm_subject(source.get('subject')) == want
                and source not in candidates):
            candidates.append(source)
    for source in candidates:
        body = source.get('body') or ''
        if body_filter:
            try:
                body = body_filter(body)
            except Exception:
                continue
        identity = _norm_quote(record['identity_quote'])
        evidence = _norm_quote(record['evidence_quote'])
        # The proof is one complete source sentence or line containing both
        # identity and status. Two independently cropped snippets can pair the
        # wrong child or occurrence, so they never certify a receipt.
        units = []
        for line in str(body or '').splitlines():
            units.extend(re.split(r'(?<=[.!?])\s+', line.strip()))
        matched_index = next((
            index for index, unit in enumerate(units)
            if str(unit).strip() and _norm_quote(unit) == evidence), None)
        matched_unit = (evidence if matched_index is not None else None)
        qualification = ''
        if matched_index is not None:
            qualification = ' '.join(
                str(unit).strip() for unit in units[
                    max(0, matched_index - 1):matched_index + 2])[:700]
        if (matched_unit is not None and identity in evidence
                and not (record.get('status') == 'confirmed'
                         and ('?' in matched_unit
                              or _REQUEST_CONTEXT_RE.search(evidence)
                              or _QUALIFIED_SUCCESS_RE.search(qualification)))):
            supported.append(source)
    return supported[0] if len(supported) == 1 else None


def _receipt_identity_key(record):
    words = [word.casefold() for word in re.findall(
        r"[A-Za-z0-9']+", str((record or {}).get('identity_quote') or ''))]
    significant = sorted({
        word for word in words if word not in _GENERIC_IDENTITY_WORDS})
    return tuple(significant)


def finalize_receipts(parsed):
    """For a source-proven identity, keep only its newest explicit status."""
    parsed = parsed or {}
    winners = {}
    order = []
    for record in parsed.get('already_handled') or []:
        if not isinstance(record, dict):
            continue
        key = _receipt_identity_key(record)
        if not key or not record.get('_source_received_at'):
            continue
        key_words = set(key)
        group_key = next((existing for existing in order
                          if len(key_words & set(existing)) >= 2
                          and (key_words <= set(existing)
                               or set(existing) <= key_words)), key)
        if group_key not in winners:
            order.append(group_key)
        previous = winners.get(group_key)
        record_clock = str(record['_source_received_at'])
        previous_clock = str((previous or {}).get('_source_received_at') or '')
        if (previous is None or record_clock > previous_clock
                or (record_clock == previous_clock
                    and previous.get('status') == 'confirmed'
                    and record.get('status') != 'confirmed')):
            winners[group_key] = record
    parsed['already_handled'] = [winners[key] for key in order if key in winners]
    return parsed


def validate_parsed_receipts(parsed, emails, today_iso, body_filter=None,
                             children=None, timezone_name=None):
    """Bind receipts to one fresh writer source and discard unproven claims."""
    parsed = parsed or {}
    sources = [item for item in (emails or []) if isinstance(item, dict)]
    try:
        today = datetime.strptime(str(today_iso)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        today = None
    first_day = today - timedelta(days=6) if today else None
    known_children = {
        str(child.get('name') or '').strip().casefold()
        for child in (children or []) if isinstance(child, dict)
        and str(child.get('name') or '').strip()
    }
    kept = []
    for raw in parsed.get('already_handled') or []:
        record = normalize_receipt(raw)
        if not record or today is None:
            continue
        child_prefix = re.match(r"^([A-Za-z][-A-Za-z'’]*)(?:'s|’s|\s*:)",
                                record['identity_quote'])
        if (child_prefix and known_children
                and child_prefix.group(1).casefold() not in known_children):
            continue
        named_for = re.search(
            r"\bregistration\s+for\s+([A-Z][-A-Za-z'’]+)\s+(?:at|in|to)\b",
            record['identity_quote'])
        if (named_for and known_children
                and named_for.group(1).casefold() not in known_children):
            continue
        source = _receipt_source(record, sources, body_filter=body_filter)
        source_clock = _source_clock(source, timezone_name=timezone_name)
        day = source_clock.date() if source_clock is not None else None
        if source is None or day is None or not first_day <= day <= today:
            continue
        gid = str(source.get('gmail_id') or source.get('id') or '').strip()
        subject = str(source.get('subject') or '').strip()
        if not (gid or subject):
            continue
        kept.append({
            'status': record['status'],
            'identity_quote': record['identity_quote'],
            'evidence_quote': record['evidence_quote'],
            '_source_gmail_id': gid,
            '_source_subject': subject,
            '_source_day': day.isoformat(),
            '_source_received_at': source_clock.astimezone(
                ZoneInfo('UTC')).isoformat(),
        })
    parsed['already_handled'] = kept
    return finalize_receipts(parsed)


def collect_already_handled(parsed, today=None):
    """Return only successful, source-bound receipts for display."""
    parsed = parsed or {}
    coverage = parsed.get('_already_handled_coverage') or {}
    if coverage.get('status') != 'complete':
        return []
    if isinstance(today, datetime):
        today = today.date()
    first_day = today - timedelta(days=6) if isinstance(today, date) else None
    records = [record for record in parsed.get('already_handled') or []
               if isinstance(record, dict) and record.get('status') == 'confirmed'
               and (record.get('_source_gmail_id')
                    or record.get('_source_subject'))
               and (first_day is None
                    or first_day.isoformat()
                    <= str(record.get('_source_day') or '') <= today.isoformat())]
    return records[:MAX_HANDLED_RECEIPTS]


def validate_parsed_notes(parsed, emails, today_iso, body_filter=None,
                          timezone_name=None):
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
                    row_day = _day(row.get(
                        'date' if key == 'events' else 'deadline'))
                    valid_dates = (note['as_of'] == today.isoformat()
                                   and today <= needed <= last_day
                                   and row_day is not None and needed <= row_day)
                except (TypeError, ValueError):
                    valid_dates = False
            source = (_source_for(row, note, sources, body_filter=body_filter)
                      if note and valid_dates else None)
            source_clock = _source_clock(source, timezone_name=timezone_name)
            source_day = source_clock.date() if source_clock else None
            if (source_day is None or today is None
                    or not today - timedelta(days=6) <= source_day <= today):
                source = None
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


def collect_notes(parsed, visible, today):
    """Collect only visible, non-terminal notes in category order."""
    if isinstance(today, datetime):
        today = today.date()
    by_category = {key: [] for key, _label in CATEGORIES}
    dated_identities = {}
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict) or not visible(row):
                continue
            title_key = 'title' if kind == 'event' else 'task'
            identity = (
                kind,
                ' '.join(re.findall(r'[a-z0-9]+', str(
                    row.get(title_key) or '').casefold())),
                ' '.join(re.findall(r'[a-z0-9]+', str(
                    row.get('child') or '').casefold())),
            )
            when = _day(row.get('date' if kind == 'event' else 'deadline'))
            if identity[1] and when is not None:
                dated_identities.setdefault(identity, set()).add(when)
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
                row_day = _day(row.get(
                    'date' if kind == 'event' else 'deadline'))
                title_key = 'title' if kind == 'event' else 'task'
                identity = (
                    kind,
                    ' '.join(re.findall(r'[a-z0-9]+', str(
                        row.get(title_key) or '').casefold())),
                    ' '.join(re.findall(r'[a-z0-9]+', str(
                        row.get('child') or '').casefold())),
                )
                if (note.get('as_of') != today.isoformat()
                        or not today <= needed <= today + timedelta(days=7)
                        or row_day is None or needed > row_day
                        or len(dated_identities.get(identity, ())) > 1):
                    continue
            except (TypeError, ValueError):
                continue
            if not (note.get('_source_gmail_id') or note.get('_source_subject')):
                continue
            by_category[note['category']].append({'kind': kind, 'row': row,
                                                  'note': note})
    remaining = MAX_TOP_NOTES
    groups = []
    for key, label in CATEGORIES:
        entries = by_category[key][:remaining]
        if entries:
            groups.append((label, entries))
            remaining -= len(entries)
        if remaining == 0:
            break
    return groups


def render_notes_html(groups, source_url, already_handled=None):
    already_handled = already_handled or []
    if not groups and not already_handled:
        return ''
    parts = [MARKER]
    if groups:
        parts.extend([
            '<div class="dn-section-heading" style="font-family:Nunito,Arial,'
            'sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:'
            '2.4px;text-transform:uppercase;margin:26px 0 8px 0;">Plan for the week</div>',
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            'style="width:100%;border-collapse:separate;background:#FDF8F3;'
            'border:1px solid #E4DCD0;border-radius:12px;">'])
    row_number = 0
    for label, entries in groups:
        for entry in entries:
            note = entry['note']
            row = entry['row']
            title = str(row.get(
                'title' if entry['kind'] == 'event' else 'task') or '').strip()
            passage = re.sub(r'(?:\*\*|__)(.*?)(?:\*\*|__)', r'\1',
                             note['text'])
            link = source_url(note)
            link_html = (f'<div style="margin-top:6px;"><a href="'
                         f'{_html.escape(link, quote=True)}" style="color:#4A7AE5;'
                         'font-family:Nunito,Arial,sans-serif;font-size:11px;'
                         'font-weight:700;text-decoration:underline;">See email</a>'
                         '</div>' if link else '')
            border = ('border-top:1px solid #E4DCD0;' if row_number else '')
            parts.append(
                f'<tr><td class="dn-plan-label" width="116" valign="top" style="{border}padding:16px '
                '8px 16px 16px;font-family:Nunito,Arial,sans-serif;font-size:10px;'
                'line-height:1.35;font-weight:800;color:#D55A53;letter-spacing:'
                '1.2px;text-transform:uppercase;">'
                + _html.escape(label) + '</td><td class="dn-plan-copy" valign="top" style="'
                f'{border}padding:14px 16px 16px 8px;">'
                '<div style="font-family:Nunito,Arial,sans-serif;font-size:15px;'
                'line-height:1.35;font-weight:800;color:#1A1A1F;">'
                + _html.escape(title) + '</div><div style="margin-top:3px;'
                'font-family:Nunito,Arial,sans-serif;font-size:13px;line-height:'
                '1.45;font-weight:500;color:#4A4A52;">'
                + _html.escape(passage) + '</div>' + link_html + '</td></tr>')
            row_number += 1
    if groups:
        parts.append('</table>')
    parts.append(render_already_handled_html(already_handled, source_url))
    return ''.join(parts)


def render_notes_text(groups, source_url, already_handled=None):
    already_handled = already_handled or []
    if not groups and not already_handled:
        return []
    lines = ['PLAN FOR THE WEEK', '']
    for label, entries in groups:
        lines.append(label.upper())
        for entry in entries:
            note = entry['note']
            row = entry['row']
            lines.append(str(row.get(
                'title' if entry['kind'] == 'event' else 'task') or '').strip())
            lines.append('  ' + re.sub(
                r'(?:\*\*|__)(.*?)(?:\*\*|__)', r'\1', note['text']))
            link = source_url(note)
            if link:
                lines.append('  See email: ' + link)
        lines.append('')
    lines.extend(render_already_handled_text(already_handled, source_url))
    return lines


def render_already_handled_html(records, source_url):
    if not records:
        return ''
    parts = []
    for record in records:
        title = re.sub(r'(?:\*\*|__)(.*?)(?:\*\*|__)', r'\1',
                       record['identity_quote'])
        try:
            confirmed = datetime.strptime(
                record['_source_day'], '%Y-%m-%d').strftime('%b %-d')
        except (TypeError, ValueError):
            confirmed = ''
        meta = ('Confirmed ' + confirmed).strip()
        link = source_url(record)
        link_html = (f'<div style="margin-top:5px;"><a href="'
                     f'{_html.escape(link, quote=True)}" style="color:#3565C7;'
                     'font-family:Nunito,Arial,sans-serif;font-size:11px;'
                     'font-weight:700;text-decoration:underline;">See email</a>'
                     '</div>' if link else '')
        parts.append(
            '<table role="presentation" width="100%" cellpadding="0" '
            'cellspacing="0" style="width:100%;margin-top:12px;background:'
            '#E8EFDF;border:1px solid #D5E0C9;border-radius:12px;"><tr>'
            '<td width="43" valign="top" style="padding:16px 0 16px 16px;">'
            '<span style="display:inline-block;width:27px;height:27px;'
            'border-radius:50%;background:#506342;color:#FFFFFF;text-align:'
            'center;font-family:Nunito,Arial,sans-serif;font-size:17px;'
            'line-height:27px;font-weight:800;">&#10003;</span></td>'
            '<td valign="top" style="padding:15px 16px 16px 0;">'
            '<div style="font-family:Nunito,Arial,sans-serif;font-size:9px;'
            'line-height:1.3;font-weight:800;color:#657A55;letter-spacing:'
            '1.25px;text-transform:uppercase;">Already handled</div>'
            '<div style="margin-top:3px;font-family:Nunito,Arial,sans-serif;'
            'font-size:15px;line-height:1.35;font-weight:800;color:#26321F;">'
            + _html.escape(title) + '</div><div style="margin-top:2px;'
            'font-family:Nunito,Arial,sans-serif;font-size:12px;line-height:'
            '1.45;font-weight:600;color:#506342;">' + _html.escape(meta)
            + '</div>' + link_html + '</td></tr></table>')
    return ''.join(parts)


def render_already_handled_text(records, source_url):
    if not records:
        return []
    lines = ['ALREADY HANDLED']
    for record in records:
        title = re.sub(r'(?:\*\*|__)(.*?)(?:\*\*|__)', r'\1',
                       record['identity_quote'])
        lines.append(title)
        if record.get('_source_day'):
            lines.append('  Confirmed ' + record['_source_day'])
        link = source_url(record)
        if link:
            lines.append('  See email: ' + link)
    lines.append('')
    return lines
