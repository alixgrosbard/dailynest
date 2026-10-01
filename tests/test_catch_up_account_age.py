"""You cannot miss a send scheduled before you existed (2026-08-30).

THE FAILURE. The catch-up pass judges "missed" by comparing the latest
DELIVERED job against today's slot. A brand-new account has no delivered
job at all, so a customer who signed up AFTER her own chosen send time
fell straight through to "they missed a digest — catch up" and was mailed
minutes after signup, while her 30-day backfill was still running (and,
that week, while the model vendor behind it was down). Maisie Dority
(signed up 6:52pm, 7:00am slot) and Felicia (10:35pm, 7:00am slot) each
got an empty "Quiet so far. That won't last." as their first-ever
impression of the product — on the weekend school starts.

THE RULE. If today's slot is at-or-before the earliest active member's
users.created_at, nothing was missed and catch-up must not fire. The
6:55pm-signup / 7:00pm-slot recovery (FIRST_DIGEST_ON_SCHEDULE_ENABLED's
reason to exist) has the slot AFTER signup, so the guard stays out of its
way — pinned here too.

Unconditional, unflagged: for any account that existed yesterday the slot
can never predate created_at, so the guard is unreachable outside the
broken population. Fail-open: an unreadable created_at behaves exactly as
before.
"""

import datetime as _dt

import pytest
from tests.neutral_db import session as neutral_session
import pytz

from database import Database


class _CaptureThread:
    dispatched = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._rec = (target, args, kwargs or {})

    def start(self):
        _CaptureThread.dispatched.append(self._rec)


def _safe_tz():
    """A timezone where local time is comfortably mid-day right now, so
    '00:00' slots and small created_at offsets never straddle midnight."""
    for z in ('America/New_York', 'Asia/Tokyo', 'Europe/London'):
        if 2 <= _dt.datetime.now(pytz.timezone(z)).hour <= 21:
            return z
    return 'UTC'


@pytest.fixture
def temp_db(tmp_path):
    return Database(db_path=str(tmp_path / 'catch_up_age.db'))


