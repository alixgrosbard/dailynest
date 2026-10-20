"""Complete source capture for a letter build (letter-accuracy slice 1).

The Oct 19 plan ("Revised order of work") says nothing later in the
rebuild may start until a letter's inputs can be shown COMPLETE: every
eligible source the build found, every original attachment and invite,
every failed or partial read, every cut with its reason, and the context
the build had at send time. Until then a graded letter is "incomplete",
never "clean". This module is that record. It changes nothing a family
sees: the writer, the letter and the send are untouched.

Two stores, both keyed by `users.id`:

  source_captures     one immutable row per piece of evidence the build
                      read: an email's own body (unaugmented) and raw html,
                      and each attachment's ORIGINAL bytes beside the text
                      we transcribed from it (PDF, image, Word, Excel, and
                      calendar invites). Insert-once: the primary key
                      includes the sha256 of the content, there is no
                      UPDATE path, and a second build that reads the same
                      bytes adds nothing.
  source_inventories  one row per letter build: the input inventory.

Encryption: every stored payload is Fernet-encrypted with a key DERIVED
per account (HKDF-SHA256 over the existing ENCRYPTION_KEY, info = the
users.id). One account's key cannot open another account's rows, paired
households included, and a row moved under another user_id fails to
decrypt. The plaintext also carries a header naming its own account and
source, checked on every read. With no ENCRYPTION_KEY set nothing is stored
(and the inventory says so) -- we never store under a throwaway key.

Retention: RETENTION_DAYS after capture (both tables), swept nightly, and
everything leaves with the account (both tables ride
`Database.USER_ID_CLEANUP_TABLES`). One attachment larger than
MAX_PART_BYTES is not stored and the inventory says so.

Switch: SOURCE_CAPTURE_ENABLED, default OFF, read at call time.
SOURCE_CAPTURE_ACCOUNTS (comma-separated emails) may only narrow it.
Activation waits on the founder's storage / retention / privacy decision:
the privacy page today says original attachments are not kept.
SUNSET: when slice 2 (linked facts) reads spans out of these captures for
every family, make capture unconditional and delete both switches; if the
privacy decision is no, delete this module and its two tables.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

import db_portable

CAPTURE_TABLE = 'source_captures'
INVENTORY_TABLE = 'source_inventories'

RETENTION_DAYS = 120
# Gmail's own attachment ceiling is 25 MB; anything bigger is not stored.
MAX_PART_BYTES = 25 * 1024 * 1024
# After the writer window is full, how many more Gmail result pages the
# inventory LISTS (ids only, no message read) so it can count what was left
# unread. Past this it says so explicitly; it never stops silently.
EXTRA_LIST_PAGES = 5
EXTRA_LIST_PAGE_SIZE = 500

HKDF_SALT = b'dailynest-source-capture-v1'
# Marks an inventory row written with no encryption key (redacted).
PLAIN_PREFIX = 'plain:'
ENVELOPE_VERSION = 1

CAPTURE_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {CAPTURE_TABLE} (
    user_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    part_key TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    mime_type TEXT,
    byte_size INTEGER NOT NULL DEFAULT 0,
    available_at TEXT,
    captured_at TEXT NOT NULL,
    first_build_id TEXT,
    payload_encrypted TEXT NOT NULL,
    PRIMARY KEY (user_id, source_kind, source_id, part_key, content_sha256)
)
"""
CAPTURE_INDEX_SQL = (
    f"CREATE INDEX IF NOT EXISTS idx_{CAPTURE_TABLE}_captured "
    f"ON {CAPTURE_TABLE}(captured_at)")

INVENTORY_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {INVENTORY_TABLE} (
    build_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT,
    caller TEXT,
    persist INTEGER NOT NULL DEFAULT 0,
    sources_found INTEGER NOT NULL DEFAULT 0,
    sources_read INTEGER NOT NULL DEFAULT 0,
    parts_found INTEGER NOT NULL DEFAULT 0,
    parts_stored INTEGER NOT NULL DEFAULT 0,
    cuts INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0,
    inventory_encrypted TEXT NOT NULL
)
"""
INVENTORY_INDEX_SQL = (
    f"CREATE INDEX IF NOT EXISTS idx_{INVENTORY_TABLE}_user_started "
    f"ON {INVENTORY_TABLE}(user_id, started_at)")

ALL_SCHEMA_SQL = (CAPTURE_SCHEMA_SQL, CAPTURE_INDEX_SQL,
                  INVENTORY_SCHEMA_SQL, INVENTORY_INDEX_SQL)

# Paths a letter build reads that this capture does NOT yet see. Written
# into every inventory, so a reader can never mistake a covered window for
# a complete one. Remove a line only with the code that covers it.
NOT_YET_CAPTURED = (
    'original emails fetched by exact id for store-carried rows (date '
    'check, amendment reconciliation, restored memory highlights): the '
    'build names each one and is never complete when one ran',
    'Gmail searches and reads by the reminder memory (asked again / looks '
    'done): the build names each read, never its search words, and is '
    'never complete when one ran',
    'pages followed from links inside an email (link reader): neither the '
    'page nor its text is stored (the stored body is the email\'s own, '
    'before any page text is added); the build names each one and is '
    'never complete when one ran',
    'texted photos and uploads (stored by their own modules); a save@ '
    'forward a build step reads (the date check) is stored with the build',
)

# A part that was not stored is only accounted for when it carries one of
# these reasons. Anything else (a failed write, no reason at all) leaves
# the build incomplete, on this attempt and on every retry that resumes it.
EXPLICIT_CUT_REASONS = frozenset({'type_not_read_by_letter',
                                  'too_large_to_store'})

# Image reads that finished. Any other outcome (failed, cut off, uncertain)
# is a partial transcription and the build is not complete.
# 'unreadable' is the provider's terminal refusal (never retried in any
# build), the same as the checkpointed reader's completed state.
_IMAGE_DONE = frozenset({'text', 'no_text', 'skipped', 'unreadable'})

# Fields that would carry another mailbox's words (or a family's search
# terms) into an inventory; dropped where they do not belong.
_PRIVATE_FIELDS = ('subject', 'sender', 'date_header', 'filename', 'query',
                   'extra_query')


# ---------------------------------------------------------------------------
# Switches (read at call time)
# ---------------------------------------------------------------------------

def _truthy(raw) -> bool:
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def capture_enabled() -> bool:
    """Default OFF. SOURCE_CAPTURE_ENABLED=1 turns it on."""
    return _truthy(os.environ.get('SOURCE_CAPTURE_ENABLED'))


def capture_accounts() -> frozenset:
    raw = os.environ.get('SOURCE_CAPTURE_ACCOUNTS') or ''
    return frozenset(v.strip().lower() for v in raw.split(',') if v.strip())


def enabled_for(user_email: str) -> bool:
    """On, and this family is in scope (or no narrowing list is set)."""
    if not capture_enabled():
        return False
    accounts = capture_accounts()
    if not accounts:
        return True
    return (user_email or '').strip().lower() in accounts


# ---------------------------------------------------------------------------
# Per-account encryption
# ---------------------------------------------------------------------------

class CaptureKeyMissing(RuntimeError):
    pass


def _master_key() -> bytes:
    raw = (os.environ.get('ENCRYPTION_KEY') or '').strip()
    if not raw:
        raise CaptureKeyMissing('ENCRYPTION_KEY is not set')
    return raw.encode('utf-8')


def account_cipher(user_id: str):
    """A Fernet keyed for exactly one account. Different user_id, different
    key: one family's rows are unreadable with another family's key."""
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    if not user_id:
        raise ValueError('account id required')
    derived = HKDF(algorithm=hashes.SHA256(), length=32, salt=HKDF_SALT,
                   info=('account:' + str(user_id)).encode('utf-8')
                   ).derive(_master_key())
    return Fernet(base64.urlsafe_b64encode(derived))


# The cipher maker, per account. Tests whose process carries a stand-in
# cryptography package replace this; the real-crypto test runs in a clean
# process (tests/test_source_capture.py).
_cipher_factory = account_cipher


def seal(user_id: str, header: Dict[str, Any], payload: bytes) -> str:
    """Encrypt `payload` with a header that names its own account."""
    head = dict(header, user_id=str(user_id), v=ENVELOPE_VERSION,
                sha256=hashlib.sha256(payload).hexdigest())
    blob = json.dumps(head, sort_keys=True).encode('utf-8') + b'\n' + payload
    return _cipher_factory(user_id).encrypt(blob).decode('ascii')


def unseal(user_id: str, token: str, expect: Optional[Dict[str, Any]] = None):
    """(header, payload) or raise ValueError. Checks the account, the
    expected identity fields and the checksum."""
    try:
        blob = _cipher_factory(user_id).decrypt(str(token).encode('ascii'))
    except Exception:
        raise ValueError('capture could not be opened for this account') from None
    head_raw, _, payload = blob.partition(b'\n')
    try:
        head = json.loads(head_raw.decode('utf-8'))
    except Exception:
        raise ValueError('capture header unreadable') from None
    if str(head.get('user_id')) != str(user_id):
        raise ValueError('capture belongs to another account')
    for key, value in (expect or {}).items():
        if str(head.get(key)) != str(value):
            raise ValueError(f'capture {key} mismatch')
    if hashlib.sha256(payload).hexdigest() != head.get('sha256'):
        raise ValueError('capture checksum mismatch')
    return head, payload


def redact(value):
    """A copy with every word-carrying field removed (see _PRIVATE_FIELDS).
    What is left is ids, sizes, checksums, statuses, counts and reasons."""
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()
                if k not in _PRIVATE_FIELDS}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: Optional[datetime] = None) -> str:
    value = value or _now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec='microseconds')


def _gmail_clock(internal_date) -> str:
    """Gmail's receipt clock (ms since epoch) as an ISO stamp, or ''."""
    try:
        ms = int(str(internal_date).strip())
    except (TypeError, ValueError):
        return ''
    return _stamp(datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc))


