"""DUPLICATE_SEND_GUARD (unset = ON) — no family gets the same letter twice.

Four families got their morning letter twice on 2026-08-24: the watchdog
declared slow-but-alive Grok jobs orphans, spawned retries, and BOTH the
original and the retry finished and emailed. Right before an automated
send (scheduled / catch_up, which watchdog retries inherit), the guard
re-reads digest_history: a letter in the last 6 hours means this send is
a duplicate and is skipped, with the job marked 'skipped_duplicate'.
Manual and direct sends are deliberate and never skipped. Fail-open.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main


def _iso(minutes_ago):
    return (datetime.utcnow()
            - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%d %H:%M:%S')


class FakeDB:
    def __init__(self, trigger='scheduled', last=None):
        self.trigger = trigger
        self.last = last
        self.completed = []

    def get_digest_job(self, job_id):
        return {'id': job_id, 'trigger_source': self.trigger}

    def get_last_digest_sent_at(self, user_id):
        return self.last

    def complete_digest_job(self, job_id, status='success', error=None):
        self.completed.append((job_id, status, error))


class ExplodingDB(FakeDB):
    def get_last_digest_sent_at(self, user_id):
        raise RuntimeError('db down')


def test_retry_after_a_sent_letter_is_skipped(monkeypatch):
    """Betty's shape: original sent 13 minutes before the retry reached
    its own send point."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='scheduled', last=_iso(13))
    assert main._already_sent_recently(db, 'u1', 'job-retry', 'b@x.com') is True
    assert db.completed == [('job-retry', 'skipped_duplicate',
                             f'duplicate send guard: last letter sent {db.last}')]


def test_catch_up_duplicate_is_skipped(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='catch_up', last=_iso(5))
    assert main._already_sent_recently(db, 'u1', 'j2') is True


def test_yesterdays_letter_does_not_block_todays(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='scheduled', last=_iso(23 * 60))
    assert main._already_sent_recently(db, 'u1', 'j3') is False
    assert db.completed == []


def test_manual_and_direct_sends_always_go(monkeypatch):
    """An admin re-send minutes after the morning letter is deliberate."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    for trig in ('manual', 'direct', 'initial_scan', 'week_ahead', ''):
        db = FakeDB(trigger=trig, last=_iso(1))
        assert main._already_sent_recently(db, 'u1', 'j4') is False


def test_first_ever_letter_goes(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='scheduled', last=None)
    assert main._already_sent_recently(db, 'u1', 'j5') is False


def test_kill_switch_off_sends_everything(monkeypatch):
    monkeypatch.setenv('DUPLICATE_SEND_GUARD', '0')
    db = FakeDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j6') is False


def test_db_error_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = ExplodingDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j7') is False


def test_clock_skew_future_timestamp_fails_open(monkeypatch):
    """A sent_at ahead of utcnow (clock skew) must not skip the send."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='scheduled', last=_iso(-10))
    assert main._already_sent_recently(db, 'u1', 'j8') is False


def test_unparseable_timestamp_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    db = FakeDB(trigger='scheduled', last='not-a-date')
    assert main._already_sent_recently(db, 'u1', 'j9') is False


def test_missing_job_row_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)

    class NoJobDB(FakeDB):
        def get_digest_job(self, job_id):
            return None

    db = NoJobDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j10') is False
