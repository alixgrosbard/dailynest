"""Give every stored school calendar to one account.

Old rows were one calendar per school name, read by every family whose
typed school folded to that name. Those shared days have no owner, so
they are quarantined: a family read never returns them. Each matching
account gets an empty calendar of its own. An official public link is
copied onto that empty calendar and fetched again for that account
alone. A link that came from a family's mail is not copied.

The public-source registry is a later change. This module does not
store one account's events for another account to read.
"""

import re

UNASSIGNED_OWNER = '__unassigned__'
QUARANTINE_OWNER = '__quarantine__'

_PRIVATE_SOURCES = frozenset({
    'email_link', 'email', 'upload', 'user_upload', 'pdf',
})

_CALENDAR_COPY_FIELDS = (
    'school_key', 'school_name', 'feed_url', 'source_url', 'source',
    'status', 'last_fetched_at', 'last_error', 'created_at',
    'registry_version',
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
        if not uid or uid in seen or uid in (UNASSIGNED_OWNER, QUARANTINE_OWNER):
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


def _http_url(url):
    text = str(url or '').strip()
    if text.lower().startswith('webcal://'):
        text = 'https://' + text[9:]
    if text.startswith('https://') or text.startswith('http://'):
        return text
    return ''


def _public_urls(calendar):
    """Official http(s) links only. A link from a family's mail stays put."""
    source = str((calendar or {}).get('source') or '').strip().lower()
    if source in _PRIVATE_SOURCES:
        return '', ''
    feed = _http_url((calendar or {}).get('feed_url'))
    source_url = _http_url((calendar or {}).get('source_url'))
    if not feed and source_url:
        feed = source_url
    return feed, source_url


def _assign_fresh_ids(rows):
    """Give every missing id a value above the ids already in the list.

    A rebuilt table inserts original ids and new ids together. Letting
    the database pick the new ones can hand a new row an id that a later
    original row still needs.
    """
    used = set()
    high = 0
    pending = []
    for row in rows or []:
        raw = row.get('id')
        if raw is None or raw == '':
            pending.append(row)
            continue
        try:
            number = int(raw)
        except (TypeError, ValueError):
            row['id'] = None
            pending.append(row)
            continue
        if number <= 0 or number in used:
            row['id'] = None
            pending.append(row)
            continue
        used.add(number)
        if number > high:
            high = number
    for row in pending:
        high += 1
        while high in used:
            high += 1
        row['id'] = high
        used.add(high)
    return rows


def _typed_name_is_exact(typed, calendar):
    """True when the parent typed this school, not a folded lookalike."""
    import school_calendar as sc
    typed_key = sc.school_key(typed or '', fold=False)
    if not typed_key or not isinstance(calendar, dict):
        return False
    exact = set()
    for raw in (calendar.get('school_name') or '', calendar.get('school_key') or ''):
        key = sc.school_key(raw, fold=False)
        if key:
            exact.add(key)
    return typed_key in exact


def _url_host(url):
    from urllib.parse import urlparse
    host = (urlparse(str(url or '')).hostname or '').lower()
    if host.startswith('www.'):
        host = host[4:]
    return host


def _owner_proved_calendar_url(owner, calendar, children, sender_domains_by_user):
    """Exact typed name, or mail from that site, before a shared address is reused."""
    uid = str(owner or '').strip()
    names = [
        (child.get('school') or '').strip()
        for child in children or []
        if str(child.get('user_id') or '').strip() == uid]
    if any(_typed_name_is_exact(name, calendar) for name in names):
        return True
    from public_calendar_sources import inbox_has_site
    domains = (sender_domains_by_user or {}).get(uid) or ()
    feed, source_url = _public_urls(calendar)
    hosts = [host for host in (_url_host(feed), _url_host(source_url)) if host]
    return any(inbox_has_site(domains, host) for host in hosts)


def plan_owned_copies(calendars, events, changes, announcements, children,
                      pending_by_key, sender_domains_by_user=None):
    """Quarantine shared days and give each matching account an empty shell.

    The old days and change notes stay on the original calendar id under
    the quarantine owner, so a family read does not return them. Each
    account that could see the shared calendar gets a new empty calendar.
    An official public link is kept on that shell so a later fetch can
    fill it from the public source. Announcements are not pointed at a
    family's new calendar.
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
        held = dict(cal)
        held['user_id'] = QUARANTINE_OWNER
        out_cals.append(held)
        for ev in events_by_cal.get(cid) or []:
            row = dict(ev)
            row['user_id'] = QUARANTINE_OWNER
            out_events.append(row)
        for ch in changes_by_cal.get(cid) or []:
            row = dict(ch)
            row['user_id'] = QUARANTINE_OWNER
            out_changes.append(row)
        feed, source_url = _public_urls(cal)
        for owner in owners:
            new_id = next_id
            next_id += 1
            proved = _owner_proved_calendar_url(
                owner, cal, children, sender_domains_by_user)
            shell = {field: cal.get(field) for field in _CALENDAR_COPY_FIELDS}
            shell['id'] = new_id
            shell['user_id'] = owner
            shell['feed_url'] = feed if proved else ''
            shell['source_url'] = source_url if proved else ''
            shell['last_fetched_at'] = None
            shell['last_error'] = None
            shell['url_proven'] = bool(proved and (feed or source_url))
            if proved and feed:
                shell['source'] = 'web'
                shell['status'] = 'active'
            out_cals.append(shell)

    _assign_fresh_ids(out_events)
    _assign_fresh_ids(out_changes)
    return {
        'calendars': out_cals,
        'events': out_events,
        'changes': out_changes,
        'announcements': [],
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
        calendars, events, changes, announcements, children, pending_by_key,
        _sender_domains_sqlite(conn))
    _swap_sqlite(conn, planned)
    removed = _delete_leaked_pending_sqlite(conn)
    fetched = _store_replacements_sqlite(conn, planned['calendars'])
    shells = sum(
        1 for cal in planned['calendars']
        if cal.get('user_id') not in (QUARANTINE_OWNER, UNASSIGNED_OWNER))
    return {
        'calendars': len(planned['calendars']),
        'copied': 0,
        'shells': shells,
        'quarantined': len(calendars),
        'pending_removed': removed,
        'fetched': fetched,
    }


def _sender_domains_sqlite(conn):
    """Domains already seen in this account's stored mail. No new fetch."""
    if not _table_exists(conn, 'processed_emails'):
        return {}
    import school_calendar as sc
    out = {}
    for row in _rows(conn, 'SELECT user_id, sender FROM processed_emails'):
        uid = str(row.get('user_id') or '').strip()
        domain = sc._sender_domain(row.get('sender') or '')
        if uid and domain:
            out.setdefault(uid, set()).add(domain)
    return out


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
            registry_version INTEGER,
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
            event_origin TEXT,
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
                    source, status, last_fetched_at, last_error, created_at,
                    registry_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cal.get('id'), cal.get('user_id'), cal.get('school_key'),
             cal.get('school_name'), cal.get('feed_url'), cal.get('source_url'),
             cal.get('source'), cal.get('status'), cal.get('last_fetched_at'),
             cal.get('last_error'), cal.get('created_at'),
             cal.get('registry_version')))
    _assign_fresh_ids(planned['events'])
    _assign_fresh_ids(planned['changes'])
    for ev in planned['events']:
        conn.execute(
            """INSERT INTO school_calendar_events_owned
                   (id, user_id, calendar_id, date, end_date, title, kind,
                    raw_uid, event_origin)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ev.get('id'), ev.get('user_id'), ev.get('calendar_id'),
             ev.get('date'), ev.get('end_date'), ev.get('title'),
             ev.get('kind'), ev.get('raw_uid'), ev.get('event_origin')))
    for ch in planned['changes']:
        conn.execute(
            """INSERT INTO school_calendar_changes_owned
                   (id, user_id, calendar_id, date, old_date, title, change,
                    detected_at, reported_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ch.get('id'), ch.get('user_id'), ch.get('calendar_id'),
             ch.get('date'), ch.get('old_date'), ch.get('title'),
             ch.get('change'), ch.get('detected_at'), ch.get('reported_at')))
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


