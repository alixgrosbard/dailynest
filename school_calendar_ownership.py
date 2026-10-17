"""Give every stored school calendar to one account.

Old rows were one calendar per school name, read by every family whose
typed school folded to that name. This copies each of those rows onto
every family that could already see it, then later reads are by account
only. Nobody loses the days they already had. A calendar nobody's
roster points at is kept under an unassigned owner and is not readable
by a family.

The public-source registry is a later change. This module does not
store URLs or events for sharing.
"""

import re

UNASSIGNED_OWNER = '__unassigned__'

_CALENDAR_COPY_FIELDS = (
    'school_key', 'school_name', 'feed_url', 'source_url', 'source',
    'status', 'last_fetched_at', 'last_error', 'created_at',
)


def accounts_for_calendar(calendar, children, announcement_user_ids,
                          pending_user_ids):
    """User ids who already receive this calendar. Stable order.

    Matching is the old folded-name behavior, so a family who sees the
    days today still has them after the split. It is not a rule for
    future reads.
    """
    import school_calendar as sc

    cal_key = (calendar.get('school_key') or '').strip()
    cal_name = (calendar.get('school_name') or '').strip()
    folded_key = sc.school_key(cal_key) if cal_key else ''
    folded_name = sc.school_key(cal_name) if cal_name else ''
    legacy_key = sc.school_key(cal_key, fold=False) if cal_key else ''
    legacy_name = sc.school_key(cal_name, fold=False) if cal_name else ''
    wanted = {k for k in (cal_key, folded_key, folded_name, legacy_key, legacy_name) if k}

    owners = []
    seen = set()

    def _add(user_id):
        uid = str(user_id or '').strip()
        if not uid or uid in seen or uid == UNASSIGNED_OWNER:
            return
        seen.add(uid)
        owners.append(uid)

    for child in children or []:
        school = (child.get('school') or '').strip()
        if not school:
            continue
        folded = sc.school_key(school)
        legacy = sc.school_key(school, fold=False)
        if folded in wanted or legacy in wanted or (folded and folded == folded_key):
            _add(child.get('user_id'))
    for uid in announcement_user_ids or []:
        _add(uid)
    for uid in pending_user_ids or []:
        _add(uid)
    owners.sort()
    return owners


def plan_owned_copies(calendars, events, changes, announcements, children,
                      pending_by_key):
    """Return owned calendar, event, change, and announcement rows.

    The first account keeps the original calendar id. Every other
    account gets a new id and a full copy of the days and change notes.
    """
    announcements = list(announcements or [])
    by_cal_ann = {}
    for row in announcements:
        by_cal_ann.setdefault(row.get('calendar_id'), []).append(row.get('user_id'))

    next_id = 1
    for cal in calendars or []:
        try:
            next_id = max(next_id, int(cal.get('id') or 0) + 1)
        except (TypeError, ValueError):
            continue

    events_by_cal = {}
    for ev in events or []:
        events_by_cal.setdefault(ev.get('calendar_id'), []).append(ev)
    changes_by_cal = {}
    for ch in changes or []:
        changes_by_cal.setdefault(ch.get('calendar_id'), []).append(ch)

    out_cals = []
    out_events = []
    out_changes = []
    # announcements rewritten to the account's own calendar id
    ann_by_pair = {}

    for cal in calendars or []:
        cid = cal.get('id')
        pending_ids = []
        key = (cal.get('school_key') or '').strip()
        if key:
            pending_ids.extend(pending_by_key.get(key) or [])
        name_key = (cal.get('school_name') or '').strip()
        if name_key and name_key != key:
            pending_ids.extend(pending_by_key.get(name_key) or [])
        owners = accounts_for_calendar(
            cal, children, by_cal_ann.get(cid) or [], pending_ids)
        if not owners:
            owners = [UNASSIGNED_OWNER]
        primary = owners[0]
        owned = dict(cal)
        owned['user_id'] = primary
        out_cals.append(owned)
        for ev in events_by_cal.get(cid) or []:
            row = dict(ev)
            row['user_id'] = primary
            out_events.append(row)
        for ch in changes_by_cal.get(cid) or []:
            row = dict(ch)
            row['user_id'] = primary
            out_changes.append(row)
        id_for = {primary: cid}
        for extra in owners[1:]:
            new_id = next_id
            next_id += 1
            id_for[extra] = new_id
            copy = {field: cal.get(field) for field in _CALENDAR_COPY_FIELDS}
            copy['id'] = new_id
            copy['user_id'] = extra
            out_cals.append(copy)
            for ev in events_by_cal.get(cid) or []:
                row = dict(ev)
                row['id'] = None
                row['calendar_id'] = new_id
                row['user_id'] = extra
                out_events.append(row)
            for ch in changes_by_cal.get(cid) or []:
                row = dict(ch)
                row['id'] = None
                row['calendar_id'] = new_id
                row['user_id'] = extra
                out_changes.append(row)
        for ann in announcements:
            if ann.get('calendar_id') != cid:
                continue
            uid = str(ann.get('user_id') or '').strip()
            target = id_for.get(uid)
            if target is None:
                continue
            ann_by_pair[(uid, target)] = {
                'user_id': uid,
                'calendar_id': target,
                'announced_at': ann.get('announced_at'),
            }

    return {
        'calendars': out_cals,
        'events': out_events,
        'changes': out_changes,
        'announcements': list(ann_by_pair.values()),
    }


