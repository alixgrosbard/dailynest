"""Encrypted, item-backed native email snapshots with exact mailbox scope.

Capture is default OFF pending approval of the accompanying privacy disclosure.
The first saved intake snapshot is immutable; attachments are not archived.
SUNSET: remove the capture gate only after the approved privacy rollout and
two weeks of verified saved-source reopening. Never enable it by code default.
"""
import json
import os

from submitted_sources import _cipher, _cursor


def enabled():
    return str(os.environ.get('NATIVE_SOURCE_RETENTION_ENABLED') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def ensure_schema(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS native_email_sources (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        mailbox_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        encrypted_content TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, mailbox_user_id, source_id)
    )''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_native_sources_mailbox '
                   'ON native_email_sources(mailbox_user_id)')


def _authorized(cursor, mark, owner, mailbox):
    cursor.execute(f'''SELECT id, household_id FROM users WHERE id IN ({mark}, {mark})
                       AND (is_active IS NULL OR is_active = 1)''', (owner, mailbox))
    users = {row[0]: row[1] for row in cursor.fetchall()}
    if owner not in users or mailbox not in users:
        return False
    if owner == mailbox:
        return True
    if not users[owner] or users[owner] != users[mailbox]:
        return False
    cursor.execute(f'SELECT primary_user_id FROM households WHERE id={mark}', (users[owner],))
    household = cursor.fetchone()
    return bool(household and household[0] == owner)


def _item_exists(cursor, mark, owner, mailbox, source):
    for table in ('pending_events', 'action_items'):
        cursor.execute(f'''SELECT 1 FROM {table} WHERE user_id={mark}
            AND source_mailbox_user_id={mark} AND source_email_id={mark} LIMIT 1''',
                       (owner, mailbox, source))
        if cursor.fetchone():
            return True
    return False


def _decode(encrypted, owner, mailbox, source):
    try:
        payload = json.loads(_cipher().decrypt(encrypted.encode()).decode())
        if (payload.get('user_id'), payload.get('mailbox_user_id'),
                payload.get('source_id'), payload.get('source_kind')) != (
                    owner, mailbox, source, 'native_email'):
            raise ValueError('binding mismatch')
        return payload
    except Exception:
        raise ValueError('Saved native source could not be verified') from None


def save_native_source(db, user_id, source_id, mailbox_user_id, subject, sender,
                       body, raw_html='', truncated=False):
    from source_email_links import native_gmail_id
    if not enabled():
        return None
    if not user_id or not mailbox_user_id or not native_gmail_id(source_id):
        raise ValueError('Invalid native source identity')
    if not all(isinstance(v, str) for v in (subject, sender, body, raw_html)):
        raise ValueError('Invalid native source content')
    payload = dict(user_id=user_id, mailbox_user_id=mailbox_user_id,
                   source_id=source_id, source_kind='native_email',
                   subject=subject, sender=sender, body=body, raw_html=raw_html,
                   truncated=bool(truncated), attachments_retained=False)
    encrypted = _cipher().encrypt(json.dumps(payload, ensure_ascii=False,
                                              sort_keys=True).encode()).decode()
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        if not _authorized(cursor, mark, user_id, mailbox_user_id):
            raise ValueError('Native source mailbox is not authorized')
        if not _item_exists(cursor, mark, user_id, mailbox_user_id, source_id):
            raise ValueError('Native source must back a saved item')
        cursor.execute(f'''INSERT INTO native_email_sources
            (user_id, mailbox_user_id, source_id, encrypted_content)
            VALUES ({mark},{mark},{mark},{mark})
            ON CONFLICT(user_id,mailbox_user_id,source_id) DO NOTHING''',
                       (user_id, mailbox_user_id, source_id, encrypted))
        cursor.execute(f'''SELECT encrypted_content FROM native_email_sources
            WHERE user_id={mark} AND mailbox_user_id={mark} AND source_id={mark}''',
                       (user_id, mailbox_user_id, source_id))
        # A re-fetch may differ after normalization or augmentation changes.
        # Always retain the first verified intake snapshot, never replace it.
        _decode(cursor.fetchone()[0], user_id, mailbox_user_id, source_id)
    return source_id


def get_native_source(db, user_id, source_id, mailbox_user_id):
    from source_email_links import native_gmail_id
    if not user_id or not mailbox_user_id or not native_gmail_id(source_id):
        return None
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        if not _authorized(cursor, mark, user_id, mailbox_user_id):
            return None
        if not _item_exists(cursor, mark, user_id, mailbox_user_id, source_id):
            return None
        cursor.execute(f'''SELECT encrypted_content FROM native_email_sources
            WHERE user_id={mark} AND mailbox_user_id={mark} AND source_id={mark}''',
                       (user_id, mailbox_user_id, source_id))
        row = cursor.fetchone()
        return _decode(row[0], user_id, mailbox_user_id, source_id) if row else None
