"""Reversible migration plan for lasting item records (slice 3). NOT WIRED.

Nothing calls this module at boot, from a route or from a send. It holds:

  * the NEW tables (added, never altering ``pending_events`` or
    ``action_items``), in TEXT-only DDL that runs unchanged on SQLite and
    Postgres;
  * ``plan_backfill``: a per-family dry run that reads the family's stored
    rows and says exactly which records, facts, sources and parent actions
    it would write. It writes nothing;
  * ``backfill``: the same, executed against a connection the caller
    hands in, idempotent per family (it replaces only rows it derived);
  * ``rollback_family`` / ``rollback_all``: copy every parent action taken
    on the new records back onto the legacy rows FIRST (Done, Hide, Undo,
    a kid or date correction), then remove the derived rows. Parent actions
    are never deleted; ``rollback_all`` renames the tables aside instead of
    dropping them.

The order the plan follows (docs/item-state-migration.md): add tables,
dry-run per family, backfill the pilot families, run the shadow runner
against them, and only then let any reader use the records. Old fields
stay untouched until a later deletion step, per rule 3 of the letter
accuracy plan.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

import item_state_shadow

TABLES = ('family_items', 'family_item_facts', 'family_item_history',
          'family_item_sources', 'family_item_parent_actions')

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS family_items (
        item_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT,
        ask_type TEXT,
        identity_words TEXT,
        kid TEXT,
        condition_text TEXT,
        status TEXT NOT NULL,
        status_message_id TEXT,
        for_item_id TEXT,
        reference TEXT,
        origin TEXT NOT NULL,
        created_at TEXT,
        updated_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS family_item_facts (
        fact_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        role TEXT NOT NULL,
        value TEXT,
        message_id TEXT,
        sent_at TEXT,
        quote TEXT)""",
    """CREATE TABLE IF NOT EXISTS family_item_history (
        history_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        seq TEXT,
        at TEXT,
        message_id TEXT,
        change TEXT,
        old_value TEXT,
        new_value TEXT,
        note TEXT)""",
    """CREATE TABLE IF NOT EXISTS family_item_sources (
        user_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        source_kind TEXT NOT NULL,
        source_key TEXT NOT NULL,
        PRIMARY KEY (user_id, source_kind, source_key, item_id))""",
    """CREATE TABLE IF NOT EXISTS family_item_parent_actions (
        action_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        item_id TEXT,
        legacy_ref TEXT,
        action TEXT NOT NULL,
        role TEXT,
        value TEXT,
        at TEXT,
        origin TEXT NOT NULL)""",
    'CREATE INDEX IF NOT EXISTS idx_family_items_user '
    'ON family_items(user_id, kind, status)',
    'CREATE INDEX IF NOT EXISTS idx_family_item_facts_item '
    'ON family_item_facts(user_id, item_id)',
    'CREATE INDEX IF NOT EXISTS idx_family_item_history_item '
    'ON family_item_history(user_id, item_id)',
    'CREATE INDEX IF NOT EXISTS idx_family_item_parent_actions_user '
    'ON family_item_parent_actions(user_id, origin)',
)

INDEXES = ('idx_family_items_user', 'idx_family_item_facts_item',
           'idx_family_item_history_item',
           'idx_family_item_parent_actions_user')

# Derived rows a re-backfill replaces. Parent actions taken on the new path
# (origin 'record') are never in this list.
DERIVED = 'backfill'
RECORD = 'record'


def apply_schema(conn):
    for stmt in SCHEMA:
        conn.execute(stmt)


def _hid(*parts) -> str:
    return hashlib.sha1('|'.join(str(p) for p in parts).encode()).hexdigest()[:24]


def _family_rows(db, user_id):
    since = '1970-01-01'      # a real timestamp on both engines
    events = item_state_shadow._rows(db, 'pending_events', user_id, since,
                                     strict=True)
    actions = item_state_shadow._rows(db, 'action_items', user_id, since,
                                      strict=True)
    return events, actions


def _kids(db, user_id):
    try:
        return [c.get('name') for c in db.get_user_children(user_id) or []
                if c.get('name')]
    except Exception:  # noqa: BLE001
        return []