class CaptureStore:
    """Short transactions on the main database (SQLite or Postgres)."""

    def __init__(self, db=None, db_path: Optional[str] = None):
        # The main database the app already uses (SQLite today, Postgres
        # after the cutover); no file of its own beside it.
        self._db = db
        self.db_path = db_path
        self._schema_ready = False
        self._lock = threading.Lock()

    def _database(self):
        if self._db is None:
            from database import Database
            self._db = (Database(self.db_path) if self.db_path
                        else Database())
        return self._db

    def _conn(self):
        db = self._database()
        outer = db._connection()

        store = self

        class _Ctx:
            def __enter__(self_inner):
                conn = outer.__enter__()
                if not store._schema_ready:
                    if not db_portable.is_postgres(db):
                        for stmt in ALL_SCHEMA_SQL:
                            conn.execute(stmt)
                    store._schema_ready = True
                return conn

            def __exit__(self_inner, *exc):
                return outer.__exit__(*exc)

        return _Ctx()

    # -- captures ----------------------------------------------------------

    def put(self, user_id: str, *, source_kind: str, source_id: str,
            part_key: str, payload: bytes, mime_type: str = '',
            available_at: str = '', build_id: str = '',
            meta: Optional[Dict[str, Any]] = None) -> bool:
        """Insert once. Returns True when a new row was written, False when
        these exact bytes were already stored for this account."""
        payload = payload or b''
        digest = hashlib.sha256(payload).hexdigest()
        header = dict(meta or {}, source_kind=source_kind,
                      source_id=str(source_id), part_key=part_key,
                      mime_type=mime_type or '')
        token = seal(user_id, header, payload)
        with self._conn() as conn:
            cur = conn.execute(
                f"""INSERT INTO {CAPTURE_TABLE}
                    (user_id, source_kind, source_id, part_key, content_sha256,
                     mime_type, byte_size, available_at, captured_at,
                     first_build_id, payload_encrypted)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, source_kind, source_id, part_key,
                                content_sha256) DO NOTHING""",
                (str(user_id), source_kind, str(source_id), part_key, digest,
                 mime_type or None, len(payload), available_at or None,
                 _stamp(), build_id or None, token))
            return int(cur.rowcount or 0) > 0

    def list_parts(self, user_id: str, source_id: str) -> List[Dict[str, Any]]:
        """Metadata only (no decryption) for one source of one account."""
        with self._conn() as conn:
            rows = conn.execute(
                f"""SELECT source_kind, part_key, content_sha256, mime_type,
                           byte_size, available_at, captured_at, first_build_id
                    FROM {CAPTURE_TABLE}
                    WHERE user_id = ? AND source_id = ?
                    ORDER BY part_key""",
                (str(user_id), str(source_id))).fetchall()
        keys = ('source_kind', 'part_key', 'content_sha256', 'mime_type',
                'byte_size', 'available_at', 'captured_at', 'first_build_id')
        return [dict(zip(keys, row)) for row in rows]

    def get(self, user_id: str, source_id: str, part_key: str,
            content_sha256: Optional[str] = None):
        """(header, payload) for one stored part of THIS account, or None.
        A row is only ever looked up under the asking account's id."""
        sql = (f"""SELECT source_kind, payload_encrypted, content_sha256
                   FROM {CAPTURE_TABLE}
                   WHERE user_id = ? AND source_id = ? AND part_key = ?""")
        args = [str(user_id), str(source_id), part_key]
        if content_sha256:
            sql += ' AND content_sha256 = ?'
            args.append(content_sha256)
        with self._conn() as conn:
            row = conn.execute(sql + ' ORDER BY captured_at', args).fetchone()
        if row is None:
            return None
        head, payload = unseal(user_id, row[1], expect={
            'source_kind': row[0], 'source_id': source_id,
            'part_key': part_key})
        if hashlib.sha256(payload).hexdigest() != row[2]:
            raise ValueError('capture checksum mismatch')
        return head, payload

    # -- inventories ---------------------------------------------------------

    def save_inventory(self, user_id: str, inventory: Dict[str, Any],
                       encrypted: bool = True) -> None:
        """Store one build's inventory. With no encryption key the caller
        passes a REDACTED inventory (ids, counts and reasons, no words) and
        encrypted=False, so a build is never left with no record at all."""
        summary = inventory.get('summary') or {}
        if encrypted:
            token = seal(user_id, {'kind': 'inventory',
                                   'build_id': inventory['build_id']},
                         json.dumps(inventory, sort_keys=True,
                                    default=str).encode('utf-8'))
        else:
            token = PLAIN_PREFIX + json.dumps(redact(inventory),
                                              sort_keys=True, default=str)
        ctx = inventory.get('context') or {}
        with self._conn() as conn:
            conn.execute(
                f"""INSERT INTO {INVENTORY_TABLE}
                    (build_id, user_id, started_at, finished_at, outcome,
                     caller, persist, sources_found, sources_read, parts_found,
                     parts_stored, cuts, failures, complete,
                     inventory_encrypted)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(build_id) DO NOTHING""",
                (inventory['build_id'], str(user_id),
                 inventory.get('started_at') or _stamp(),
                 inventory.get('finished_at'), inventory.get('outcome'),
                 ctx.get('caller'), 1 if ctx.get('persist') else 0,
                 int(summary.get('sources_found') or 0),
                 int(summary.get('sources_read') or 0),
                 int(summary.get('parts_found') or 0),
                 int(summary.get('parts_stored') or 0),
                 int(summary.get('cuts') or 0),
                 int(summary.get('failures') or 0),
                 1 if summary.get('complete') else 0, token))

    def list_inventories(self, user_id: str, limit: int = 20):
        with self._conn() as conn:
            rows = conn.execute(
                f"""SELECT build_id, started_at, finished_at, outcome, caller,
                           persist, sources_found, sources_read, parts_found,
                           parts_stored, cuts, failures, complete
                    FROM {INVENTORY_TABLE} WHERE user_id = ?
                    ORDER BY started_at DESC LIMIT ?""",
                (str(user_id), int(limit))).fetchall()
        keys = ('build_id', 'started_at', 'finished_at', 'outcome', 'caller',
                'persist', 'sources_found', 'sources_read', 'parts_found',
                'parts_stored', 'cuts', 'failures', 'complete')
        return [dict(zip(keys, row)) for row in rows]

    def get_inventory(self, user_id: str, build_id: str):
        """The decrypted inventory, only when the build is THIS account's."""
        with self._conn() as conn:
            row = conn.execute(
                f"""SELECT inventory_encrypted FROM {INVENTORY_TABLE}
                    WHERE build_id = ? AND user_id = ?""",
                (str(build_id), str(user_id))).fetchone()
        if row is None:
            return None
        if str(row[0]).startswith(PLAIN_PREFIX):
            # Written with no encryption key: ids, counts and reasons only.
            return json.loads(str(row[0])[len(PLAIN_PREFIX):])
        _head, payload = unseal(user_id, row[0], expect={
            'kind': 'inventory', 'build_id': build_id})
        return json.loads(payload.decode('utf-8'))

    # -- hygiene -------------------------------------------------------------

    def cleanup(self, retention_days: int = RETENTION_DAYS,
                now: Optional[datetime] = None) -> int:
        cutoff = _stamp((now or _now())
                        - timedelta(days=max(1, int(retention_days))))
        with self._conn() as conn:
            db_portable.begin_write(conn, CAPTURE_TABLE)
            a = conn.execute(
                f"DELETE FROM {CAPTURE_TABLE} WHERE captured_at < ?", (cutoff,))
            b = conn.execute(
                f"DELETE FROM {INVENTORY_TABLE} WHERE started_at < ?",
                (cutoff,))
            return int(a.rowcount or 0) + int(b.rowcount or 0)

    def delete_user(self, user_id: str) -> int:
        with self._conn() as conn:
            a = conn.execute(f"DELETE FROM {CAPTURE_TABLE} WHERE user_id = ?",
                             (str(user_id),))
            b = conn.execute(f"DELETE FROM {INVENTORY_TABLE} WHERE user_id = ?",
                             (str(user_id),))
            return int(a.rowcount or 0) + int(b.rowcount or 0)


