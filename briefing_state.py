"""Authoritative source-owned state shared by the briefing and SMS.

The writer may propose a structured update, but this module accepts it only
when it names an existing row owned by the user and cites a source in the
current input with that source's actual timestamp. Ambiguous updates fail
softly so the rest of the briefing can continue.
"""

import json
import hashlib
import re
import sqlite3
from datetime import datetime
from email.utils import parsedate_to_datetime


def ensure_briefing_state_schema(cursor):
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS briefing_item_state (
            user_id TEXT NOT NULL,
            item_kind TEXT NOT NULL CHECK(item_kind IN ('event', 'action')),
            item_id TEXT NOT NULL,
            canceled INTEGER NOT NULL DEFAULT 0,
            linked_event_id TEXT,
            source_series_key TEXT,
            source_email_id TEXT NOT NULL,
            source_timestamp TEXT NOT NULL,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            revision INTEGER NOT NULL DEFAULT 1,
            provenance_json TEXT NOT NULL,
            PRIMARY KEY (user_id, item_kind, item_id)
        )
    ''')
    cursor.execute('''
        CREATE INDEX IF NOT EXISTS idx_briefing_state_linked_event
        ON briefing_item_state(user_id, linked_event_id)
    ''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS briefing_schedule_changes (
        change_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        event_id TEXT NOT NULL, field TEXT NOT NULL,
        old_value TEXT NOT NULL, new_value TEXT NOT NULL,
        source_email_id TEXT NOT NULL, source_timestamp TEXT NOT NULL,
        evidence_quote TEXT NOT NULL, accepted_at TEXT NOT NULL
    )''')
    cursor.execute('''CREATE INDEX IF NOT EXISTS idx_briefing_schedule_changes_user_event
        ON briefing_schedule_changes(user_id,event_id,accepted_at)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS briefing_change_claims (
        change_id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
        owner_id TEXT NOT NULL, claimed_at TEXT NOT NULL
    )''')


def _source_map(current_sources):
    out = {}
    for source in current_sources or []:
        if not isinstance(source, dict):
            continue
        source_id = str(source.get('gmail_id') or source.get('id') or '').strip()
        timestamp = _source_clock(source.get('source_timestamp') or
                                  source.get('date') or
                                  source.get('received_at'))
        if source_id and timestamp:
            out[source_id] = {
                'source_email_id': source_id,
                'timestamp': timestamp,
                'source_series_key': source.get('source_series_key'),
                'body': str(source.get('body') or ''),
                'mailbox_user_id': str(
                    source.get('source_mailbox_user_id') or '').strip(),
                'subject': str(source.get('subject') or '').strip(),
                'sender': str(source.get('sender') or '').strip(),
                'truncated': bool(source.get('truncated')),
                'body_truncated': bool(source.get('body_truncated')),
            }
    return out


def _source_clock(value):
    raw = str(value or '').strip()
    if not raw:
        return ''
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed is None:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            return ''
    if parsed.tzinfo is not None:
        from datetime import timezone
        parsed = parsed.astimezone(timezone.utc)
        return parsed.isoformat(sep=' ', timespec='seconds')
    return parsed.isoformat(sep=' ', timespec='seconds')


def _clock_value(value):
    normalized = _source_clock(value)
    if not normalized:
        return None
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        from datetime import timezone
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _application_timestamp(commit, applied_at):
    """Resolve the caller-owned application clock before any writes."""
    if applied_at is None:
        if not commit:
            raise ValueError('valid applied_at is required when commit=False')
        return datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    normalized = _source_clock(applied_at)
    if not normalized:
        raise ValueError('valid applied_at is required')
    return normalized


def _date(value):
    return str(value or '')[:10]


def _clock_hhmm(value):
    """Normalize stored and spoken clock forms for receipt comparison."""
    normalized = re.sub(r'\s+', ' ', str(value or '').strip()).replace('.', '')
    for fmt in ('%I:%M %p', '%I %p', '%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(
                normalized.upper() if '%p' in fmt else normalized,
                fmt).strftime('%H:%M')
        except ValueError:
            continue
    return ''


_SOURCE_WRAPPED_URL_RE = re.compile(
    r'\(\s*(?:https?://|www\.)[^\s)\]>]+\s*\)', re.IGNORECASE)
_SOURCE_URL_RE = re.compile(r'(?:https?://|www\.)[^\s)\]>]+', re.IGNORECASE)
_SOURCE_INLINE_EMAIL_RE = re.compile(
    r'<[a-z0-9!#$%&\'*+/=?^_`{|}~-]+'
    r'(?:\.[a-z0-9!#$%&\'*+/=?^_`{|}~-]+)*'
    r'@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    r'(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+>',
    re.IGNORECASE)
_SOURCE_QUOTE_PREFIX_RE = re.compile(r'(?m)^[ \t]*(?:>[ \t]*)+')


def _source_quote_in_body(body, quote):
    """Match exact quote words, allowing transport-only gaps."""
    normalized_quote = re.sub(r'\s+', ' ', str(quote or '').strip()).casefold()
    if not normalized_quote:
        return False
    raw = str(body or '').casefold()
    raw_normalized = re.sub(r'\s+', ' ', raw).strip()
    if normalized_quote in raw_normalized:
        return True
    raw = _SOURCE_QUOTE_PREFIX_RE.sub('', raw)
    if normalized_quote in re.sub(r'\s+', ' ', raw).strip():
        return True
    # Some quoted email bodies render an inline address between words. Treat
    # only a syntactically valid angle-bracket email as transport markup.
    without_urls = _SOURCE_WRAPPED_URL_RE.sub(' ', raw)
    without_urls = _SOURCE_INLINE_EMAIL_RE.sub(' ', without_urls)
    without_urls = _SOURCE_URL_RE.sub(' ', without_urls)
    without_urls = re.sub(r'\s+', ' ', without_urls).strip()
    return normalized_quote in without_urls


def _child(value):
    return str(value or '').strip().casefold()


def _target(conn, kind, item_id, user_id):
    if kind == 'event':
        return conn.execute(
            'SELECT * FROM pending_events WHERE event_id=? AND user_id=?',
            (item_id, user_id)).fetchone()
    if kind == 'action':
        return conn.execute(
            'SELECT * FROM action_items WHERE item_id=? AND user_id=?',
            (item_id, user_id)).fetchone()
    return None


def _locked_target(conn, kind, item_id, user_id):
    """Read one mutation target under its backend's write serialization."""
    if kind == 'event':
        query = 'SELECT * FROM pending_events WHERE event_id=? AND user_id=?'
    elif kind == 'action':
        query = 'SELECT * FROM action_items WHERE item_id=? AND user_id=?'
    else:
        return None
    # SQLite's transaction-level write lock is acquired by the public
    # mutation wrapper before this read; it has no row-level FOR UPDATE.
    return conn.execute(query, (item_id, user_id)).fetchone()


def _parent_date_conflict(conn, user_id, kind, item_id, values):
    if 'start_time' not in values:
        return False
    try:
        return conn.execute(
            'SELECT 1 FROM parent_item_decisions WHERE user_id=? '
            'AND item_kind=? AND item_id=? AND undone_at IS NULL '
            "AND COALESCE(old_date,'')<>COALESCE(new_date,'') LIMIT 1",
            (user_id, kind, item_id)).fetchone() is not None
    except Exception:
        return False


def _valid_link(conn, user_id, action, event_id):
    event = _target(conn, 'event', event_id, user_id)
    if event is None:
        return False
    return (bool(_child(action['child_name'])) and
            _child(action['child_name']) == _child(event['child_name']) and
            bool(_date(action['deadline'])) and
            _date(action['deadline']) == _date(event['start_time']))


def _bound_context_for_amendment(target, source_id, source, source_timestamp,
                                 old_value, old_clock, new_value, previous,
                                 all_sources):
    """Re-derive a school expansion from the exact original source only."""
    try:
        from bound_school_context import derive_bound_school_context
        mailbox = str(target['source_mailbox_user_id'] or '').strip()
        if not mailbox or mailbox != str(source.get('mailbox_user_id') or '').strip():
            return None
        origin = {}
        if previous is not None:
            provenance = json.loads(previous['provenance_json'] or '{}')
            origin = provenance.get('amendment_identity_origin') or {}
        if origin:
            canonical = ((json.loads(previous['provenance_json'] or '{}').get(
                'schedule_fields') or {}).get('start_time') or {})
            if (not isinstance(origin, dict) or
                    str(origin.get('source_mailbox_user_id') or '') != mailbox or
                    str(origin.get('old_value') or '') != old_value or
                    str(origin.get('target_title') or '') != str(target['title'] or '') or
                    str(canonical.get('value') or '') != new_value or
                    str(target['source_email_id'] or '') != source_id):
                return None
            original_id = str(origin.get('source_email_id') or '').strip()
        else:
            original_id = str(target['source_email_id'] or '').strip()
            if not original_id or original_id == source_id:
                return None
        original = (all_sources or {}).get(original_id)
        if original is None:
            return None
        raw_original = {
            'gmail_id': original_id,
            'source_mailbox_user_id': original.get('mailbox_user_id'),
            'source_timestamp': original.get('timestamp'),
            'subject': original.get('subject'),
            'body': original.get('body'),
            'truncated': bool(original.get('truncated')),
            'body_truncated': bool(original.get('body_truncated')),
        }
        return derive_bound_school_context(
            str(target['title'] or ''), old_value[:10], old_clock, raw_original,
            expected_source_id=original_id, expected_mailbox=mailbox,
            amendment_timestamp=source_timestamp)
    except (AttributeError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _self_contained_amendment_ok(update, target, source, source_timestamp,
                                 previous=None, all_sources=None):
    """Validate the exceptional old-to-new source statement at write time."""
    try:
        from source_backed_amendments import (
            SOURCE_BACKED_AMENDMENT_PROOF, explicit_old_to_new,
            amendment_identity_matches, names_day)
        claim = update.get('_source_backed_amendment') or {}
        if claim.get('proof') is not SOURCE_BACKED_AMENDMENT_PROOF:
            return False
        if source.get('truncated') or source.get('body_truncated'):
            return False
        values = update.get('values') or {}
        if set(values) != {'start_time'}:
            return False
        if target['dismissed_at'] or target['hidden_at']:
            return False
        if previous is not None and previous['canceled']:
            return False
        source_mailbox = str(source.get('mailbox_user_id') or '').strip()
        target_mailbox = str(target['source_mailbox_user_id'] or '').strip()
        if not source_mailbox or source_mailbox != target_mailbox:
            return False
        amended = explicit_old_to_new(source.get('body'))
        if not amended:
            return False
        old_clock, new_clock, body = amended
        old_value = _normalized_schedule_value('start_time', target['start_time'])
        new_value = _normalized_schedule_value('start_time', values.get('start_time'))
        bound_context = _bound_context_for_amendment(
            target, str(source.get('source_email_id') or ''), source,
            source_timestamp, old_value, old_clock, new_value, previous,
            all_sources)
        if (not old_value or not new_value or old_value == new_value or
                old_value[:10] != new_value[:10] or
                claim.get('old_value') != old_value or
                claim.get('new_value') != new_value or
                old_value[11:16] != old_clock or new_value[11:16] != new_clock or
                not names_day(body, old_value[:10]) or
                not amendment_identity_matches(
                    target['title'], source.get('body'), old_value[:10],
                    new_clock, bound_context)):
            return False
        claim['_derived_bound_context'] = bound_context
        prior = _clock_value(source_timestamp)
        old_timestamp = _clock_value(
            previous['source_timestamp'] if previous is not None else
            target['created_at'])
        source_day = datetime.fromisoformat(source_timestamp).date()
        occurrence_day = datetime.strptime(old_value[:10], '%Y-%m-%d').date()
        return bool(prior is not None and old_timestamp is not None and
                    prior > old_timestamp and
                    abs((source_day - occurrence_day).days) <= 31)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _source_backed_activity_detail(title, body, day, new_clock,
                                   bound_context=None):
    """Return one explicitly labelled companion activity, if unambiguous.

    An amendment can mention a separately timed pre-event activity.  Keep it
    as context, never as a second schedule change or inferred event clock.
    """
    try:
        from source_backed_amendments import amendment_identity_context
        context = amendment_identity_context(
            title, body, day, new_clock, bound_context)
        if not context:
            return ''
        matches = list(re.finditer(
            r'\b(?:events?|activities?)\s+start\s+at\s+'
            r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\s*\.',
            context, re.I))
        return matches[0].group(0).strip() if len(matches) == 1 else ''
    except (AttributeError, TypeError, ValueError):
        return ''


def _skip(bucket, update, reason):
    bucket.append({'kind': update.get('kind'),
                   'item_id': update.get('item_id'), 'reason': reason})


def _quote_in_source(quote, body):
    return re.sub(r'\s+', ' ', str(quote or '')).strip() in \
        re.sub(r'\s+', ' ', str(body or '')).strip()


def _normalized_schedule_value(field, value):
    raw = str(value or '').strip()
    if not raw:
        return ''
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return ''
    if parsed.tzinfo is not None:
        return ''
    # A date-only source establishes a day, not a midnight clock. Keep that
    # distinction so later mail which supplies a time is not called a move.
    if not re.search(r'(?:T|\s)\d{1,2}:\d{2}', raw):
        return parsed.strftime('%Y-%m-%d')
    return parsed.strftime('%Y-%m-%d %H:%M:%S')


def _quote_supports_schedule_value(field, value, quote):
    """Require the new date and every stated clock in the field quote."""
    lowered = str(quote or '').casefold()
    if any(term in lowered for term in (
            'would it be possible', 'planning', 'tentative', 'proposed',
            'might be', 'could be', 'if possible', '?')):
        return False
    normalized = _normalized_schedule_value(field, value)
    if not normalized:
        return False
    parsed = datetime.fromisoformat(normalized)
    date_forms = [parsed.strftime('%Y-%m-%d'), parsed.strftime('%B %-d'),
                  parsed.strftime('%b %-d')]
    if not any(re.search(r'(?<!\w)' + re.escape(form.casefold()) +
                         r'(?:st|nd|rd|th)?(?!\d)', lowered)
               for form in date_forms):
        return False
    years = re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', lowered)
    if len(set(years)) > 1 or (years and str(parsed.year) not in years):
        return False
    written_dates = re.findall(
        r'\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
        r'jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|'
        r'dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?\b', lowered)
    iso_dates = re.findall(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)', lowered)
    if len(set(written_dates + iso_dates)) > 1:
        return False
    has_clock = len(normalized) > 10
    if has_clock:
        range_pattern = (r'(?<!\d)(\d{1,2}(?::\d{2})?)\s*(am|pm)?\s*'
                         r'(?:-|–|—|to)\s*(\d{1,2}(?::\d{2})?)\s*'
                         r'(am|pm)(?!\w)')
        ranges = re.findall(range_pattern, lowered.replace('.', ''))
        if len(ranges) > 1:
            return False
        range_match = re.search(range_pattern, lowered.replace('.', ''))
        if range_match:
            first, first_meridiem, last, last_meridiem = range_match.groups()
            first_meridiem = first_meridiem or last_meridiem
            endpoint = ((first, first_meridiem) if field == 'start_time'
                        else (last, last_meridiem))
            try:
                endpoint_clock = datetime.strptime(
                    f'{endpoint[0]} {endpoint[1]}', '%I:%M %p'
                    if ':' in endpoint[0] else '%I %p')
            except ValueError:
                return False
            return (endpoint_clock.hour, endpoint_clock.minute) == \
                (parsed.hour, parsed.minute)
        standalone_clocks = re.findall(
            r'(?<!\d)\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)(?!\w)',
            lowered)
        if len(standalone_clocks) != 1:
            return False
        if field == 'end_time':
            if not re.search(r'\b(?:end(?:s|ing)?|until|through)\b', lowered):
                return False
        elif re.search(r'\b(?:end(?:s|ing)?|until|through)\b', lowered):
            return False
        clock_forms = {parsed.strftime('%-I:%M %p').casefold(),
                       parsed.strftime('%H:%M').casefold()}
        if parsed.minute == 0:
            clock_forms.add(parsed.strftime('%-I %p').casefold())
        compact = re.sub(r'\s+', '', lowered).replace('.', '')
        if not any(re.search(r'(?<!\d)' + re.escape(
                       re.sub(r'\s+', '', form).replace('.', '')) + r'(?!\d)',
                       compact) for form in clock_forms):
            return False
    return True


def _schedule_change_id(user_id, item_id, field, old_value, new_value,
                        source_id, source_timestamp):
    material = '\0'.join((user_id, item_id, field, old_value, new_value,
                          source_id, source_timestamp))
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def _source_receipt_for_item(target, kind, item_id, source):
    """Build a receipt only from an exact persisted row and fetched source."""
    candidate = source.get('_source_receipt') if isinstance(source, dict) else None
    if not isinstance(candidate, dict):
        return None
    source_id = str(source.get('gmail_id') or '').strip()
    mailbox = str(source.get('source_mailbox_user_id') or '').strip()
    if source.get('truncated') or source.get('body_truncated'):
        return None
    quote = str(candidate.get('source_quote') or '').strip()
    if (str(candidate.get('item_id') or '').strip() != str(item_id or '').strip()
            or str(candidate.get('kind') or '').strip() != kind
            or str(candidate.get('source_email_id') or '').strip() != source_id
            or str(candidate.get('source_mailbox_user_id') or '').strip() != mailbox
            or not quote
            or not _source_quote_in_body(source.get('body'), quote)):
        return None
    source_subject = str(source.get('subject') or '').strip()
    source_sender = str(source.get('sender') or '').strip()
    if (str(candidate.get('source_subject') or '').strip() != source_subject or
            str(candidate.get('source_sender') or '').strip() != source_sender):
        return None
    values = {
        'title': str(target['title'] or '').strip() if kind == 'event' else '',
        'task': str(target['task'] or '').strip() if kind == 'action' else '',
        'date': str(target['start_time'] or '')[:10] if kind == 'event' else '',
        'deadline': str(target['deadline'] or '')[:10] if kind == 'action' else '',
        'time': str(target['start_time'] or '')[11:16] if kind == 'event' else '',
        'child': str(target['child_name'] or '').strip(),
    }
    if kind == 'event' and 'description' in target.keys():
        values['description'] = str(target['description'] or '').strip()
    for field, value in values.items():
        candidate_value = str(candidate.get(field) or '')
        if field == 'time' and candidate_value and value:
            # The writer can display a start-to-end range while the stored
            # event keeps the start clock. Compare that first clock rather
            # than rejecting an otherwise exact original-source receipt.
            first_clock = re.split(
                r'\s*(?:\bto\b|[–—-])\s*', candidate_value,
                maxsplit=1, flags=re.I)[0]
            first_clock = re.sub(
                r'(?<=\d)\s*(am|pm)\b', r' \1', first_clock, flags=re.I)
            candidate_value = _clock_hhmm(first_clock)
        if field in candidate and candidate_value != value:
            return None
    # Descriptions are editorial summaries and may paraphrase the source.
    # Keep one only when the exact text is independently present. The source
    # receipt must not make an arbitrary editorial paraphrase look sourced.
    description = str(candidate.get('description') or '').strip()
    description_proven = bool(
        description and _source_quote_in_body(source.get('body'), description))
    if not description_proven:
        values.pop('description', None)
    return {
        'version': 1, 'kind': kind, 'item_id': str(item_id), **values,
        'source_kind': 'email', 'source_ref': source_id,
        '_source_binding_ref': source_id,
        'source_quote': quote, 'source_evidence': {},
        'source_email_id': source_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': _source_clock(source.get('source_timestamp') or
                                          source.get('date') or
                                          source.get('received_at')),
        'source_subject': source_subject, 'source_sender': source_sender,
        'source_body_digest': hashlib.sha256(
            str(source.get('body') or '').encode()).hexdigest(),
        **({'description': description} if description_proven else {}),
    }


def _register_item_source(conn, user_id, kind, item_id, source):
    """Record the original source clock before later mail may revise a row."""
    target = _locked_target(conn, kind, item_id, user_id)
    sources = _source_map([source])
    if target is None or len(sources) != 1:
        return False
    source_id, metadata = next(iter(sources.items()))
    receipt = _source_receipt_for_item(target, kind, item_id, source)
    target_source_id = str(target['source_email_id'] or '').strip() \
        if 'source_email_id' in target.keys() else ''
    if target_source_id and source_id != target_source_id:
        return False
    existing = conn.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=? AND item_kind=? '
        'AND item_id=?', (user_id, kind, item_id)).fetchone()
    if receipt is not None:
        receipt['revision'] = int(existing['revision']) if existing is not None else 0
    schedule_fields = {}
    if kind == 'event':
        evidence = source.get('_schedule_field_evidence') or {}
        if isinstance(evidence, dict):
            for field in ('start_time', 'end_time'):
                value = _normalized_schedule_value(
                    field, target[field] if field in target.keys() else None)
                quote = str(evidence.get(field) or '').strip()
                if (value and len(quote.split()) >= 3 and
                        _quote_in_source(quote, metadata['body']) and
                        _quote_supports_schedule_value(field, value, quote)):
                    schedule_fields[field] = {
                        'value': value, 'evidence_quote': quote,
                        'source_email_id': source_id,
                        'source_timestamp': metadata['timestamp']}
    if existing is not None:
        # A first pass may have established identity before the writer supplied
        # exact old-field evidence. Permit proof enrichment only from that same
        # original source and only for values still stored unchanged.
        if source_id != existing['source_email_id']:
            return True
        try:
            old_provenance = json.loads(existing['provenance_json'] or '{}')
        except (TypeError, ValueError):
            old_provenance = {}
        merged = dict(old_provenance.get('schedule_fields') or {})
        merged.update(schedule_fields)
        changed = merged != (old_provenance.get('schedule_fields') or {})
        if changed:
            old_provenance['schedule_fields'] = merged
        if receipt is not None:
            old_provenance['source_receipt'] = receipt
            changed = True
        if changed:
            conn.execute('UPDATE briefing_item_state SET provenance_json=? '
                         'WHERE user_id=? AND item_kind=? AND item_id=?',
                         (json.dumps(old_provenance, sort_keys=True), user_id,
                          kind, item_id))
            conn.commit()
        return True
    provenance = json.dumps({
        'source_email_ids': [source_id],
        'source_timestamp': metadata['timestamp'],
        'schedule_fields': schedule_fields,
        **({'source_receipt': receipt} if receipt is not None else {}),
    }, sort_keys=True)
    conn.execute('''INSERT INTO briefing_item_state
        (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
         source_email_id,source_timestamp,applied_at,revision,provenance_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
        (user_id, kind, item_id, 0, None, metadata.get('source_series_key'),
         source_id, metadata['timestamp'],
         datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), 0, provenance))
    conn.commit()
    return True


