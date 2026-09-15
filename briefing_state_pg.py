"""Postgres twin of `briefing_state.py`.

Same authoritative source-owned state engine (`briefing_item_state`,
`briefing_schedule_changes`, `briefing_change_claims`), same rules, same
rejection reasons -- only the SQL dialect and row-access mechanics differ,
because a psycopg2 connection has no `conn.execute(...)` convenience method
and uses `%s` placeholders instead of sqlite3's `?`.

Every pure-Python predicate (no SQL) is imported BY NAME from
`briefing_state.py` rather than copied, per the repo's measurement-parity
rule: `_source_map`, `_source_clock`, `_clock_value`, `_date`, `_child`,
`_skip`, `_quote_in_source`, `_normalized_schedule_value`,
`_quote_supports_schedule_value`, `_schedule_change_id`. Only the
SQL-touching functions (`_target`, `_parent_date_conflict`, `_valid_link`,
`register_item_source`, `apply_state_updates`, `annotate_sms_candidates`,
`build_remember_state`) have a Postgres-flavored body here.

Every column this module writes or compares
(`applied_at`/`source_timestamp`/`accepted_at`/etc.) is TEXT on both
backends by design (see `migrations/sql/0044_parent_item_decisions.sql`
and `0045_briefing_schedule_changes.sql`) -- so, unlike most of
`database_pg.py`, there is no datetime-vs-text coercion to do here; a
formatted string round-trips identically on both sides.

`ensure_briefing_state_schema` has no twin here on purpose: Postgres schema
comes from Alembic, not from a runtime `CREATE TABLE IF NOT EXISTS` (see
`database_pg.py`'s standing convention and the translation inventory's
`_init_db` exclusion).
"""

import json
from datetime import datetime

import psycopg2.extras

from briefing_state import (
    _application_timestamp,
    _child,
    _clock_value,
    _date,
    _normalized_schedule_value,
    _quote_in_source,
    _quote_supports_schedule_value,
    _schedule_change_id,
    _skip,
    _source_clock,
    _source_map,
)


def _cur(conn):
    return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)


def _target(conn, kind, item_id, user_id):
    cur = _cur(conn)
    if kind == 'event':
        cur.execute(
            'SELECT * FROM pending_events WHERE event_id=%s AND user_id=%s',
            (item_id, user_id))
        return cur.fetchone()
    if kind == 'action':
        cur.execute(
            'SELECT * FROM action_items WHERE item_id=%s AND user_id=%s',
            (item_id, user_id))
        return cur.fetchone()
    return None


def _locked_target(conn, kind, item_id, user_id):
    """Read one mutation target while holding its exact row lock."""
    if kind == 'event':
        query = ('SELECT * FROM pending_events '
                 'WHERE event_id=%s AND user_id=%s FOR UPDATE')
    elif kind == 'action':
        query = ('SELECT * FROM action_items '
                 'WHERE item_id=%s AND user_id=%s FOR UPDATE')
    else:
        return None
    cur = _cur(conn)
    cur.execute(query, (item_id, user_id))
    return cur.fetchone()


def _parent_date_conflict(conn, user_id, kind, item_id, values):
    if 'start_time' not in values:
        return False
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT 1 FROM parent_item_decisions WHERE user_id=%s '
            'AND item_kind=%s AND item_id=%s AND undone_at IS NULL '
            "AND COALESCE(old_date,'')<>COALESCE(new_date,'') LIMIT 1",
            (user_id, kind, item_id))
        return cur.fetchone() is not None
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


