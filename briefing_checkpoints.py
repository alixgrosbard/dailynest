"""Durable, lease-owned checkpoints for one briefing build."""

import copy
import hashlib
import json
import os
import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional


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


class Checkpoints:
    """Transactional SQLite store; each method opens a short connection."""

    def __init__(self, db_path: str, *, enabled: Optional[bool] = None,
                 lease_seconds: int = 300,
                 clock: Optional[Callable[[], datetime]] = None):
        self.db_path = Path(db_path)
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

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, timeout=10)

    def claim(self, owner_id: str, slot_key: str, purpose: str, generation: int,
              worker_id: str) -> ClaimResult:
        if not self.enabled:
            return ClaimResult(False, None, None, "disabled")
        if not all(str(v).strip() for v in (owner_id, slot_key, purpose, worker_id)):
            raise ValueError("owner, slot, purpose, and worker are required")

        now = self._clock()
        expires = self._stamp(now + timedelta(seconds=self.lease_seconds))
        token = secrets.token_urlsafe(32)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT build_id, status, lease_expires_at
                   FROM briefing_builds
                   WHERE owner_id = ? AND slot_key = ? AND purpose = ? AND generation = ?""",
                (owner_id, slot_key, purpose, generation),
            ).fetchone()
            if row is None:
                build_id = str(uuid.uuid4())
                stamp = self._stamp(now)
                conn.execute(
                    """INSERT INTO briefing_builds
                       (build_id, owner_id, slot_key, purpose, generation,
                        input_manifest, pipeline_version, status, lease_owner,
                        lease_token, lease_expires_at, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, '{}', '', 'active', ?, ?, ?, ?, ?)""",
                    (build_id, owner_id, slot_key, purpose, generation, worker_id,
                     token, expires, stamp, stamp),
                )
                conn.commit()
                return ClaimResult(True, build_id, token, "acquired")

            build_id, status, lease_expires_at = row
            lease_live = (status == "active" and lease_expires_at and
                          self._parse(lease_expires_at) > now)
            if lease_live or status in {"completed", "abandoned"}:
                conn.commit()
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
            conn.commit()
            return ClaimResult(True, build_id, token, "acquired")
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def renew(self, build_id: str, lease_token: str) -> bool:
        now = self._clock()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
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
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def load(self, build_id: str, stage_key: str, digest: str,
             schema_version: int) -> Optional[Any]:
        conn = self._connect()
        try:
            row = conn.execute(
                """SELECT payload, checksum FROM briefing_checkpoints
                   WHERE build_id = ? AND stage_key = ? AND input_digest = ?
                         AND schema_version = ?""",
                (build_id, stage_key, digest, schema_version),
            ).fetchone()
        finally:
            conn.close()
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
        now = self._clock()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT lease_token, lease_expires_at, status FROM briefing_builds WHERE build_id = ?",
                (build_id,),
            ).fetchone()
            if not self._owns_live_lease(row, lease_token, now):
                raise LeaseLostError("briefing build lease expired or was superseded")
            conn.execute(
                """INSERT INTO briefing_checkpoints
                   (build_id, stage_key, input_digest, schema_version, payload,
                    checksum, completed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(build_id, stage_key, input_digest, schema_version)
                   DO UPDATE SET payload = excluded.payload,
                                 checksum = excluded.checksum,
                                 completed_at = excluded.completed_at""",
                (build_id, stage_key, digest, schema_version, payload_text,
                 checksum, self._stamp(now)),
            )
            conn.execute("UPDATE briefing_builds SET updated_at = ? WHERE build_id = ?",
                         (self._stamp(now), build_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def finish(self, build_id: str, lease_token: str, terminal_state: str) -> None:
        if terminal_state not in {"completed", "failed", "abandoned"}:
            raise ValueError("invalid terminal state")
        now = self._clock()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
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
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _owns_live_lease(self, row, lease_token: str, now: datetime) -> bool:
        return bool(row and row[2] == "active" and row[0] == lease_token and
                    row[1] and self._parse(row[1]) > now)