def run_cleanup(db_path: Optional[str] = None) -> int:
    """Nightly retention sweep. Fail-soft; harmless on empty tables."""
    try:
        removed = CaptureStore(db_path=db_path).cleanup()
        print(f'[source-capture] cleanup removed {removed} row(s)')
        return removed
    except Exception as e:                                  # noqa: BLE001
        print(f'[source-capture] cleanup failed: {type(e).__name__}: {e}')
        return 0


# ---------------------------------------------------------------------------
# One letter build: the collector
# ---------------------------------------------------------------------------

_ACTIVE: contextvars.ContextVar = contextvars.ContextVar(
    'source_capture_build', default=None)


def active():
    """The build being captured on this thread / context, or None."""
    return _ACTIVE.get()


class Build:
    """Collects one build's inventory and writes its captures as it goes.

    Every method is fail-open for the letter: an error inside capture is
    written into the inventory as a failure (never swallowed silently) and
    the build carries on exactly as if capture were off."""

    def __init__(self, user_id: str, *, store: Optional[CaptureStore] = None,
                 context: Optional[Dict[str, Any]] = None):
        self.user_id = str(user_id)
        self.build_id = 'b_' + uuid.uuid4().hex
        self.store = store or CaptureStore()
        self.started_at = _stamp()
        self._lock = threading.Lock()
        self._memo: Dict[tuple, bytes] = {}
        self.context = dict(context or {})
        self.queries: List[Dict[str, Any]] = []
        self.sources: Dict[str, Dict[str, Any]] = {}
        self.cuts: List[Dict[str, Any]] = []
        self.failures: List[Dict[str, Any]] = []
        self.stages: List[Dict[str, Any]] = []
        self.uncaptured_ran: List[Dict[str, Any]] = []
        self._unread_mailboxes: set = set()
        self.key_ok = True
        try:
            _master_key()
        except CaptureKeyMissing:
            self.key_ok = False
            self.failure('', 'capture', 'encryption_key_missing')

    # -- recording -----------------------------------------------------------

    def cut(self, source_id: str, stage: str, reason: str, **detail) -> None:
        with self._lock:
            self.cuts.append(dict(detail, source_id=str(source_id or ''),
                                  stage=stage, reason=reason))

    def failure(self, source_id: str, stage: str, reason: str,
                **detail) -> None:
        record = dict(detail, source_id=str(source_id or ''), stage=stage,
                      reason=reason)
        with self._lock:
            # The same failure seen twice (one email fetched twice in a
            # build) is one failure.
            if record not in self.failures:
                self.failures.append(record)

    def uncaptured(self, path: str, source_id: str = '', **detail) -> None:
        """A path this capture does not store yet actually ran in this
        build (an original fetched by id, a followed link page). The
        inventory names it and the build cannot be complete."""
        with self._lock:
            self.uncaptured_ran.append(dict(detail, path=path,
                                            source_id=str(source_id or '')))

    def stage(self, name: str, **detail) -> None:
        with self._lock:
            self.stages.append(dict(detail, stage=name, at=_stamp()))

    def query(self, record: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.queries.append(record)
        return record

    def found(self, source_id: str, *, query_index: Optional[int] = None,
              **meta) -> Dict[str, Any]:
        with self._lock:
            entry = self.sources.setdefault(str(source_id), {
                'source_id': str(source_id), 'status': 'found',
                'parts': [], 'queries': []})
            if query_index is not None and query_index not in entry['queries']:
                entry['queries'].append(query_index)
            for key, value in meta.items():
                if value is not None:
                    entry[key] = value
            return entry

    def mark(self, source_id: str, status: str, **meta) -> None:
        entry = self.found(source_id, **meta)
        with self._lock:
            entry['status'] = status

    # -- attachment bytes the build fetched ----------------------------------

    def remember_bytes(self, message_id: str, attachment_id: str,
                       data) -> None:
        """Keep the bytes the build itself fetched, so capture never makes a
        second Gmail call for them. Base64url text or bytes accepted."""
        if not data or not attachment_id:
            return
        try:
            raw = _decode_b64(data) if isinstance(data, str) else bytes(data)
        except Exception:
            return
        with self._lock:
            self._memo[(str(message_id), str(attachment_id))] = raw

    def _take_bytes(self, message_id: str, attachment_id: str):
        with self._lock:
            return self._memo.pop((str(message_id), str(attachment_id)), None)

    def _drop_memo(self, message_id: str) -> None:
        with self._lock:
            for key in [k for k in self._memo if k[0] == str(message_id)]:
                self._memo.pop(key, None)

    # -- one message ---------------------------------------------------------

    def _owner(self, owner_id) -> str:
        """The mailbox a source belongs to. A paired household's partner
        mailbox is stored under the PARTNER's own users.id and key, so the
        partner's copies leave with the partner's account."""
        return str(owner_id or self.user_id)

    def capture_message(self, message_id: str, message: Dict[str, Any],
                        *, body: str, raw_html: str,
                        transcripts: Dict[str, str],
                        owner_id: Optional[str] = None,
                        linked_pages: int = 0,
                        linked_outcomes: Optional[List[Dict[str, Any]]] = None,
                        linked_text_chars: Optional[int] = None,
                        extraction: Optional[Dict[str, Any]] = None,
                        extractor_versions: Optional[Dict[str, str]] = None,
                        writer_body: Optional[str] = None
                        ) -> None:
        """Store this message's own body and every attachment / invite part
        with the text we transcribed from it, and inventory every part,
        stored or not. Never raises.

        `extraction` is what the reader said about its own work: status
        'completed' or not, and whether a PDF read failed. Anything short
        of completed is a partial transcription and the build is not
        complete.

        `writer_body` is the text the writer is handed (the body plus the
        attachment and invite text read this time). Its checksum goes in the
        part list, so a restart can name the transcription its writer used."""
        mid = str(message_id)
        owner = self._owner(owner_id)
        # What the reader said about its own work. Recorded as failures on
        # this build AND written into the stored part list, so a later
        # attempt that takes this email from its checkpoint (where the
        # reader's 'empty' and 'partial' still count as finished) cannot
        # read as complete.
        passed_on = (bool(linked_pages) if linked_text_chars is None
                     else int(linked_text_chars) > 0)
        gaps = (_extraction_gaps(extraction or {})
                + _link_gaps(linked_outcomes, owner == self.user_id,
                             passed_on))
        with self._lock:
            # Reads already reported on this build (an image read that
            # failed); carried into the part list, not recorded twice.
            gaps += [dict({k: v for k, v in f.items()
                           if k not in ('source_id', 'stage')},
                          from_note=True)
                     for f in self.failures
                     if f.get('source_id') == mid
                     and f.get('reason') == 'transcription_incomplete']
        for gap in gaps:
            if gap.get('from_note'):
                continue
            detail = {k: v for k, v in gap.items() if k != 'reason'}
            self.failure(mid, _gap_stage(gap['reason']), gap['reason'],
                         **detail)
        try:
            self._capture_message(mid, message or {}, body or '',
                                  raw_html or '', transcripts or {}, owner,
                                  dict(extractor_versions or {}),
                                  int(linked_pages or 0),
                                  [{k: v for k, v in g.items()
                                    if k != 'from_note'} for g in gaps],
                                  writer_body=writer_body)
            if linked_pages:
                self.uncaptured('linked_page', mid, pages=int(linked_pages))
        except Exception as e:                              # noqa: BLE001
            self.failure(mid, 'capture', 'capture_error',
                         error_type=type(e).__name__)
        finally:
            self._drop_memo(mid)

    def mailbox_unread(self, mailbox_user_id: str, reason: str,
                       **detail) -> None:
        """A mailbox this build was meant to read could not be read at all
        (a partner's dead login, a list that never started). Recorded once
        per mailbox; the build is never complete."""
        key = str(mailbox_user_id or '')
        with self._lock:
            if key in self._unread_mailboxes:
                return
            self._unread_mailboxes.add(key)
        self.failure('', 'mailbox', 'mailbox_unread', reason_detail=reason,
                     mailbox_user_id=key, **detail)

    def note_extraction(self, message_id: str, kind: str, status: str,
                        reason: str = '', part: str = '') -> None:
        """One attachment read's own outcome. A read that did not finish
        (failed, cut off, uncertain, over a size cap, no reader installed)
        is a partial transcription. `part` is the MIME part id, so two
        different files that both failed stay two records."""
        if str(status or '') not in _IMAGE_DONE:
            self.failure(message_id, 'attachment', 'transcription_incomplete',
                         kind=kind, status=str(status or ''),
                         reason_detail=str(reason or ''), part=str(part or ''))

    def capture_text(self, source_kind: str, source_id: str, part_key: str,
                     text: str, **meta) -> bool:
        """Store a non-mail input the writer was handed (published school
        calendar lines). Recorded as a source; a failed write leaves the
        build incomplete."""
        payload = (text or '').encode('utf-8')
        entry = self.found(source_id, source_kind=source_kind)
        stored = self._put(source_id, None, source_kind=source_kind,
                           part_key=part_key, mime_type='text/plain',
                           payload=payload, meta=meta)
        with self._lock:
            entry['status'] = 'read'
            entry['body_stored'] = bool(stored)
            entry['body_sha256'] = hashlib.sha256(payload).hexdigest()
            entry['body_chars'] = len(text or '')
        return stored

    def _put(self, source_id, owner=None, **kwargs) -> bool:
        if not self.key_ok:
            return False
        try:
            self.store.put(self._owner(owner), source_id=source_id,
                           build_id=self.build_id, **kwargs)
            return True
        except Exception as e:                              # noqa: BLE001
            self.failure(source_id, 'capture', 'store_write_failed',
                         part=kwargs.get('part_key'),
                         error_type=type(e).__name__)
            return False

    def _scrub(self, owner, record: Dict[str, Any]) -> Dict[str, Any]:
        """Another mailbox's words (subject, sender, file names) never ride
        in this account's inventory: they are stored, encrypted, under the
        mailbox's own account and leave with it."""
        if owner == self.user_id:
            return record
        return {k: v for k, v in record.items() if k not in _PRIVATE_FIELDS}

    def _capture_message(self, mid, message, body, raw_html, transcripts,
                         owner, versions, linked_pages=0,
                         extraction_gaps=None, writer_body=None):
        payload = message.get('payload') or {}
        headers = {str(h.get('name', '')).lower(): h.get('value', '')
                   for h in (payload.get('headers') or [])
                   if isinstance(h, dict)}
        available_at = _gmail_clock(message.get('internalDate'))
        own = owner == self.user_id
        body_bytes = body.encode('utf-8')
        body_sha = hashlib.sha256(body_bytes).hexdigest()
        entry = self.found(
            mid, mailbox_user_id=owner,
            thread_id=message.get('threadId') or '',
            available_at=available_at,
            subject=headers.get('subject', '') if own else None,
            sender=headers.get('from', '') if own else None,
            date_header=headers.get('date', '') if own else None,
            body_chars=len(body), raw_html_chars=len(raw_html),
            body_sha256=body_sha,
            raw_html_sha256=(hashlib.sha256(raw_html.encode('utf-8'))
                             .hexdigest() if raw_html else None),
            gmail_size_estimate=message.get('sizeEstimate'))
        stored_body = self._put(
            mid, owner, source_kind='gmail', part_key='body',
            mime_type='text/plain', payload=body_bytes,
            available_at=available_at,
            meta={'subject': headers.get('subject', ''),
                  'sender': headers.get('from', ''),
                  'date_header': headers.get('date', ''),
                  'thread_id': message.get('threadId') or '',
                  'label_ids': list(message.get('labelIds') or [])})
        stored_html = bool(raw_html) and self._put(
            mid, owner, source_kind='gmail', part_key='raw_html',
            mime_type='text/html', payload=raw_html.encode('utf-8'),
            available_at=available_at)
        with self._lock:
            entry['status'] = 'read'
            entry['body_stored'] = bool(stored_body)
            entry['raw_html_stored'] = bool(stored_html)
            if message.get('truncated') or message.get('body_truncated'):
                entry['provider_truncated'] = True
        if raw_html and not stored_html and self.key_ok:
            # A raw html that would not store is a gap in this source.
            entry['body_stored'] = False
        if message.get('truncated') or message.get('body_truncated'):
            self.cut(mid, 'gmail_fetch', 'provider_truncated')

        chunks = _transcript_chunks(transcripts)
        records = []
        for index, part in enumerate(walk_parts(payload)):
            records.append(self._capture_part(mid, index, part, available_at,
                                              chunks, owner, versions))
        # The part list itself, bound to this exact body version, so a later
        # attempt that takes the email from its checkpoint can prove every
        # part (bytes AND transcription, by checksum) was stored.
        # A followed link page fed this body; it is not stored, so a resume
        # that takes this email from its checkpoint must say so too.
        manifest = {'body_sha256': body_sha,
                    'writer_body_sha256': (
                        hashlib.sha256(str(writer_body).encode('utf-8')
                                       ).hexdigest()
                        if writer_body is not None else None),
                    'linked_pages': linked_pages,
                    'extraction_gaps': list(extraction_gaps or []),
                    'parts': [
            {k: r.get(k) for k in _MANIFEST_KEYS} for r in records]}
        with self._lock:
            entry['parts'] = [self._scrub(owner, r) for r in records]
        entry['manifest_stored'] = self._put(
            mid, owner, source_kind='gmail', part_key='parts_manifest',
            mime_type='application/json', available_at=available_at,
            payload=json.dumps(manifest, sort_keys=True).encode('utf-8'))
        if not entry['manifest_stored'] and self.key_ok:
            entry['body_stored'] = False

    def _capture_part(self, mid, index, part, available_at, chunks, owner,
                      versions) -> Dict[str, Any]:
        kind = part['kind']
        part_key = f"part:{part['part_id'] or index}:{kind}"
        record = {'part_key': part_key, 'kind': kind,
                  'filename': part['filename'], 'mime_type': part['mime_type'],
                  'declared_size': part['size'], 'stored': False}
        hide = (lambda **kw: self._scrub(owner, kw))
        raw = None
        if part['inline_data']:
            try:
                raw = _decode_b64(part['inline_data'])
            except Exception:
                raw = None
        elif part['attachment_id']:
            raw = self._take_bytes(mid, part['attachment_id'])
        text, scope = _transcript_for(kind, part['filename'], chunks)
        record['transcript_chars'] = len(text)
        record['transcript_scope'] = scope
        if raw is None:
            record['reason'] = ('not_read_by_build' if part['readable']
                                else 'type_not_read_by_letter')
            if part['readable']:
                self.failure(mid, 'attachment', 'bytes_not_available',
                             **hide(part=part_key, filename=part['filename']))
            else:
                self.cut(mid, 'attachment', 'type_not_read_by_letter',
                         **hide(part=part_key, filename=part['filename'],
                                mime_type=part['mime_type']))
        elif len(raw) > MAX_PART_BYTES:
            record['reason'] = 'too_large_to_store'
            record['byte_size'] = len(raw)
            self.cut(mid, 'attachment', 'too_large_to_store', part=part_key,
                     byte_size=len(raw), limit=MAX_PART_BYTES)
        else:
            record['byte_size'] = len(raw)
            record['sha256'] = hashlib.sha256(raw).hexdigest()
            # The ORIGINAL bytes, on their own: the same bytes read again
            # later are the same row, whatever the reader made of them.
            record['stored'] = self._put(
                mid, owner, source_kind='gmail_attachment', part_key=part_key,
                mime_type=part['mime_type'], payload=raw,
                available_at=available_at,
                meta={'filename': part['filename'], 'kind': kind})
            if not record['stored']:
                record['reason'] = ('store_write_failed' if self.key_ok
                                    else 'encryption_key_missing')
        if text:
            # The transcription is its own VERSIONED row: a new reading of
            # the same bytes (another model, prompt or day) is a new row,
            # and this build's inventory names exactly the one it used.
            version = versions.get(_KIND_TO_TRANSCRIPT.get(kind, ''), '')
            record['transcript_sha256'] = hashlib.sha256(
                text.encode('utf-8')).hexdigest()
            record['extractor_version'] = version
            record['transcript_stored'] = self._put(
                mid, owner, source_kind='gmail_transcript',
                part_key=part_key + ':text', mime_type='text/plain',
                payload=text.encode('utf-8'), available_at=available_at,
                meta={'bytes_sha256': record.get('sha256') or '',
                      'extractor_version': version, 'scope': scope,
                      'kind': kind})
        return record

    # -- the writer's view ---------------------------------------------------

    def note_window(self, stage: str, before: Iterable, after: Iterable,
                    reason: str) -> None:
        """Every email in `before` that is not in `after` is a cut at this
        stage, with this reason. Order-insensitive, by Gmail id."""
        keep = {_email_id(e) for e in (after or [])}
        for em in before or []:
            gid = _email_id(em)
            if gid and gid not in keep:
                self.cut(gid, stage, reason)

    def note_writer_plan(self, emails_in: List[Dict[str, Any]],
                         emails_out: List[Dict[str, Any]], caller: str,
                         body_cap: int, attach_cap: int) -> None:
        """Per email: what the writer was handed against the full text."""
        self.note_window('writer_plan', emails_in, emails_out,
                         'dropped_for_relevance')
        for em in emails_out or []:
            gid = _email_id(em)
            if not gid:
                continue
            try:
                full, handed, full_att, handed_att = _writer_sizes(em)
            except Exception as e:                          # noqa: BLE001
                self.failure(gid, 'writer_plan', 'size_unmeasured',
                             error_type=type(e).__name__)
                continue
            self.found(gid).setdefault('writer', []).append({
                'caller': caller, 'prose_chars': full,
                'prose_handed': handed, 'attachment_chars': full_att,
                'attachment_handed': handed_att, 'body_cap': body_cap,
                'attach_cap': attach_cap})
            if handed < full:
                self.cut(gid, 'writer_plan', 'prose_shortened',
                         caller=caller, full=full, handed=handed)
            if handed_att < full_att:
                self.cut(gid, 'writer_plan', 'attachment_text_shortened',
                         caller=caller, full=full_att, handed=handed_att)

    # -- finish ----------------------------------------------------------------

    def summary(self) -> Dict[str, Any]:
        sources = list(self.sources.values())
        parts = [p for s in sources for p in s.get('parts') or []]
        more_pages = any(q.get('pages_remaining') for q in self.queries)
        # A source read in this build must have its own body stored; one
        # read by an earlier attempt must already be in the store, bound to
        # the exact version this attempt used. Every part must be stored
        # (bytes and transcription) or carry an explicit cut reason: a part
        # marked not stored with no reason is a gap, never accounted for.
        # A build that read no mail itself (a pre-graded letter, or emails
        # handed in by a caller) cannot vouch for its inputs: not complete.
        parts_ok = all(_part_accounted(p) for p in parts)
        complete = (self.key_ok and bool(self.queries) and not self.failures
                    and not more_pages and not self.uncaptured_ran
                    and parts_ok
                    and all(s.get('status') == 'not_read'
                            or (s.get('status') in ('read', 'from_checkpoint')
                                and s.get('body_stored'))
                            for s in sources))
        return {
            'sources_found': len(sources),
            'sources_read': sum(1 for s in sources
                                if s.get('status') in ('read',
                                                       'from_checkpoint')),
            'parts_found': len(parts),
            'parts_stored': sum(1 for p in parts if p.get('stored')),
            'parts_unaccounted': sum(1 for p in parts
                                     if not _part_accounted(p)),
            'cuts': len(self.cuts),
            'failures': len(self.failures),
            'pages_remaining': more_pages,
            'gathered_mail': bool(self.queries),
            'uncaptured_paths_ran': len(self.uncaptured_ran),
            'encryption_key_present': bool(self.key_ok),
            # Complete means: every source found was accounted for, nothing
            # failed, and no result page was left unlisted. Cuts are allowed
            # (they are recorded with their reason); silence is not.
            'complete': bool(complete),
        }

    def inventory(self, outcome: str = '') -> Dict[str, Any]:
        with self._lock:
            return {
                'build_id': self.build_id,
                'user_id': self.user_id,
                'started_at': self.started_at,
                'finished_at': _stamp(),
                'outcome': outcome,
                'context': dict(self.context),
                'queries': [dict(q) for q in self.queries],
                'sources': {k: dict(v) for k, v in self.sources.items()},
                'cuts': list(self.cuts),
                'failures': list(self.failures),
                'stages': list(self.stages),
                'not_yet_captured': list(NOT_YET_CAPTURED),
                'uncaptured_paths_ran': list(self.uncaptured_ran),
                'summary': self.summary(),
            }

    def _check_checkpointed(self) -> None:
        """A source this build took from its own earlier attempt was read
        then. Prove, against the store, that THE VERSION this attempt used
        (its body checksum) was stored, with every part it had: the bytes
        and the transcription, each by checksum. An earlier attempt's
        failures are not forgotten by a resume: whatever that attempt could
        not store is a failure here too.

        The same body can be read twice and transcribed two ways (Thursday's
        flyer read, Friday's re-read). Only the part list whose writer text
        matches what THIS attempt's writer was handed counts; with no such
        list the transcription it used cannot be proved and the build is not
        complete."""
        for sid, entry in list(self.sources.items()):
            if entry.get('status') != 'from_checkpoint' or 'body_stored' in entry:
                continue
            owner = self._owner(entry.get('mailbox_user_id'))
            want = entry.get('body_sha256')
            writer_want = entry.get('writer_body_sha256')
            entry['body_stored'] = False
            if not want:
                self.failure(sid, 'capture', 'checkpoint_version_unknown')
                continue
            try:
                stored = {(p['part_key'], p['content_sha256'])
                          for p in self.store.list_parts(owner, sid)}
                manifest = None
                same_body = False
                gaps: List[Dict[str, Any]] = []
                linked = 0
                for key, digest in sorted(stored):
                    if key != 'parts_manifest':
                        continue
                    got = self.store.get(owner, sid, key, digest)
                    doc = json.loads(got[1].decode('utf-8')) if got else None
                    if not (isinstance(doc, dict)
                            and doc.get('body_sha256') == want):
                        continue
                    same_body = True
                    if not (writer_want
                            and doc.get('writer_body_sha256') == writer_want):
                        # Another attempt's reading of the same email: it
                        # says nothing about the text this writer used.
                        continue
                    # Every earlier attempt's report on this exact version
                    # counts, not just whichever part list sorts first.
                    if manifest is None:
                        manifest = doc
                    linked = max(linked, int(doc.get('linked_pages') or 0))
                    for gap in doc.get('extraction_gaps') or []:
                        if gap not in gaps:
                            gaps.append(gap)
                if manifest is not None:
                    manifest = dict(manifest, linked_pages=linked,
                                    extraction_gaps=gaps)
            except Exception as e:                          # noqa: BLE001
                self.failure(sid, 'capture', 'store_read_failed',
                             error_type=type(e).__name__)
                continue
            if ('body', want) not in stored:
                self.failure(sid, 'capture', 'checkpoint_body_missing')
                continue
            entry['body_stored'] = True
            if manifest is None:
                if same_body:
                    # The email was stored, but not the reading of it this
                    # attempt's writer used (or the attempt cannot say
                    # which reading that was).
                    self.failure(sid, 'capture',
                                 'checkpoint_extraction_unverified')
                    entry['parts_unverified'] = True
                    continue
                # No proof of which attachments and invites it had.
                self.failure(sid, 'capture', 'checkpoint_parts_unverified')
                continue
            if manifest.get('linked_pages'):
                self.uncaptured('linked_page', sid,
                                pages=int(manifest['linked_pages']),
                                from_checkpoint=True)
            for gap in manifest.get('extraction_gaps') or []:
                detail = {k: v for k, v in gap.items() if k != 'reason'}
                reason = gap.get('reason') or 'transcription_incomplete'
                self.failure(sid, _gap_stage(reason), reason,
                             from_checkpoint=True, **detail)
            parts = [dict(p) for p in manifest.get('parts') or []]
            entry['parts'] = parts
            for part in parts:
                key = part.get('part_key')
                if part.get('stored'):
                    if (key, part.get('sha256')) not in stored:
                        part['stored'] = False
                        part['reason'] = 'missing_from_store'
                        self.failure(sid, 'capture', 'checkpoint_part_missing',
                                     part=key)
                elif part.get('reason') not in EXPLICIT_CUT_REASONS:
                    self.failure(sid, 'capture', 'checkpoint_part_not_stored',
                                 part=key,
                                 earlier_reason=part.get('reason') or 'none')
                if part.get('transcript_sha256'):
                    if ((key + ':text', part['transcript_sha256'])
                            not in stored):
                        part['transcript_stored'] = False
                        self.failure(sid, 'capture',
                                     'checkpoint_transcript_missing', part=key)

    def finish(self, outcome: str = '') -> Optional[Dict[str, Any]]:
        if self.key_ok:
            self._check_checkpointed()
        inv = self.inventory(outcome)
        try:
            # With no key the build still leaves a durable record: ids,
            # counts and reasons, no words and no bodies.
            self.store.save_inventory(self.user_id, inv,
                                      encrypted=self.key_ok)
            s = inv['summary']
            print(f"[source-capture] build={self.build_id} "
                  f"found={s['sources_found']} read={s['sources_read']} "
                  f"parts={s['parts_found']} stored={s['parts_stored']} "
                  f"cuts={s['cuts']} failures={s['failures']} "
                  f"complete={int(s['complete'])}"
                  + ('' if self.key_ok else ' (no ENCRYPTION_KEY: '
                     'inventory only, redacted, nothing stored)'))
        except Exception as e:                              # noqa: BLE001
            print(f'[source-capture] inventory not stored: '
                  f'{type(e).__name__}')
        return inv


def _gap_stage(reason: str) -> str:
    """One stage per gap kind, the same on a fresh build and a resume."""
    return 'link' if reason == 'linked_page_unread' else 'attachment'


def part_ref(part) -> str:
    """A MIME part's id (never its file name): partId, else attachment id."""
    if isinstance(part, dict):
        body = part.get('body') or {}
        return str(part.get('partId') or body.get('attachmentId') or '')
    return str(part or '')


def _link_gaps(outcomes, own: bool,
               passed_on: bool = True) -> List[Dict[str, Any]]:
    """Every link the reader tried and got nothing from. Judged by what
    the reader actually passed on to the letter, not its own char count:
    when it passed on nothing, every link it tried went unread (a thin
    relay page reports chars and still gives the letter nothing). The
    page's host is kept for this account's own mail only."""
    from urllib.parse import urlparse
    gaps: List[Dict[str, Any]] = []
    for index, outcome in enumerate(outcomes or []):
        if not isinstance(outcome, dict) or not outcome.get('url'):
            continue
        if passed_on and (outcome.get('chars')
                          or outcome.get('reason') == 'duplicate'):
            continue
        gap = {'reason': 'linked_page_unread', 'link': index,
               'reason_detail': str(outcome.get('reason') or '')}
        if own:
            try:
                gap['host'] = urlparse(str(outcome['url'])).hostname or ''
            except Exception:                               # noqa: BLE001
                gap['host'] = ''
        gaps.append(gap)
    return gaps


def _extraction_gaps(ex: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The reader's own report on a message, as failure records."""
    gaps: List[Dict[str, Any]] = []
    if ex.get('status') and ex.get('status') != 'completed':
        gaps.append({'reason': 'transcription_incomplete',
                     'status': str(ex.get('status'))})
    if ex.get('pdf_failed'):
        gaps.append({'reason': 'pdf_read_failed'})
    if ex.get('pdf_unread'):
        # A picture PDF whose pages gave no text: its dates were never read.
        gaps.append({'reason': 'transcription_incomplete', 'kind': 'pdf',
                     'status': 'no_text', 'parts': int(ex['pdf_unread'])})
    if ex.get('pdf_partial'):
        gaps.append({'reason': 'transcription_incomplete', 'kind': 'pdf',
                     'status': 'partial', 'parts': int(ex['pdf_partial'])})
    return gaps


def _part_accounted(part: Dict[str, Any]) -> bool:
    """Stored (and its transcription too, when it had one), or not stored
    for an explicit, recorded reason."""
    if part.get('stored'):
        return (not part.get('transcript_sha256')
                or bool(part.get('transcript_stored')))
    return part.get('reason') in EXPLICIT_CUT_REASONS


# Only these engine callers are real letters; previews, shadows, the dress
# rehearsal, the letter facts check, the bake-off and the ledger shadow
# store nothing.
LIVE_CALLERS = frozenset({'oneshot_digest', 'oneshot_initial_scan'})


def captures_build(caller: str, persist: bool, strict_shadow: bool) -> bool:
    return (bool(persist) and not strict_shadow
            and (caller or '') in LIVE_CALLERS)


def note_mailbox_unread(mailbox_user_id, reason: str, **detail) -> None:
    """Record on the active build (if any) that a mailbox was not read."""
    build = active()
    if build is not None:
        try:
            build.mailbox_unread(mailbox_user_id, reason, **detail)
        except Exception:                                   # noqa: BLE001
            pass


def capture_submitted(owner_id, source_id: str, read) -> Any:
    """A saved forward (save@) a build step read to check or change a fact.
    `read` is the zero-argument reader. Its whole decoded content is stored
    on the active build under the forward's owner; an unreadable or missing
    forward is named in the inventory, never silent. Returns what `read`
    returned and re-raises what it raised."""
    build = active()
    if build is None:
        return read()
    sid = str(source_id or '')
    try:
        source = read()
    except Exception as e:
        build.failure(sid, 'submitted_source', 'read_failed',
                      error_type=type(e).__name__)
        raise
    try:
        if isinstance(source, dict):
            # The forward belongs to whoever sent it in. A partner's forward
            # is stored under the PARTNER's own users.id and key, so it
            # leaves with the partner (household exit, account deletion)
            # and the primary's key never opens it.
            owner = build._owner(source.get('submitting_user_id') or owner_id)
            body = json.dumps(source, sort_keys=True, default=str)
            entry = build.found(sid, source_kind='submitted_source',
                                mailbox_user_id=owner)
            stored = build._put(sid, owner, source_kind='submitted_source',
                                part_key='content',
                                mime_type='application/json',
                                payload=body.encode('utf-8'))
            with build._lock:
                entry['status'] = 'read'
                entry['body_stored'] = bool(stored)
                entry['body_sha256'] = hashlib.sha256(
                    body.encode('utf-8')).hexdigest()
                entry['body_chars'] = len(str(source.get('body') or ''))
            # Named gaps, never silent, whatever the key: an empty read is a
            # cut AND a failure, a forward saved shortened is a gap.
            if not str(source.get('body') or '').strip():
                build.cut(sid, 'submitted_source', 'empty_read')
                build.failure(sid, 'submitted_source', 'empty_read')
            if source.get('truncated'):
                build.failure(sid, 'submitted_source', 'shortened')
        else:
            build.cut(sid, 'submitted_source', 'not_found_or_not_authorized')
            build.failure(sid, 'submitted_source', 'empty_read')
    except Exception as e:                                  # noqa: BLE001
        build.failure(sid, 'capture', 'capture_error',
                      error_type=type(e).__name__)
    return source


def note_uncaptured(path: str, source_id: str = '', **detail) -> None:
    """Record on the active build (if any) that an uncaptured path ran."""
    build = active()
    if build is not None:
        try:
            build.uncaptured(path, source_id, **detail)
        except Exception:                                   # noqa: BLE001
            pass


def begin(user: Dict[str, Any], *, context: Optional[Dict[str, Any]] = None,
          store: Optional[CaptureStore] = None):
    """Start capturing a build for this family, or return None (switch off,
    or family out of scope). Sets the active build for this context."""
    if not user or not enabled_for(user.get('email') or ''):
        return None, None
    ctx = {
        'timezone': user.get('timezone') or '',
        'digest_time': user.get('digest_time') or '',
        'started_at_utc': _stamp(),
    }
    ctx.update(context or {})
    build = Build(str(user.get('id') or ''), store=store, context=ctx)
    token = _ACTIVE.set(build)
    return build, token


def end(build, token, outcome: str = '') -> None:
    try:
        if token is not None:
            _ACTIVE.reset(token)
    except Exception:
        pass
    if build is not None:
        try:
            build.finish(outcome)
        except Exception as e:                              # noqa: BLE001
            print(f'[source-capture] finish failed (letter unaffected): '
                  f'{type(e).__name__}')


def run_in_context(fn):
    """Wrap `fn` so a worker thread sees the active build of the caller.
    Each call runs in its own copy (one Context cannot be entered by two
    threads at once)."""
    ctx = contextvars.copy_context()
    return lambda *a, **k: ctx.copy().run(fn, *a, **k)


def capture_text(source_kind: str, source_id: str, part_key: str,
                 text: str, **meta) -> None:
    """Store a non-mail writer input on the active build, if any."""
    build = active()
    if build is not None and text:
        try:
            build.capture_text(source_kind, source_id, part_key, text, **meta)
        except Exception as e:                              # noqa: BLE001
            build.failure(source_id, 'capture', 'capture_error',
                          error_type=type(e).__name__)


def note_extraction(gmail, message_id: str, kind: str, status: str,
                    reason: str = '', part=None) -> None:
    """A Gmail client with a bound collector reports one read's outcome.
    `part` is the MIME part (or its id); only its id is recorded."""
    build = getattr(gmail, '_source_capture', None)
    if build is not None:
        try:
            build.note_extraction(message_id, kind, status, reason,
                                  part=part_ref(part))
        except Exception:                                   # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _decode_b64(data: str) -> bytes:
    data = str(data)
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def _email_id(em) -> str:
    if not isinstance(em, dict):
        return ''
    return str(em.get('gmail_id') or em.get('id') or '').strip()


_READABLE_KINDS = ('pdf', 'calendar_invite', 'docx', 'xlsx', 'image',
                   'inline_image')


def _part_kind(mime: str, filename: str, has_filename: bool) -> str:
    mime = (mime or '').lower()
    name = (filename or '').lower()
    if mime == 'application/pdf' or name.endswith('.pdf'):
        return 'pdf'
    if (mime in ('text/calendar', 'application/ics')
            or name.endswith('.ics') or name.endswith('.ical')):
        return 'calendar_invite'
    if name.endswith('.docx') or 'wordprocessingml' in mime:
        return 'docx'
    if name.endswith('.xlsx') or 'spreadsheetml' in mime:
        return 'xlsx'
    if mime.startswith('image/') or name.endswith(
            ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.tiff', '.webp')):
        return 'image' if has_filename else 'inline_image'
    return 'other'


def walk_parts(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every attachment-like MIME part: anything with a filename, an
    attachment id, or a calendar / image / document type. Body text parts
    (text/plain and text/html with no filename) are the body, not parts."""
    out: List[Dict[str, Any]] = []

    def visit(part):
        if not isinstance(part, dict):
            return
        children = part.get('parts') or []
        mime = (part.get('mimeType') or '').lower()
        filename = part.get('filename') or ''
        body = part.get('body') or {}
        if not children:
            is_body_text = (mime in ('text/plain', 'text/html')
                            and not filename and not body.get('attachmentId'))
            kind = _part_kind(mime, filename, bool(filename))
            if not is_body_text and (filename or body.get('attachmentId')
                                     or kind != 'other'):
                out.append({
                    'part_id': str(part.get('partId') or ''),
                    'filename': filename, 'mime_type': mime, 'kind': kind,
                    'size': int(body.get('size') or 0),
                    'attachment_id': body.get('attachmentId') or '',
                    'inline_data': body.get('data') or '',
                    'readable': kind in _READABLE_KINDS,
                })
        for child in children:
            visit(child)

    visit(payload or {})
    return out


_MANIFEST_KEYS = ('part_key', 'kind', 'stored', 'reason', 'sha256',
                  'transcript_sha256', 'transcript_stored',
                  'extractor_version')

_KIND_TO_TRANSCRIPT = {'pdf': 'pdf', 'calendar_invite': 'ics',
                       'docx': 'docx', 'xlsx': 'xlsx', 'image': 'image',
                       'inline_image': 'image'}


def _transcript_chunks(transcripts: Dict[str, str]):
    try:
        from letter_ledger_sources import split_extracted_chunks
    except Exception:                                       # noqa: BLE001
        split_extracted_chunks = None
    out = {}
    for kind, text in (transcripts or {}).items():
        text = text or ''
        chunks = (split_extracted_chunks(text, '') if split_extracted_chunks
                  else [('', text)])
        out[kind] = {'whole': text, 'chunks': chunks}
    return out


def _transcript_for(kind: str, filename: str, chunks) -> tuple:
    """(text, scope): the transcription of this exact file when the
    extractor labelled it, else every transcription of that kind in the
    message (scope says which)."""
    group = chunks.get(_KIND_TO_TRANSCRIPT.get(kind, ''), None)
    if not group or not group['whole']:
        return '', 'none'
    for title, text in group['chunks']:
        if filename and title and title.strip().lower() == filename.lower():
            return text, 'this_file'
    return group['whole'], 'all_files_of_this_type_in_message'


def _writer_sizes(em) -> tuple:
    """(prose_full, prose_handed, attachment_full, attachment_handed)."""
    import attachment_text
    import oneshot_digest as od
    prose, attachment = attachment_text.split_attachment(em.get('body') or '')
    handed = len(od.trim_body(prose, od._writer_body_cap(em)))
    handed_att = (len(od.trim_body(attachment, od.MAX_BODY_CHARS,
                                   od._writer_attach_cap(em)))
                  if attachment else 0)
    return len(prose), handed, len(attachment or ''), handed_att


def list_remaining(gmail, query: str, page_token: Optional[str],
                   build: Build, query_index: int,
                   execute=None) -> None:
    """After the writer window is full, LIST (ids only) the result pages
    still left, so the inventory names every eligible message the build
    did not read. Bounded; says so when the bound is hit."""
    if not page_token:
        return
    record = build.queries[query_index]
    pages = 0
    listed = 0
    try:
        while page_token and pages < EXTRA_LIST_PAGES:
            req = gmail.service.users().messages().list(
                userId='me', q=query, maxResults=EXTRA_LIST_PAGE_SIZE,
                pageToken=page_token)
            resp = execute(req) if execute else req.execute()
            pages += 1
            for message in (resp.get('messages') or []):
                mid = str(message.get('id') or '')
                if not mid or mid in build.sources:
                    continue
                listed += 1
                build.found(mid, query_index=query_index)
                build.mark(mid, 'not_read')
                build.cut(mid, 'gmail_list', 'beyond_window_cap')
            page_token = resp.get('nextPageToken')
    except Exception as e:                                  # noqa: BLE001
        build.failure('', 'gmail_list', 'remaining_pages_unlisted',
                      error_type=type(e).__name__, query_index=query_index)
        record['pages_remaining'] = True
        return
    record['extra_pages_listed'] = pages
    record['extra_ids_listed'] = listed
    record['pages_remaining'] = bool(page_token)
    if page_token:
        build.cut('', 'gmail_list', 'listing_bound_reached',
                  query_index=query_index, pages=pages)


def elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
