"""Encrypted, owner-bound originals for confirmed calendar uploads."""
import base64
import hashlib
import json
import re
from submitted_sources import _cipher, _cursor

MAX_BYTES = 10 * 1024 * 1024
ALLOWED_TYPES = frozenset({'application/pdf', 'image/jpeg', 'image/png',
                           'image/gif', 'image/webp'})
# The JSON contains a base64 copy of the upload, then Fernet adds its own
# framing/padding and base64 encoding. Bound the outer ciphertext accordingly
# before attempting a decrypt, while still permitting a valid 10 MB artifact.
_MAX_PLAINTEXT_BYTES = MAX_BYTES * 4 // 3 + 2048
_MAX_FERNET_RAW_BYTES = 57 + ((_MAX_PLAINTEXT_BYTES + 15) // 16 * 16)
MAX_ENCRYPTED_BYTES = 4 * ((_MAX_FERNET_RAW_BYTES + 2) // 3)

def ensure_schema(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS uploaded_sources (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        submitting_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        encrypted_content TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, source_id)
    )''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_uploaded_sources_user ON uploaded_sources(user_id)')

def _safe_filename(name):
    name = re.sub(r'[\x00-\x1f\x7f"\\/]+', '_', str(name or '').strip())
    name = re.sub(r'[^A-Za-z0-9._ ()-]+', '_', name).strip(' .')[:160]
    return name or 'uploaded-calendar'

def _validate(user_id, source_id, filename, content_type, data):
    if (not user_id or not isinstance(source_id, str)
            or not re.fullmatch(r'upload-[A-Za-z0-9_-]{8,128}', source_id)):
        raise ValueError('Invalid uploaded source identity')
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_BYTES:
        raise ValueError('Uploaded source is too large or empty')
    ctype = _detected_type(bytes(data))
    if not ctype:
        raise ValueError('Uploaded source type is not allowed')
    # The browser MIME header is advisory and may be empty or forged. The
    # signed artifact records the byte-derived type instead.
    del content_type
    return _safe_filename(filename), ctype, bytes(data)

def _detected_type(data):
    signatures = {
        'application/pdf': data.startswith(b'%PDF-'),
        'image/jpeg': data.startswith(b'\xff\xd8\xff'),
        'image/png': data.startswith(b'\x89PNG\r\n\x1a\n'),
        'image/gif': data[:6] in (b'GIF87a', b'GIF89a'),
        'image/webp': data[:4] == b'RIFF' and data[8:12] == b'WEBP',
    }
    for ctype, matches in signatures.items():
        if matches:
            return ctype
    return ''

def _authorized_submitter(cursor, mark, owner_id, submitter_id):
    from native_sources import _authorized
    return _authorized(cursor, mark, owner_id, submitter_id)

def save_uploaded_source(db, user_id, submitting_user_id, source_id, filename,
                         content_type, data):
    filename, content_type, data = _validate(
        user_id, source_id, filename, content_type, data)
    if not submitting_user_id:
        raise ValueError('Uploaded source submitter is required')
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        cursor.execute(f'''SELECT id,household_id,is_active FROM users
                           WHERE id IN ({mark},{mark})''',
                       (user_id, submitting_user_id))
        users = {row[0]: row for row in cursor.fetchall()}
        owner = users.get(user_id)
        submitter = users.get(submitting_user_id)
        if (not owner or owner[2] not in (None, 1)
                or not submitter or submitter[2] not in (None, 1)):
            raise ValueError('Uploaded source owner is not active')
        if not _authorized_submitter(cursor, mark, user_id, submitting_user_id):
            raise ValueError('Uploaded source submitter is not authorized')
        digest = hashlib.sha256(data).hexdigest()
        payload = json.dumps({'user_id': user_id, 'source_id': source_id,
                              'submitting_user_id': submitting_user_id,
                              'source_kind': 'user_upload', 'filename': filename,
                              'content_type': content_type, 'size_bytes': len(data),
                              'sha256': digest,
                              'data_b64': base64.b64encode(data).decode('ascii')},
                             ensure_ascii=False, sort_keys=True)
        encrypted = _cipher().encrypt(payload.encode()).decode()
        cursor.execute(f'''INSERT INTO uploaded_sources
            (user_id,source_id,submitting_user_id,encrypted_content)
            VALUES ({mark},{mark},{mark},{mark})
            ON CONFLICT(user_id,source_id) DO NOTHING''',
            (user_id, source_id, submitting_user_id, encrypted))
        cursor.execute(f'''SELECT submitting_user_id, encrypted_content FROM uploaded_sources
                           WHERE user_id={mark} AND source_id={mark}''',
                       (user_id, source_id))
        existing = cursor.fetchone()
        if not existing:
            raise ValueError('Uploaded source was not retained')
        try:
            if existing[0] != submitting_user_id:
                raise ValueError('Uploaded source submitter changed')
            old = json.loads(_cipher().decrypt(existing[1].encode()).decode())
        except Exception as exc:
            raise ValueError('Uploaded source identity is corrupt') from exc
        if (old.get('user_id') != user_id or old.get('source_id') != source_id
                or old.get('submitting_user_id') != submitting_user_id
                or old.get('source_kind') != 'user_upload'
                or old.get('sha256') != digest
                or old.get('size_bytes') != len(data)
                or old.get('content_type') != content_type
                or old.get('filename') != filename):
            raise ValueError('Uploaded source identity already has different content')
    return source_id

def get_uploaded_source(db, user_id, source_id, requester_id=None):
    if not user_id or not isinstance(source_id, str) or not source_id.startswith('upload-'):
        return None
    with db._connection() as connection:
        cursor, mark = _cursor(db, connection)
        requester_id = requester_id or user_id
        cursor.execute(f'''SELECT u.is_active, s.submitting_user_id,
                                  s.encrypted_content
                           FROM users u JOIN uploaded_sources s ON s.user_id=u.id
                           WHERE u.id={mark} AND s.source_id={mark}''', (user_id, source_id))
        row = cursor.fetchone()
        if (not row or row[0] not in (None, 1)
                or not _authorized_submitter(cursor, mark, user_id, row[1])
                or not _authorized_submitter(cursor, mark, user_id, requester_id)
                or not row[2] or len(row[2].encode('utf-8')) > MAX_ENCRYPTED_BYTES):
            return None
        try:
            payload = json.loads(_cipher().decrypt(row[2].encode()).decode())
            if (payload.get('user_id') != user_id
                    or payload.get('source_id') != source_id
                    or payload.get('submitting_user_id') != row[1]
                    or payload.get('source_kind') != 'user_upload'):
                return None
            encoded = payload['data_b64']
            if (not isinstance(encoded, str)
                    or len(encoded) > (MAX_BYTES * 4 // 3 + 8)):
                return None
            data = base64.b64decode(encoded.encode('ascii'), validate=True)
            if (payload.get('content_type') not in ALLOWED_TYPES
                    or _detected_type(data) != payload.get('content_type')
                    or int(payload.get('size_bytes')) != len(data)
                    or len(data) > MAX_BYTES
                    or hashlib.sha256(data).hexdigest() != payload['sha256']):
                return None
            payload['data'] = data
            payload.pop('data_b64', None)
            return payload
        except Exception:
            return None