def _rows(conn, sql, args=()):
    cur = conn.execute(sql, args)
    raw = cur.fetchall()
    if not raw:
        return []
    if hasattr(raw[0], 'keys'):
        return [dict(row) for row in raw]
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in raw]


def _ident(name):
    if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name or ''):
        raise ValueError('bad table name')
    return name


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    cur = conn.execute('SELECT * FROM %s LIMIT 0' % _ident(table))
    return {d[0] for d in (cur.description or [])}


def _table_sql(conn, table):
    from database import sqlite_table_create_sql
    return sqlite_table_create_sql(conn, table)


def _already_owned(sql):
    compact = (sql or '').replace(' ', '').lower()
    return 'unique(user_id,school_key)' in compact


def migrate_sqlite(conn):
    """Split shared calendars on a SQLite connection. Idempotent."""
    cols = _columns(conn, 'school_calendars')
    if not cols:
        return {'calendars': 0, 'copied': 0}
    if 'user_id' in cols and _already_owned(_table_sql(conn, 'school_calendars')):
        return {'calendars': 0, 'copied': 0, 'skipped': True}

    calendars = _rows(conn, 'SELECT * FROM school_calendars')
    events = _rows(conn, 'SELECT * FROM school_calendar_events')
    changes = _rows(conn, 'SELECT * FROM school_calendar_changes')
    announcements = _rows(conn, 'SELECT * FROM school_calendar_announcements')
    children = []
    if _table_exists(conn, 'children'):
        children = _rows(
            conn, "SELECT user_id, TRIM(school) AS school FROM children "
                  "WHERE TRIM(COALESCE(school, '')) != ''")
    pending_by_key = {}
    if (_table_exists(conn, 'pending_events')
            and 'school_calendar_key' in _columns(conn, 'pending_events')):
        for row in _rows(
                conn,
                "SELECT DISTINCT user_id, school_calendar_key FROM pending_events "
                "WHERE TRIM(COALESCE(school_calendar_key, '')) != '' "
                "AND TRIM(COALESCE(user_id, '')) != ''"):
            pending_by_key.setdefault(row['school_calendar_key'], []).append(
                row['user_id'])

    planned = plan_owned_copies(
        calendars, events, changes, announcements, children, pending_by_key)
    _swap_sqlite(conn, planned)
    copied = max(0, len(planned['calendars']) - len(calendars))
    return {'calendars': len(planned['calendars']), 'copied': copied}


def _table_exists(conn, name):
    try:
        conn.execute('SELECT 1 FROM %s LIMIT 0' % _ident(name))
        return True
    except Exception:
        return False


