"""Exact durable identities for the rows the letter writer approved.

The legacy stores intentionally use fuzzy matching. A Hide control cannot:
it must target this child and occurrence without changing another item.
"""
import json
import re
import sqlite3
import uuid
from datetime import datetime


def _text(value):
    return ' '.join(str(value or '').split()).casefold()


def _occurrence(value):
    value = str(value or '').strip().replace('T', ' ')
    try:
        return datetime.fromisoformat(value).isoformat(' ') if len(value) > 10 else value
    except ValueError:
        return value


def _child_key(value, children):
    """Only registered names or explicitly saved nicknames establish aliases."""
    keys = []
    for part in str(value or '').split(','):
        raw = _text(part)
        if not raw:
            continue
        matches = []
        for child in children:
            name = _text(child.get('name'))
            aliases = child.get('nicknames') or []
            if isinstance(aliases, str):
                try:
                    aliases = json.loads(aliases)
                except (ValueError, TypeError):
                    aliases = []
            if raw == name or raw in {_text(alias) for alias in aliases}:
                matches.append(name)
        keys.append(matches[0] if len(set(matches)) == 1 else raw)
    return tuple(sorted(set(keys)))


def _title_key(value, child, children, kind):
    if kind == 'event':
        from title_utils import strip_known_name_prefix, strip_generic_label_prefix
        # A prefix can be removed only if it belongs to the already named kid.
        names = [c.get('name') for c in children
                 if _child_key(c.get('name'), children) == _child_key(child, children)]
        value, _ = strip_known_name_prefix(str(value or ''), names)
        if _text(child) in ('family', 'both', 'unknown', ''):
            value, _ = strip_generic_label_prefix(value)
    return _text(value).replace("'", '').replace('"', '')


def _same_wording(left, right):
    """Equivalent ordered words, never an overlap or semantic similarity score.

    This narrowly covers punctuation and ordinary present-tense inflection
    such as "GYFL Flag Football: season start" / "season starts". All
    names, numbers, negations, and other words must remain in the same order.
    Short titles and broader paraphrases require a trusted stored ID.
    """
    inflections = {'starts': 'start', 'begins': 'begin', 'ends': 'end',
                   'opens': 'open', 'closes': 'close'}

    def words(value):
        return tuple(inflections.get(word, word)
                     for word in re.findall(r'\w+', _text(value)))

    left_words, right_words = words(left), words(right)
    return len(left_words) >= 3 and left_words == right_words


def legacy_decision_is_unique(db, user_id, fact):
    """A date-only correction cannot choose between separate stored items."""
    from database import _normalize_event_title
    with db._connection() as conn:
        placeholder = '?' if isinstance(conn, sqlite3.Connection) else '%s'
        cur = conn.cursor()
        sql = """SELECT DISTINCT item_id FROM parent_item_decisions
            WHERE user_id=? AND item_kind='event' AND source_email_id=?
              AND title_normalized=? AND undone_at IS NULL
              AND ((COALESCE(old_date,'')=?
                    AND COALESCE(lower(trim(old_child)),'')=?)
                   OR (COALESCE(new_date,'')=?
                       AND COALESCE(lower(trim(new_child)),'')=?))"""
        child = str(fact.get('child') or '').strip().lower()
        date = str(fact.get('date') or '')
        cur.execute(sql.replace('?', placeholder),
                    (user_id, fact.get('gmail_id'),
                     _normalize_event_title(fact.get('title') or ''),
                     date, child, date, child))
        return len(cur.fetchall()) == 1


def _verified_same_source_end(db, user_id, row, stored):
    """Retain the ordinary parse-correction contract for an exact event.

    A corrected reading of the same source is not a schedule-change record.
    Accepted state updates already own their stored end and must not be
    overwritten by a stale writer value.
    """
    source = row.get('gmail_id') or ''
    if (not source or source != (stored.get('source_email_id') or '')
            or row.get('_state_id_accepted') or not row.get('end_time')):
        return None
    from briefing_upgrades import changes_enabled_for_user
    if not changes_enabled_for_user(db, user_id):
        return None
    from briefing_state import (_normalized_schedule_value, _quote_in_source,
                                _quote_supports_schedule_value)
    evidence = row.get('schedule_field_evidence') or {}
    if not isinstance(evidence, dict):
        return None
    desired = _normalized_schedule_value('end_time', row['end_time'])
    quote = str(evidence.get('end_time') or '').strip()
    if (desired and quote and _quote_in_source(quote, str(row.get('source_quote') or ''))
            and _quote_supports_schedule_value('end_time', desired, quote)):
        return desired
    return None


