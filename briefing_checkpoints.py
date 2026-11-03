"""Durable, lease-owned checkpoints for one briefing build."""

import copy
import hashlib
import json
import os
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import db_portable


# SUNSET: remove this switch after broad rollout has clean restart and delivery
# evidence; checkpoint persistence can then become the only build path.
def checkpoints_enabled() -> bool:
    return (os.environ.get("BRIEFING_CHECKPOINTS_ENABLED") or "").strip().lower() in {
        "1", "true", "yes", "on"
    }


def canonical_json(value: Any) -> str:
    """Return the stable JSON bytes-as-text used for payload checksums."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def input_digest(value: Any) -> str:
    """Return a full SHA-256 fingerprint of a JSON-compatible input manifest."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def normalize_slot_key(value: Any) -> str:
    """Normalize an aware scheduled slot to its UTC instant."""
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (TypeError, ValueError) as exc:
            raise ValueError("slot_key must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("slot_key must include a timezone offset")
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LeaseLostError(RuntimeError):
    """The caller no longer owns a live lease for this build."""


@dataclass(frozen=True)
class ClaimResult:
    acquired: bool
    build_id: Optional[str]
    lease_token: Optional[str]
    reason: str

    @property
    def busy(self) -> bool:
        return self.reason == "busy"


@dataclass(frozen=True)
class CheckpointContext:
    """Lease-bound convenience wrapper used by resumable pipeline stages."""

    store: "Checkpoints"
    build_id: str
    lease_token: str

    def load(self, stage_key: str, inputs: Any,
             schema_version: int = 1) -> Optional[Any]:
        return self.store.load(
            self.build_id, stage_key, input_digest(inputs), schema_version)

    def save(self, stage_key: str, inputs: Any, payload: Any,
             schema_version: int = 1) -> None:
        self.store.save(
            self.build_id, self.lease_token, stage_key,
            input_digest(inputs), schema_version, payload)

    def save_many(self, entries) -> None:
        self.store.save_many(
            self.build_id, self.lease_token,
            [(stage, input_digest(inputs), version, payload)
             for stage, inputs, payload, version in entries])


class Checkpoints:
    """Transactional store on the main database (SQLite or Postgres); each
    method is one short transaction.

    `db_path` is a SQLite file path (tests, the SQLite backend's own
    `Database.db_path`) or a database object (`Database()` /
    `PostgresDatabase`), which is what a Postgres process must pass: it has
    no file."""

    _LOCK_KEY = "briefing_builds"

    TERMINAL_RETENTION_SECONDS = 30 * 24 * 60 * 60

    def __init__(self, db_path, *, enabled: Optional[bool] = None,
                 lease_seconds: int = 300,
                 clock: Optional[Callable[[], datetime]] = None):
        if isinstance(db_path, (str, os.PathLike)):
            self.db_path = Path(db_path)
            self._db = None
        else:
            self._db = db_path
            raw_path = getattr(db_path, "db_path", None)
            self.db_path = Path(raw_path) if raw_path else None
        self.enabled = checkpoints_enabled() if enabled is None else enabled
        self.lease_seconds = lease_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    @staticmethod
    def _stamp(value: datetime) -> str:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds")

    @staticmethod
    def _parse(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _database(self):
        if self._db is None:
            from database import Database
            self._db = Database(str(self.db_path))
        return self._db

    @contextmanager
    def _connect(self):
        """One transaction: commits on success, rolls back on error, always
        released. Foreign keys are on, so a deleted build takes its
        checkpoints with it on SQLite as it does on Postgres."""
        with self._database()._connection() as conn:
            db_portable.enable_foreign_keys(conn)
            yield conn

    def _begin(self, conn) -> None:
        db_portable.begin_write(conn, self._LOCK_KEY)

    def claim(self, owner_id: str, slot_key: str, purpose: str, generation: int,
              worker_id: str, *, input_manifest: Any = None,
              pipeline_version: str = "") -> ClaimResult:
        if not self.enabled:
            return ClaimResult(False, None, None, "disabled")
        if not all(str(v).strip() for v in (owner_id, slot_key, purpose, worker_id)):
            raise ValueError("owner, slot, purpose, and worker are required")
        normalized_slot = normalize_slot_key(slot_key)
        manifest_json = canonical_json(input_manifest if input_manifest is not None else {})
        manifest_digest = hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()

        token = secrets.token_urlsafe(32)
        with self._connect() as conn:
            self._begin(conn)
            # Capture time only after obtaining the write lock. A process may
            # wait here longer than the old owner's remaining lease.
            now = self._clock()
            expires = self._stamp(now + timedelta(seconds=self.lease_seconds))
            row = conn.execute(
                """SELECT build_id, status, lease_expires_at
                   FROM briefing_builds
                   WHERE owner_id = ? AND slot_key = ? AND purpose = ?
                         AND generation = ? AND input_digest = ?
                         AND pipeline_version = ?""",
                (owner_id, normalized_slot, purpose, generation,
                 manifest_digest, pipeline_version),
            ).fetchone()
            if row is None:
                build_id = str(uuid.uuid4())
                stamp = self._stamp(now)
                conn.execute(
                    """INSERT INTO briefing_builds
                       (build_id, owner_id, slot_key, purpose, generation,
                        input_manifest, input_digest, pipeline_version, status, lease_owner,
                        lease_token, lease_expires_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)""",
                    (build_id, owner_id, normalized_slot, purpose, generation,
                     manifest_json, manifest_digest, pipeline_version, worker_id,
                     token, expires, stamp, stamp),
                )
                return ClaimResult(True, build_id, token, "acquired")

            build_id, status, lease_expires_at = row
            lease_live = (status == "active" and lease_expires_at and
                          self._parse(lease_expires_at) > now)
            if lease_live or status in {"completed", "abandoned"}:
                return ClaimResult(False, build_id, None,
                                   "busy" if lease_live else "terminal")

            stamp = self._stamp(now)
            conn.execute(
                """UPDATE briefing_builds
                   SET status = 'active', lease_owner = ?, lease_token = ?,
                       lease_expires_at = ?, updated_at = ?, finished_at = NULL
                   WHERE build_id = ?""",
                (worker_id, token, expires, stamp, build_id),
            )
            return ClaimResult(True, build_id, token, "acquired")

    def renew(self, build_id: str, lease_token: str) -> bool:
        with self._connect() as conn:
            self._begin(conn)
            now = self._clock()
            row = conn.execute(
                "SELECT lease_token, lease_expires_at, status FROM briefing_builds WHERE build_id = ?",
                (build_id,),
            ).fetchone()
            if not self._owns_live_lease(row, lease_token, now):
                conn.rollback()
                return False
            conn.execute(
                "UPDATE briefing_builds SET lease_expires_at = ?, updated_at = ? WHERE build_id = ?",
                (self._stamp(now + timedelta(seconds=self.lease_seconds)),
                 self._stamp(now), build_id),
            )
            return True

    def load(self, build_id: str, stage_key: str, digest: str,
             schema_version: int) -> Optional[Any]:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT c.payload, c.checksum FROM briefing_checkpoints c
                   JOIN briefing_builds b ON b.build_id = c.build_id
                   WHERE c.build_id = ? AND c.stage_key = ?
                         AND c.input_digest = ? AND c.schema_version = ?
                         AND c.owner_id = b.owner_id
                         AND b.owner_id IS NOT NULL AND TRIM(b.owner_id) != ''""",
                (build_id, stage_key, digest, schema_version),
            ).fetchone()
        if row is None:
            return None
        payload_text, checksum = row
        actual = hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
        if not secrets.compare_digest(actual, checksum):
            return None
        try:
            value = json.loads(payload_text)
        except (TypeError, ValueError):
            return None
        return copy.deepcopy(value)

    def save(self, build_id: str, lease_token: str, stage_key: str, digest: str,
             schema_version: int, payload: Any) -> None:
        payload_text = canonical_json(payload)
        checksum = hashlib.sha256(payload_text.encode("utf-8")).hexdigest()
        with self._connect() as conn:
            self._begin(conn)
            now = self._clock()
            row = conn.execute(
                "SELECT lease_token, lease_expires_at, status, owner_id "
                "FROM briefing_builds WHERE build_id = ?",
                (build_id,),
            ).fetchone()
            if not self._owns_live_lease(row[:3] if row else row, lease_token, now):
                raise LeaseLostError("briefing build lease expired or was superseded")
            owner_id = str(row[3] or '').strip()
            if not owner_id:
                raise LeaseLostError("briefing build has no owner")
            conn.execute(
                """INSERT INTO briefing_checkpoints
                   (build_id, stage_key, input_digest, schema_version, payload,
                    checksum, completed_at, owner_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(build_id, stage_key, input_digest, schema_version)
                   DO UPDATE SET payload = excluded.payload,
                                 checksum = excluded.checksum,
                                 completed_at = excluded.completed_at,
                                 owner_id = excluded.owner_id""",
                (build_id, stage_key, digest, schema_version, payload_text,
                 checksum, self._stamp(now), owner_id),
            )
            conn.execute("UPDATE briefing_builds SET updated_at = ? WHERE build_id = ?",
                         (self._stamp(now), build_id))

    def save_many(self, build_id: str, lease_token: str, entries) -> None:
        """Commit related completed records under one lease transaction."""
        encoded = []
        for stage_key, digest, schema_version, payload in entries:
            payload_text = canonical_json(payload)
            encoded.append((stage_key, digest, schema_version, payload_text,
                            hashlib.sha256(payload_text.encode('utf-8')).hexdigest()))
        with self._connect() as conn:
            self._begin(conn)
            now = self._clock()
            row = conn.execute(
                "SELECT lease_token, lease_expires_at, status, owner_id "
                "FROM briefing_builds WHERE build_id = ?", (build_id,)).fetchone()
            if not self._owns_live_lease(row[:3] if row else row, lease_token, now):
                raise LeaseLostError("briefing build lease expired or was superseded")
            owner_id = str(row[3] or '').strip()
            if not owner_id:
                raise LeaseLostError("briefing build has no owner")
            stamp = self._stamp(now)
            for stage_key, digest, schema_version, payload_text, checksum in encoded:
                conn.execute(
                    """INSERT INTO briefing_checkpoints
                       (build_id, stage_key, input_digest, schema_version, payload,
                        checksum, completed_at, owner_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(build_id, stage_key, input_digest, schema_version)
                       DO UPDATE SET payload = excluded.payload,
                                     checksum = excluded.checksum,
                                     completed_at = excluded.completed_at,
                                     owner_id = excluded.owner_id""",
                    (build_id, stage_key, digest, schema_version, payload_text,
                     checksum, stamp, owner_id))
            conn.execute("UPDATE briefing_builds SET updated_at = ? WHERE build_id = ?",
                         (stamp, build_id))

    def finish(self, build_id: str, lease_token: str, terminal_state: str) -> None:
        if terminal_state not in {"completed", "failed", "abandoned"}:
            raise ValueError("invalid terminal state")
        with self._connect() as conn:
            self._begin(conn)
            now = self._clock()
            row = conn.execute(
                "SELECT lease_token, lease_expires_at, status FROM briefing_builds WHERE build_id = ?",
                (build_id,),
            ).fetchone()
            if not self._owns_live_lease(row, lease_token, now):
                raise LeaseLostError("briefing build lease expired or was superseded")
            stamp = self._stamp(now)
            conn.execute(
                """UPDATE briefing_builds SET status = ?, lease_owner = NULL,
                   lease_token = NULL, lease_expires_at = NULL, updated_at = ?,
                   finished_at = ? WHERE build_id = ?""",
                (terminal_state, stamp, stamp, build_id),
            )

    def cleanup_terminal(self, *, older_than_seconds=None, now=None) -> int:
        """Delete old terminal builds and their private checkpoints.

        Active builds and delivery-unknown builds are retained. Foreign-key
        cascade removes checkpoint payloads with each build.
        """
        age = (self.TERMINAL_RETENTION_SECONDS if older_than_seconds is None
               else max(0, int(older_than_seconds)))
        current = now or self._clock()
        cutoff = self._stamp(current - timedelta(seconds=age))
        with self._connect() as conn:
            self._begin(conn)
            cur = conn.execute(
                "DELETE FROM briefing_builds WHERE status IN "
                "('completed','failed','abandoned') AND updated_at < ?",
                (cutoff,))
            return int(cur.rowcount or 0)

    def delete_owner(self, owner_id: str) -> int:
        """Erase all saved private build payloads for an account."""
        with self._connect() as conn:
            self._begin(conn)
            cur = conn.execute(
                "DELETE FROM briefing_builds WHERE owner_id = ?", (owner_id,))
            return int(cur.rowcount or 0)

    def _owns_live_lease(self, row, lease_token: str, now: datetime) -> bool:
        return bool(row and row[2] == "active" and row[0] == lease_token and
                    row[1] and self._parse(row[1]) > now)
