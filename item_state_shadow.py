"""Item state shadow runner (letter accuracy slice 3). Read-only.

For one named family over N consecutive delivered letters, rebuild the
lasting item records (``item_state``) as they stood when each letter was
sent, from the family's own stored rows and their own Done / Hide /
corrections, and compare each night:

  * ``held_open``      -- rows yesterday's letter showed whose item is
                          still open in today's records;
  * ``vanished_open``  -- of those, the ones today's letter did not show
                          (the overnight loss item state must stop);
  * ``returned_wrong`` -- rows today's letter showed that the records
                          say should not have come back: a closed item
                          (done, hidden, cancelled, no action, expired),
                          an old version (the row's date is not the
                          item's current date), or a second row for an
                          item already shown;
  * ``closed_since``   -- yesterday's rows whose item closed, with why.

No Gmail read, no model call, no customer-table write, no send. The only
write is the optional report artifact in the shadow folder
(``oneshot_digest.save_shadow_artifact``). Nothing in a send path imports
this module.

What the stored rows cannot say, and the report states it every time:
their message's real sent time (``created_at`` stands in, which keeps
order but not the exact clock), a place (pending_events has no place
column), a thread id or an ICS UID. Explicit-change words are read from
the stored title, description and sender subject only.
"""

from __future__ import annotations

import html as _html
import json
from datetime import datetime, timedelta

import item_state
from item_state import Mention, ParentAction

LOOKBACK_DAYS = 120
STORE_NOTE = (
    'Built from stored rows: created_at stands in for each message\'s sent '
    'time; stored events have no place; no thread ids or calendar UIDs are '
    'stored, so identity falls back to the words rule. Parent Fix It edits '
    'are rewound for earlier nights from their own history. MACHINE edits '
    'are not: the date check, an admin date correction, our own title '
    'rewrites and kid relabels change the stored row in place with no '
    'history, so an earlier night may read the row as it is today. Rows '
    'carry no build id: saves within 10 minutes of each other count as one '
    'build, and rows of one build are never folded together by reworded '
    'matching.')


def _rows(db, table, user_id, since_iso, strict=False):
    """Every row of ``table`` for this family created on or after
    ``since_iso``. Plain portable SELECT, read-only. ``strict`` raises
    instead of returning nothing (a migration must never read an error
    as an empty family)."""
    sql = (f'SELECT * FROM {table} WHERE user_id = ? AND created_at >= ? '
           'ORDER BY created_at')
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(sql, (str(user_id), since_iso))
            cols = [d[0] for d in (cur.description or [])]
            return [dict(zip(cols, tuple(r))) for r in cur.fetchall()]
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise
        print(f'[item-state-shadow] {table} read failed (non-fatal): {exc}')
        return []


def _s(value) -> str:
    return str(value or '').strip()


def _stamp(value) -> str:
    """Stored timestamps as sortable ISO text ('2026-10-01T09:00:00')."""
    s = _s(value).replace(' ', 'T')
    return s[:19]


BUILD_GAP_MINUTES = 10
# Columns that name the build which wrote a row, used whenever present;
# the save-gap guess is only the fallback. TODAY NONE OF THEM EXISTS on
# pending_events or action_items (digest_job_id lives only in
# discovery_telemetry), so in production the save-gap guess is what runs.
# The path is kept for the day source capture adds a build column.
BUILD_ID_COLUMNS = ('digest_job_id', 'job_id', 'build_id', 'run_id')


def build_batches(events, actions, gap_minutes=BUILD_GAP_MINUTES) -> dict:
    """{legacy_id: build key}. A real build or job id on the row wins.
    Without one (today's stored rows carry none), a build is inferred:
    saves no more than ``gap_minutes`` apart are one build, however a clock
    hour falls (09:59:59 and 10:00:01 are one build). Never a clock bucket.
    A row with no readable save time is its own build. Known limit of the
    fallback: one build whose saves pause longer than the gap reads as two
    builds."""
    stamped, out = [], {}
    for kind, rows, key in (('event', events, 'event_id'),
                            ('action', actions, 'item_id')):
        for row in rows:
            legacy = f"{kind}:{_s(row.get(key))}"
            job = next((_s(row.get(c)) for c in BUILD_ID_COLUMNS
                        if _s(row.get(c))), '')
            if job:
                out[legacy] = f'job:{job}'    # a real build id wins
                continue
            stamped.append((item_state.as_time(row.get('created_at')),
                            legacy))
    last, current = None, ''
    for when, legacy in sorted(stamped, key=lambda p: (
            p[0] is None, p[0] or datetime.min, p[1])):
        if when is None:
            out[legacy] = f'solo:{legacy}'
            continue
        if last is None or (when - last).total_seconds() > gap_minutes * 60:
            current = f'build:{when.isoformat()}'
        out[legacy] = current
        last = when
    return out