def persist_control_row(db, user_id, kind, row, proposed_id, postgres=False):
    """Return a verified row, atomically reusing an exact identity or inserting.

    This bypasses fuzzy matching altogether, including its updates to the
    survivor. Parent decisions are the sole authority permitted to alter the
    writer's child/date. The caller applies occurrence corrections first.
    """
    if kind not in ('event', 'action') or not user_id:
        raise ValueError('A user and event/action kind are required')
    from database import _valid_source_series_key
    table, id_col, title_col, date_col = (
        ('pending_events', 'event_id', 'title', 'start_time') if kind == 'event'
        else ('action_items', 'item_id', 'task', 'deadline'))
    title = str(row.get('title' if kind == 'event' else 'task') or '').strip()
    occurrence = row.get('date' if kind == 'event' else 'deadline') or ''
    if kind == 'event':
        from oneshot_digest import _day_and_clock
        occurrence = _day_and_clock(occurrence, row.get('time')) or occurrence
    child = row.get('child')
    source = row.get('gmail_id') or ''
    children = db.get_user_children(user_id) or []
    series = row.get('source_series_key')
    evidence = row.get('series_key_evidence')
    if not _valid_source_series_key(series, evidence):
        series = evidence = None
    placeholder = '%s' if postgres else '?'
    with db._connection() as conn:
        if postgres:
            cur = db._dict_cursor(conn)
            cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                        ('digest-controls:' + str(user_id),))
        else:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute('BEGIN IMMEDIATE')

        def execute(sql, params=()):
            return cur.execute(sql.replace('?', placeholder), params)

        series_decision = None
        original_child = child
        if series:
            execute("""SELECT * FROM parent_item_decisions
                       WHERE user_id=? AND scope='series' AND source_series_key=?
                         AND undone_at IS NULL
                         AND COALESCE(lower(trim(series_subject_child)),'')=
                             COALESCE(lower(trim(?)),'')
                       ORDER BY sequence_id DESC LIMIT 1""", (user_id, series, child))
            series_decision = cur.fetchone()
            if series_decision and series_decision['decision_action'] == 'correct':
                child = series_decision['new_child']

        # THE PILL IS A CLAIM; THE DURABLE CONTROL IS A DIFFERENT THING.
        # `oneshot_digest._one_brain_audit_kid_pills` blanks a kid tag
        # this row's own evidence cannot prove (founder 2026-09-21). The
        # row is the same row -- same title, same day, same source -- so
        # the label it wore before that audit still identifies its stored
        # control, and the parent's Done or Dismiss tap stays attached.
        wanted = (_title_key(title, child, children, kind),
                  _child_key(child, children), _occurrence(occurrence))
        wanted_forms = [wanted]
        was = str(row.get('_kid_tag_was') or '').strip()
        if was and _child_key(was, children) != wanted[1]:
            wanted_forms.append((_title_key(title, was, children, kind),
                                 _child_key(was, children),
                                 _occurrence(occurrence)))
        execute(f"""SELECT * FROM {table} WHERE user_id=?
                    AND substr(COALESCE({date_col},''),1,10)=?""",
                (user_id, str(occurrence)[:10]))
        from oneshot_digest import verified_stored_control_id
        trusted_id = verified_stored_control_id(row, kind)
        matches, same_day, trusted_matches, wording_matches = [], [], [], []
        for candidate in cur.fetchall():
            candidate = dict(candidate)
            if kind == 'event' and candidate.get('school_calendar_key'):
                continue
            identity = (_title_key(candidate[title_col], candidate.get('child_name'), children, kind),
                        _child_key(candidate.get('child_name'), children),
                        _occurrence(candidate[date_col]))
            if identity in wanted_forms:
                matches.append(candidate)
            if any(identity[:2] == form[:2] for form in wanted_forms):
                same_day.append(candidate)
            same_context = (source and candidate.get('source_email_id') == source
                            and any(identity[1:] == form[1:]
                                    for form in wanted_forms))
            source_free_identity = (
                trusted_id and candidate[id_col] == trusted_id
                and not source and not candidate.get('source_email_id')
                and any(identity[1:] == form[1:] for form in wanted_forms))
            if source_free_identity:
                trusted_matches.append(candidate)
            if same_context:
                if trusted_id and candidate[id_col] == trusted_id:
                    trusted_matches.append(candidate)
                if occurrence and _same_wording(identity[0], wanted[0]):
                    wording_matches.append(candidate)
        # Source attachment can prove an explicit durable ID despite a
        # rewritten title. Recheck every non-title identity fact here before
        # giving it authority over the parent's controls.
        if len(trusted_matches) == 1:
            matches = trusted_matches
        elif not matches and len(wording_matches) == 1:
            matches = wording_matches
        # Before clocks were persisted, a parent's Hide/Done could belong
        # to a date-only copy. Fill the missing clock only when both the
        # stored day and this letter contain exactly one matching source
        # occurrence. No source, child, title, or parent state is replaced.
        if (not matches and row.get('_digest_unique_day')
                and len(str(occurrence)) > 10 and len(same_day) == 1):
            legacy = same_day[0]
            if (source and legacy.get('source_email_id') == source
                    and len(str(legacy[date_col] or '')) == 10):
                execute(f'UPDATE {table} SET {date_col}=? WHERE {id_col}=? AND user_id=?',
                        (occurrence, legacy[id_col], user_id))
                legacy[date_col] = occurrence
                matches.append(legacy)
        if matches:
            # An existing parent tap must not be lost to an old exact duplicate.
            matches.sort(key=lambda r: (bool(r.get('dismissed_at') or r.get('done')),
                                       r.get('source_email_id') == source,
                                       str(r.get('created_at') or ''), str(r[id_col])), reverse=True)
            result = matches[0]
            if kind == 'event':
                corrected_end = _verified_same_source_end(db, user_id, row, result)
                if corrected_end:
                    execute('UPDATE pending_events SET end_time=? '
                            'WHERE event_id=? AND user_id=? AND source_email_id=?',
                            (corrected_end, result[id_col], user_id, source))
                    result['end_time'] = corrected_end
            # A quote matched to exactly one fetched message can repair an
            # older bad pair on this same durable item. Ordinary writer IDs
            # and subject matches cannot overwrite stored provenance.
            from oneshot_digest import verified_source_update
            source_update = verified_source_update(row)
            if source_update:
                fields = ('source_email_id', 'source_subject')
                fields += ('source_mailbox_user_id',)
                if kind == 'event':
                    fields += ('source_sender',)
                changes = {field: source_update.get(field) or '' for field in fields}
                changes['source_mailbox_user_id'] = source_update.get('source_mailbox_user_id') or None
                execute(f"UPDATE {table} SET " + ','.join(f'{field}=?' for field in changes)
                        + f' WHERE {id_col}=? AND user_id=?',
                        (*changes.values(), result[id_col], user_id))
                result.update(changes)
            elif (source and result.get('source_email_id') == source
                  and row.get('source_mailbox_user_id')
                  and not result.get('source_mailbox_user_id')):
                # Caller supplies server-bound mailbox context; never infer it
                # from the household state owner for a legacy row.
                execute(f'UPDATE {table} SET source_mailbox_user_id=? '
                        f'WHERE {id_col}=? AND user_id=? AND source_email_id=? '
                        "AND COALESCE(source_mailbox_user_id,'')=''",
                        (row['source_mailbox_user_id'], result[id_col], user_id, source))
                result['source_mailbox_user_id'] = row['source_mailbox_user_id']
            if series_decision and series_decision['decision_action'] == 'correct':
                result['_digest_parent_child'] = child
            return result

        # Never overwrite a proposed ID that already belongs to another fact.
        execute(f'SELECT {id_col} FROM {table} WHERE {id_col}=?', (proposed_id,))
        if cur.fetchone():
            proposed_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                json.dumps([user_id, kind, proposed_id, wanted], sort_keys=True)))
        dismissed = (str(datetime.now()) if series_decision and
                     series_decision['decision_action'] == 'stop' else None)
        values = {id_col: proposed_id, 'user_id': user_id, title_col: title,
                  date_col: occurrence, 'child_name': child, 'source_email_id': source,
                  'source_subject': row.get('source_subject') or '',
                  'source_mailbox_user_id': row.get('source_mailbox_user_id') or None,
                  'source_series_key': series, 'series_key_evidence': evidence,
                  'dismissed_at': dismissed}
        if kind == 'event':
            values.update(description=row.get('description') or '',
                          end_time=row.get('end_time') or row.get('end_date'),
                          source_sender=row.get('source_sender') or '',
                          all_day=int(not bool(row.get('time')) and len(str(occurrence)) <= 10))
            # An erased date ("date to confirm") is stored as erased, so the
            # next read can bring the row back (database.undated_arm_enabled).
            if row.get('_date_stripped') and not occurrence:
                values['date_stripped'] = 1
        else:
            values.update(urgency=row.get('urgency') or 'medium', item_type='action',
                          parent_actionable=row.get('parent_actionable', 1))
        execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                tuple(values.values()))
        if series_decision:
            if dismissed:
                execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_dismissed_at,applied_dismissed_at)
                    VALUES (?,?,?,NULL,?)""",
                        (series_decision['decision_id'], kind, proposed_id, dismissed))
            elif series_decision['decision_action'] == 'correct':
                execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_child,applied_child)
                    VALUES (?,?,?,?,?)""",
                        (series_decision['decision_id'], kind, proposed_id, original_child, child))
        execute(f'SELECT * FROM {table} WHERE {id_col}=? AND user_id=?',
                (proposed_id, user_id))
        result = dict(cur.fetchone())
        if series_decision and series_decision['decision_action'] == 'correct':
            result['_digest_parent_child'] = child
        return result
