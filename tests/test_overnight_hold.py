"""A briefing never mails in the middle of the night (founder 2026-09-02).

An automatic send finishing between 22:00 and 06:00 local, not within
90 minutes after one of the family's own slots, parks and releases at
06:00 local. OVERNIGHT_HOLD_ENABLED, unset = ON.
"""
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import overnight_hold as oh  # noqa: E402

CT = pytz.timezone('America/Chicago')
MEG = {'email': 'meg@example.com', 'timezone': 'America/Chicago',
       'digest_time': '19:00'}


def _utc(local_dt):
    return local_dt.astimezone(timezone.utc)


def _at(hour, minute=0, day=1):
    return _utc(CT.localize(datetime(2026, 9, day, hour, minute)))


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.delenv(oh.FLAG, raising=False)


def test_meg_after_midnight_catch_up_is_held(flag_on):
    """The anchor: a 7pm letter retried at 00:46 waits for 6am."""
    assert oh.should_hold(MEG, 'catch_up', now=_at(0, 46, day=2)) is True
    rel = datetime.fromisoformat(oh.morning_release_at(MEG, now=_at(0, 46, day=2)))
    assert rel.astimezone(CT).strftime('%Y-%m-%d %H:%M') == '2026-09-02 06:01'


def test_late_evening_catch_up_is_held(flag_on):
    assert oh.should_hold(MEG, 'catch_up', now=_at(23, 30)) is True
    rel = datetime.fromisoformat(oh.morning_release_at(MEG, now=_at(23, 30)))
    assert rel.astimezone(CT).strftime('%Y-%m-%d %H:%M') == '2026-09-02 06:01'


def test_on_time_evening_slot_sends(flag_on):
    """19:00 slot at 19:40 is on time, not held (grace)."""
    assert oh.should_hold(MEG, 'scheduled', now=_at(19, 40)) is False


def test_nine_pm_slot_family_still_gets_their_letter(flag_on):
    user = dict(MEG, digest_time='21:00')
    assert oh.should_hold(user, 'scheduled', now=_at(21, 5)) is False
    assert oh.should_hold(user, 'catch_up', now=_at(22, 20)) is False
    assert oh.should_hold(user, 'catch_up', now=_at(23, 0)) is True


def test_slot_just_before_midnight_grace_crosses_the_day(flag_on):
    user = dict(MEG, digest_time='23:30')
    assert oh.should_hold(user, 'scheduled', now=_at(0, 15, day=2)) is False


def test_daytime_never_held(flag_on):
    for hour in (6, 7, 12, 15, 20):
        assert oh.should_hold(MEG, 'catch_up', now=_at(hour)) is False


def test_human_and_signup_sends_are_never_held(flag_on):
    for trigger in ('direct', 'manual', 'admin', 'onboarding',
                    'billing_success', 'connect_attach', 'freeze_build',
                    'code_test', '', None):
        assert oh.should_hold(MEG, trigger, now=_at(1)) is False


def test_recovery_is_held_like_catch_up(flag_on):
    assert oh.should_hold(MEG, 'recovery', now=_at(2)) is True


def test_flag_off_sends_whenever(monkeypatch):
    monkeypatch.setenv(oh.FLAG, '0')
    assert oh.should_hold(MEG, 'catch_up', now=_at(1)) is False
    sender = SimpleNamespace()
    assert oh.maybe_park(sender, None, MEG, 'j1', 'catch_up',
                         now=_at(1)) is False
    assert getattr(sender, '_freeze_park', None) is None


def test_maybe_park_stamps_sender_with_morning_release(flag_on):
    now = _at(0, 46, day=2)
    sender = SimpleNamespace()
    assert oh.maybe_park(sender, None, MEG, 'j1', 'catch_up',
                         now=now) is True
    park = sender._freeze_park
    assert park['overnight_hold'] is True
    assert park['user_email'] == 'meg@example.com'
    assert park['slot_at'] == oh.intended_slot_at(MEG, now)
    assert park['render_at'] == park['release_at']
    rel = datetime.fromisoformat(park['release_at'])
    assert rel.astimezone(CT).hour == 6


