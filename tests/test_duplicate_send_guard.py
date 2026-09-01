"""DUPLICATE_SEND_GUARD (unset = ON) — no family gets the same letter twice.

Aug 31 2026: eleven families got the same briefing more than once. Two
earlier fixes (watchdog success-check, See-email links) did not cover
what was left:

  A. Admin/manual sends skipped the guard entirely, so a loop hitting
     /admin/send-digest mailed Becky four times.
  B. The guard only looked back 6 hours, so a late catch-up mailed
     Felicia a second copy of the morning letter.
  C. (tested in test_log_digest_after_first_recipient.py) the send was
     recorded after every recipient, so a crash mid-loop looked like
     "never sent".

The question is now "already today, in this family's timezone" —
digest_recovery.history_has_letter_today, not a second clock. A
success job without a history row is not a mailed letter. A job the
watchdog already auto-resolved must not still mail. repeat=1 is the
deliberate second copy.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_recovery
import main


# Felicia's second copy: 19:47 UTC Aug 31 = 3:47pm ET. Her morning
# letter was 09:32 UTC the same local day, 10 hours earlier.
_FROZEN = datetime(2026, 8, 31, 19, 47, 0)


class FrozenDateTime(datetime):
    """Pin utcnow/now so 'today' is a known Eastern day in any hour."""

    @classmethod
    def utcnow(cls):
        return cls(2026, 8, 31, 19, 47, 0)

    @classmethod
    def now(cls, tz=None):
        naive = cls(2026, 8, 31, 19, 47, 0)
        if tz is None:
            return naive
        return naive.replace(tzinfo=timezone.utc).astimezone(tz)


def _iso(minutes_ago, frozen=_FROZEN):
    return (frozen - timedelta(minutes=minutes_ago)).strftime(
        '%Y-%m-%d %H:%M:%S')


def _freeze(monkeypatch):
    monkeypatch.setattr(main, 'datetime', FrozenDateTime)
    monkeypatch.setattr(digest_recovery, 'datetime', FrozenDateTime)


class FakeDB:
    def __init__(self, trigger='scheduled', last=None, status='running',
                 user=None, history=None, job_since=False):
        self.trigger = trigger
        self.last = last
        self.status = status
        self.user = user or {
            'id': 'u1',
            'email': 'b@x.com',
            'timezone': 'America/New_York',
        }
        self.history = history
        self.job_since = job_since
        self.completed = []

    def get_digest_job(self, job_id):
        return {
            'id': job_id,
            'trigger_source': self.trigger,
            'status': self.status,
        }

    def get_user(self, user_id):
        return self.user

    def get_user_digest_history(self, user_id, limit=10):
        if self.history is not None:
            return self.history
        if self.last:
            return [{'sent_at': self.last}]
        return []

    def has_digest_job_since(self, *a, **k):
        return self.job_since

    def get_last_digest_sent_at(self, user_id):
        return self.last

    def complete_digest_job(self, job_id, status='success', error=None):
        self.completed.append((job_id, status, error))


class ExplodingDB(FakeDB):
    def get_user(self, user_id):
        raise RuntimeError('db down')

    def get_last_digest_sent_at(self, user_id):
        raise RuntimeError('db down')


def test_retry_after_a_sent_letter_is_skipped(monkeypatch):
    """Betty's shape: original sent 13 minutes before the retry reached
    its own send point."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(13))
    assert main._already_sent_recently(db, 'u1', 'job-retry', 'b@x.com') is True
    assert db.completed == [('job-retry', 'skipped_duplicate',
                             f'duplicate send guard: last letter sent {db.last}')]


def test_catch_up_duplicate_is_skipped(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='catch_up', last=_iso(5))
    assert main._already_sent_recently(db, 'u1', 'j2') is True


def test_admin_send_is_skipped_when_a_letter_already_went_today(monkeypatch):
    """Hole A. Allison / Becky: /admin/send-digest was exempt, so a
    loop (and orphan-retries of those jobs) mailed the same briefing
    again. An admin send is not a free pass once today's letter exists.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='admin', last=_iso(30))
    assert main._already_sent_recently(
        db, 'u1', 'job-admin', 'allison@x.com') is True
    assert db.completed[0][1] == 'skipped_duplicate'


def test_manual_and_direct_sends_are_skipped_too(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    for trig in ('manual', 'direct', 'recovery', 'freeze_release'):
        db = FakeDB(trigger=trig, last=_iso(20))
        assert main._already_sent_recently(db, 'u1', 'j-' + trig) is True


def test_week_ahead_is_a_different_letter_and_still_goes(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    for trig in ('week_ahead', 'admin_week_ahead', 'code_test'):
        db = FakeDB(trigger=trig, last=_iso(1))
        assert main._already_sent_recently(db, 'u1', 'j4') is False


def test_repeat_flag_sends_a_deliberate_second_copy(monkeypatch):
    """repeat=1 on /admin/send-digest is the human 'yes I mean it'."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='admin', last=_iso(15))
    assert main._already_sent_recently(
        db, 'u1', 'j-repeat', allow_repeat=True) is False
    assert db.completed == []


