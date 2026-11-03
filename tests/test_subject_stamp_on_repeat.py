"""Stamp-only-on-repeat subject threading (founder decision 2026-07-17).

The per-day date stamp ("· Jul 17") existed because the old constant
subjects ("Today from DailyNest") made Gmail collapse every digest into one
thread. Voiced subjects are usually unique, and the unconditional stamp read
as part of the sentence ("…Superhero Day on Thursday · Jul 17" for a July 30
event). Now the stamp is appended ONLY when the base subject exactly matches
one sent in the last 7 days. SUBJECT_STAMP_ALWAYS restores unconditional
stamping; a missing db/user context or a read error falls open to stamping.
"""
import datetime
import os
import shutil
import sys
import tempfile

import pytest
from tests.neutral_db import session as neutral_session
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database
from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _ds(db=None, user_id=None, now=datetime.datetime(2026, 7, 17, 7, 0)):
    ds = DigestSender.__new__(DigestSender)
    ds.db = db
    ds.user_id = user_id
    ds._v2_local_now_cache = NY.localize(now)
    return ds


def _db_user(tmp):
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return db, uid


def _clear_flag(monkeypatch):
    monkeypatch.delenv('SUBJECT_STAMP_ALWAYS', raising=False)


# ---------------------------------------------------------------- db layer

def test_log_digest_stores_subject_and_getter_returns_it(tmp):
    db, uid = _db_user(tmp)
    db.log_digest(1, 1, '<html>x</html>', user_id=uid,
                  subject='Jack has Spirit Day on Friday')
    assert db.get_recent_digest_subjects(uid) == [
        'Jack has Spirit Day on Friday']


def test_log_digest_without_subject_stays_null_and_is_skipped(tmp):
    db, uid = _db_user(tmp)
    db.log_digest(1, 1, '<html>x</html>', user_id=uid)  # legacy caller shape
    assert db.get_recent_digest_subjects(uid) == []


def test_recent_subjects_respects_the_window(tmp):
    db, uid = _db_user(tmp)
    db.log_digest(1, 1, '<html>x</html>', user_id=uid, subject='Old subject')
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_history SET sent_at = datetime('now', '-9 days') "
            "WHERE user_id = ?", (uid,))
        conn.commit()
    assert db.get_recent_digest_subjects(uid, days=7) == []


def test_recent_subjects_fail_soft_on_bad_user():
    db = Database.__new__(Database)  # no _connection set up
    assert db.get_recent_digest_subjects(None) == []


# ------------------------------------------------------------ stamp logic

def test_unique_subject_gets_no_stamp(tmp, monkeypatch):
    _clear_flag(monkeypatch)
    db, uid = _db_user(tmp)
    db.log_digest(1, 1, 'x', user_id=uid,
                  subject='All clear today. Next up: Pool Party Sunday, Jul 26')
    ds = _ds(db, uid)
    s = ds._thread_unique_subject(
        'Jack & Lucie have Superhero Day on Thursday, Jul 30')
    assert s == 'Jack & Lucie have Superhero Day on Thursday, Jul 30'


def test_repeat_subject_gets_stamped(tmp, monkeypatch):
    _clear_flag(monkeypatch)
    db, uid = _db_user(tmp)
    quiet = 'All clear today. Next up: Pool Party Sunday, Jul 26'
    db.log_digest(1, 1, 'x', user_id=uid, subject=quiet)
    ds = _ds(db, uid)
    assert ds._thread_unique_subject(quiet) == f'{quiet} · Jul 17'


def test_repeat_beyond_window_not_stamped(tmp, monkeypatch):
    _clear_flag(monkeypatch)
    db, uid = _db_user(tmp)
    quiet = 'DailyNest: Quiet day.'
    db.log_digest(1, 1, 'x', user_id=uid, subject=quiet)
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_history SET sent_at = datetime('now', '-9 days') "
            "WHERE user_id = ?", (uid,))
        conn.commit()
    ds = _ds(db, uid)
    assert ds._thread_unique_subject(quiet) == quiet


def test_no_db_context_falls_open_to_stamping(monkeypatch):
    _clear_flag(monkeypatch)
    ds = _ds(db=None, user_id=None)
    assert ds._thread_unique_subject('Quiet day.') == 'Quiet day. · Jul 17'


def test_kill_switch_restores_unconditional_stamp(tmp, monkeypatch):
    monkeypatch.setenv('SUBJECT_STAMP_ALWAYS', '1')
    db, uid = _db_user(tmp)
    ds = _ds(db, uid)
    s = ds._thread_unique_subject('A subject never sent before')
    assert s == 'A subject never sent before · Jul 17'


def test_never_double_stamps(tmp, monkeypatch):
    monkeypatch.setenv('SUBJECT_STAMP_ALWAYS', '1')
    ds = _ds()
    assert ds._thread_unique_subject('Quiet day. · Jul 17') == 'Quiet day. · Jul 17'