def register_item_source(conn, user_id, kind, item_id, source):
    """Record the original source clock before later mail may revise a row.

    Mirrors `briefing_state.register_item_source` line for line; only the
    placeholders and the explicit cursor are different."""
    target = _locked_target(conn, kind, item_id, user_id)
    sources = _source_map([source])
    if target is None or len(sources) != 1:
        return False
    source_id, metadata = next(iter(sources.items()))
    target_source_id = str(target['source_email_id'] or '').strip() \
        if 'source_email_id' in target.keys() else ''
    if target_source_id and source_id != target_source_id:
        return False
    cur = _cur(conn)
    cur.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=%s AND item_kind=%s '
        'AND item_id=%s', (user_id, kind, item_id))
    existing = cur.fetchone()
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
        if merged != (old_provenance.get('schedule_fields') or {}):
            old_provenance['schedule_fields'] = merged
            upd = conn.cursor()
            upd.execute(
                'UPDATE briefing_item_state SET provenance_json=%s '
                'WHERE user_id=%s AND item_kind=%s AND item_id=%s',
                (json.dumps(old_provenance, sort_keys=True), user_id,
                 kind, item_id))
            conn.commit()
        return True
    provenance = json.dumps({
        'source_email_ids': [source_id],
        'source_timestamp': metadata['timestamp'],
        'schedule_fields': schedule_fields,
    }, sort_keys=True)
    ins = conn.cursor()
    ins.execute('''INSERT INTO briefing_item_state
        (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
         source_email_id,source_timestamp,applied_at,revision,provenance_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (user_id, kind, item_id, 0, None, metadata.get('source_series_key'),
         source_id, metadata['timestamp'],
         datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'), 0, provenance))
    conn.commit()
    return True


def apply_state_updates(conn, user_id, updates, current_sources,
                        schedule_only=False, *, commit=True, applied_at=None):
    """Apply independently validated writer proposals to existing rows.

    Mirrors `briefing_state.apply_state_updates` line for line: same
    validation order, same skip/conflict reasons, same accepted-row shape.
    Only the SQL dialect differs (`%s` placeholders, an explicit
    RealDictCursor instead of sqlite3.Row, `ON CONFLICT ... DO NOTHING` in
    place of `INSERT OR IGNORE`, which Postgres does not have)."""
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
        allowed_statuses = {'canceled', 'active'} if kind == 'event' else {'completed'}
        if status and status not in allowed_statuses:
            _skip(result['skipped'], update, 'invalid_status')
            continue

        prev_cur = _cur(conn)
        prev_cur.execute(
            'SELECT * FROM briefing_item_state WHERE user_id=%s '
            'AND item_kind=%s AND item_id=%s', (user_id, kind, item_id))
        previous = prev_cur.fetchone()
        if previous is None:
            _skip(result['skipped'], update, 'missing_source_baseline')
            continue
        only_series_metadata = bool(update.get('source_series_key')) and not (
            update.get('status') or update.get('values') or
            update.get('linked_event_id'))
        if (previous is not None and not only_series_metadata and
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

        write_cur = conn.cursor()
        if kind == 'event':
            allowed = ({field: new for field, _old, new, _quote, _cid
                        in accepted_schedule} if schedule_only else
                       {k: values[k] for k in ('start_time',)
                        if k in values and str(values[k]).strip()})
            if allowed:
                assignments = ','.join(f'{field}=%s' for field in allowed)
                write_cur.execute(
                    f'UPDATE pending_events SET {assignments} '
                    'WHERE event_id=%s AND user_id=%s',
                    (*allowed.values(), item_id, user_id))
            # A newer, explicitly cited reinstatement clears cancellation.
            # A date edit alone retains it.
            canceled = (1 if status == 'canceled' else 0 if status == 'active'
                        else int(previous['canceled']))
        else:
            if status == 'completed':
                write_cur.execute(
                    'UPDATE action_items SET done=1, done_at=%s '
                    'WHERE item_id=%s AND user_id=%s',
                    (source_timestamp, item_id, user_id))
            canceled = 0

        revision = int(previous['revision']) + 1 if previous is not None else 1
        provenance_row = {'source_email_ids': evidence_ids,
                          'source_timestamp': source_timestamp}
        if schedule_only:
            try:
                prior_provenance = json.loads(previous['provenance_json'] or '{}')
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
        provenance = json.dumps(provenance_row, sort_keys=True)
        write_cur.execute('''
            INSERT INTO briefing_item_state
                (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
                 source_email_id,source_timestamp,applied_at,revision,
                 provenance_json)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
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
                write_cur.execute('''INSERT INTO briefing_schedule_changes
                    (change_id,user_id,event_id,field,old_value,new_value,
                     source_email_id,source_timestamp,evidence_quote,accepted_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (change_id) DO NOTHING''',
                    (change_id, user_id, item_id, field, old_value, new_value,
                     source_id, source_timestamp, field_quote,
                     applied_at))
                accepted_row['changes'].append(change_id)
        result['accepted'].append(accepted_row)
    if commit:
        conn.commit()
    return result


def annotate_sms_candidates(conn, user_id, events, actions):
    """Attach accepted state so the existing pure SMS qualifier can filter."""
    cur = _cur(conn)
    cur.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=%s', (user_id,))
    state_rows = cur.fetchall()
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
    cur = _cur(conn)
    cur.execute(
        'SELECT * FROM briefing_item_state WHERE user_id=%s '
        'ORDER BY item_kind,item_id', (user_id,))
    states = cur.fetchall()
    out = []
    for state in states:
        state = dict(state)
        if state['item_kind'] == 'event':
            item_cur = _cur(conn)
            item_cur.execute(
                'SELECT * FROM pending_events '
                'WHERE user_id=%s AND event_id=%s',
                (user_id, state['item_id']))
            item = item_cur.fetchone()
            if item is None:
                continue
            title = item['title']; child = item['child_name']; date = item['start_time']
            end_time = item['end_time'] if 'end_time' in item.keys() else None
        else:
            item_cur = _cur(conn)
            item_cur.execute(
                'SELECT task,child_name,deadline FROM action_items '
                'WHERE user_id=%s AND item_id=%s',
                (user_id, state['item_id']))
            item = item_cur.fetchone()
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
        out.append(remembered)
    return out