def test_same_local_day_is_skipped_even_after_six_hours(monkeypatch):
    """Hole B. Felicia: morning letter 09:32 UTC, catch-up 19:47 UTC.
    Ten hours later, still Aug 31 in America/New_York. The old 6-hour
    window had expired; the local-day question has not.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='catch_up', last='2026-08-31 09:32:00')
    assert main._already_sent_recently(db, 'u1', 'j-felicia') is True


def test_guard_calls_history_has_letter_today_by_name():
    """Measurement-parity: same local-day clock, history row only.
    has_letter_today's job fallback would skip a hold rerun."""
    import inspect
    src = inspect.getsource(main._already_sent_recently)
    assert 'history_has_letter_today' in src
    assert 'digest_recovery' in src
    assert src.count('has_letter_today') == src.count('history_has_letter_today')


def test_yesterdays_letter_does_not_block_todays(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last='2026-08-30 20:00:00')
    assert main._already_sent_recently(db, 'u1', 'j3') is False
    assert db.completed == []


def test_auto_resolved_job_does_not_still_send(monkeypatch):
    """Becky 23:07: watchdog marked the job success at 23:00 because
    digest_history already had a letter, and the running thread mailed
    her seven minutes later. A job that is no longer running must not
    send, and must not overwrite the watchdog's status.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='admin', last=_iso(20), status='success')
    assert main._already_sent_recently(db, 'u1', '77862247') is True
    assert db.completed == []


def test_hold_success_without_history_does_not_block_the_rerun(monkeypatch):
    """A safety-gate hold finalizes the job as success and writes no
    digest_history. The 2h auto-rerun goes through run_digest_for_user
    as direct. A success job is not a mailed letter.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='direct', last=None, status='running', job_since=True)
    assert main._already_sent_recently(db, 'u1', 'j-hold-rerun') is False
    assert db.completed == []


def test_failed_job_without_history_still_sends(monkeypatch):
    """Watchdog marked this job failed while the thread was still
    writing. No letter went out. Skipping would leave the family
    silent, especially with the retry ladder off.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=None, status='failed')
    assert main._already_sent_recently(db, 'u1', 'j-orphan') is False
    assert db.completed == []


def test_failed_job_with_history_does_not_send_again(monkeypatch):
    """The letter already reached her; the watchdog then expired the
    still-running row as failed. Do not mail a second copy, and do
    not overwrite that status.
    """
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(10), status='failed')
    assert main._already_sent_recently(db, 'u1', 'j-late-fail') is True
    assert db.completed == []


def test_first_ever_letter_goes(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=None)
    assert main._already_sent_recently(db, 'u1', 'j5') is False


def test_kill_switch_off_sends_everything(monkeypatch):
    monkeypatch.setenv('DUPLICATE_SEND_GUARD', '0')
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j6') is False


def test_db_error_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = ExplodingDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j7') is False


def test_unparseable_timestamp_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last='not-a-date')
    assert main._already_sent_recently(db, 'u1', 'j9') is False


def test_missing_job_row_fails_open(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)

    class NoJobDB(FakeDB):
        def get_digest_job(self, job_id):
            return None

    db = NoJobDB(trigger='scheduled', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j10') is False


def test_magicmock_job_fails_open_even_when_history_exists(monkeypatch):
    """91dbee96: a MagicMock job looked already-closed, so first-letter
    tests (and any mocked caller) skipped the send. A mock is not a
    stored trigger — fail open."""
    from unittest.mock import MagicMock
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(1))
    db.get_digest_job = lambda job_id: MagicMock()
    assert main._already_sent_recently(db, 'u1', 'j-mock') is False
    assert db.completed == []


def test_unknown_trigger_fails_open_even_with_todays_letter(monkeypatch):
    """Allow-list, not deny-list: a typo or a new job kind must send."""
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='mystery', last=_iso(1))
    assert main._already_sent_recently(db, 'u1', 'j-mystery') is False
    assert db.completed == []


def test_non_string_status_is_treated_as_still_running(monkeypatch):
    """A MagicMock status used to look already-closed, so the running
    thread never marked the job skipped and tests thought the letter
    was withheld. Only a real stored string may count as closed."""
    from unittest.mock import MagicMock
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(13))
    orig = db.get_digest_job

    def get_job(job_id):
        row = orig(job_id)
        row['status'] = MagicMock()
        return row

    db.get_digest_job = get_job
    assert main._already_sent_recently(db, 'u1', 'j-mock-status') is True
    assert db.completed == [('j-mock-status', 'skipped_duplicate',
                             f'duplicate send guard: last letter sent {db.last}')]


def test_empty_status_is_treated_as_still_running(monkeypatch):
    monkeypatch.delenv('DUPLICATE_SEND_GUARD', raising=False)
    _freeze(monkeypatch)
    db = FakeDB(trigger='scheduled', last=_iso(13), status='')
    assert main._already_sent_recently(db, 'u1', 'j-blank-status') is True
    assert db.completed[0][1] == 'skipped_duplicate'
