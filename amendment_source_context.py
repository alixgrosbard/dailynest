"""Bounded original-source retrieval for source-backed schedule amendments.

The supplement is intentionally pure. Callers can inject a narrowly scoped
fetcher in the live gather path; previews and tests omit it and never touch a
provider.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from source_backed_amendments import clock, explicit_old_to_new, names_day


MAX_ORIGINAL_SOURCE_FETCHES = 8


def _text(value):
    return str(value or '').strip()


def _source_id(row):
    return _text((row or {}).get('gmail_id') or (row or {}).get('id'))


def _source_timestamp(row):
    return _text((row or {}).get('source_timestamp') or
                 (row or {}).get('received_at') or (row or {}).get('date'))


def _parsed_timestamp(value):
    raw = _text(value)
    if not raw:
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
        from auth import get_user_credentials
        from gmail_client import GmailClient
        credentials = get_user_credentials(mailbox)
        if not credentials:
            return None
        details = GmailClient(credentials=credentials)._get_email_details(
            requested_id, include_source_parts=False)
    except Exception:
        return None
    if (not isinstance(details, dict) or _source_id(details) != requested_id or
            details.get('truncated') or details.get('body_truncated')):
        return None
    body = details.get('_source_archive_body')
    if body is None:
        body = details.get('body')
    timestamp = _source_timestamp(details)
    if not _text(body) or _parsed_timestamp(timestamp) is None:
        return None
    return {
        'gmail_id': requested_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': timestamp,
        'date': _text(details.get('date')),
        'received_at': _text(details.get('received_at')),
        'subject': _text(details.get('subject')),
        'sender': _text(details.get('sender')),
        'body': str(body),
        'raw_html': str(details.get('raw_html') or ''),
    }
