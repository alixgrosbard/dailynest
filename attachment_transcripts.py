"""Reuse a finished picture read across days (AI-cost plan, Step C).

A school flyer attached to a newsletter sits in the family's Gmail window
for weeks. Every morning the 2.0 gather fetched the same bytes and paid the
vision model to transcribe them again. The per-build checkpoint
(`briefing_checkpoints`) only remembers a read for ONE build, so it could
never stop the next morning's repeat.

This module is the durable, per-mailbox memory of COMPLETE transcriptions:

  key     = owning mailbox (users.id) + sha256 of the exact bytes and type
            + the extractor version (model, prompt, token cap)
  value   = the transcription, Fernet-encrypted with the same ENCRYPTION_KEY
            that protects OAuth tokens, plus a checksum of the plaintext

Only a `text` outcome is ever stored. "No text", cut-off, uncertain and
failed reads are NOT reusable results and are asked again (plan: reuse only
successful, complete text initially). Legacy per-build `empty` checkpoints
from before the typed outcomes carry the old extractor version and are never
loaded (`gmail_client._IMAGE_OCR_EXTRACTOR_VERSION` moved to v2 in Step B).

Concurrency: a read is CLAIMED atomically before the provider is called, so
two builds that overlap on the same mailbox share one paid read. The loser
waits a bounded time for the winner's row, then falls back to reading it
itself; a claim left behind by a dead build expires and is taken over.

Storage failure of any kind falls back to the current reading path: this
module can only ever SAVE a read, never lose one.

Scope: the mailbox user id is the whole isolation boundary. A row is looked
up and written under exactly one users.id; nothing here reads across
accounts, paired households included. Rows leave with the account (the
table rides `Database.USER_ID_CLEANUP_TABLES`) and age out after
RETENTION_DAYS without a hit.

Rollout: ON by default since 2026-11-18 (founder approved; the host is at
its environment-variable cap, so the default lives in code).
ATTACHMENT_TRANSCRIPT_REUSE_ENABLED=0 turns it off.
ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS (comma-separated emails) narrows it to
named families; empty = every family. SUNSET: after two clean fleet weeks
with the hit log showing reused reads and no wrong-text report, make reuse
unconditional and delete both switches.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

import db_portable

TABLE = 'attachment_transcripts'

# A first letter reads back to May 1 (~120 days), so an attachment that was
# in that window can plausibly be re-read that far apart; anything older
# than this with no hit is not saving anyone money.
RETENTION_DAYS = 120

# A claim outlives the worst honest read: sms_media.MAX_ATTEMPTS x its 120s
# timeout plus backoff is ~6 minutes. Past this the claimant is presumed dead.
CLAIM_SECONDS = 10 * 60

# How long a build that lost the claim waits for the winner's text before
# reading the picture itself. Short on purpose: overlapping builds on one
# mailbox are a defect (Step F), not the normal shape.
WAIT_SECONDS = 20.0
WAIT_POLL_SECONDS = 1.0

STATUS_PENDING = 'pending'
STATUS_COMPLETE = 'complete'

SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    user_id TEXT NOT NULL,
    content_key TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    status TEXT NOT NULL,
    text_encrypted TEXT,
    text_sha256 TEXT,
    text_chars INTEGER,
    claim_token TEXT,
    claim_expires_at TEXT,
    caller TEXT,
    first_message_id TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    last_used_at TEXT NOT NULL,
    use_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, content_key, extractor_version)
)
"""
INDEX_SQL = (f"CREATE INDEX IF NOT EXISTS idx_{TABLE}_last_used "
             f"ON {TABLE}(last_used_at)")


# ---------------------------------------------------------------------------
# Switches (read at call time)
# ---------------------------------------------------------------------------