def register_item_source(conn, user_id, kind, item_id, source):
    """Register source provenance while serializing SQLite mutations."""
    started = isinstance(conn, sqlite3.Connection) and not conn.in_transaction
    if started:
        conn.execute('BEGIN IMMEDIATE')
    try:
        result = _register_item_source(conn, user_id, kind, item_id, source)
        if started and not conn.in_transaction:
            return result
        if started:
            conn.commit()
        return result
    except Exception:
        if started:
            conn.rollback()
        raise


def _apply_state_updates(conn, user_id, updates, current_sources,
                          schedule_only=False, *, commit=True, applied_at=None):
    """Apply independently validated writer proposals to existing rows.

    The default commits once on success, preserving existing callers. Set
    ``commit=False`` to leave transaction ownership with the caller; that mode
    requires a valid caller-supplied ``applied_at`` used for every application
    and schedule-change receipt written by this call.
    """
    applied_at = _application_timestamp(commit, applied_at)
    result = {'accepted': [], 'skipped': [], 'conflicts': []}
    sources = _source_map(current_sources)
    for raw in updates or []:
        update = raw if isinstance(raw, dict) else {}
        kind = str(update.get('kind') or '').strip()
        item_id = str(update.get('item_id') or '').strip()
        target = _locked_target(conn, kind, item_id, user_id)
        if target is None:
            _skip(result['skipped'], update, 'unknown_or_foreign_target')
            continue
        evidence_ids = update.get('source_email_ids') or []
        if isinstance(evidence_ids, str):
            evidence_ids = [evidence_ids]
        evidence_ids = [str(x).strip() for x in evidence_ids if str(x).strip()]
        matching = [sid for sid in evidence_ids if sid in sources]
        if not matching:
            _skip(result['skipped'], update, 'unproven_source')
            continue
        source_id = matching[0]
        source_timestamp = sources[source_id]['timestamp']
        claimed_timestamp = _source_clock(update.get('source_timestamp'))
        if claimed_timestamp and claimed_timestamp != source_timestamp:
            _skip(result['skipped'], update, 'source_timestamp_mismatch')
            continue
        quote = str(update.get('evidence_quote') or '').strip()
        source_body = sources[source_id].get('body') or ''
        semantic_change = bool(update.get('status') or update.get('values') or
                               update.get('linked_event_id'))
        if semantic_change and (len(quote.split()) < 3 or
                                not _quote_in_source(quote, source_body)):
            _skip(result['skipped'], update, 'unproven_evidence_quote')
            continue
        source_series_key = update.get('source_series_key')
        if source_series_key:
            series_quote = str(update.get('series_key_evidence') or '').strip()
            namespaced = (str(source_series_key).startswith(('https://', 'urn:')))
            if (not namespaced or len(series_quote.split()) < 2 or
                    series_quote not in source_body or
                    str(source_series_key) not in source_body):
                _skip(result['skipped'], update, 'unproven_series_key')
                continue

        values = update.get('values') or {}
        if not isinstance(values, dict):
            _skip(result['skipped'], update, 'invalid_values')
            continue
        status = str(update.get('status') or '').strip().lower()
        schedule_fields = {'start_time', 'end_time'} if schedule_only \
            else {'start_time'}
        unknown_values = set(values) - schedule_fields
        if (unknown_values or (kind != 'event' and values) or
                any(not _source_clock(values[field]) for field in values)):
            _skip(result['skipped'], update, 'invalid_values')
            continue
        if schedule_only:
            if (kind != 'event' or update.get('confirmed') is not True or
                    status or update.get('linked_event_id') or not values):
                _skip(result['skipped'], update, 'unconfirmed_schedule_change')
                continue
            field_quotes = update.get('field_quotes') or {}
            if not isinstance(field_quotes, dict):
                _skip(result['skipped'], update, 'unproven_field_value')
                continue
        previous = conn.execute(
            'SELECT * FROM briefing_item_state WHERE user_id=? '
            'AND item_kind=? AND item_id=?', (user_id, kind, item_id)).fetchone()
        self_contained_amendment = bool(
            schedule_only and _self_contained_amendment_ok(
                update, target, {**sources[source_id], 'source_email_id': source_id},
                source_timestamp, previous, sources))
        if (schedule_only and update.get('_source_backed_amendment') and
                not self_contained_amendment):
            _skip(result['skipped'], update, 'unproven_self_contained_amendment')
            continue
        allowed_statuses = {'canceled', 'active'} if kind == 'event' else {'completed'}
        if status and status not in allowed_statuses:
            _skip(result['skipped'], update, 'invalid_status')
            continue

        if previous is None and not self_contained_amendment:
            _skip(result['skipped'], update, 'missing_source_baseline')
            continue
        only_series_metadata = bool(update.get('source_series_key')) and not (
            update.get('status') or update.get('values') or
            update.get('linked_event_id'))
        if (previous is not None and not self_contained_amendment and
                not only_series_metadata and
                not schedule_only and
                _clock_value(source_timestamp) <=
                _clock_value(previous['source_timestamp'])):
            _skip(result['skipped'], update, 'stale_source')
            continue

        linked_event_id = str(update.get('linked_event_id') or '').strip() or None
        if linked_event_id and (kind != 'action' or
                                not _valid_link(conn, user_id, target,
                                                linked_event_id)):
            _skip(result['skipped'], update, 'invalid_event_link')
            continue

        if _parent_date_conflict(conn, user_id, kind, item_id, values):
            _skip(result['conflicts'], update, 'parent_decision_conflict')
            continue

        accepted_schedule = []
        if schedule_only:
            if self_contained_amendment:
                old_value = _normalized_schedule_value(
                    'start_time', target['start_time'])
                new_value = _normalized_schedule_value(
                    'start_time', values.get('start_time'))
                accepted_schedule.append((
                    'start_time', old_value, new_value, source_body,
                    _schedule_change_id(user_id, item_id, 'start_time',
                                        old_value, new_value, source_id,
                                        source_timestamp)))
            else:
                for field, new_raw in values.items():
                    old_raw = target[field]
                    old_value = _normalized_schedule_value(field, old_raw)
                    new_value = _normalized_schedule_value(field, new_raw)
                    field_quote = str(field_quotes.get(field) or '').strip()
                    old_clock = len(old_value) > 10
                    new_clock = len(new_value) > 10
                    if (not old_value or not new_value or old_value == new_value or
                            old_clock != new_clock or
                            len(field_quote.split()) < 3 or
                            not _quote_in_source(field_quote, source_body) or
                            not _quote_supports_schedule_value(
                                field, new_value, field_quote)):
                        continue
                    try:
                        baseline = json.loads(previous['provenance_json'] or '{}')
                    except (TypeError, ValueError):
                        baseline = {}
                    old_proof = (baseline.get('schedule_fields') or {}).get(field) or {}
                    if (old_proof.get('value') != old_value or
                            not old_proof.get('evidence_quote') or
                            not old_proof.get('source_timestamp') or
                            _clock_value(source_timestamp) <=
                            _clock_value(old_proof.get('source_timestamp'))):
                        continue
                    change_id = _schedule_change_id(
                        user_id, item_id, field, old_value, new_value,
                        source_id, source_timestamp)
                    accepted_schedule.append((field, old_value, new_value,
                                              field_quote, change_id))
            if not accepted_schedule:
                _skip(result['skipped'], update, 'unproven_field_value')
                continue
            accepted_values = {field: new for field, _old, new, _quote, _cid
                               in accepted_schedule}
            candidate_start = accepted_values.get(
                'start_time', _normalized_schedule_value(
                    'start_time', target['start_time']))
            candidate_end = accepted_values.get(
                'end_time', _normalized_schedule_value(
                    'end_time', target['end_time']
                    if 'end_time' in target.keys() else None))
            start_dt = datetime.fromisoformat(candidate_start) \
                if candidate_start else None
            end_dt = datetime.fromisoformat(candidate_end) \
                if candidate_end else None
            invalid_range = bool(
                start_dt and end_dt and
                (end_dt.date() < start_dt.date() or
                 (end_dt.date() == start_dt.date() and
                  len(candidate_start) > 10 and len(candidate_end) > 10 and
                  end_dt <= start_dt)))
            if invalid_range:
                _skip(result['skipped'], update, 'invalid_schedule_range')
                continue

        if kind == 'event':
            allowed = ({field: new for field, _old, new, _quote, _cid
                        in accepted_schedule} if schedule_only else
                       {k: values[k] for k in ('start_time',)
                        if k in values and str(values[k]).strip()})
            if allowed:
                if self_contained_amendment:
                    allowed.update({
                        'source_email_id': source_id,
                        'source_mailbox_user_id': sources[source_id][
                            'mailbox_user_id'],
                        'source_subject': sources[source_id]['subject'],
                        'source_sender': sources[source_id]['sender'],
                    })
                    activity_detail = _source_backed_activity_detail(
                        target['title'], source_body, new_value[:10],
                        new_value[11:16],
                        (update.get('_source_backed_amendment') or {}).get(
                            '_derived_bound_context'))
                    prior_description = str(target['description'] or '').strip()
                    if (activity_detail and activity_detail.casefold() not in
                            prior_description.casefold()):
                        allowed['description'] = ' '.join(part for part in (
                            prior_description, activity_detail) if part)
                assignments = ','.join(f'{field}=?' for field in allowed)
                conn.execute(f'UPDATE pending_events SET {assignments} '
                             'WHERE event_id=? AND user_id=?',
                             (*allowed.values(), item_id, user_id))
            # A newer, explicitly cited reinstatement clears cancellation.
            # A date edit alone retains it.
            canceled = (1 if status == 'canceled' else 0 if status == 'active'
                        else int(previous['canceled']) if previous is not None
                        else 0)
        else:
            if status == 'completed':
                conn.execute('UPDATE action_items SET done=1, done_at=? '
                             'WHERE item_id=? AND user_id=?',
                             (source_timestamp, item_id, user_id))
            canceled = 0

        revision = int(previous['revision']) + 1 if previous is not None else 1
        provenance_row = {'source_email_ids': evidence_ids,
                          'source_timestamp': source_timestamp}
        if schedule_only:
            try:
                prior_provenance = json.loads(
                    previous['provenance_json'] if previous is not None else '{}')
            except (TypeError, ValueError):
                prior_provenance = {}
            schedule_provenance = dict(
                prior_provenance.get('schedule_fields') or {})
            schedule_provenance.update({
                field: {'value': new_value, 'evidence_quote': field_quote,
                        'source_email_id': source_id,
                        'source_timestamp': source_timestamp}
                for field, _old_value, new_value, field_quote, _change_id
                in accepted_schedule})
            provenance_row['schedule_fields'] = schedule_provenance
            bound_context = ((update.get('_source_backed_amendment') or {}).get(
                '_derived_bound_context'))
            if self_contained_amendment and isinstance(bound_context, dict):
                provenance_row['amendment_identity_origin'] = {
                    'source_email_id': str(
                        bound_context.get('source_email_id') or ''),
                    'source_mailbox_user_id': str(
                        bound_context.get('source_mailbox_user_id') or ''),
                    'source_timestamp': str(
                        bound_context.get('source_timestamp') or ''),
                    'old_value': str(bound_context.get('old_value') or ''),
                    'target_title': str(bound_context.get('target_title') or ''),
                }
        provenance = json.dumps(provenance_row, sort_keys=True)
        conn.execute('''
            INSERT INTO briefing_item_state
                (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
                 source_email_id,source_timestamp,applied_at,revision,
                 provenance_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id,item_kind,item_id) DO UPDATE SET
                canceled=excluded.canceled,
                linked_event_id=COALESCE(excluded.linked_event_id,
                                         briefing_item_state.linked_event_id),
                source_series_key=COALESCE(excluded.source_series_key,
                                           briefing_item_state.source_series_key),
                source_email_id=excluded.source_email_id,
                source_timestamp=excluded.source_timestamp,
                applied_at=excluded.applied_at,
                revision=excluded.revision,
                provenance_json=excluded.provenance_json
        ''', (user_id, kind, item_id, canceled, linked_event_id,
              source_series_key, source_id,
              source_timestamp, applied_at,
              revision, provenance))
        accepted_row = {'kind': kind, 'item_id': item_id,
                        'revision': revision}
        if schedule_only:
            accepted_row['changes'] = []
            for field, old_value, new_value, field_quote, change_id in \
                    accepted_schedule:
                conn.execute('''INSERT OR IGNORE INTO briefing_schedule_changes
                    (change_id,user_id,event_id,field,old_value,new_value,
                     source_email_id,source_timestamp,evidence_quote,accepted_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)''',
                    (change_id, user_id, item_id, field, old_value, new_value,
                     source_id, source_timestamp, field_quote,
                     applied_at))
                accepted_row['changes'].append(change_id)
        result['accepted'].append(accepted_row)
    if commit:
        conn.commit()
    return result


