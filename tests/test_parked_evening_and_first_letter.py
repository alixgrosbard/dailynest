"""Two defects from the first evening wave on the new rules (2026-09-02).

1. Meg Roth's 7pm letter was pre-built at 1:30pm local for the 7pm slot.
   The evening rule checks the render clock, so it stayed off and the
   letter said "Today: assessment today" at 8pm. For a PARKED letter the
   clock that matters is the hour it mails, which the park knows.

2. Kristin Pinnell signed up at 2:32pm for a 7:30pm first letter. The
   inbox read ran long; the letter that finished at 9:29pm was parked by
   the overnight hold until 6am. A family's first letter is never held.
"""
import os
import sys
from datetime import datetime

import pytest
import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import evening_letter as el
import overnight_hold as onh
from database import Database


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'pe.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.delenv('EVENING_LETTER_TOMORROW', raising=False)
    monkeypatch.delenv('OVERNIGHT_HOLD_ENABLED', raising=False)
    return Database(db_path=path)


def test_release_local_hour_reads_the_park_stamp_in_the_family_zone():
    assert el.release_local_hour('2026-09-03T00:01:00+00:00',
                                 {'timezone': 'America/Chicago'}) == 19
    assert el.release_local_hour('2026-09-03T00:01:00+00:00',
                                 {'timezone': 'America/New_York'}) == 20
    assert el.release_local_hour('2026-09-03T11:01:00+00:00',
                                 {'timezone': 'America/New_York'}) == 7
    assert el.release_local_hour('garbage', {}) is None
    assert el.release_local_hour('', None) is None


def test_a_parked_7pm_prebuild_is_an_evening_letter_even_at_1pm(db):
    from digest_sender import DigestSender
    uid = db.create_user('meg@example.com', 'g-meg', 'Meg')
    db.update_user(uid, digest_time='19:00', timezone='America/Chicago')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._oneshot_path = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    # Render clock is 1:30pm local, the pre-build hour.
    s._v2_local_now_cache = pytz.timezone('America/Chicago').localize(
        datetime(2026, 9, 2, 13, 30))
    # Not parked: afternoon clock, the rule stays off (pre-feature).
    assert s._evening_letter_active() is False
    # Parked for the 7pm slot: the mailing hour decides.
    s2 = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s2._oneshot_path = True
    s2._render_variant = 'new'
    s2._force_layout_refresh = True
    s2._v2_local_now_cache = s._v2_local_now_cache
    s2._freeze_park = {'release_at': '2026-09-03T00:01:00+00:00'}
    assert s2._evening_letter_active() is True


def test_a_parked_7am_prebuild_is_still_a_morning_letter(db):
    from digest_sender import DigestSender
    uid = db.create_user('am@example.com', 'g-am', 'Am')
    db.update_user(uid, digest_time='07:00', timezone='America/New_York')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._oneshot_path = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
        datetime(2026, 9, 3, 2, 10))
    s._freeze_park = {'release_at': '2026-09-03T11:01:00+00:00'}
    assert s._evening_letter_active() is False


class _Sender:
    pass


def test_first_letter_ever_is_sent_now_not_held(db, monkeypatch):
    monkeypatch.setenv('FIRST_LETTERS_SEND_NOW', '1')   # the exemption is opt-in since 2026-09-03
    uid = db.create_user('kristin@example.com', 'g-k', 'Kristin')
    db.update_user(uid, digest_time='19:30', timezone='America/New_York')
    user = db.get_user(uid)
    now = pytz.utc.localize(datetime(2026, 9, 3, 2, 25))   # 10:25pm ET, inside the 10pm-6am hold window
    assert onh.should_hold(user, 'scheduled', now=now) is True
    s = _Sender()
    assert onh.maybe_park(s, db, user, 'job-1', trigger_source='scheduled', now=now) is False
    assert not hasattr(s, '_freeze_park')
    # Once she is past her first two letters, the same hour holds as before.
    with db._connection() as conn:
        for _ in range(2):
            conn.execute("INSERT INTO digest_history (user_id, email_count, items_extracted, "
                         "digest_content) VALUES (?, 1, 1, 'x')", (uid,))
    s = _Sender()
    assert onh.maybe_park(s, db, user, 'job-2', trigger_source='scheduled', now=now) is True
    assert s._freeze_park['overnight_hold'] is True


def test_unreadable_letter_count_still_holds(db, monkeypatch):
    import first_letter_freeze as flf
    monkeypatch.setenv('FIRST_LETTERS_SEND_NOW', '1')
    uid = db.create_user('k2@example.com', 'g-k2', 'K')
    db.update_user(uid, digest_time='19:30', timezone='America/New_York')
    user = db.get_user(uid)
    monkeypatch.setattr(flf, 'letters_sent', lambda *a, **k: None)
    now = pytz.utc.localize(datetime(2026, 9, 3, 2, 25))
    s = _Sender()
    assert onh.maybe_park(s, db, user, 'job-3', trigger_source='scheduled', now=now) is True
