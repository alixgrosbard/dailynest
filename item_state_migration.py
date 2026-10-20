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

While this stays an unactivated plan, tests/test_schema_parity_sqlite_postgres
lists this module in _STATIC_SCAN_IGNORE. REMOVE THAT EXCLUSION in the same
change that wires the backfill (the Alembic revision plus an ensure-schema
call), so the five tables get the same parity check as every other table.
"""

from __future__ import annotations

import hashlib
import json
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
        seq TEXT,
        baseline TEXT,
        mirrored_at TEXT,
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
        user_id, events, actions, '', kids=_kids(db, user_id),
        decisions=decisions, final=True)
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


_FIELDS = {
    'event': ('dismissed_at', 'child_name', 'start_time', 'end_time'),
    'action': ('done', 'done_at', 'dismissed_at', 'child_name', 'deadline'),
}
_TABLE = {'event': ('pending_events', 'event_id'),
          'action': ('action_items', 'item_id')}


def _split_ref(legacy_ref):
    kind, _, legacy_id = (legacy_ref or '').partition(':')
    return (kind, legacy_id) if kind in _TABLE and legacy_id else ('', '')


def _norm(value):
    s = '' if value is None else str(value).strip()
    return '' if s in ('None', '0') else s


def _state(row, kind):
    return {f: _norm(row.get(f)) for f in _FIELDS[kind]}


def record_parent_action(conn, user_id, action, legacy_ref='', item_id='',
                         role='', value='', at='', household_id=None):
    """How the new path stores a parent tap: with a per-family sequence (two
    taps in one second replay in the order made) and a BASELINE, the old
    row's state at the moment of the tap, so a rollback can tell when the
    old path changed the row since."""
    cur = conn.execute('SELECT COUNT(*) FROM family_item_parent_actions '
                       'WHERE user_id = ?', (str(user_id),))
    seq = f'{(cur.fetchone()[0] or 0) + 1:010d}'
    baseline = ''
    kind, legacy_id = _split_ref(legacy_ref)
    if kind:
        table, key = _TABLE[kind]
        row = _legacy_row(conn, table, key, legacy_id, str(user_id),
                          household_id)
        if row is not None:
            baseline = json.dumps(_state(row, kind), sort_keys=True)
    action_id = _hid(user_id, 'record', seq, legacy_ref, action, at)
    _insert(conn, 'family_item_parent_actions', {
        'action_id': action_id, 'user_id': str(user_id), 'item_id': item_id,
        'legacy_ref': legacy_ref, 'action': action, 'role': role,
        'value': value, 'at': at, 'seq': seq, 'baseline': baseline,
        'origin': RECORD})
    return action_id


def _scope_sql(household_id):
    if household_id:
        return ('(user_id = ? OR (household_id IS NOT NULL '
                'AND household_id = ?))')
    return 'user_id = ?'


def _scope_args(user_id, household_id):
    return (user_id, household_id) if household_id else (user_id,)


def _legacy_row(conn, table, key, legacy_id, user_id, household_id):
    cur = conn.execute(
        f'SELECT * FROM {table} WHERE {key} = ? AND '
        f'{_scope_sql(household_id)}',
        (legacy_id,) + _scope_args(user_id, household_id))
    row = cur.fetchone()
    if row is None:
        return None
    return dict(zip([d[0] for d in cur.description], tuple(row)))


def _old_path_dismissed_since(conn, user_id, kind, legacy_id, since):
    """A dismiss on the old path after ``since`` leaves a dismiss_signals
    row. A missing table means no signal, never a guess."""
    try:
        cur = conn.execute(
            'SELECT dismissed_at FROM dismiss_signals WHERE user_id = ? '
            'AND item_kind = ? AND item_id = ?', (user_id, kind, legacy_id))
        rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        if 'no such table' in str(exc).lower() or 'does not exist' in str(
                exc).lower():
            return False
        raise
    from item_state import as_time
    t0 = as_time(since)
    return any(t0 is None or (as_time(r[0]) or t0) > t0 for r in rows)


def _replay(state, kind, actions):
    """The old row's fields after these actions, in order, with Undo
    taking back the last action (a Done, a Hide or a correction).
    Returns (new_state, not_mirrorable_action_ids)."""
    state = dict(state)
    stack, uncopyable = [], set()
    for a in actions:
        action, role, value = a['action'], a.get('role') or '', a.get(
            'value') or ''
        at = a.get('at') or ''
        if action == 'undo':
            if stack:
                for f, prev in stack.pop():
                    state[f] = prev
            else:
                # Nothing on the new path to take back: it un-hides or
                # un-does the old row only if that happened before the Undo.
                from item_state import as_time
                t = as_time(at)
                for f, clear in (('dismissed_at', ''), ('done_at', '')):
                    when = as_time(state.get(f))
                    if state.get(f) and t and when and when <= t:
                        state[f] = clear
                        if f == 'done_at' and 'done' in state:
                            state['done'] = ''
            continue
        changes = []
        if action == 'done' and kind == 'action':
            if state['done'] != '1':
                changes = [('done', '1'), ('done_at', at)]
        elif action in ('hide', 'done'):
            # An event has no done column; Done is "gone from my letter".
            # An earlier hide keeps its own time.
            if not state['dismissed_at']:
                changes = [('dismissed_at', at or 'unknown')]
        elif action == 'correct' and role == 'kid':
            changes = [('child_name', value)]
        elif action == 'correct' and role == 'event_day' and kind == 'event':
            changes = [('start_time', value[:10] + state['start_time'][10:])]
        elif action == 'correct' and role == 'start_time' and kind == 'event' \
                and state['start_time'][:10] and len(value) >= 4:
            changes = [('start_time',
                        f"{state['start_time'][:10]} {value[:5]}:00")]
        elif action == 'correct' and role == 'end_day' and kind == 'event':
            changes = [('end_time', value[:10] + state['end_time'][10:])]
        elif action == 'correct' and role == 'deadline' and kind == 'action':
            changes = [('deadline', value)]
        else:
            # A place correction has no old column to go back to.
            uncopyable.add(a['action_id'])
            continue
        stack.append([(f, state[f]) for f, _ in changes])
        for f, v in changes:
            state[f] = v
    return state, uncopyable


def _write(conn, kind, legacy_id, user_id, household_id, before, after):
    table, key = _TABLE[kind]
    changed = [f for f in _FIELDS[kind] if before[f] != after[f]]
    if not changed:
        return False
    sets = ', '.join(f'{f} = ?' for f in changed)
    vals = tuple((after[f] if after[f] != '' else
                  (0 if f == 'done' else None)) for f in changed)
    conn.execute(f'UPDATE {table} SET {sets} WHERE {key} = ? AND '
                 f'{_scope_sql(household_id)}',
                 vals + (legacy_id,) + _scope_args(user_id, household_id))
    return True


def _legacy_refs(conn, user_id, a):
    """Every stored row the action's record was built from, so a Done on a
    record that gathered two rows closes both. A read failure RAISES: a
    rollback that cannot see its mappings stops before removing them."""
    refs = [a.get('legacy_ref')] if a.get('legacy_ref') else []
    item_id = a.get('item_id')
    if item_id:
        cur = conn.execute(
            'SELECT source_key FROM family_item_sources WHERE user_id = ? '
            "AND item_id = ? AND source_kind = 'legacy'", (user_id, item_id))
        refs += [r[0] for r in cur.fetchall()]
    seen, out = set(), []
    for r in refs:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _record_actions(conn, user_id=None):
    """Parent actions taken on the new path that no rollback has copied
    back yet, oldest first; same-second taps by their sequence."""
    sql = ('SELECT action_id, user_id, item_id, legacy_ref, action, role, '
           'value, at, seq, baseline FROM family_item_parent_actions '
           'WHERE origin = ? AND mirrored_at IS NULL')
    args = (RECORD,)
    if user_id is not None:
        sql += ' AND user_id = ?'
        args += (str(user_id),)
    cur = conn.execute(sql + ' ORDER BY user_id, at, seq', args)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _mirror_all(conn, actions, household_of, stamp):
    """Group actions by the old row they touch, replay each row's actions
    in order onto its current state, and write once. An action is marked
    copied only when every row it touches took it (or already showed it);
    a missing row, a later old-path change or an uncopyable correction
    leaves it unmarked, so nothing is ever claimed that did not happen."""
    per_ref, refs_of = {}, {}
    for a in actions:
        refs = _legacy_refs(conn, a['user_id'], a)
        refs_of[a['action_id']] = refs
        for ref in refs:
            per_ref.setdefault((a['user_id'], ref), []).append(a)
    counts, ok = {}, {}

    def note(outcome, ids):
        counts[outcome] = counts.get(outcome, 0) + 1
        for i in ids:
            ok.setdefault(i, True)
            if outcome not in ('mirrored', 'already'):
                ok[i] = False

    for (user_id, ref), acts in per_ref.items():
        ids = [a['action_id'] for a in acts]
        kind, legacy_id = _split_ref(ref)
        hh = household_of(user_id)
        if not kind:
            note('missing', ids)
            continue
        table, key = _TABLE[kind]
        row = _legacy_row(conn, table, key, legacy_id, user_id, hh)
        if row is None:
            note('missing', ids)
            continue
        current = _state(row, kind)
        first = acts[0]
        baseline = json.loads(first['baseline']) if first.get(
            'baseline') else None
        if (baseline is not None and baseline != current) or \
                _old_path_dismissed_since(conn, user_id, kind, legacy_id,
                                          first.get('at')):
            # The old path changed this row after the tap (an Undo, a new
            # Hide, a Fix It): its answer stands.
            note('later_change', ids)
            continue
        after, uncopyable = _replay(current, kind, acts)
        wrote = _write(conn, kind, legacy_id, user_id, hh, current, after)
        note('mirrored' if wrote else 'already',
             [i for i in ids if i not in uncopyable])
        if uncopyable:
            note('not_mirrorable', list(uncopyable))
    for a in actions:
        if not refs_of[a['action_id']]:
            note('missing', [a['action_id']])
    for action_id, good in ok.items():
        if good:
            conn.execute('UPDATE family_item_parent_actions SET mirrored_at '
                         '= ? WHERE action_id = ?', (stamp, action_id))
    return counts


def rollback_family(conn, user_id, household_id=None, stamp=None):
    """Put every parent action taken on the new records back onto the
    legacy rows, then remove the family's derived records. Parent actions
    themselves are kept; the copied ones are marked."""
    stamp = stamp or datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S')
    counts = _mirror_all(conn, _record_actions(conn, user_id),
                         lambda _uid: household_id, stamp)
    _clear_derived(conn, str(user_id))
    return {'user_id': str(user_id),
            'mirrored_parent_actions': counts.get('mirrored', 0),
            'outcomes': counts}


def rollback_all(conn, stamp=None, households=None):
    """Whole-table rollback: mirror every family's parent actions, then
    set the tables aside under a dated name. Nothing is dropped.
    ``households`` maps user_id -> household_id for partner rows."""
    stamp = stamp or datetime.utcnow().strftime('%Y%m%d%H%M%S')
    households = households or {}
    counts = _mirror_all(conn, _record_actions(conn),
                         lambda uid: households.get(uid), stamp)
    mirrored = counts.get('mirrored', 0)
    # Index names do not follow a renamed table on every engine; drop them
    # (no data in an index) so a later apply_schema indexes fresh tables.
    for name in INDEXES:
        conn.execute(f'DROP INDEX IF EXISTS {name}')
    for table in TABLES:
        conn.execute(f'ALTER TABLE {table} RENAME TO {table}_rolled_back_{stamp}')
    return {'mirrored_parent_actions': mirrored, 'renamed_suffix': stamp}