def apply_state_updates(conn, user_id, updates, current_sources,
                        schedule_only=False, *, commit=True, applied_at=None):
    """Apply state updates with SQLite's write transaction started up front."""
    # Validate the caller-owned clock before taking an owned write lock. In
    # commit=False mode the caller owns both commit and rollback, even when
    # the supplied connection was initially idle.
    applied_at = _application_timestamp(commit, applied_at)
    started = (isinstance(conn, sqlite3.Connection) and
               not conn.in_transaction)
    if started:
        conn.execute('BEGIN IMMEDIATE')
    try:
        return _apply_state_updates(
            conn, user_id, updates, current_sources,
            schedule_only=schedule_only, commit=commit, applied_at=applied_at)
    except Exception:
        if started and commit:
            conn.rollback()
        raise


def annotate_sms_candidates(conn, user_id, events, actions):
    """Attach accepted state so the existing pure SMS qualifier can filter."""
    state_rows = conn.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=?',
        (user_id,)).fetchall()
    state = {(r['item_kind'], r['item_id']): dict(r) for r in state_rows}
    canceled_events = {r['item_id'] for r in state.values()
                       if r['item_kind'] == 'event' and r['canceled']}
    out_events = []
    for raw in events or []:
        row = dict(raw)
        row['_briefing_canceled'] = bool(
            state.get(('event', row.get('event_id')), {}).get('canceled'))
        out_events.append(row)
    out_actions = []
    for raw in actions or []:
        row = dict(raw)
        linked = state.get(('action', row.get('item_id')), {}).get(
            'linked_event_id')
        row['_briefing_linked_event_id'] = linked
        row['_briefing_linked_event_canceled'] = linked in canceled_events
        out_actions.append(row)
    return out_events, out_actions


