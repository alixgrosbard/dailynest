"""A freeze build gets the same headroom as every other first-send job.

Found 2026-08-31 on Patricia Ryfa's first letter, minutes after the freeze
finally reached her.

WHAT HAPPENED. Her freeze build started 07:04:02 UTC and was marked

    Killed during deploy after 25 minutes; auto-retry spawned

at 07:34. No deploy happened anywhere near it -- the last one was 04:44. The
message is just what `expire_stale_digest_jobs` writes when a job passes its
staleness threshold, and `freeze_build` was getting the 25-minute default.

WHY THAT CANNOT WORK. A freeze build runs the IDENTICAL first-send pipeline as
the five triggers already on SLOW_TRIGGERS, including the one-per-life May 1
deep look-back that `ONESHOT_FIRST_LETTER_MAY1` turns on for a family's first
letter. The list's own comment says why those five got 90 minutes: "May 1 /
120-day-floor backfill is longer than the old 30-day scan; 30 minutes was
killing still-running jobs." `freeze_build` shipped 2026-08-30, one day after
that comment was last touched, and was never added.

So the freeze could never finish a first letter. It would be killed at 25
minutes, retried, killed again, spend both attempts, and the slot would render
the letter fresh at send time -- the precise outcome the freeze exists to
prevent ("no more render-time surprises -- build the digest, review it, and
send THAT ONE").

A longer threshold is also the safer direction, for the reason the
connect_attach note in that docstring already gives: retrying a job that is
still genuinely running is how you get two letters. For a freeze build that
would mean two parked holds for the same morning.
"""
import inspect

import pytest
from tests.neutral_db import session as neutral_session

import database
from database import STALE_DIGEST_JOB_MINUTES, Database


def _slow_triggers():
    """The one shared tuple both backends import (2026-09-02)."""
    return tuple(database.SLOW_DIGEST_JOB_TRIGGERS)


def test_freeze_build_is_a_slow_trigger():
    assert 'freeze_build' in _slow_triggers()


def test_the_original_five_are_still_there():
    slow = _slow_triggers()
    for trigger in ('initial_scan', 'billing_success', 'onboarding',
                    'connect_attach', 'onboarding_no_card'):
        assert trigger in slow


def test_ordinary_daily_sends_are_not_slow():
    """A scheduled letter that hangs must still be caught quickly -- the
    25-minute default is what stops a wedged morning going unnoticed."""
    slow = _slow_triggers()
    for trigger in ('scheduled', 'catch_up', 'manual', 'admin', 'direct'):
        assert trigger not in slow


def test_the_slow_threshold_is_longer_than_the_default():
    src = inspect.getsource(Database.expire_stale_digest_jobs)
    assert 'slow_age_minutes = 90' in src
    assert STALE_DIGEST_JOB_MINUTES == 40


@pytest.mark.parametrize("minutes_ago,should_expire", [
    (30, False),   # past the 25-minute default, inside the slow window
    (60, False),
    (95, True),    # genuinely stuck
])
def test_a_freeze_build_survives_past_the_default_cutoff(
        tmp_path, minutes_ago, should_expire):
    db = Database(db_path=str(tmp_path / "slow.db"))
    uid = db.create_user("mimi@example.com", "g-mimi", "Mimi")
    with neutral_session(db) as _c:
        for _days in (30, 15):
            _c.execute(
                "INSERT INTO digest_history (user_id, email_count, "
                "items_extracted, digest_content, sent_at) "
                f"VALUES (?, 1, 1, 'x', datetime('now', '-{_days} days'))",
                (uid,))
    job = db.create_digest_job(uid, trigger_source='freeze_build')
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET created_at = "
            "datetime('now', ?) WHERE id = ?",
            ('-%d minutes' % minutes_ago, job))
    expired = db.expire_stale_digest_jobs() or []
    touched = [e for e in expired if e.get('original_job_id') == job]
    assert bool(touched) is should_expire
    row = db.get_digest_job(job) or {}
    assert (row.get('status') != 'running') is should_expire


def test_a_scheduled_job_is_still_expired_at_the_default(tmp_path):
    """The counterpart: this change must not have widened the window for
    ordinary sends."""
    db = Database(db_path=str(tmp_path / "fast.db"))
    uid = db.create_user("mom@example.com", "g-mom", "Mom")
    with neutral_session(db) as _c:
        for _days in (30, 15):
            _c.execute(
                "INSERT INTO digest_history (user_id, email_count, "
                "items_extracted, digest_content, sent_at) "
                f"VALUES (?, 1, 1, 'x', datetime('now', '-{_days} days'))",
                (uid,))
    job = db.create_digest_job(uid, trigger_source='scheduled')
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET created_at = "
            "datetime('now', '-50 minutes') WHERE id = ?", (job,))
    db.expire_stale_digest_jobs()
    assert (db.get_digest_job(job) or {}).get('status') != 'running'
