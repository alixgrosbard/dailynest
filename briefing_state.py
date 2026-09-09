"""Authoritative source-owned state shared by the briefing and SMS.

The writer may propose a structured update, but this module accepts it only
when it names an existing row owned by the user and cites a source in the
current input with that source's actual timestamp. Ambiguous updates fail
softly so the rest of the briefing can continue.
"""

import json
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
                'timestamp': timestamp,
                'source_series_key': source.get('source_series_key'),
                'body': str(source.get('body') or ''),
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


def _date(value):
    return str(value or '')[:10]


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


def _skip(bucket, update, reason):
    bucket.append({'kind': update.get('kind'),
                   'item_id': update.get('item_id'), 'reason': reason})


def register_item_source(conn, user_id, kind, item_id, source):
    """Record the original source clock before later mail may revise a row."""
    target = _target(conn, kind, item_id, user_id)
    sources = _source_map([source])
    if target is None or len(sources) != 1:
        return False
    source_id, metadata = next(iter(sources.items()))
    existing = conn.execute(
        'SELECT 1 FROM briefing_item_state WHERE user_id=? AND item_kind=? '
        'AND item_id=?', (user_id, kind, item_id)).fetchone()
    if existing is not None:
        return True
    provenance = json.dumps({'source_email_ids': [source_id],
                             'source_timestamp': metadata['timestamp']},
                            sort_keys=True)
    conn.execute('''INSERT INTO briefing_item_state
        (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
         source_email_id,source_timestamp,applied_at,revision,provenance_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
        (user_id, kind, item_id, 0, None, metadata.get('source_series_key'),
         source_id, metadata['timestamp'],
         datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), 0, provenance))
    conn.commit()
    return True


def apply_state_updates(conn, user_id, updates, current_sources):
    """Apply independently validated writer proposals to existing rows."""
    result = {'accepted': [], 'skipped': [], 'conflicts': []}
    sources = _source_map(current_sources)
    for raw in updates or []:
        update = raw if isinstance(raw, dict) else {}
        kind = str(update.get('kind') or '').strip()
        item_id = str(update.get('item_id') or '').strip()
        target = _target(conn, kind, item_id, user_id)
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
        if semantic_change and (len(quote.split()) < 3 or quote not in source_body):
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
        unknown_values = set(values) - {'start_time'}
        if (unknown_values or (kind != 'event' and values) or
                ('start_time' in values and
                 not _source_clock(values['start_time']))):
            _skip(result['skipped'], update, 'invalid_values')
            continue
        status = str(update.get('status') or '').strip().lower()
        allowed_statuses = {'canceled', 'active'} if kind == 'event' else {'completed'}
        if status and status not in allowed_statuses:
            _skip(result['skipped'], update, 'invalid_status')
            continue

        previous = conn.execute(
            'SELECT * FROM briefing_item_state WHERE user_id=? '
            'AND item_kind=? AND item_id=?', (user_id, kind, item_id)).fetchone()
        if previous is None:
            _skip(result['skipped'], update, 'missing_source_baseline')
            continue
        only_series_metadata = bool(update.get('source_series_key')) and not (
            update.get('status') or update.get('values') or
            update.get('linked_event_id'))
        if (previous is not None and not only_series_metadata and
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

        if kind == 'event':
            allowed = {k: values[k] for k in ('start_time',)
                       if k in values and str(values[k]).strip()}
            if allowed:
                conn.execute('UPDATE pending_events SET start_time=? '
                             'WHERE event_id=? AND user_id=?',
                             (str(allowed['start_time']), item_id, user_id))
            # A newer, explicitly cited reinstatement clears cancellation.
            # A date edit alone retains it.
            canceled = (1 if status == 'canceled' else 0 if status == 'active'
                        else int(previous['canceled']))
        else:
            if status == 'completed':
                conn.execute('UPDATE action_items SET done=1, done_at=? '
                             'WHERE item_id=? AND user_id=?',
                             (source_timestamp, item_id, user_id))
            canceled = 0

        revision = int(previous['revision']) + 1 if previous is not None else 1
        provenance = json.dumps({'source_email_ids': evidence_ids,
                                 'source_timestamp': source_timestamp},
                                sort_keys=True)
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
              source_timestamp, datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
              revision, provenance))
        result['accepted'].append({'kind': kind, 'item_id': item_id,
                                   'revision': revision})
    conn.commit()
    return result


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
                'SELECT title,child_name,start_time FROM pending_events '
                'WHERE user_id=? AND event_id=?',
                (user_id, state['item_id'])).fetchone()
            if item is None:
                continue
            title = item['title']; child = item['child_name']; date = item['start_time']
        else:
            item = conn.execute(
                'SELECT task,child_name,deadline FROM action_items '
                'WHERE user_id=? AND item_id=?',
                (user_id, state['item_id'])).fetchone()
            if item is None:
                continue
            title = item['task']; child = item['child_name']; date = item['deadline']
        out.append({
            'kind': state['item_kind'],
            'item_id': state['item_id'],
            'title': title,
            'child': child,
            'date': date,
            'canceled': bool(state['canceled']),
            'linked_event_id': state['linked_event_id'],
            'source_timestamp': state['source_timestamp'],
            'revision': state['revision'],
        })
    return out