def mention_from_event(row) -> Mention:
    start = _s(row.get('start_time')).replace('T', ' ')
    clock = start[11:16] if len(start) >= 16 else ''
    if clock == '00:00' or str(row.get('all_day') or '0') in ('1', 'True'):
        clock = ''
    return Mention(
        kind='event', title=_s(row.get('title')),
        message_id=_s(row.get('source_email_id')),
        sent_at=_stamp(row.get('source_received_at') or row.get('created_at')),
        date=start[:10], end_date=_s(row.get('end_time'))[:10], time=clock,
        kid=_s(row.get('child_name')),
        # Only the row's own words can state a change or a status. The
        # sender's subject is shared by every row from one email.
        text=_s(row.get('description')),
        context=_s(row.get('source_subject')),
        legacy_id=f"event:{_s(row.get('event_id'))}")


def mention_from_action(row) -> Mention:
    return Mention(
        kind='task', title=_s(row.get('task')),
        message_id=_s(row.get('source_email_id')),
        sent_at=_stamp(row.get('source_received_at') or row.get('created_at')),
        date=_s(row.get('deadline'))[:10], kid=_s(row.get('child_name')),
        context=_s(row.get('source_subject')),
        legacy_id=f"action:{_s(row.get('item_id'))}")


def parent_actions_from(row, kind):
    """The parent's own taps and edits on a stored row."""
    legacy = (f"event:{_s(row.get('event_id'))}" if kind == 'event'
              else f"action:{_s(row.get('item_id'))}")
    out = []
    if kind == 'action' and _s(row.get('done')) not in ('', '0', 'None',
                                                         'False'):
        # No done_at means we do not know WHEN; never guess a time.
        out.append(ParentAction('done', at=_stamp(row.get('done_at')),
                                legacy_id=legacy))
    if row.get('dismissed_at'):
        out.append(ParentAction('hide', at=_stamp(row.get('dismissed_at')),
                                legacy_id=legacy))
    if _s(row.get('kid_write_source')) == 'user':
        # The row only says a parent set this kid, not when.
        out.append(ParentAction('correct', at='', legacy_id=legacy,
                                role='kid', value=_s(row.get('child_name'))))
    return out


def parent_decisions(db, user_id, strict=False):
    """Fix It decisions the parent made (a kid, a date, a stop), read-only.
    Each row: dict with item_kind, item_id, decision_action, new_child,
    new_date, created_at, undone_at."""
    return _rows(db, 'parent_item_decisions', user_id, '1970-01-01',
                 strict=strict)


def actions_from_decision(row):
    kind = _s(row.get('item_kind'))
    if kind not in ('event', 'action'):
        return []
    legacy = f"{kind}:{_s(row.get('item_id'))}"
    at = _stamp(row.get('created_at'))
    if _s(row.get('decision_action')) == 'stop':
        return [ParentAction('hide', at=at, legacy_id=legacy)]
    # A Fix It save fills BOTH new_child and new_date, copying the old
    # value into the field the parent did not touch. Only a field whose
    # new value differs from its old one is a correction; a kid set to
    # blank (NULL) from a named kid is a real correction to "no kid".
    out = []
    if _s(row.get('new_child')).lower() != _s(row.get('old_child')).lower():
        out.append(ParentAction('correct', at=at, legacy_id=legacy,
                                role='kid', value=_s(row.get('new_child'))))
    new_day, old_day = _s(row.get('new_date'))[:10], _s(row.get('old_date'))[:10]
    if new_day and new_day != old_day:
        out.append(ParentAction(
            'correct', at=at, legacy_id=legacy,
            role=item_state.EVENT_DAY if kind == 'event'
            else item_state.DEADLINE, value=_s(row.get('new_date'))[:10]))
    return out


def _at_or_before(when, cutoff):
    """Real-time compare; an unknown time is never 'before'."""
    t, c = item_state.as_time(when), item_state.as_time(cutoff)
    if t is None:
        return False
    return c is None or t <= c


