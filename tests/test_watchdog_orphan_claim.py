"""The watchdog must not mail a family a letter they already got.

Lauren (lcfreeman@gmail.com) got THREE copies of the same briefing on
2026-08-31 — 13:24, 13:51 and 14:18 UTC. The third came from here.

Timeline of the third copy: the catch-up job started 13:28:26 and handed
her letter to Resend at 13:51:38, 23 minutes in. At 13:53:32 the watchdog
declared that same job an orphan and spawned a retry, which mailed her
again at 14:18. Two numbers were on the wrong side of how long a letter
actually takes:

  * `success_check_window_min = 15` — the "did this job already send?"
    check only looked 15 minutes past the job's start, so a send at
    minute 23 was invisible to it. Now there is no upper bound: the
    question is "has this family had a letter since this job began."

  * The orphan cutoff was 25 minutes. Measured that morning (job start ->
    "Email sent to"): 5.7, 6.7, 10.3, 10.9, 11.2, 11.5, 23.0, 24.0, 24.1
    minutes. The tail sat ON the cutoff. Now 40.

Separately, the same morning three jobs were each claimed FOUR times
inside 100ms — two sweeps run against this table (in-process every 5 min,
cron every 10) and the unconditional UPDATE let every overlapping sweep
queue its own retry for the same job. Every transition is now an atomic
claim.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database, STALE_DIGEST_JOB_MINUTES
import job_liveness


@pytest.fixture(autouse=True)
def _clean_liveness_registry():
    job_liveness._reset_for_tests()
    yield
    job_liveness._reset_for_tests()


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'wd.db'))


def _new_family(db, email='lcfreeman@gmail.com'):
    uid = 'u-' + email.split('@')[0]
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, google_id, email, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, 'g-' + uid, email))
    return uid


def _user(db, email='lcfreeman@gmail.com'):
    """An ESTABLISHED family (Lauren, Becky): two letters delivered weeks
    ago, so the ordinary watchdog patience applies. A family inside their
    first two letters gets FIRST_LETTERS_JOB_MINUTES instead (2026-09-02,
    Kristin) — those tests use _new_family."""
    uid = _new_family(db, email)
    _log_send(db, uid, 60 * 24 * 30)
    _log_send(db, uid, 60 * 24 * 15)
    return uid


def _age_job(db, job_id, minutes):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes)
            ).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute("UPDATE digest_jobs SET created_at = ? WHERE id = ?",
                     (when, job_id))
    return when


def _log_send(db, user_id, minutes_ago):
    when = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
            ).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_history (user_id, email_count, "
            "items_extracted, digest_content, sent_at) VALUES (?, 1, 1, ?, ?)",
            (user_id, '<html>x</html>', when))


def _status(db, job_id):
    with db._connection() as conn:
        row = conn.execute("SELECT status FROM digest_jobs WHERE id = ?",
                           (job_id,)).fetchone()
    return row[0] if row else None


# ------------------------------------------------------ Lauren's third copy

def test_a_letter_sent_at_minute_23_is_not_retried(db):
    """THE ANCHOR. The old 15-minute success window could not see a send
    that happened 23 minutes into the job, so it retried and mailed a
    second copy."""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='catch_up')
    _age_job(db, job, 45)              # older than the 40-minute cutoff
    _log_send(db, uid, 22)             # letter went out 23 min into the job

    retries = db.expire_stale_digest_jobs()

    assert retries == [], 'a family who already got the letter was retried'
    assert _status(db, job) == 'success'


def test_a_job_that_truly_never_sent_still_retries(db):
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 45)

    retries = db.expire_stale_digest_jobs()

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == job
    assert _status(db, job) == 'failed'


def test_a_send_before_the_job_started_does_not_resolve_it(db):
    """Yesterday's letter is not evidence that today's job delivered."""
    uid = _user(db)
    _log_send(db, uid, 600)            # 10 hours ago
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 45)

    retries = db.expire_stale_digest_jobs()

    assert len(retries) == 1
    assert _status(db, job) == 'failed'


# ------------------------------------------------------- the 25-minute edge

def test_a_live_letter_at_the_old_cutoff_is_left_alone(db):
    """A 2.0 letter routinely runs 24-25 minutes. At the old threshold it
    was killed and retried while still writing — two live jobs, and the
    duplicate that follows."""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 26)

    retries = db.expire_stale_digest_jobs()

    assert retries == []
    assert _status(db, job) == 'running'
    assert STALE_DIGEST_JOB_MINUTES == 40


# --------------------------------------------------- concurrent sweep claim

def test_a_later_sweep_does_not_requeue_a_claimed_job(db):
    """Idempotency across ticks. (This passes without the fix too — the
    second sweep's SELECT no longer sees the row. The race that actually
    bit us is the one below, where both sweeps read 'running' first.)"""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 45)

    first = db.expire_stale_digest_jobs()
    second = db.expire_stale_digest_jobs()

    assert len(first) == 1
    assert second == []


def test_two_sweeps_that_both_read_running_claim_it_once(db):
    """THE RACE, at the level it happens. Two sweeps overlap (in-process
    every 5 min, cron every 10), both SELECT the job while it is still
    'running', and both then try to move it. On 2026-08-31 three jobs
    were each marked orphan FOUR times inside 100ms, and every one of
    those queued its own retry letter.

    Exercised directly against the claim, because a sequential pair of
    sweeps cannot reproduce it: by the time the second one SELECTs, the
    row is already out of 'running'."""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 45)

    claim = ("UPDATE digest_jobs SET status = 'failed', error = 'x', "
             "completed_at = ? WHERE id = ? AND status = 'running'")
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

    with db._connection() as conn:
        won = conn.execute(claim, (now, job)).rowcount
    with db._connection() as conn:
        lost = conn.execute(claim, (now, job)).rowcount

    assert won == 1, 'the first sweep must claim the job'
    assert lost == 0, (
        'a second sweep claimed the same job — that is one duplicate '
        'letter per overlapping sweep')


def test_the_claim_is_conditional_in_both_backends():
    """Measurement-parity: SQLite and the dark Postgres twin must both
    refuse to act on a job another sweep already moved out of 'running'."""
    for path in ('database.py', 'database_pg.py'):
        text = open(path, encoding='utf-8').read()
        body = text.split('def expire_stale_digest_jobs', 1)[1]
        body = body.split('\n    def ', 1)[0]
        transitions = body.count('UPDATE digest_jobs SET status =')
        claims = (body.count("WHERE id = ? AND status = 'running'")
                  + body.count("WHERE id = %s AND status = 'running'"))
        assert transitions > 0, f'{path}: watchdog has no state transitions'
        assert claims == transitions, (
            f"{path}: every state transition in the watchdog must carry "
            f"the atomic claim ({claims} claims for {transitions} transitions)")
        assert 'success_check_window_min' not in body, (
            f"{path}: the fixed success-check window is the defect")
        assert 'newer letter is already being written' in body, (
            f"{path}: a live gather must block a retry of a dead row")
        assert 'ORDER BY dj.created_at DESC' in body, (
            f"{path}: stale jobs must be newest-first so a dead retry "
            f"cannot look live to an older original")
        assert body.count('created_at < datetime') + body.count(
            "created_at < (NOW() AT TIME ZONE 'UTC')") >= 4, (
            f"{path}: a 'live' sibling must use the same freshness window "
            f"as the stale fetch, not any newer running row")


def test_neither_backend_bounds_the_success_check():
    """The upper bound is what hid a real send from the watchdog."""
    for path in ('database.py', 'database_pg.py'):
        text = open(path, encoding='utf-8').read()
        body = text.split('def expire_stale_digest_jobs', 1)[1]
        body = body.split('\n    def ', 1)[0]
        assert 'FROM digest_history' in body
        assert "+{} minutes" not in body
        assert "INTERVAL '{} minutes'" not in body


def test_a_dead_row_is_not_retried_while_a_newer_gather_is_live(db):
    """Becky 2026-08-31: watchdog retried a pre-restart job while the
    live gather on the new box was still reading camp links."""
    uid = _user(db, 'beckykatzdavis@gmail.com')
    dead = db.create_digest_job(uid, trigger_source='admin')
    live = db.create_digest_job(uid, trigger_source='admin')
    _age_job(db, dead, 45)
    _age_job(db, live, 5)

    retries = db.expire_stale_digest_jobs()
    assert retries == []
    assert _status(db, dead) == 'failed'
    assert _status(db, live) == 'running'


def test_a_stale_retry_does_not_count_as_a_live_gather(db):
    """A dead retry this sweep is about to give up is not a live letter.
    Treating it as one left the original with no respawn."""
    uid = _user(db, 'allison.hamilton33@gmail.com')
    original = db.create_digest_job(uid, trigger_source='catch_up')
    retry = db.create_digest_job(
        uid, trigger_source='catch_up', retry_count=1, parent_job_id=original)
    _age_job(db, original, 50)
    _age_job(db, retry, 45)

    retries = db.expire_stale_digest_jobs()
    assert len(retries) == 1
    assert retries[0]['original_job_id'] == original
    assert _status(db, original) == 'failed'
    assert _status(db, retry) == 'failed'


def test_watchdog_spawn_checks_for_a_live_job():
    """The spawn loop must refuse a retry when a live gather is already
    running — expire_stale is not the only caller that can start a thread."""
    text = open('web_server.py', encoding='utf-8').read()
    body = text.split('def run_watchdog_sweep', 1)[1]
    body = body.split('\n    def ', 1)[0] if '\n    def ' in body else body.split('\n@app.route', 1)[0]
    assert 'has_running_digest_job' in body


# ------------------------------------------ Kristin's first letter (2026-09-02)

def test_a_first_letter_is_left_running_for_three_hours(db):
    """A family inside their first two letters: a plain `scheduled` job
    100 minutes in is NOT an orphan. Kristin's took 115."""
    uid = _new_family(db, 'krissi85de@gmail.com')
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 100)
    retries = db.expire_stale_digest_jobs()
    assert retries == []
    assert _status(db, job) == 'running'