def _delete_leaked_pending_sqlite(conn):
    """Remove published-calendar copies. A row from a real email stays."""
    if not _table_exists(conn, 'pending_events'):
        return 0
    cols = _columns(conn, 'pending_events')
    if 'source_subject' not in cols and 'school_calendar_key' not in cols:
        return 0
    clauses = []
    if 'source_subject' in cols:
        clauses.append(
            "LOWER(TRIM(COALESCE(source_subject, ''))) = 'published school calendar'")
    if 'school_calendar_key' in cols:
        clauses.append("TRIM(COALESCE(school_calendar_key, '')) != ''")
    email_guard = ''
    if 'source_email_id' in cols:
        email_guard = " AND TRIM(COALESCE(source_email_id, '')) = ''"
    cur = conn.execute(
        "DELETE FROM pending_events WHERE (%s)%s" % (
            ' OR '.join(clauses), email_guard))
    return cur.rowcount or 0


def _replacement_events(calendars):
    """Fetch each shell's public link. A failed fetch leaves the shell empty."""
    import school_calendar as sc
    found = []
    for cal in calendars or []:
        uid = str(cal.get('user_id') or '')
        if uid in (QUARANTINE_OWNER, UNASSIGNED_OWNER, ''):
            continue
        if cal.get('url_proven') is not True:
            continue
        url = str(cal.get('feed_url') or '').strip()
        if not url:
            continue
        try:
            result = sc.fetch_ics(url)
        except Exception as exc:
            print('[school-calendar] own-copy fetch failed: %s' % exc)
            continue
        if not getattr(result, 'ok', False):
            continue
        events = [
            ev for ev in (result.events or [])
            if (ev.get('date') or '') and (ev.get('title') or '')]
        if events:
            found.append((cal, events))
    return found