def test_maybe_park_never_overrides_a_freeze_park(flag_on):
    sender = SimpleNamespace(_freeze_park={'release_at': 'x'})
    assert oh.maybe_park(sender, None, MEG, 'j1', 'catch_up',
                         now=_at(1)) is False
    assert sender._freeze_park == {'release_at': 'x'}


def test_main_calls_the_hold_at_the_20_sender_site():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'main.py')).read()
    assert src.count('_onh.maybe_park(sender, db, user, job_id') == 1


def test_morning_slot_family_is_skipped_not_held(flag_on):
    """A 7am family's letter retried at 22:00 is not parked for 06:01
    (stale, and it would block the fresh 07:00 letter): it is skipped."""
    user = dict(MEG, digest_time='07:00')
    assert oh.should_hold(user, 'catch_up', now=_at(22)) is False
    assert oh.should_skip(user, 'catch_up', now=_at(22)) is True
    # Meg (19:00) is held, never skipped
    assert oh.should_skip(MEG, 'catch_up', now=_at(0, 46, day=2)) is False
    # daytime: neither
    assert oh.should_skip(user, 'catch_up', now=_at(12)) is False
    # a 7am+7pm family at 23:00 has a morning slot: skip
    both = dict(MEG, digest_time='07:00,19:00')
    assert oh.should_skip(both, 'catch_up', now=_at(23)) is True


def test_abandon_for_morning_slot_marks_job_skipped(flag_on):
    class DB:
        def __init__(self):
            self.calls = []

        def complete_digest_job(self, job_id, status=None, error=None):
            self.calls.append((job_id, status, error))

    db = DB()
    user = dict(MEG, digest_time='07:00')
    assert oh.abandon_for_morning_slot(db, user, 'j9', 'catch_up',
                                       now=_at(22)) is True
    assert db.calls and db.calls[0][1] == 'skipped'
    assert oh.abandon_for_morning_slot(db, MEG, 'j9', 'catch_up',
                                       now=_at(22)) is False


def test_main_skips_morning_slot_family_before_building():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'main.py')).read()
    assert '_onh_skip.abandon_for_morning_slot(' in src


def test_cutoff_is_ten_pm(flag_on):
    """Founder 2026-09-02: 10pm, not 9pm. Kristin's first letter finished
    at 9:25pm and sat until morning."""
    assert oh.should_hold(MEG, 'scheduled', now=_at(21, 25)) is False
    assert oh.should_hold(MEG, 'scheduled', now=_at(21, 59)) is False
    assert oh.should_hold(MEG, 'scheduled', now=_at(22, 0)) is True


class _DBWithLetters:
    def __init__(self, count):
        self._count = count

    class _Conn:
        def __init__(self, count):
            self._count = count

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=()):
            count = self._count

            class R:
                @staticmethod
                def fetchone():
                    return (count,)
            return R()

    def _connection(self):
        return self._Conn(self._count)

    def complete_digest_job(self, *a, **k):
        pass

    def count_digest_history(self, user_id):
        # 2026-09-09: first_letter_freeze.letters_sent stopped running its
        # own SELECT against `_connection()` and started calling this
        # shared method instead. Match the real Database.count_digest_history
        # contract (an int) so `never_had_a_letter` sees the same count
        # this fixture's `_count` always meant.
        return self._count


