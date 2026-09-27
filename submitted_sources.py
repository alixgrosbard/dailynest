"""Durable encrypted originals for forwarded-email item sources.

Payloads are immutable and bound to the state owner, source ID, and submitter.
There is no age-based cleanup: originals remain until account deletion. Unlike
OAuth's development fallback, missing encryption configuration fails closed.
"""
import json
import os

from cryptography.fernet import Fernet


def ensure_schema(cursor):
    cursor.execute("""CREATE TABLE IF NOT EXISTS submitted_sources (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        submitting_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_kind TEXT NOT NULL CHECK (source_kind = 'forwarded_email'),
        encrypted_content TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, source_id)
    )""")
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_submitted_sources_submitter '
                   'ON submitted_sources(submitting_user_id)')


def _cipher():
    key = os.environ.get('ENCRYPTION_KEY')
    if not key:
        raise ValueError('Submitted source encryption is not configured')
    return Fernet(key.encode())


def _cursor(db, connection):
    return connection.cursor(), '%s' if hasattr(db, '_dict_cursor') else '?'


def _decode(cipher, stored, user_id, source_id):
    try:
        payload = json.loads(cipher.decrypt(stored[1].encode()).decode())
        if (payload['user_id'] != user_id or payload['source_id'] != source_id
                or payload['submitting_user_id'] != stored[0]
                or payload['source_kind'] != 'forwarded_email'):
            raise ValueError('binding mismatch')
        return payload
    except Exception:
        raise ValueError('Submitted source could not be verified') from None


def save_submitted_source(db, user_id, source_id, submitting_user_id,
                          subject, sender, body, truncated=False):
    if (not user_id or not submitting_user_id or not isinstance(source_id, str)
            or not source_id.startswith('fwd-') or len(source_id) <= 4):
        raise ValueError('Invalid forwarded source identity')
    if not all(isinstance(value, str) for value in (subject, sender, body)):
        raise ValueError('Invalid forwarded source content')
    payload = dict(user_id=user_id, source_id=source_id,
                   submitting_user_id=submitting_user_id,
                   source_kind='forwarded_email', subject=subject, sender=sender,
                   body=body, truncated=bool(truncated))
    cipher = _cipher()
    encrypted = cipher.encrypt(json.dumps(payload, ensure_ascii=False,
                                          sort_keys=True).encode()).decode()
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        cursor.execute(f'''SELECT id, household_id FROM users WHERE id IN ({mark}, {mark})
                           AND (is_active IS NULL OR is_active = 1)''',
                       (user_id, submitting_user_id))
        users = {row[0]: row[1] for row in cursor.fetchall()}
        if user_id not in users or submitting_user_id not in users:
            raise ValueError('Forwarded source owner is not active')
        if submitting_user_id != user_id:
            if not users[user_id] or users[user_id] != users[submitting_user_id]:
                raise ValueError('Forwarded source submitter is outside this household')
            cursor.execute(f'SELECT primary_user_id FROM households WHERE id = {mark}',
                           (users[user_id],))
            household = cursor.fetchone()
            if not household or household[0] != user_id:
                raise ValueError('Forwarded source owner is not the household primary')
        cursor.execute(f'''INSERT INTO submitted_sources
            (user_id, source_id, submitting_user_id, source_kind, encrypted_content)
            VALUES ({mark}, {mark}, {mark}, {mark}, {mark})
            ON CONFLICT(user_id, source_id) DO NOTHING''',
                       (user_id, source_id, submitting_user_id, 'forwarded_email', encrypted))
        cursor.execute(f'''SELECT submitting_user_id, encrypted_content
                           FROM submitted_sources WHERE user_id = {mark} AND source_id = {mark}''',
                       (user_id, source_id))
        stored = cursor.fetchone()
        if _decode(cipher, stored, user_id, source_id) != payload:
            raise ValueError('Forwarded source identity already has different content')
    return source_id


def get_submitted_source(db, user_id, source_id):
    """Caller supplies its authenticated resolved state owner, never writer data."""
    if not user_id or not isinstance(source_id, str) or not source_id.startswith('fwd-'):
        return None
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        cursor.execute(f'''SELECT submitting_user_id, encrypted_content
                           FROM submitted_sources WHERE user_id = {mark} AND source_id = {mark}''',
                       (user_id, source_id))
        stored = cursor.fetchone()
        if stored:
            # A previously signed URL must not preserve access after the
            # source account leaves, is deactivated, or changes household.
            from native_sources import _authorized
            if not _authorized(cursor, mark, user_id, stored[0]):
                return None
    return _decode(_cipher(), stored, user_id, source_id) if stored else None