def _truthy(raw) -> bool:
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def reuse_enabled() -> bool:
    """Kill switch: unset = ON (default ON since 2026-11-18, founder
    approved; the host is at its env-var cap so the default lives in code).
    ATTACHMENT_TRANSCRIPT_REUSE_ENABLED=0/false/no/off turns it off.

    SUNSET: make reuse unconditional and delete both switches after two
    clean fleet weeks with the hit log showing reused reads and no
    wrong-text report."""
    raw = (os.environ.get('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def reuse_accounts() -> frozenset:
    """Named families only, when set. Empty means every family."""
    raw = os.environ.get('ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS') or ''
    return frozenset(v.strip().lower() for v in raw.split(',') if v.strip())


def default_db_path() -> str:
    return os.environ.get(
        'DATABASE_PATH',
        str(Path(__file__).parent / 'data' / 'dailynest.db'))


def _main_database(db_path: Optional[str] = None):
    """The main database, whichever engine this process runs on: SQLite at
    `db_path` (default DATABASE_PATH), or Postgres when the backend switch
    says so (the path is then ignored)."""
    from database import Database
    return Database(db_path or default_db_path())


def _user_email(user_id: str, db_path: Optional[str] = None) -> str:
    try:
        with _main_database(db_path)._connection() as conn:
            row = conn.execute(
                'SELECT email FROM users WHERE id = ?', (str(user_id),)
            ).fetchone()
    except Exception:
        return ''
    return (row[0] or '').strip().lower() if row else ''


def reuse_enabled_for(user_id, db_path: Optional[str] = None) -> bool:
    """Switch on, and this mailbox is in scope (or no scope list is set)."""
    if not user_id or not reuse_enabled():
        return False
    accounts = reuse_accounts()
    if not accounts:
        return True
    return _user_email(user_id, db_path) in accounts


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------

def content_key(raw: bytes, content_type: str) -> str:
    """sha256 over the declared type and the exact bytes we were handed.

    Computed on the ORIGINAL bytes, before `sms_media._shrink_for_ocr`, so a
    Pillow upgrade that re-encodes differently cannot split one attachment
    into two keys, and a different type header on identical bytes cannot
    collide with a read made under the other."""
    h = hashlib.sha256()
    h.update(((content_type or '').split(';')[0].strip().lower()
              + '\0').encode('utf-8'))
    h.update(raw or b'')
    return h.hexdigest()


def extractor_version() -> str:
    """Everything that could change the transcription for the same bytes:
    the model that actually answers (post xAI remap), the prompt, the cap.
    Any change here is a fresh read, which is the point."""
    try:
        import llm_client
        import sms_media
        model = llm_client.resolve_model(sms_media._model())
        prompt_sig = hashlib.sha256(
            sms_media._OCR_PROMPT.encode('utf-8')).hexdigest()[:12]
        return f'ocr-v1|{model}|{prompt_sig}|{int(sms_media.MAX_OCR_TOKENS)}'
    except Exception:
        return 'ocr-v1|unknown'


def worker_id() -> str:
    return f'{os.getpid()}:{threading.get_ident()}'


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Begin:
    """Result of asking the store before a paid read."""
    status: str            # 'hit' | 'claimed' | 'busy' | 'unavailable'
    text: str = ''
    token: str = ''

    @property
    def hit(self) -> bool:
        return self.status == 'hit'


def _default_encrypt(text: str) -> str:
    from token_manager import encrypt_token
    return encrypt_token(text)


def _default_decrypt(blob: str) -> str:
    from token_manager import decrypt_token
    return decrypt_token(blob)


class TranscriptStore:
    """Short-connection store on the main database (SQLite or Postgres);
    every method is its own transaction."""

    def __init__(self, db_path: Optional[str] = None, *,
                 db=None,
                 clock: Optional[Callable[[], datetime]] = None,
                 encrypt: Optional[Callable[[str], str]] = None,
                 decrypt: Optional[Callable[[str], str]] = None,
                 claim_seconds: int = CLAIM_SECONDS):
        self.db_path = str(db_path or default_db_path())
        self._db = db
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._encrypt = encrypt or _default_encrypt
        self._decrypt = decrypt or _default_decrypt
        self.claim_seconds = int(claim_seconds)
        self._schema_ready = False

    # -- plumbing ---------------------------------------------------------

    @staticmethod
    def _stamp(value: datetime) -> str:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec='microseconds')

    @staticmethod
    def _parse(value) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _database(self):
        if self._db is None:
            self._db = _main_database(self.db_path)
        return self._db

    @contextmanager
    def _conn(self):
        """One transaction on the main database: commits on success, rolls
        back on error, always released."""
        db = self._database()
        with db._connection() as conn:
            if not self._schema_ready:
                # Postgres schema comes from Alembic (0052); SQLite makes it
                # here as well as at boot, as it always has.
                if not db_portable.is_postgres(db):
                    conn.execute(SCHEMA_SQL)
                    conn.execute(INDEX_SQL)
                self._schema_ready = True
            yield conn

    @staticmethod
    def _text_sha(text: str) -> str:
        return hashlib.sha256((text or '').encode('utf-8')).hexdigest()

    def _open(self, row) -> Optional[str]:
        """Decrypt + verify a complete row; None when it cannot be trusted
        (key rotated, corrupt blob, checksum mismatch)."""
        blob, digest = row
        if not blob or not digest:
            return None
        try:
            text = self._decrypt(blob)
        except Exception:
            return None
        if not text or self._text_sha(text) != digest:
            return None
        return text

    # -- the protocol ----------------------------------------------------

    def begin(self, user_id: str, key: str, version: str,
              worker: Optional[str] = None) -> Begin:
        """Hit, or an exclusive claim to read, or 'busy' (someone else is).

        One BEGIN IMMEDIATE transaction, so two builds asking at the same
        moment cannot both come away claimed."""
        if not (user_id and key and version):
            return Begin('unavailable')
        token = hashlib.sha256(
            f'{worker or worker_id()}|{time.monotonic_ns()}|{os.urandom(8).hex()}'
            .encode('utf-8')).hexdigest()[:32]
        with self._conn() as conn:
            db_portable.begin_write(conn, TABLE)
            now = self._clock()
            stamp = self._stamp(now)
            row = conn.execute(
                f"""SELECT status, text_encrypted, text_sha256, claim_expires_at
                    FROM {TABLE}
                    WHERE user_id = ? AND content_key = ? AND extractor_version = ?""",
                (str(user_id), key, version)).fetchone()
            if row is not None and row[0] == STATUS_COMPLETE:
                text = self._open((row[1], row[2]))
                if text is not None:
                    conn.execute(
                        f"""UPDATE {TABLE} SET last_used_at = ?, use_count = use_count + 1
                            WHERE user_id = ? AND content_key = ? AND extractor_version = ?""",
                        (stamp, str(user_id), key, version))
                    return Begin('hit', text=text)
                # Unreadable stored text: treat as absent and re-claim below.
            if row is not None and row[0] == STATUS_PENDING:
                expires = self._parse(row[3])
                if expires is not None and expires > now:
                    return Begin('busy')
            expires_at = self._stamp(now + timedelta(seconds=self.claim_seconds))
            conn.execute(
                f"""INSERT INTO {TABLE}
                    (user_id, content_key, extractor_version, status,
                     text_encrypted, text_sha256, text_chars,
                     claim_token, claim_expires_at, created_at, last_used_at,
                     use_count)
                    VALUES (?, ?, ?, ?, NULL, NULL, NULL, ?, ?, ?, ?, 0)
                    ON CONFLICT(user_id, content_key, extractor_version)
                    DO UPDATE SET status = excluded.status,
                                  text_encrypted = NULL, text_sha256 = NULL,
                                  text_chars = NULL,
                                  claim_token = excluded.claim_token,
                                  claim_expires_at = excluded.claim_expires_at,
                                  last_used_at = excluded.last_used_at""",
                (str(user_id), key, version, STATUS_PENDING,
                 token, expires_at, stamp, stamp))
            return Begin('claimed', token=token)

    def lookup(self, user_id: str, key: str, version: str) -> Optional[str]:
        """Read-only: the stored complete text, or None."""
        with self._conn() as conn:
            row = conn.execute(
                f"""SELECT status, text_encrypted, text_sha256 FROM {TABLE}
                    WHERE user_id = ? AND content_key = ? AND extractor_version = ?""",
                (str(user_id), key, version)).fetchone()
        if row is None or row[0] != STATUS_COMPLETE:
            return None
        return self._open((row[1], row[2]))

    def wait_for(self, user_id: str, key: str, version: str, *,
                 timeout: float = WAIT_SECONDS,
                 poll: float = WAIT_POLL_SECONDS,
                 sleep: Callable[[float], None] = time.sleep) -> Optional[str]:
        """Bounded wait for another build's read of the same bytes."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            text = self.lookup(user_id, key, version)
            if text is not None:
                return text
            if time.monotonic() >= deadline:
                return None
            sleep(max(0.05, float(poll)))

    def complete(self, user_id: str, key: str, version: str, text: str, *,
                 token: str = '', caller: str = '', message_id: str = '') -> bool:
        """Store a COMPLETE transcription. Never downgrades an existing
        complete row; a token is not required (a build that lost the
        claim and read the bytes itself still has a valid answer)."""
        text = (text or '').strip()
        if not (user_id and key and version and text):
            return False
        try:
            blob = self._encrypt(text)
        except Exception as e:                        # noqa: BLE001
            print(f'[attachment-reuse] encrypt failed: {type(e).__name__}; '
                  f'not storing')
            return False
        digest = self._text_sha(text)
        with self._conn() as conn:
            db_portable.begin_write(conn, TABLE)
            stamp = self._stamp(self._clock())
            cur = conn.execute(
                f"""INSERT INTO {TABLE}
                    (user_id, content_key, extractor_version, status,
                     text_encrypted, text_sha256, text_chars,
                     claim_token, claim_expires_at, caller, first_message_id,
                     created_at, completed_at, last_used_at, use_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, 0)
                    ON CONFLICT(user_id, content_key, extractor_version)
                    DO UPDATE SET status = excluded.status,
                                  text_encrypted = excluded.text_encrypted,
                                  text_sha256 = excluded.text_sha256,
                                  text_chars = excluded.text_chars,
                                  claim_token = NULL, claim_expires_at = NULL,
                                  caller = COALESCE({TABLE}.caller, excluded.caller),
                                  first_message_id = COALESCE({TABLE}.first_message_id,
                                                              excluded.first_message_id),
                                  completed_at = excluded.completed_at,
                                  last_used_at = excluded.last_used_at
                    WHERE {TABLE}.status != '{STATUS_COMPLETE}'""",
                (str(user_id), key, version, STATUS_COMPLETE, blob, digest,
                 len(text), caller or None, message_id or None,
                 stamp, stamp, stamp))
            return int(cur.rowcount or 0) > 0

    def release(self, user_id: str, key: str, version: str, token: str) -> None:
        """Give up a claim whose read produced nothing reusable, so the
        next build can ask straight away instead of waiting it out."""
        if not token:
            return
        with self._conn() as conn:
            db_portable.begin_write(conn, TABLE)
            conn.execute(
                f"""DELETE FROM {TABLE}
                    WHERE user_id = ? AND content_key = ? AND extractor_version = ?
                          AND status = '{STATUS_PENDING}' AND claim_token = ?""",
                (str(user_id), key, version, token))

    # -- hygiene -----------------------------------------------------------

    def cleanup(self, *, retention_days: int = RETENTION_DAYS,
                now: Optional[datetime] = None) -> int:
        """Age out rows nobody has hit in `retention_days`, and pending
        claims that expired more than a day ago."""
        current = now or self._clock()
        cutoff = self._stamp(current - timedelta(days=max(1, int(retention_days))))
        stale_claim = self._stamp(current - timedelta(days=1))
        with self._conn() as conn:
            db_portable.begin_write(conn, TABLE)
            a = conn.execute(
                f"DELETE FROM {TABLE} WHERE last_used_at < ?", (cutoff,))
            b = conn.execute(
                f"""DELETE FROM {TABLE} WHERE status = '{STATUS_PENDING}'
                    AND claim_expires_at IS NOT NULL AND claim_expires_at < ?""",
                (stale_claim,))
            return int(a.rowcount or 0) + int(b.rowcount or 0)

    def delete_user(self, user_id: str) -> int:
        with self._conn() as conn:
            db_portable.begin_write(conn, TABLE)
            cur = conn.execute(f"DELETE FROM {TABLE} WHERE user_id = ?",
                               (str(user_id),))
            return int(cur.rowcount or 0)

    def count(self, user_id: Optional[str] = None) -> int:
        with self._conn() as conn:
            if user_id:
                row = conn.execute(
                    f"SELECT COUNT(*) FROM {TABLE} WHERE user_id = ?",
                    (str(user_id),)).fetchone()
            else:
                row = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()
        return int(row[0] or 0)


# ---------------------------------------------------------------------------
# The one seam every picture reader goes through
# ---------------------------------------------------------------------------

def store_for(user_id, db_path: Optional[str] = None) -> Optional[TranscriptStore]:
    """A store when reuse applies to this mailbox, else None."""
    try:
        if not reuse_enabled_for(user_id, db_path):
            return None
        return TranscriptStore(db_path)
    except Exception as e:                            # noqa: BLE001
        print(f'[attachment-reuse] store unavailable: {type(e).__name__}')
        return None


def read_with_reuse(user_id, raw: bytes, content_type: str, reader, *,
                    caller: str = '', message_id: str = '',
                    store: Optional[TranscriptStore] = None,
                    wait_timeout: float = WAIT_SECONDS,
                    sleep: Callable[[float], None] = time.sleep):
    """Return an `sms_media.OcrOutcome`, reusing a stored complete read.

    `reader(raw, content_type) -> OcrOutcome` is the paid path. It is called
    exactly when the store has no complete text for these bytes: on a miss,
    after a bounded wait for a busy claim, or whenever the store itself is
    unavailable. Only a `text` outcome is written back.
    """
    import sms_media

    if store is None or not user_id or not raw:
        return reader(raw, content_type)

    key = content_key(raw, content_type)
    version = extractor_version()
    short = key[:12]
    token = ''
    try:
        begun = store.begin(str(user_id), key, version)
    except Exception as e:                            # noqa: BLE001
        print(f'[attachment-reuse] begin failed ({type(e).__name__}); '
              f'reading without reuse')
        begun = Begin('unavailable')

    if begun.hit:
        print(f'[attachment-reuse] hit key={short} caller={caller or "?"} '
              f'chars={len(begun.text)}; no paid read')
        return sms_media.OcrOutcome(sms_media.STATUS_TEXT, text=begun.text,
                                    reason='reused')
    if begun.status == 'busy':
        try:
            text = store.wait_for(str(user_id), key, version,
                                  timeout=wait_timeout, sleep=sleep)
        except Exception as e:                        # noqa: BLE001
            print(f'[attachment-reuse] wait failed ({type(e).__name__})')
            text = None
        if text:
            print(f'[attachment-reuse] hit-after-wait key={short} '
                  f'caller={caller or "?"} chars={len(text)}; no paid read')
            return sms_media.OcrOutcome(sms_media.STATUS_TEXT, text=text,
                                        reason='reused')
        print(f'[attachment-reuse] busy claim on key={short} did not finish '
              f'in {wait_timeout:g}s; reading it here')
    elif begun.status == 'claimed':
        token = begun.token

    outcome = reader(raw, content_type)

    try:
        if outcome.status == sms_media.STATUS_TEXT and outcome.text:
            stored = store.complete(str(user_id), key, version, outcome.text,
                                    token=token, caller=caller,
                                    message_id=message_id)
            if stored:
                print(f'[attachment-reuse] stored key={short} '
                      f'caller={caller or "?"} chars={len(outcome.text)}')
        elif token:
            store.release(str(user_id), key, version, token)
    except Exception as e:                            # noqa: BLE001
        print(f'[attachment-reuse] write-back failed ({type(e).__name__}); '
              f'the read itself is unaffected')
    return outcome


def run_cleanup(db_path: Optional[str] = None) -> int:
    """Daily hygiene tick (scheduled in web_server). Fail-soft."""
    try:
        removed = TranscriptStore(db_path).cleanup()
        print(f'[attachment-reuse] cleanup removed {removed} row(s)')
        return removed
    except Exception as e:                            # noqa: BLE001
        print(f'[attachment-reuse] cleanup failed: {type(e).__name__}: {e}')
        return 0