def build_remember_state(conn, user_id):
    """Structured accepted state for the writer's Remember context."""
    states = conn.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=? '
        'ORDER BY item_kind,item_id', (user_id,)).fetchall()
    out = []
    for state in states:
        state = dict(state)
        if state['item_kind'] == 'event':
            item = conn.execute(
                'SELECT * FROM pending_events '
                'WHERE user_id=? AND event_id=?',
                (user_id, state['item_id'])).fetchone()
            if item is None:
                continue
            title = item['title']; child = item['child_name']; date = item['start_time']
            end_time = item['end_time'] if 'end_time' in item.keys() else None
        else:
            item = conn.execute(
                'SELECT task,child_name,deadline FROM action_items '
                'WHERE user_id=? AND item_id=?',
                (user_id, state['item_id'])).fetchone()
            if item is None:
                continue
            title = item['task']; child = item['child_name']; date = item['deadline']
            end_time = None
        try:
            provenance = json.loads(state.get('provenance_json') or '{}')
        except (TypeError, ValueError):
            provenance = {}
        remembered = {
            'kind': state['item_kind'],
            'item_id': state['item_id'],
            'title': title,
            'child': child,
            'date': date,
            'canceled': bool(state['canceled']),
            'linked_event_id': state['linked_event_id'],
            'source_timestamp': state['source_timestamp'],
            'revision': state['revision'],
        }
        if end_time:
            remembered['end_time'] = end_time
        if provenance.get('schedule_fields'):
            remembered['schedule_fields'] = provenance['schedule_fields']
        if isinstance(provenance.get('amendment_identity_origin'), dict):
            remembered['amendment_identity_origin'] = dict(
                provenance['amendment_identity_origin'])
        out.append(remembered)
    return out