def test_a_first_letter_dead_for_four_hours_is_still_retried(db):
    uid = _new_family(db, 'krissi85de@gmail.com')
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 200)
    retries = db.expire_stale_digest_jobs()
    assert [r['user_id'] for r in retries] == [uid]
    assert _status(db, job) == 'failed'


def test_an_established_family_keeps_the_ordinary_patience(db):
    """Two letters already delivered (long before this job): the 40-minute
    rule applies as before."""
    uid = _user(db, 'lcfreeman@gmail.com')
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 100)
    retries = db.expire_stale_digest_jobs()
    assert [r['user_id'] for r in retries] == [uid]


def test_first_letter_patience_is_in_both_backends():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('database.py', 'database_pg.py'):
        src = open(os.path.join(root, name)).read()
        assert '_inside_first_letters(cursor, user_id' in src, name
        assert 'FIRST_LETTERS_JOB_MINUTES' in src, name


def test_a_first_letter_that_already_sent_still_resolves(db):
    """The success check runs BEFORE the first-letters patience, so a
    new family's job that mailed at minute 50 is marked success, not
    left running for three hours."""
    uid = _new_family(db, 'krissi85de@gmail.com')
    job = db.create_digest_job(uid, trigger_source='scheduled')
    _age_job(db, job, 100)
    _log_send(db, uid, 50)
    retries = db.expire_stale_digest_jobs()
    assert retries == []
    assert _status(db, job) == 'success'


