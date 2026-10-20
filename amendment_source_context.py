"""Bounded original-source retrieval for source-backed schedule amendments.

The supplement is intentionally pure. Callers can inject a narrowly scoped
fetcher in the live gather path; previews and tests omit it and never touch a
provider.
"""

import base64
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import html
import re
from urllib.parse import quote

from source_backed_amendments import clock, explicit_old_to_new, names_day


MAX_ORIGINAL_SOURCE_FETCHES = 8
ORIGINAL_SOURCE_TIMEOUT_SECONDS = 15.0


def _text(value):
    return str(value or '').strip()


def _source_id(row):
    return _text((row or {}).get('gmail_id') or (row or {}).get('id'))


def _source_timestamp(row):
    return _text((row or {}).get('source_timestamp') or
                 (row or {}).get('internalDate') or
                 (row or {}).get('internal_date') or
                 (row or {}).get('received_at') or (row or {}).get('date'))


def _parsed_timestamp(value):
    raw = _text(value)
    if not raw:
        return None
    if raw.lstrip('+-').isdigit():
        try:
            numeric = int(raw)
            # Gmail internalDate is milliseconds since the epoch. Supporting
            # seconds as well keeps this parser compatible with stored rows.
            if abs(numeric) >= 100_000_000_000:
                numeric /= 1000
            return datetime.fromtimestamp(numeric, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = parsedate_to_datetime(raw)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _complete_source(row):
    return bool(not ((row or {}).get('truncated') or
                     (row or {}).get('body_truncated')) and
                _source_id(row) and
                _text((row or {}).get('source_mailbox_user_id')) and
                _text((row or {}).get('body')) and
                _parsed_timestamp(_source_timestamp(row)) is not None)


def _event_id(event):
    return _text((event or {}).get('event_id') or (event or {}).get('id'))


def _event_day(event):
    return _text((event or {}).get('start_time') or
                 (event or {}).get('date'))[:10]


def _event_clock(event):
    value = (event or {}).get('time')
    if not value:
        value = _text((event or {}).get('start_time') or
                      (event or {}).get('date'))[11:16]
    return clock(value)


def _schedule_value(state):
    fields = (state or {}).get('schedule_fields') or {}
    start = fields.get('start_time') or {}
    return _text(start.get('value') if isinstance(start, dict) else '')


def _value_day_clock(value):
    raw = _text(value)
    return raw[:10], clock(raw[11:])


def _original_pointer(event, state, *, day, old_clock, new_clock, mailbox):
    """Return an exact prior source pointer for a direct or accepted replay."""
    if (_event_day(event) != day or
            _text((event or {}).get('source_mailbox_user_id')) != mailbox):
        return None

    direct_id = _text((event or {}).get('source_email_id'))
    if _event_clock(event) == old_clock and direct_id:
        return mailbox, direct_id

    origin = (state or {}).get('amendment_identity_origin') or {}
    if not isinstance(origin, dict):
        return None
    old_day, origin_old_clock = _value_day_clock(origin.get('old_value'))
    canonical_day, canonical_clock = _value_day_clock(_schedule_value(state))
    if (not _text(origin.get('source_timestamp')) or
            _text(origin.get('source_mailbox_user_id')) != mailbox or
            not _text(origin.get('source_email_id')) or
            old_day != day or origin_old_clock != old_clock or
            canonical_day != day or canonical_clock != new_clock or
            _event_clock(event) != new_clock):
        return None
    target_title = _text(origin.get('target_title'))
    if target_title and target_title != _text((event or {}).get('title')):
        return None
    return mailbox, _text(origin.get('source_email_id'))


def _candidate_pointers(open_events, state_by_event_id, emails):
    """Yield exact stored source pointers, never a search query or broad scope."""
    states = state_by_event_id if isinstance(state_by_event_id, dict) else {}
    for current in emails or []:
        if not isinstance(current, dict) or not _complete_source(current):
            continue
        amendment = explicit_old_to_new(current.get('body'))
        if not amendment:
            continue
        old_clock, new_clock, body = amendment
        mailbox = _text(current.get('source_mailbox_user_id'))
        for event in open_events or []:
            if not isinstance(event, dict):
                continue
            event_id = _event_id(event)
            day = _event_day(event)
            if not event_id or not day or not names_day(body, day):
                continue
            pointer = _original_pointer(
                event, states.get(event_id) or {}, day=day,
                old_clock=old_clock, new_clock=new_clock, mailbox=mailbox)
            if pointer:
                yield current, pointer


def supplement_amendment_original_sources(open_events, state_by_event_id, emails,
                                          *, fetch_source=None):
    """Append exact original sources needed to re-check an explicit amendment.

    Nothing is fetched without the caller-injected adapter. Every lookup is an
    exact `(mailbox_user_id, source_email_id)` pointer from an already-scoped
    event or a trusted accepted-amendment origin. Invalid or incomplete rows
    simply do not supplement the gathered input.
    """
    result = [dict(row) if isinstance(row, dict) else row for row in (emails or [])]
    if fetch_source is None:
        return result

    present = {
        (_text(row.get('source_mailbox_user_id')), _source_id(row))
        for row in result if isinstance(row, dict) and _source_id(row)
    }
    requested = set()
    for current, pointer in _candidate_pointers(open_events, state_by_event_id, emails):
        if len(requested) >= MAX_ORIGINAL_SOURCE_FETCHES:
            break
        mailbox, source_id = pointer
        if (mailbox, source_id) in present or (mailbox, source_id) in requested:
            continue
        requested.add((mailbox, source_id))
        try:
            fetched = fetch_source(mailbox, source_id)
        except Exception:
            continue
        if (not isinstance(fetched, dict) or
                _source_id(fetched) != source_id or
                _text(fetched.get('source_mailbox_user_id')) != mailbox or
                not _complete_source(fetched)):
            continue
        current_stamp = _parsed_timestamp(_source_timestamp(current))
        original_stamp = _parsed_timestamp(_source_timestamp(fetched))
        if current_stamp is None or original_stamp is None or original_stamp >= current_stamp:
            continue
        result.append(dict(fetched))
        present.add((mailbox, source_id))
    return result


def fetch_original_source(mailbox_user_id, source_id):
    """Fetch one original Gmail message by exact ID for the live gather path.

    This adapter intentionally has no search fallback. It is called only by a
    caller that opted into supplementation; unit tests use injected fakes.
    """
    mailbox = _text(mailbox_user_id)
    requested_id = _text(source_id)
    if not mailbox or not requested_id:
        return None
    try:
        # Source capture does not store originals fetched by id yet; a
        # build that fetches one cannot call its capture complete.
        import source_capture
        source_capture.note_uncaptured('original_by_id', requested_id,
                                       mailbox_user_id=mailbox)
    except Exception:
        pass
    try:
        from auth import get_user_credentials
        import requests
        credentials = get_user_credentials(
            mailbox, refresh_timeout_seconds=ORIGINAL_SOURCE_TIMEOUT_SECONDS)
        token = _text(getattr(credentials, 'token', ''))
        if not token:
            return None
        response = requests.get(
            'https://gmail.googleapis.com/gmail/v1/users/me/messages/' +
            quote(requested_id, safe=''),
            params={'format': 'full'},
            headers={'Authorization': f'Bearer {token}'},
            timeout=ORIGINAL_SOURCE_TIMEOUT_SECONDS)
        if getattr(response, 'status_code', 0) != 200:
            return None
        message = response.json()
    except Exception:
        return None
    try:
        if (not isinstance(message, dict) or
                _text(message.get('id')) != requested_id or
                message.get('truncated') or message.get('body_truncated')):
            return None
        payload = message.get('payload') or {}
        if not isinstance(payload, dict):
            return None
        body, raw_html = _body_only(payload)
        received_at = _text(message.get('internalDate'))
        timestamp = _normalized_timestamp(received_at)
        if not _text(body) or _parsed_timestamp(timestamp) is None:
            return None
        headers = _headers(payload)
        return {
            'gmail_id': requested_id,
            'source_mailbox_user_id': mailbox,
            'source_timestamp': timestamp,
            'date': headers['date'],
            'received_at': received_at,
            'subject': headers['subject'],
            'sender': headers['sender'],
            'body': str(body),
            'raw_html': raw_html,
        }
    except Exception:
        return None


def _headers(payload):
    values = {'subject': '', 'sender': '', 'date': ''}
    names = {'subject': 'subject', 'from': 'sender', 'date': 'date'}
    header_rows = payload.get('headers') or []
    if not isinstance(header_rows, (list, tuple)):
        return values
    for header in header_rows:
        if not isinstance(header, dict):
            continue
        name = names.get(_text(header.get('name')).lower())
        if name and not values[name]:
            values[name] = _text(header.get('value'))
    return values


def _decode_part(body):
    data = (body or {}).get('data') if isinstance(body, dict) else None
    if not data:
        return ''
    try:
        encoded = _text(data)
        encoded += '=' * (-len(encoded) % 4)
        return base64.urlsafe_b64decode(encoded).decode('utf-8', 'replace')
    except (TypeError, ValueError, UnicodeError):
        return ''


def _body_only(payload):
    """Decode inline text MIME parts without reading attachments or links."""
    plain = []
    html = []
    incomplete = False

    def attachment_part(part):
        if _text(part.get('filename')):
            return True
        header_rows = part.get('headers') or []
        if not isinstance(header_rows, (list, tuple)):
            return False
        for header in header_rows:
            if (isinstance(header, dict) and
                    _text(header.get('name')).lower() == 'content-disposition' and
                    'attachment' in _text(header.get('value')).lower()):
                return True
        return False

    def visit(part):
        nonlocal plain, html, incomplete
        if not isinstance(part, dict):
            return
        mime = _text(part.get('mimeType')).lower()
        if mime == 'message/rfc822' or attachment_part(part):
            return
        part_body = part.get('body') if isinstance(part.get('body'), dict) else {}
        if (mime in ('text/plain', 'text/html') and
                part_body.get('attachmentId') and not part_body.get('data')):
            incomplete = True
            return
        decoded = _decode_part(part.get('body'))
        if mime == 'text/plain' and decoded:
            plain.append(decoded)
        elif mime == 'text/html' and decoded:
            html.append(decoded)
        children = part.get('parts') or []
        if not isinstance(children, (list, tuple)):
            incomplete = True
            return
        for child in children:
            visit(child)

    visit(payload)
    if incomplete:
        return '', ''
    raw_html = _html_without_quoted_tail('\n\n'.join(html))
    readable_html = _html_to_readable_text(raw_html)
    return (readable_html or '\n\n'.join(plain)).strip(), raw_html


def _html_without_quoted_tail(value):
    """Discard quoted HTML reply history before it can support an amendment."""
    raw = _text(value)
    quote = re.search(r'<blockquote\b', raw, re.I)
    return raw[:quote.start()] if quote else raw


def _html_to_readable_text(value):
    """Flatten HTML body text while retaining semantic paragraph boundaries."""
    text = html.unescape(_text(value))
    if not text:
        return ''
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.I)
    text = re.sub(r'</?(?:p|li|div|tr|h[1-6])\b[^>]*>', '\n\n', text,
                  flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    lines = []
    previous_blank = True
    for line in text.replace('\xa0', ' ').splitlines():
        cleaned = re.sub(r'[ \t]+', ' ', line).strip()
        if not cleaned:
            if not previous_blank:
                lines.append('')
            previous_blank = True
            continue
        lines.append(cleaned)
        previous_blank = False
    return '\n'.join(lines).strip()


def _normalized_timestamp(value):
    parsed = _parsed_timestamp(value)
    return parsed.isoformat() if parsed is not None else ''