def test_first_two_letters_are_never_held(flag_on, monkeypatch):
    """With the send-now switch ON, a family inside their first two
    letters gets them the moment they are done, even at 1am. From letter
    three on, the 6am rule applies."""
    monkeypatch.setenv('FIRST_LETTERS_SEND_NOW', '1')
    kristin = dict(MEG, id='u-kristin')
    for sent in (0, 1):
        sender = SimpleNamespace()
        assert oh.maybe_park(sender, _DBWithLetters(sent), kristin, 'j1',
                             'scheduled', now=_at(1)) is False
        assert getattr(sender, '_freeze_park', None) is None
    sender2 = SimpleNamespace()
    assert oh.maybe_park(sender2, _DBWithLetters(2), kristin, 'j1',
                         'scheduled', now=_at(1)) is True
    assert sender2._freeze_park.get('overnight_hold') is True


def test_first_letter_ever_is_never_skipped_for_morning_slot(flag_on, monkeypatch):
    monkeypatch.setenv('FIRST_LETTERS_SEND_NOW', '1')
    user = dict(MEG, id='u-new', digest_time='07:00')
    assert oh.abandon_for_morning_slot(_DBWithLetters(0), user, 'j9',
                                       'catch_up', now=_at(22, 30)) is False
    assert oh.abandon_for_morning_slot(_DBWithLetters(2), user, 'j9',
                                       'catch_up', now=_at(22, 30)) is True


def test_overnight_held_first_letter_is_due_the_moment_the_releaser_looks(monkeypatch):
    """With the send-now switch ON, a parked first letter goes out as soon
    as the releaser looks, not at 6am. A freeze pre-build is untouched."""
    monkeypatch.setenv('FIRST_LETTERS_SEND_NOW', '1')
    import json
    import first_letter_freeze as flf
    held = flf.REASON_PREFIX + '|' + json.dumps(
        {'release_at': '2026-09-03T10:01:00+00:00', 'overnight_hold': True})
    assert flf.first_letters_hold_due_now(_DBWithLetters(0), 'u-k', held) is True
    assert flf.first_letters_hold_due_now(_DBWithLetters(1), 'u-k', held) is True
    assert flf.first_letters_hold_due_now(_DBWithLetters(2), 'u-k', held) is False
    slot = flf.REASON_PREFIX + '|' + json.dumps(
        {'release_at': '2026-09-03T23:31:00+00:00'})
    assert flf.first_letters_hold_due_now(_DBWithLetters(0), 'u-k', slot) is False
    assert flf.first_letters_hold_due_now(None, 'u-k', held) is False


def test_first_letters_park_like_everyone_when_send_now_is_off(monkeypatch, flag_on):
    """Founder 2026-09-03: every letter is parked and checked before it
    mails, first letters included. Default OFF = the first-letter
    exemption does not exist: the overnight hold parks it, the morning
    slot skip applies, and a parked first letter waits for its release."""
    import json
    import first_letter_freeze as flf
    monkeypatch.delenv('FIRST_LETTERS_SEND_NOW', raising=False)
    kristin = dict(MEG, id='u-kristin')
    sender = SimpleNamespace()
    assert oh.maybe_park(sender, _DBWithLetters(0), kristin, 'j1',
                         'scheduled', now=_at(1)) is True
    assert sender._freeze_park.get('overnight_hold') is True
    user = dict(MEG, id='u-new', digest_time='07:00')
    assert oh.abandon_for_morning_slot(_DBWithLetters(0), user, 'j9',
                                       'catch_up', now=_at(22, 30)) is True
    held = flf.REASON_PREFIX + '|' + json.dumps(
        {'release_at': '2026-09-03T10:01:00+00:00', 'overnight_hold': True})
    assert flf.first_letters_hold_due_now(_DBWithLetters(0), 'u-k', held) is False


def test_releaser_and_catch_up_are_wired():
    root = os.path.join(os.path.dirname(__file__), '..')
    ws = open(os.path.join(root, 'web_server.py')).read()
    assert '_flf.first_letters_hold_due_now(' in ws
    sched = open(os.path.join(root, 'scheduler.py')).read()
    assert 'self.db.has_running_digest_job(primary_uid)' in sched
