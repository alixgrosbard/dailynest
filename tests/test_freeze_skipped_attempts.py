"""A pre-build the duplicate guard skipped must not spend one of the two
freeze attempts (2026-09-02: ten 7am families burned both on skips)."""
import os
import sqlite3
from tests.neutral_db import connect as neutral_connect
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import first_letter_freeze as flf
from database import Database


def _mk(db, email):
    uid = db.create_user(email, 'g-' + email, 'Test Parent')
    conn = neutral_connect(db)
    conn.execute("UPDATE users SET digest_time = '07:00', timezone = "
                 "'America/New_York' WHERE id = ?", (uid,))
    conn.commit()
    conn.close()
    return db.get_user(uid)


def test_skipped_duplicate_pre_builds_do_not_spend_attempts(tmp_path):
    db = Database(db_path=str(tmp_path / 'f.db'))
    user = _mk(db, 'seven@example.com')
    now = datetime.now(timezone.utc)
    j1 = db.create_digest_job(user['id'], trigger_source='freeze_build')
    db.complete_digest_job(j1, status='skipped_duplicate', error='dup')
    j2 = db.create_digest_job(user['id'], trigger_source='freeze_build')
    db.complete_digest_job(j2, status='skipped_duplicate', error='dup')
    assert flf._freeze_jobs_today(db, user, now) == 0
    j3 = db.create_digest_job(user['id'], trigger_source='freeze_build')
    db.complete_digest_job(j3, status='skipped', error='parked')
    j4 = db.create_digest_job(user['id'], trigger_source='freeze_build')
    db.complete_digest_job(j4, status='failed', error='boom')
    assert flf._freeze_jobs_today(db, user, now) == 2
