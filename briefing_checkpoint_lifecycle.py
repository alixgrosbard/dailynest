"""Bind durable checkpoint leases to existing digest job attempts."""

import sqlite3
import threading
from datetime import datetime, timedelta, timezone

from briefing_checkpoints import CheckpointContext, Checkpoints, ClaimResult


PIPELINE_VERSION = "briefing-pipeline-v1"
LEASE_SECONDS = 4 * 60 * 60


def context_for_claim(db, claim, *, lease_seconds=LEASE_SECONDS):
    """Return a stage helper only for the worker that acquired the build."""
    if not claim.acquired or not claim.build_id or not claim.lease_token:
        return None
    return CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=lease_seconds),
        claim.build_id, claim.lease_token)


def _slot_instant(user, trigger_source, now):
    import pytz
    import digest_recovery

    now = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    try:
        tz = pytz.timezone((user or {}).get("timezone") or "America/New_York")
    except Exception:
        tz = pytz.timezone("America/New_York")
    local_now = now.astimezone(tz)
    candidates = []
    for day_offset in (-1, 0, 1):
        day = (local_now + timedelta(days=day_offset)).date()
        for hour, minute in digest_recovery.slot_times(user):
            candidates.append(tz.localize(datetime(day.year, day.month, day.day,
                                                   hour, minute)))
    candidates.sort()
    if trigger_source == "freeze_build":
        slot = next((value for value in candidates if value > local_now), None)
    else:
        grace = timedelta(minutes=digest_recovery.SLOT_GRACE_MINUTES)
        eligible = [value for value in candidates if value - grace <= local_now]
        slot = eligible[-1] if eligible else None
    if slot is None:
        raise RuntimeError("could not resolve digest checkpoint slot")
    return slot.astimezone(timezone.utc)


def _heartbeat(db_path, job_id, build_id, lease_token, lease_seconds):
    interval = max(1.0, min(60.0, lease_seconds / 3.0))
    while True:
        threading.Event().wait(interval)
        try:
            conn = sqlite3.connect(db_path, timeout=10)
            try:
                row = conn.execute(
                    "SELECT status, checkpoint_build_id, checkpoint_lease_token "
                    "FROM digest_jobs WHERE id = ?", (job_id,)).fetchone()
            finally:
                conn.close()
            if not row or row != ("running", build_id, lease_token):
                return
            if not Checkpoints(db_path, enabled=True,
                               lease_seconds=lease_seconds).renew(build_id, lease_token):
                return
        except Exception as exc:
            print(f"[briefing-checkpoint] lease renewal stopped: {exc}")
            return


def begin_digest_checkpoint(db, user, job_id, trigger_source, *, now=None,
                            input_manifest=None, pipeline_version=PIPELINE_VERSION,
                            generation=1, enabled=None, start_heartbeat=True,
                            lease_seconds=LEASE_SECONDS) -> ClaimResult:
    """Claim the family/slot build and bind the winning lease to this job."""
    store = Checkpoints(str(db.db_path), enabled=enabled,
                        lease_seconds=lease_seconds)
    if not store.enabled:
        return ClaimResult(False, None, None, "disabled")
    now = now or datetime.now(timezone.utc)
    owner_id = (user or {}).get("household_id") or (user or {}).get("id")
    slot = _slot_instant(user, trigger_source, now)
    purpose = "daily"
    manifest = input_manifest if input_manifest is not None else {
        "owner_id": owner_id,
        "slot_at": slot.astimezone(timezone.utc).isoformat(),
        "purpose": purpose,
        "generation": generation,
    }
    result = store.claim(
        owner_id, slot, purpose, generation, str(job_id),
        input_manifest=manifest, pipeline_version=pipeline_version)
    if result.acquired:
        db.attach_digest_job_checkpoint(job_id, result.build_id, result.lease_token)
        if start_heartbeat:
            threading.Thread(
                target=_heartbeat,
                args=(str(db.db_path), str(job_id), result.build_id,
                      result.lease_token, lease_seconds),
                daemon=True,
            ).start()
    return result