def _scheduler(temp_db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = temp_db
    return s


def _household(temp_db, monkeypatch, email, gid, created_at_sql=None):
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    uid = temp_db.create_user(email, gid, 'AgeGuard')
    with neutral_session(temp_db) as conn:
        conn.execute(
            "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
            "VALUES (?, ?, ?)", (uid, 'a', 'r'))
    temp_db.update_user(uid, onboarding_complete=1)
    hh_id = temp_db.get_user(uid)['household_id']
    tz = _safe_tz()
    with neutral_session(temp_db) as conn:
        conn.execute(
            "UPDATE households SET digest_time = '00:00', timezone = ? "
            "WHERE id = ?", (tz, hh_id))
        if created_at_sql:
            conn.execute(
                f"UPDATE users SET created_at = {created_at_sql} "
                "WHERE id = ?", (uid,))
    return uid, temp_db.fetch_household(hh_id)


def _run(temp_db, monkeypatch, household):
    _CaptureThread.dispatched = []
    import scheduler as sched_mod
    monkeypatch.setattr(sched_mod.threading, 'Thread', _CaptureThread)
    _scheduler(temp_db)._catch_up_missed_household_digests([household])
    return _CaptureThread.dispatched


def test_signup_after_todays_slot_gets_no_instant_catch_up(
        temp_db, monkeypatch):
    """The Maisie/Felicia shape: account created now, slot at 00:00 today
    (i.e. before the account existed), no jobs at all. Old behavior fired
    a catch-up minutes after signup; the guard must swallow it."""
    uid, hh = _household(temp_db, monkeypatch, 'maisie@example.com', 'g-mai')

    assert _run(temp_db, monkeypatch, hh) == []
    assert temp_db.get_latest_digest_job(uid) is None, (
        'no catch_up job row may be minted for a slot that predates the '
        'account')


def test_established_account_still_catches_up(temp_db, monkeypatch):
    """An account older than today's slot with nothing delivered really
    did miss it — the guard must not eat the true catch-up."""
    uid, hh = _household(temp_db, monkeypatch, 'old@example.com', 'g-old',
                         created_at_sql="datetime('now', '-2 days')")

    dispatched = _run(temp_db, monkeypatch, hh)
    assert len(dispatched) == 1
    job = temp_db.get_latest_digest_job(uid)
    assert job['trigger_source'] == 'catch_up'


def test_slot_after_signup_same_day_still_catches_up(temp_db, monkeypatch):
    """The 6:55pm-signup / 7:00pm-slot recovery: signup BEFORE the slot,
    slot now passed, backfill done but nothing delivered. This is the case
    FIRST_DIGEST_ON_SCHEDULE_ENABLED protects; the guard must not fire."""
    monkeypatch.setenv('FIRST_DIGEST_ON_SCHEDULE_ENABLED', '1')
    uid, hh = _household(temp_db, monkeypatch, 'evening@example.com', 'g-eve',
                         created_at_sql="datetime('now', '-3 hours')")
    # Slot minted after signup and already passed: one minute ago, local.
    tz = pytz.timezone(hh.get('timezone') or 'UTC')
    slot = (_dt.datetime.now(tz) - _dt.timedelta(minutes=1)).strftime('%H:%M')
    with neutral_session(temp_db) as conn:
        conn.execute("UPDATE households SET digest_time = ? WHERE id = ?",
                     (slot, hh['id']))
    hh = temp_db.fetch_household(hh['id'])
    # Completed backfill on record — a non-sending job, so under the flag
    # the delivered-check must look past it and catch up.
    jid = temp_db.create_digest_job(uid, trigger_source='initial_scan')
    with neutral_session(temp_db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET status = 'success', completed_at = "
            "CURRENT_TIMESTAMP WHERE id = ?", (jid,))

    dispatched = _run(temp_db, monkeypatch, hh)
    assert len(dispatched) == 1, (
        'signup-before-slot is a real miss; the age guard must not eat it')


def test_unreadable_created_at_fails_open(temp_db, monkeypatch):
    """A created_at the guard cannot parse behaves exactly as before the
    guard existed (catch-up fires) rather than silently withholding."""
    # SQLite will store any text; a Postgres TIMESTAMP column cannot hold
    # "not-a-timestamp", so the unreadable state there is a missing value.
    # The guard must fail open on both.
    unreadable = ("NULL" if type(temp_db).__name__ == 'PostgresDatabase'
                  else "'not-a-timestamp'")
    uid, hh = _household(temp_db, monkeypatch, 'weird@example.com', 'g-wrd',
                         created_at_sql=unreadable)

    dispatched = _run(temp_db, monkeypatch, hh)
    assert len(dispatched) == 1


def test_failed_latest_job_does_not_catch_up_when_letter_already_sent(
        temp_db, monkeypatch):
    """Blair 2026-08-31: a letter went out, then a later failed catch-up
    job became the latest row. Catch-up used to treat that as a miss and
    mail a second copy. digest_history today is the stop."""
    uid, hh = _household(temp_db, monkeypatch, 'blair@example.com', 'g-blair',
                         created_at_sql="datetime('now', '-2 days')")
    tz = pytz.timezone(hh.get('timezone') or 'UTC')
    now = _dt.datetime.now(tz)
    with neutral_session(temp_db) as conn:
        conn.execute(
            "INSERT INTO digest_history (user_id, sent_at, subject) "
            "VALUES (?, ?, ?)",
            (uid, now.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S'),
             'Today: Yellowstone'))
    jid = temp_db.create_digest_job(uid, trigger_source='catch_up')
    with neutral_session(temp_db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET status = 'failed', error = 'orphan' "
            "WHERE id = ?", (jid,))

    assert _run(temp_db, monkeypatch, hh) == []
    latest = temp_db.get_latest_digest_job(uid)
    assert latest['id'] == jid
    assert latest['status'] == 'failed'


def test_failed_latest_job_still_catches_up_when_no_letter(
        temp_db, monkeypatch):
    """A real miss: latest job failed and nothing in digest_history today."""
    uid, hh = _household(temp_db, monkeypatch, 'miss@example.com', 'g-miss',
                         created_at_sql="datetime('now', '-2 days')")
    jid = temp_db.create_digest_job(uid, trigger_source='catch_up')
    with neutral_session(temp_db) as conn:
        conn.execute(
            "UPDATE digest_jobs SET status = 'failed', error = 'orphan' "
            "WHERE id = ?", (jid,))

    dispatched = _run(temp_db, monkeypatch, hh)
    assert len(dispatched) == 1
    latest = temp_db.get_latest_digest_job(uid)
    assert latest['trigger_source'] == 'catch_up'
    assert latest['id'] != jid


def test_catch_up_asks_has_letter_today():
    """The Blair/Jkorver restack is closed at the one catch-up site, with
    the same has_letter_today recovery already uses."""
    src = open('scheduler.py', encoding='utf-8').read()
    body = src.split('def _catch_up_missed_household_digests', 1)[1]
    body = body.split('\n    def ', 1)[0]
    assert 'has_letter_today' in body