def _write_plan(user_id, state, now):
    """The exact rows a backfill would insert, as (table, dict) pairs."""
    out = []
    for rec in sorted(state.records.values(), key=lambda r: r.item_id):
        out.append(('family_items', {
            'item_id': rec.item_id, 'user_id': user_id, 'kind': rec.kind,
            'title': rec.title, 'ask_type': rec.ask_type,
            'identity_words': ' '.join(sorted(rec.identity)), 'kid': rec.kid,
            'condition_text': rec.condition, 'status': rec.status,
            'status_message_id': rec.status_message_id,
            'for_item_id': rec.for_item_id, 'reference': rec.reference,
            'origin': DERIVED, 'created_at': now, 'updated_at': now}))
        for role, fact in sorted(rec.facts.items()):
            out.append(('family_item_facts', {
                'fact_id': _hid(user_id, rec.item_id, role),
                'user_id': user_id, 'item_id': rec.item_id, 'role': role,
                'value': fact.value, 'message_id': fact.message_id,
                'sent_at': fact.sent_at, 'quote': fact.quote}))
        for i, h in enumerate(rec.history):
            out.append(('family_item_history', {
                'history_id': _hid(user_id, rec.item_id, i),
                'user_id': user_id, 'item_id': rec.item_id,
                'seq': f'{i:05d}', 'at': h.get('at'),
                'message_id': h.get('message_id'), 'change': h.get('change'),
                'old_value': h.get('old'), 'new_value': h.get('new'),
                'note': h.get('note')}))
        keys = ([('legacy', k) for k in sorted(rec.legacy_ids)]
                + [('gmail', m) for m in rec.message_ids if m]
                + [(k.split(':', 1)[0], k.split(':', 1)[1])
                   for k in sorted(rec.source_keys)])
        for kind, key in keys:
            out.append(('family_item_sources', {
                'user_id': user_id, 'item_id': rec.item_id,
                'source_kind': kind, 'source_key': key}))
    return out


def _parent_plan(user_id, state, events, actions, decisions=()):
    out = []
    for row in decisions:
        if row.get('undone_at'):
            continue
        for a in item_state_shadow.actions_from_decision(row):
            out.append(('family_item_parent_actions', {
                'action_id': _hid(user_id, 'decision',
                                  row.get('decision_id'), a.role, a.action),
                'user_id': user_id,
                'item_id': state.resolve_legacy(a.legacy_id),
                'legacy_ref': a.legacy_id, 'action': a.action,
                'role': a.role, 'value': a.value, 'at': a.at,
                'origin': DERIVED}))
    for kind, rows in (('event', events), ('action', actions)):
        for row in rows:
            for a in item_state_shadow.parent_actions_from(row, kind):
                out.append(('family_item_parent_actions', {
                    'action_id': _hid(user_id, a.legacy_id, a.action, a.at),
                    'user_id': user_id,
                    'item_id': state.resolve_legacy(a.legacy_id),
                    'legacy_ref': a.legacy_id, 'action': a.action,
                    'role': a.role, 'value': a.value, 'at': a.at,
                    'origin': DERIVED}))
    return out


def plan_backfill(db, user_id, now=None):
    """Dry run for one family. Reads only; writes nothing anywhere."""
    events, actions = _family_rows(db, user_id)
    decisions = item_state_shadow.parent_decisions(db, user_id, strict=True)
    state = item_state_shadow.build_as_of(
        user_id, events, actions, '9999', kids=_kids(db, user_id),
        decisions=decisions)
    now = now or datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')
    rows = (_write_plan(str(user_id), state, now)
            + _parent_plan(str(user_id), state, events, actions, decisions))
    counts = {}
    for table, _ in rows:
        counts[table] = counts.get(table, 0) + 1
    merged = sum(1 for r in state.records.values() if len(r.legacy_ids) > 1)
    return {
        'user_id': str(user_id), 'dry_run': True,
        'stored_rows': {'events': len(events), 'actions': len(actions)},
        'records': len(state.records), 'records_with_several_rows': merged,
        'unresolved': state.unresolved, 'would_write': counts,
        'sample': [r.to_dict() for r in list(state.records.values())[:5]],
        '_rows': rows,
    }


def _insert(conn, table, row):
    cols = ', '.join(row)
    qs = ', '.join('?' for _ in row)
    conn.execute(f'INSERT INTO {table} ({cols}) VALUES ({qs})',
                 tuple(row.values()))


def _clear_derived(conn, user_id):
    for table in ('family_item_facts', 'family_item_history',
                  'family_item_sources'):
        conn.execute(f'DELETE FROM {table} WHERE user_id = ? AND item_id IN '
                     '(SELECT item_id FROM family_items WHERE user_id = ? '
                     'AND origin = ?)', (user_id, user_id, DERIVED))
    conn.execute('DELETE FROM family_items WHERE user_id = ? AND origin = ?',
                 (user_id, DERIVED))
    conn.execute('DELETE FROM family_item_parent_actions WHERE user_id = ? '
                 'AND origin = ?', (user_id, DERIVED))


def backfill(db, user_id, conn=None, execute=False, now=None):
    """Dry run unless ``execute`` and a connection are both given. The
    connection's transaction is the caller's; this never commits."""
    plan = plan_backfill(db, user_id, now=now)
    rows = plan.pop('_rows')
    if not execute or conn is None:
        return plan
    apply_schema(conn)
    _clear_derived(conn, str(user_id))
    for table, row in rows:
        _insert(conn, table, row)
    plan['dry_run'] = False
    return plan