def build_as_of(user_id, events, actions, cutoff, kids=(), decisions=(),
                final=False):
    """The records as they stood at ``cutoff``: only rows stored before it,
    only parent actions taken before it, and each row's words as they were
    THEN. A later Fix It edit is undone for an earlier night (its old kid
    and old date put back); a parent action whose time we do not know is
    left out of a historical night and counted as unknown. ``final=True``
    (the migration's view of today) applies every parent action."""
    by_row = {}
    for row in decisions or ():
        kind = _s(row.get('item_kind'))
        by_row.setdefault(f"{kind}:{_s(row.get('item_id'))}", []).append(row)
    mentions, acts, unknown = [], [], 0
    batches = build_batches(events, actions)
    for kind, rows, make in (('event', events, mention_from_event),
                             ('action', actions, mention_from_action)):
        for row in rows:
            if not final and not _at_or_before(row.get('created_at'), cutoff):
                continue
            m = make(row)
            if not m.title:
                continue
            m.batch = batches.get(m.legacy_id, '')
            legacy = m.legacy_id
            if not final:
                later = sorted(
                    (d for d in by_row.get(legacy, ())
                     if not _at_or_before(d.get('created_at'), cutoff)),
                    key=lambda d: item_state.as_time(d.get('created_at'))
                    or datetime.max)
                if later:
                    first = later[0]
                    if _s(first.get('old_child')).lower() != _s(
                            first.get('new_child')).lower():
                        m.kid = _s(first.get('old_child'))
                    old_day = _s(first.get('old_date'))[:10]
                    if old_day and old_day != _s(first.get('new_date'))[:10]:
                        m.date = old_day
            for a in parent_actions_from(row, kind):
                if final:
                    acts.append(a)
                elif not a.at:
                    unknown += 1
                    if a.action == 'correct' and a.role == 'kid' \
                            and not by_row.get(legacy):
                        m.kid = ''         # who set it, and when, unknown
                elif _at_or_before(a.at, cutoff):
                    acts.append(a)
            mentions.append(m)
    series_notes = []
    for row in decisions or ():
        if row.get('undone_at') and (
                final or _at_or_before(row.get('undone_at'), cutoff)):
            continue                       # the parent took it back
        if not final and not _at_or_before(row.get('created_at'), cutoff):
            continue
        acts.extend(actions_from_decision(row))
        if _s(row.get('scope')) not in ('', 'occurrence'):
            # A series-wide fix is applied to the row it was made on only;
            # the stored rows carry no series key to find the others by.
            series_notes.append({
                'title': _s(row.get('title_normalized')),
                'message_id': _s(row.get('source_email_id')),
                'why': 'series_decision_applied_to_one_row'})
    state = item_state.build(user_id, mentions, acts, kids=kids)
    state.unresolved.extend(series_notes)
    state.unknown_parent_actions = unknown
    return state


def _row_day(row, kind):
    return _s(row.get('start_time' if kind == 'event' else 'deadline'))[:10]


def _entry(rec, row, kind, why=''):
    out = {'kind': kind,
           'title': _s(row.get('title' if kind == 'event' else 'task'))
           if row else (rec.title if rec else ''),
           'item_id': rec.item_id if rec else '',
           'kid': (rec.kid if rec else _s((row or {}).get('child_name'))),
           'day': rec.day() if rec else _row_day(row or {}, kind)}
    if why:
        out['why'] = why
    return out


def compare_night(state, today_iso, prev_ids, cur_ids, rows_by_legacy):
    """One night: yesterday's shown ids against today's records and
    today's shown ids. Ids are ('event'|'action', stored_id)."""
    night = {'held_open': [], 'vanished_open': [], 'returned_wrong': [],
             'closed_since': [], 'not_in_records': 0}

    def rec_for(kind, item_id):
        legacy = f'{kind}:{item_id}'
        return state.get(state.resolve_legacy(legacy)), rows_by_legacy.get(
            legacy)

    shown_today = set()
    for kind, item_id in cur_ids:
        rec, _ = rec_for(kind, item_id)
        if rec is not None:
            shown_today.add(rec.item_id)
    for kind, item_id in prev_ids:
        rec, row = rec_for(kind, item_id)
        if rec is None:
            night['not_in_records'] += 1
            continue
        why = state.why_closed(rec, today_iso)
        if why:
            night['closed_since'].append(_entry(rec, row, kind, why))
            continue
        night['held_open'].append(_entry(rec, row, kind))
        if rec.item_id not in shown_today:
            night['vanished_open'].append(_entry(rec, row, kind))
    # Group today's shown rows by item. The first row showing the item's
    # current date is the one that belongs; every other row is either an
    # old version (another date) or a repeat.
    groups = {}
    for kind, item_id in cur_ids:
        rec, row = rec_for(kind, item_id)
        if rec is not None:
            groups.setdefault(rec.item_id, (rec, []))[1].append((kind, row))
    for rec, shown in groups.values():
        why = state.why_closed(rec, today_iso)
        if why:
            for kind, row in shown:
                night['returned_wrong'].append(_entry(rec, row, kind,
                                                      f'closed:{why}'))
            continue
        current = rec.day()
        keep = next((i for i, (kind, row) in enumerate(shown)
                     if not current or not row
                     or _row_day(row, kind) in ('', current)), None)
        for i, (kind, row) in enumerate(shown):
            if i == keep:
                continue
            day = _row_day(row, kind) if row else ''
            reason = (f'old_version:{day}' if current and day
                      and day != current else 'repeat')
            night['returned_wrong'].append(_entry(rec, row, kind, reason))
    # A to-do the records closed is still shown with its "old" row; the
    # same row can be both returned_wrong and in closed_since, by design.
    return night