# ---------------------------------- Maisie's freeze build (2026-09-13)

def test_a_registered_live_build_is_left_running(db):
    """Maisie's freeze build: 95 minutes in, still genuinely working on
    this worker. The watchdog must not retry it."""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='freeze_build')
    _age_job(db, job, 95)
    job_liveness.mark_running(job, uid)

    retries = db.expire_stale_digest_jobs()

    assert retries == []
    assert _status(db, job) == 'running'


def test_an_unregistered_job_still_orphans_as_before(db):
    """A restart empties the registry. The exact same age, with nothing
    registered, must be retried exactly as it was before this change."""
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='freeze_build')
    _age_job(db, job, 95)
    # Deliberately NOT registered -- simulates a worker restart.

    retries = db.expire_stale_digest_jobs()

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == job
    assert _status(db, job) == 'failed'


def test_a_registered_job_past_the_ceiling_is_treated_as_hung(db, monkeypatch):
    """Registered does not mean immortal. Past liveness_max_minutes the
    job is treated as hung and the normal age-based path runs."""
    monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '60')
    uid = _user(db)
    job = db.create_digest_job(uid, trigger_source='freeze_build')
    _age_job(db, job, 95)
    job_liveness.mark_running(job, uid)
    # Backdate the registration itself, so the ceiling check sees a
    # thread that has genuinely been "running" 95 minutes, not one
    # registered a moment ago.
    job_liveness._running[job]['started_at'] -= timedelta(minutes=95)

    retries = db.expire_stale_digest_jobs()

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == job
    assert _status(db, job) == 'failed'


def test_job_liveness_check_is_in_both_backends():
    """Measurement-parity: both backends must call the same predicate,
    never re-implement it."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('database.py', 'database_pg.py'):
        src = open(os.path.join(root, name)).read()
        assert '_job_liveness.watchdog_leaves_running(job_id)' in src, name