def _mirror_one(conn, user_id, legacy_ref, a):
    """Copy one parent action onto one legacy row. Returns rows changed."""
    kind, _, legacy_id = (legacy_ref or '').partition(':')
    if not legacy_id or kind not in ('event', 'action'):
        return 0
    table, key = (('pending_events', 'event_id') if kind == 'event'
                  else ('action_items', 'item_id'))
    action, at = a.get('action'), a.get('at') or ''
    if action == 'done' and kind == 'action':
        sql, args = (f'UPDATE {table} SET done = 1, done_at = ? '
                     f'WHERE {key} = ? AND user_id = ?', (at, legacy_id))
    elif action == 'hide' or (action == 'done' and kind == 'event'):
        # An event has no done column; Done on an event is "gone from my
        # letter", the same as a parent dismiss.
        sql, args = (f'UPDATE {table} SET dismissed_at = ? '
                     f'WHERE {key} = ? AND user_id = ?', (at, legacy_id))
    elif action == 'undo':
        extra = ', done = 0, done_at = NULL' if kind == 'action' else ''
        sql, args = (f'UPDATE {table} SET dismissed_at = NULL{extra} '
                     f'WHERE {key} = ? AND user_id = ?', (legacy_id,))
    elif action == 'correct' and a.get('role') == 'kid':
        sql, args = (f'UPDATE {table} SET child_name = ? '
                     f'WHERE {key} = ? AND user_id = ?',
                     (a.get('value'), legacy_id))
    elif action == 'correct' and a.get('role') == 'event_day' \
            and kind == 'event':
        # Keep the clock: replace only the date part of start_time.
        sql, args = (f"UPDATE {table} SET start_time = ? || "
                     f"COALESCE(substr(start_time, 11), '') "
                     f'WHERE {key} = ? AND user_id = ?',
                     (str(a.get('value') or '')[:10], legacy_id))
    elif action == 'correct' and a.get('role') == 'deadline' \
            and kind == 'action':
        sql, args = (f'UPDATE {table} SET deadline = ? '
                     f'WHERE {key} = ? AND user_id = ?',
                     (a.get('value'), legacy_id))
    else:
        return 0
    return conn.execute(sql, args + (user_id,)).rowcount or 0


def _legacy_refs(conn, user_id, a):
    """Every stored row the action's record was built from, so a Done on a
    record that gathered two rows closes both."""
    refs = [a.get('legacy_ref')] if a.get('legacy_ref') else []
    item_id = a.get('item_id')
    if item_id:
        try:
            cur = conn.execute(
                'SELECT source_key FROM family_item_sources WHERE user_id = ? '
                "AND item_id = ? AND source_kind = 'legacy'",
                (user_id, item_id))
            refs += [r[0] for r in cur.fetchall()]
        except Exception:  # noqa: BLE001
            pass
    seen, out = set(), []
    for r in refs:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _mirror(conn, user_id, a):
    return sum(_mirror_one(conn, user_id, ref, a)
               for ref in _legacy_refs(conn, user_id, a))


def _record_actions(conn, user_id=None):
    sql = ('SELECT action_id, user_id, item_id, legacy_ref, action, role, '
           'value, at FROM family_item_parent_actions WHERE origin = ?')
    args = (RECORD,)
    if user_id is not None:
        sql += ' AND user_id = ?'
        args += (str(user_id),)
    cur = conn.execute(sql + ' ORDER BY at, action_id', args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def rollback_family(conn, user_id):
    """Put every parent action taken on the new records back onto the
    legacy rows, then remove the family's derived records. Parent actions
    themselves are kept."""
    mirrored = sum(_mirror(conn, str(user_id), a)
                   for a in _record_actions(conn, user_id))
    _clear_derived(conn, str(user_id))
    return {'user_id': str(user_id), 'mirrored_parent_actions': mirrored}


def rollback_all(conn, stamp=None):
    """Whole-table rollback: mirror every family's parent actions, then
    set the tables aside under a dated name. Nothing is dropped."""
    mirrored = 0
    for a in _record_actions(conn):
        mirrored += _mirror(conn, a['user_id'], a)
    stamp = stamp or datetime.utcnow().strftime('%Y%m%d%H%M%S')
    # Index names do not follow a renamed table on every engine; drop them
    # (no data in an index) so a later apply_schema indexes fresh tables.
    for name in INDEXES:
        conn.execute(f'DROP INDEX IF EXISTS {name}')
    for table in TABLES:
        conn.execute(f'ALTER TABLE {table} RENAME TO {table}_rolled_back_{stamp}')
    return {'mirrored_parent_actions': mirrored, 'renamed_suffix': stamp}