def _letter_ids(html):
    from carry_forward import shipped_ids
    events, actions = shipped_ids(html)
    return ([('event', i) for i in events] + [('action', i) for i in actions])


def run(db, user_id, days=7, household_id=None, kids=None, now=None):
    """The shadow report for one family over its last ``days`` days of
    delivered letters. Read-only; fail-open to an error dict."""
    try:
        history = db.get_user_digest_history(user_id, limit=max(2, days * 3))
    except Exception as exc:  # noqa: BLE001
        return {'error': f'history read failed: {exc}'}
    letters = sorted(
        [(_stamp(r.get('sent_at')), r.get('digest_content') or '')
         for r in history or [] if r.get('digest_content')],
        key=lambda p: p[0])
    now = now or datetime.utcnow()
    cutoff_day = (now - timedelta(days=days)).strftime('%Y-%m-%d')
    letters = [p for p in letters if p[0][:10] >= cutoff_day]
    if kids is None:
        try:
            kids = [c.get('name') for c in db.get_user_children(user_id) or []
                    if c.get('name')]
        except Exception:  # noqa: BLE001
            kids = []
    if not letters:
        return {'letters': 0, 'nights': [], 'note': STORE_NOTE}
    since = (datetime.strptime(letters[0][0][:10], '%Y-%m-%d')
             - timedelta(days=LOOKBACK_DAYS)).strftime('%Y-%m-%d')
    events = _rows(db, 'pending_events', user_id, since)
    actions = _rows(db, 'action_items', user_id, since)
    have = ({f"event:{r.get('event_id')}" for r in events}
            | {f"action:{r.get('item_id')}" for r in actions})
    # A shown row created before the lookback, or a household partner's
    # row, is read by id and kept only when it belongs to this family.
    for _, html in letters:
        for kind, item_id in _letter_ids(html):
            legacy = f'{kind}:{item_id}'
            if legacy in have:
                continue
            have.add(legacy)
            try:
                row = (db.get_pending_event(item_id) if kind == 'event'
                       else db.get_action_item(item_id))
            except Exception:  # noqa: BLE001
                row = None
            if not row:
                continue
            owner = _s(row.get('user_id'))
            if owner != _s(user_id) and not (
                    household_id and _s(row.get('household_id'))
                    == _s(household_id)):
                continue
            (events if kind == 'event' else actions).append(row)
    decisions = parent_decisions(db, user_id)
    rows_by_legacy = {f"event:{r.get('event_id')}": r for r in events}
    rows_by_legacy.update({f"action:{r.get('item_id')}": r for r in actions})

    nights = []
    totals = {'held_open': 0, 'vanished_open': 0, 'returned_wrong': 0,
              'closed_since': 0}
    for (sent_a, html_a), (sent_b, html_b) in zip(letters, letters[1:]):
        state = build_as_of(user_id, events, actions, sent_b, kids=kids,
                            decisions=decisions)
        night = compare_night(state, sent_b[:10], _letter_ids(html_a),
                              _letter_ids(html_b), rows_by_legacy)
        night.update({'from': sent_a, 'to': sent_b,
                      'records': len(state.records),
                      'active_records': len(state.active(sent_b[:10])),
                      'unresolved': len(state.unresolved),
                      'unknown_parent_actions': state.unknown_parent_actions,
                      'unattached_parent_actions': state.unattached_actions,
                      'conflicts': [
                          dict(c, item_id=r.item_id, title=r.title)
                          for r in state.records.values()
                          for c in r.conflicts]})
        for key in totals:
            totals[key] += len(night[key])
        nights.append(night)
    return {'letters': len(letters), 'nights': nights, 'totals': totals,
            'stored_rows': {'events': len(events), 'actions': len(actions)},
            'note': STORE_NOTE}


def save_report(email, report):
    """Store the report in the shadow folder. Returns where it landed."""
    from oneshot_digest import save_shadow_artifact
    body = ('<html><body><h1>Item state shadow</h1><pre>'
            + _html.escape(json.dumps(report, indent=2, default=str))
            + '</pre></body></html>')
    return save_shadow_artifact(email, '[item-state shadow]', body)
