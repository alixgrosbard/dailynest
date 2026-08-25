"""One-time pantry cleanse: stale 1.0 leftover store rows stop leaking
into Digest 2.0 Today.

The 2.0 engine already refuses leftover-catalog titles at conserve
time. Rows that landed BEFORE a family moved still sit in the store
and get pulled back as "homework." This pass hides those recoverably
(Hidden footer, one tap back). It does not invent a new hide-list —
it reuses oneshot_digest leftover-catalog titles.

Dry-run first. Execute only with an explicit flag. Users who are not
on 2.0 (no oneshot_live_at) are not touched.

Admin: /admin/pantry-cleanse?key=...  (dry)
       /admin/pantry-cleanse?key=...&execute=1
Sunset: delete the admin route once the one-time pass has run and
conserve stays the only net.
"""

from __future__ import annotations

import sqlite3

REASON = 'pantry_leftover'


def _ts_key(val):
    if val is None or val == '':
        return None
    try:
        if hasattr(val, 'strftime'):
            return val.strftime('%Y-%m-%d %H:%M:%S')
        s = str(val).strip().replace('T', ' ')
        if len(s) >= 19:
            return s[:19]
        return s or None
    except Exception:
        return None


def _is_before(created_at, live_at):
    c = _ts_key(created_at)
    live = _ts_key(live_at)
    if not c or not live:
        return False
    return c < live


def plan(db, user_email=None):
    """Rows that would be hidden. Never writes. Fail-open to []."""
    from oneshot_digest import _is_leftover_catalog_title
    matches = []
    try:
        emails, live_at, kids = {}, {}, {}
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            for r in cur.execute(
                    "SELECT id, email, oneshot_live_at FROM users"
            ).fetchall():
                if not (r['oneshot_live_at'] or '').strip():
                    continue
                emails[r['id']] = r['email']
                live_at[r['id']] = r['oneshot_live_at']
            if not emails:
                return []
            want = None
            if user_email:
                want = (user_email or '').strip().lower()
                uids = [uid for uid, em in emails.items()
                        if (em or '').lower() == want]
                if not uids:
                    return []
                emails = {uid: emails[uid] for uid in uids}
                live_at = {uid: live_at[uid] for uid in uids}
            for r in cur.execute(
                    "SELECT user_id, name FROM children "
                    "WHERE name IS NOT NULL"
            ).fetchall():
                if r['user_id'] in emails:
                    kids.setdefault(r['user_id'], []).append(
                        {'name': r['name']})
            kinds = (
                ('event',
                 "SELECT user_id, event_id AS id, title, created_at, "
                 "start_time AS when_ FROM pending_events "
                 "WHERE dismissed_at IS NULL AND hidden_at IS NULL"),
                ('action',
                 "SELECT user_id, item_id AS id, task AS title, "
                 "created_at, deadline AS when_ FROM action_items "
                 "WHERE dismissed_at IS NULL AND hidden_at IS NULL "
                 "AND (done IS NULL OR done = 0)"),
            )
            for kind, sql in kinds:
                for r in cur.execute(sql).fetchall():
                    row = dict(r)
                    uid = row['user_id']
                    if uid not in emails:
                        continue
                    if not _is_before(row.get('created_at'), live_at[uid]):
                        continue
                    title = (row.get('title') or '').strip()
                    if not _is_leftover_catalog_title(
                            title, children=kids.get(uid) or []):
                        continue
                    matches.append({
                        'kind': kind,
                        'user': emails[uid],
                        'user_id': uid,
                        'id': row['id'],
                        'text': title[:160],
                        'when': row.get('when_'),
                        'created_at': _ts_key(row.get('created_at')),
                    })
    except Exception as e:
        print(f'[pantry-cleanse] plan failed open: {e}')
        return []
    return matches


def execute(db, matches):
    """Hide planned rows recoverably. Returns (hidden, refused)."""
    hidden, refused = 0, []
    for m in matches or []:
        try:
            ok = (
                db.mark_event_hidden(m['user_id'], m['id'], REASON)
                if m['kind'] == 'event'
                else db.mark_action_hidden(m['user_id'], m['id'], REASON))
            if ok:
                hidden += 1
            else:
                refused.append(m['id'])
        except Exception as e:
            refused.append('%s:%s' % (m.get('id'), type(e).__name__))
    return hidden, refused