def _store_replacements_sqlite(conn, calendars):
    stored = 0
    for cal, events in _replacement_events(calendars):
        cid = cal.get('id')
        uid = cal.get('user_id')
        for ev in events:
            conn.execute(
                """INSERT INTO school_calendar_events
                       (user_id, calendar_id, date, end_date, title, kind,
                        raw_uid, event_origin)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'fetched')
                   ON CONFLICT(calendar_id, date, title) DO NOTHING""",
                (uid, cid, ev.get('date'), ev.get('end_date'), ev.get('title'),
                 ev.get('kind'), ev.get('raw_uid')))
        conn.execute(
            """UPDATE school_calendars
                  SET last_fetched_at = CURRENT_TIMESTAMP, last_error = ''
                WHERE id = ?""",
            (cid,))
        stored += 1
    return stored


def _sender_domains_postgres(conn):
    """Domains already seen in this account's stored mail. No new fetch."""
    from sqlalchemy import text
    import school_calendar as sc
    try:
        rows = conn.execute(text(
            'SELECT user_id, sender FROM processed_emails')).mappings().all()
    except Exception:
        return {}
    out = {}
    for row in rows:
        uid = str(row.get('user_id') or '').strip()
        domain = sc._sender_domain(row.get('sender') or '')
        if uid and domain:
            out.setdefault(uid, set()).add(domain)
    return out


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
        calendars, events, changes, announcements, children, pending_by_key,
        _sender_domains_postgres(conn))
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
    removed = _delete_leaked_pending_postgres(conn)
    fetched = _store_replacements_postgres(conn, planned['calendars'])
    _postgres_finish(conn)
    shells = sum(
        1 for cal in planned['calendars']
        if cal.get('user_id') not in (QUARANTINE_OWNER, UNASSIGNED_OWNER))
    return {
        'calendars': len(planned['calendars']),
        'copied': 0,
        'shells': shells,
        'quarantined': len(calendars),
        'pending_removed': removed,
        'fetched': fetched,
    }


def _delete_leaked_pending_postgres(conn):
    from sqlalchemy import text
    cols = {row['column_name'] for row in conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'pending_events'")).mappings().all()}
    if not cols:
        return 0
    clauses = []
    if 'source_subject' in cols:
        clauses.append(
            "LOWER(TRIM(COALESCE(source_subject, ''))) = 'published school calendar'")
    if 'school_calendar_key' in cols:
        clauses.append("TRIM(COALESCE(school_calendar_key, '')) <> ''")
    if not clauses:
        return 0
    email_guard = ''
    if 'source_email_id' in cols:
        email_guard = " AND TRIM(COALESCE(source_email_id, '')) = ''"
    result = conn.execute(text(
        "DELETE FROM pending_events WHERE (%s)%s" % (
            ' OR '.join(clauses), email_guard)))
    return result.rowcount or 0


def _store_replacements_postgres(conn, calendars):
    from sqlalchemy import text
    conn.execute(text(
        'ALTER TABLE school_calendar_events '
        'ADD COLUMN IF NOT EXISTS event_origin TEXT'))
    conn.execute(text(
        'ALTER TABLE school_calendar_events '
        'ADD COLUMN IF NOT EXISTS own_fetch INTEGER NOT NULL DEFAULT 0'))
    stored = 0
    for cal, events in _replacement_events(calendars):
        cid = cal.get('_inserted_id') or cal.get('id')
        uid = cal.get('user_id')
        for ev in events:
            conn.execute(text(
                """INSERT INTO school_calendar_events
                       (user_id, calendar_id, date, end_date, title, kind,
                        raw_uid, event_origin, own_fetch)
                   VALUES (:user_id, :calendar_id, :date, :end_date, :title,
                           :kind, :raw_uid, 'fetched', 1)
                """), {
                    'user_id': uid,
                    'calendar_id': cid,
                    'date': ev.get('date'),
                    'end_date': ev.get('end_date'),
                    'title': ev.get('title'),
                    'kind': ev.get('kind'),
                    'raw_uid': ev.get('raw_uid'),
                })
        conn.execute(text(
            """UPDATE school_calendars
                  SET last_fetched_at = CURRENT_TIMESTAMP, last_error = ''
                WHERE id = :id"""), {'id': cid})
        stored += 1
    return stored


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
