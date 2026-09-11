from datetime import datetime, timedelta, timezone

from briefing_checkpoint_lifecycle import begin_digest_checkpoint
from briefing_checkpoints import Checkpoints
from database import Database


def family(db):
    user_id = db.create_user("parent@example.com", "google-parent")
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET timezone = ?, digest_time = ? WHERE id = ?",
            ("America/New_York", "07:00", user_id),
        )
    return db.get_user(user_id)


def test_advance_and_scheduled_retry_share_one_build(tmp_path):
    db = Database(str(tmp_path / "lifecycle.db"))
    user = family(db)
    advance_job = db.create_digest_job(user["id"], trigger_source="freeze_build")
    with db._connection() as conn:
        conn.execute("UPDATE digest_jobs SET created_at = ? WHERE id = ?",
                     ("2026-09-11 06:00:00", advance_job))
    advance = begin_digest_checkpoint(
        db, user, advance_job, "freeze_build",
        now=datetime(2026, 9, 11, 6, 1, tzinfo=timezone.utc),
        enabled=True, start_heartbeat=False)
    scheduled_job = db.create_digest_job(user["id"], trigger_source="scheduled")
    scheduled = begin_digest_checkpoint(
        db, user, scheduled_job, "scheduled",
        now=datetime(2026, 9, 11, 11, 0, tzinfo=timezone.utc),
        enabled=True, start_heartbeat=False)

    assert advance.acquired
    assert not scheduled.acquired
    assert scheduled.build_id == advance.build_id


def test_live_checkpoint_lease_blocks_elapsed_time_watchdog(tmp_path):
    db = Database(str(tmp_path / "watchdog.db"))
    user = family(db)
    job_id = db.create_digest_job(user["id"], trigger_source="scheduled")
    lease = begin_digest_checkpoint(
        db, user, job_id, "scheduled", enabled=True, start_heartbeat=False)
    assert lease.acquired
    with db._connection() as conn:
        old = (datetime.now(timezone.utc) - timedelta(hours=4)).strftime(
            "%Y-%m-%d %H:%M:%S")
        conn.execute("UPDATE digest_jobs SET created_at = ? WHERE id = ?", (old, job_id))

    assert db.expire_stale_digest_jobs(max_age_minutes=1) == []
    assert db.get_digest_job(job_id)["status"] == "running"


def test_completing_digest_job_finishes_attached_build(tmp_path):
    db = Database(str(tmp_path / "finish.db"))
    user = family(db)
    job_id = db.create_digest_job(user["id"], trigger_source="scheduled")
    lease = begin_digest_checkpoint(
        db, user, job_id, "scheduled", enabled=True, start_heartbeat=False)
    assert lease.acquired

    db.complete_digest_job(job_id, status="success")

    with db._connection() as conn:
        status = conn.execute(
            "SELECT status FROM briefing_builds WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0]
    assert status == "completed"


def test_digest_job_can_renew_its_attached_lease(tmp_path):
    db = Database(str(tmp_path / "renew.db"))
    user = family(db)
    job_id = db.create_digest_job(user["id"], trigger_source="scheduled")
    lease = begin_digest_checkpoint(
        db, user, job_id, "scheduled", enabled=True, start_heartbeat=False,
        lease_seconds=30)
    with db._connection() as conn:
        before = conn.execute(
            "SELECT lease_expires_at FROM briefing_builds WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0]

    assert db.renew_digest_job_checkpoint(job_id)
    with db._connection() as conn:
        after = conn.execute(
            "SELECT lease_expires_at FROM briefing_builds WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0]
    assert after > before