def _swap_sqlite(conn, planned):
    from database import sqlite_set_foreign_keys
    sqlite_set_foreign_keys(conn, False)
    conn.execute('DROP TABLE IF EXISTS school_calendars_owned')
    conn.execute('DROP TABLE IF EXISTS school_calendar_events_owned')
    conn.execute('DROP TABLE IF EXISTS school_calendar_changes_owned')
    conn.execute('DROP TABLE IF EXISTS school_calendar_announcements_owned')
    conn.execute("""
        CREATE TABLE school_calendars_owned (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            school_key TEXT NOT NULL,
            school_name TEXT,
            feed_url TEXT,
            source_url TEXT,
            source TEXT,
            status TEXT,
            last_fetched_at TIMESTAMP,
            last_error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, school_key)
        )
    """)
    conn.execute("""
        CREATE TABLE school_calendar_events_owned (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            calendar_id INTEGER NOT NULL,
            date TEXT NOT NULL,
            end_date TEXT,
            title TEXT NOT NULL,
            kind TEXT,
            raw_uid TEXT,
            UNIQUE(calendar_id, date, title)
        )
    """)
    conn.execute("""
        CREATE TABLE school_calendar_changes_owned (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            calendar_id INTEGER NOT NULL,
            date TEXT,
            old_date TEXT,
            title TEXT,
            change TEXT,
            detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reported_at TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE school_calendar_announcements_owned (
            user_id TEXT NOT NULL,
            calendar_id INTEGER NOT NULL,
            announced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, calendar_id)
        )
    """)
    for cal in planned['calendars']:
        conn.execute(
            """INSERT INTO school_calendars_owned
                   (id, user_id, school_key, school_name, feed_url, source_url,
                    source, status, last_fetched_at, last_error, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cal.get('id'), cal.get('user_id'), cal.get('school_key'),
             cal.get('school_name'), cal.get('feed_url'), cal.get('source_url'),
             cal.get('source'), cal.get('status'), cal.get('last_fetched_at'),
             cal.get('last_error'), cal.get('created_at')))
    for ev in planned['events']:
        if ev.get('id'):
            conn.execute(
                """INSERT INTO school_calendar_events_owned
                       (id, user_id, calendar_id, date, end_date, title, kind, raw_uid)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ev.get('id'), ev.get('user_id'), ev.get('calendar_id'),
                 ev.get('date'), ev.get('end_date'), ev.get('title'),
                 ev.get('kind'), ev.get('raw_uid')))
        else:
            conn.execute(
                """INSERT INTO school_calendar_events_owned
                       (user_id, calendar_id, date, end_date, title, kind, raw_uid)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (ev.get('user_id'), ev.get('calendar_id'), ev.get('date'),
                 ev.get('end_date'), ev.get('title'), ev.get('kind'),
                 ev.get('raw_uid')))
    for ch in planned['changes']:
        if ch.get('id'):
            conn.execute(
                """INSERT INTO school_calendar_changes_owned
                       (id, user_id, calendar_id, date, old_date, title, change,
                        detected_at, reported_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (ch.get('id'), ch.get('user_id'), ch.get('calendar_id'),
                 ch.get('date'), ch.get('old_date'), ch.get('title'),
                 ch.get('change'), ch.get('detected_at'), ch.get('reported_at')))
        else:
            conn.execute(
                """INSERT INTO school_calendar_changes_owned
                       (user_id, calendar_id, date, old_date, title, change,
                        detected_at, reported_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ch.get('user_id'), ch.get('calendar_id'), ch.get('date'),
                 ch.get('old_date'), ch.get('title'), ch.get('change'),
                 ch.get('detected_at'), ch.get('reported_at')))
    for ann in planned['announcements']:
        conn.execute(
            """INSERT INTO school_calendar_announcements_owned
                   (user_id, calendar_id, announced_at)
               VALUES (?, ?, COALESCE(?, CURRENT_TIMESTAMP))""",
            (ann.get('user_id'), ann.get('calendar_id'), ann.get('announced_at')))

    conn.execute('DROP TABLE school_calendars')
    conn.execute('DROP TABLE school_calendar_events')
    conn.execute('DROP TABLE school_calendar_changes')
    conn.execute('DROP TABLE school_calendar_announcements')
    conn.execute('ALTER TABLE school_calendars_owned RENAME TO school_calendars')
    conn.execute(
        'ALTER TABLE school_calendar_events_owned RENAME TO school_calendar_events')
    conn.execute(
        'ALTER TABLE school_calendar_changes_owned RENAME TO school_calendar_changes')
    conn.execute(
        'ALTER TABLE school_calendar_announcements_owned '
        'RENAME TO school_calendar_announcements')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_school_cal_events_cal_date '
        'ON school_calendar_events(calendar_id, date)')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_school_cal_events_user '
        'ON school_calendar_events(user_id, calendar_id)')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_school_cal_changes_cal '
        'ON school_calendar_changes(calendar_id, reported_at)')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_school_calendars_user '
        'ON school_calendars(user_id, school_key)')
    sqlite_set_foreign_keys(conn, True)


def migrate_postgres(conn):
    """Split shared calendars on a SQLAlchemy connection. Idempotent."""
    from sqlalchemy import text

    def _all(sql, **params):
        result = conn.execute(text(sql), params)
        return [dict(row) for row in result.mappings().all()]

    cols = {row['column_name'] for row in _all(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'school_calendars'")}
    if not cols:
        return {'calendars': 0, 'copied': 0}
    if 'user_id' not in cols:
        conn.execute(text(
            'ALTER TABLE school_calendars ADD COLUMN IF NOT EXISTS user_id TEXT'))
        conn.execute(text(
            'ALTER TABLE school_calendar_events ADD COLUMN IF NOT EXISTS user_id TEXT'))
        conn.execute(text(
            'ALTER TABLE school_calendar_changes ADD COLUMN IF NOT EXISTS user_id TEXT'))
    # The old unique key blocks a second row for the same school. Drop it
    # before copies. The new pair-unique is added after every row has an owner.
    conn.execute(text(
        'ALTER TABLE school_calendars DROP CONSTRAINT IF EXISTS '
        'school_calendars_school_key_key'))

    calendars = _all('SELECT * FROM school_calendars')
    if calendars and all((row.get('user_id') or '').strip() for row in calendars):
        _postgres_finish(conn)
        return {'calendars': len(calendars), 'copied': 0, 'skipped': True}

    events = _all('SELECT * FROM school_calendar_events')
    changes = _all('SELECT * FROM school_calendar_changes')
    announcements = _all('SELECT * FROM school_calendar_announcements')
    children = _all(
        "SELECT user_id, TRIM(school) AS school FROM children "
        "WHERE TRIM(COALESCE(school, '')) != ''")
    pending_by_key = {}
    pending_cols = {row['column_name'] for row in _all(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'pending_events'")}
    if 'school_calendar_key' in pending_cols:
        for row in _all(
                "SELECT DISTINCT user_id, school_calendar_key FROM pending_events "
                "WHERE TRIM(COALESCE(school_calendar_key, '')) != '' "
                "AND TRIM(COALESCE(user_id, '')) != ''"):
            pending_by_key.setdefault(row['school_calendar_key'], []).append(
                row['user_id'])

    planned = plan_owned_copies(
        calendars, events, changes, announcements, children, pending_by_key)
    original_ids = {row.get('id') for row in calendars}
    for cal in planned['calendars']:
        if cal.get('id') in original_ids:
            conn.execute(text(
                'UPDATE school_calendars SET user_id = :user_id WHERE id = :id'),
                {'user_id': cal['user_id'], 'id': cal['id']})
            continue
        inserted_row = conn.execute(text(
            """INSERT INTO school_calendars
                   (user_id, school_key, school_name, feed_url, source_url,
                    source, status, last_fetched_at, last_error, created_at)
               VALUES (:user_id, :school_key, :school_name, :feed_url, :source_url,
                       :source, :status, :last_fetched_at, :last_error, :created_at)
               RETURNING id
            """), {
                'user_id': cal.get('user_id'),
                'school_key': cal.get('school_key'),
                'school_name': cal.get('school_name'),
                'feed_url': cal.get('feed_url'),
                'source_url': cal.get('source_url'),
                'source': cal.get('source'),
                'status': cal.get('status'),
                'last_fetched_at': cal.get('last_fetched_at'),
                'last_error': cal.get('last_error'),
                'created_at': cal.get('created_at'),
            }).mappings().first()
        cal['_inserted_id'] = inserted_row['id'] if inserted_row else None

    # Map planned new ids to inserted ids for events/announcements.
    inserted = {}
    for cal in planned['calendars']:
        if cal.get('_inserted_id'):
            inserted[cal['id']] = cal['_inserted_id']

    for ev in planned['events']:
        cid = ev.get('calendar_id')
        real_cid = inserted.get(cid, cid)
        if ev.get('id') and cid in original_ids:
            conn.execute(text(
                'UPDATE school_calendar_events SET user_id = :user_id WHERE id = :id'),
                {'user_id': ev['user_id'], 'id': ev['id']})
            continue
        conn.execute(text(
            """INSERT INTO school_calendar_events
                   (user_id, calendar_id, date, end_date, title, kind, raw_uid)
               VALUES (:user_id, :calendar_id, :date, :end_date, :title, :kind, :raw_uid)
            """), {
                'user_id': ev.get('user_id'),
                'calendar_id': real_cid,
                'date': ev.get('date'),
                'end_date': ev.get('end_date'),
                'title': ev.get('title'),
                'kind': ev.get('kind'),
                'raw_uid': ev.get('raw_uid'),
            })
    for ch in planned['changes']:
        cid = ch.get('calendar_id')
        real_cid = inserted.get(cid, cid)
        if ch.get('id') and cid in original_ids:
            conn.execute(text(
                'UPDATE school_calendar_changes SET user_id = :user_id WHERE id = :id'),
                {'user_id': ch['user_id'], 'id': ch['id']})
            continue
        conn.execute(text(
            """INSERT INTO school_calendar_changes
                   (user_id, calendar_id, date, old_date, title, change,
                    detected_at, reported_at)
               VALUES (:user_id, :calendar_id, :date, :old_date, :title, :change,
                       :detected_at, :reported_at)
            """), {
                'user_id': ch.get('user_id'),
                'calendar_id': real_cid,
                'date': ch.get('date'),
                'old_date': ch.get('old_date'),
                'title': ch.get('title'),
                'change': ch.get('change'),
                'detected_at': ch.get('detected_at'),
                'reported_at': ch.get('reported_at'),
            })
    conn.execute(text('DELETE FROM school_calendar_announcements'))
    for ann in planned['announcements']:
        real_cid = inserted.get(ann['calendar_id'], ann['calendar_id'])
        conn.execute(text(
            """INSERT INTO school_calendar_announcements
                   (user_id, calendar_id, announced_at)
               VALUES (:user_id, :calendar_id, COALESCE(:announced_at, CURRENT_TIMESTAMP))
            """), {
                'user_id': ann['user_id'],
                'calendar_id': real_cid,
                'announced_at': ann.get('announced_at'),
            })
    _postgres_finish(conn)
    copied = max(0, len(planned['calendars']) - len(calendars))
    return {'calendars': len(planned['calendars']), 'copied': copied}


def _postgres_finish(conn):
    from sqlalchemy import text
    conn.execute(text(
        "UPDATE school_calendars SET user_id = :owner "
        "WHERE user_id IS NULL OR TRIM(user_id) = ''"),
        {'owner': UNASSIGNED_OWNER})
    conn.execute(text(
        "UPDATE school_calendar_events SET user_id = :owner "
        "WHERE user_id IS NULL OR TRIM(user_id) = ''"),
        {'owner': UNASSIGNED_OWNER})
    conn.execute(text(
        "UPDATE school_calendar_changes SET user_id = :owner "
        "WHERE user_id IS NULL OR TRIM(user_id) = ''"),
        {'owner': UNASSIGNED_OWNER})
    conn.execute(text(
        'ALTER TABLE school_calendars ALTER COLUMN user_id SET NOT NULL'))
    conn.execute(text(
        'ALTER TABLE school_calendar_events ALTER COLUMN user_id SET NOT NULL'))
    conn.execute(text(
        'ALTER TABLE school_calendar_changes ALTER COLUMN user_id SET NOT NULL'))
    conn.execute(text(
        'CREATE UNIQUE INDEX IF NOT EXISTS uq_school_calendars_user_school '
        'ON school_calendars (user_id, school_key)'))
    conn.execute(text(
        'CREATE INDEX IF NOT EXISTS idx_school_cal_events_user '
        'ON school_calendar_events (user_id, calendar_id)'))
