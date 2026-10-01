"""The duplicate-send guard must count letters per SEND SLOT, not per
calendar day.

Meg Roth, 2026-09-01: a 7pm family whose late/retried letter landed at
00:46 local. digest_recovery.history_has_letter_today asked "any
digest_history row since LOCAL MIDNIGHT", so that after-midnight letter
read as TODAY's, and the next evening's scheduled send, the catch-up, the
freeze release and the freeze tick all skipped. She lost a whole letter.

The question every caller means is "has this family had a letter since
the start of their CURRENT send slot" (latest slot <= now, minus a small
grace for letters released a little early). Same function name, same
signature, so every caller benefits.
"""
import os
import sqlite3
from tests.neutral_db import connect as neutral_connect
import sys
from datetime import datetime, timedelta

import pytest
import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_recovery as dr
from database import Database

NY = pytz.timezone('America/New_York')


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'slot.db'))


def _mk_user(db, email, digest_time, tz='America/New_York'):
    uid = db.create_user(email, 'g-' + email, 'Test Parent')
    conn = neutral_connect(db)
    conn.execute(
        "UPDATE users SET digest_time = ?, timezone = ? WHERE id = ?",
        (digest_time, tz, uid))
    conn.commit()
    conn.close()
    return db.get_user(uid)


def _local(y, m, d, hh, mm):
    return NY.localize(datetime(y, m, d, hh, mm))


def _add_history(db, uid, when_local):
    conn = neutral_connect(db)
    conn.execute(
        "INSERT INTO digest_history (user_id, sent_at, subject) "
        "VALUES (?, ?, ?)",
        (uid, when_local.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S'),
         'Briefing'))
    conn.commit()
    conn.close()


def test_helper_window_opens_three_hours_before_the_slot():
    user = {'digest_time': '19:00', 'timezone': 'America/New_York'}
    now = _local(2026, 9, 1, 19, 0) + timedelta(seconds=5)
    got = dr.slot_window_start_utc(user, now)
    want = _local(2026, 9, 1, 16, 0).astimezone(pytz.utc).strftime(
        '%Y-%m-%d %H:%M:%S')
    assert got == want


def test_hand_release_two_hours_early_still_blocks_a_second_letter(db):
    """The invariant tests/test_digest_recovery.py already pins: a letter
    the family already has (05:00, slot 07:00) must stop recovery AND the
    07:00 send. A flat slot-minus-60 window would have mailed twice."""
    user = _mk_user(db, 'hand@example.com', '07:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 5, 0))
    assert dr.history_has_letter_today(db, user, _local(2026, 9, 1, 6, 0)) is True
    assert dr.history_has_letter_today(
        db, user, _local(2026, 9, 1, 7, 0) + timedelta(seconds=5)) is True


def test_7pm_family_after_midnight_letter_does_not_block_next_evening(db):
    """(a) Meg's case: letter at 00:46 local; 19:00 scheduled send that
    evening must NOT be skipped."""
    user = _mk_user(db, 'meg@example.com', '19:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 0, 46))
    now = _local(2026, 9, 1, 19, 0) + timedelta(seconds=5)
    assert dr.history_has_letter_today(db, user, now) is False
    assert dr.has_letter_today(db, user, now) is False


def test_7am_family_catch_up_after_morning_letter_is_skipped(db):
    """(b) 7am family, letter at 07:10, catch-up at 09:00 IS a duplicate."""
    user = _mk_user(db, 'morning@example.com', '07:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 7, 10))
    now = _local(2026, 9, 1, 9, 0)
    assert dr.history_has_letter_today(db, user, now) is True
    assert dr.has_letter_today(db, user, now) is True


def test_two_slot_family_morning_letter_does_not_block_evening_slot(db):
    """(c) '07:00,19:00': the morning letter belongs to the morning slot."""
    user = _mk_user(db, 'twice@example.com', '07:00,19:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 7, 5))
    evening = _local(2026, 9, 1, 19, 0) + timedelta(seconds=5)
    assert dr.history_has_letter_today(db, user, evening) is False
    # ...but the morning letter still counts for the morning slot itself.
    mid_morning = _local(2026, 9, 1, 9, 30)
    assert dr.history_has_letter_today(db, user, mid_morning) is True


def test_letter_released_slightly_early_counts_for_its_slot(db):
    """A freeze released 20 minutes before the slot is that slot's letter."""
    user = _mk_user(db, 'early@example.com', '07:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 6, 40))
    now = _local(2026, 9, 1, 7, 0) + timedelta(seconds=5)
    assert dr.history_has_letter_today(db, user, now) is True


def test_yesterdays_letter_never_counts_for_todays_slot(db):
    user = _mk_user(db, 'yday@example.com', '07:00')
    _add_history(db, user['id'], _local(2026, 8, 31, 7, 10))
    now = _local(2026, 9, 1, 7, 0) + timedelta(seconds=5)
    assert dr.history_has_letter_today(db, user, now) is False
    # Once today's slot window has opened (slot minus grace), yesterday's
    # letter no longer counts: the pre-builder must be free to build today's.
    before = _local(2026, 9, 1, 5, 0)
    assert dr.history_has_letter_today(db, user, before) is False
    # A hand release two hours early IS today's letter (recovery invariant).
    _add_history(db, user['id'], _local(2026, 9, 1, 5, 0))
    assert dr.history_has_letter_today(db, user, _local(2026, 9, 1, 7, 5)) is True


def test_pre_build_asks_about_the_upcoming_slot(db, monkeypatch):
    """Alix and Heather, 2026-09-02 06:04 UTC: the 7am pre-build at 02:04
    ET read yesterday's 07:24 letter as today's and skipped. A
    freeze_build asks about the UPCOMING slot; a catch-up still asks
    about the slot just past."""
    import main
    user = _mk_user(db, 'pre@example.com', '07:00')
    _add_history(db, user['id'], _local(2026, 9, 1, 7, 24))
    fixed = _local(2026, 9, 2, 2, 4).astimezone(pytz.utc)

    class _Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    monkeypatch.setattr(main, 'datetime', _Now)
    pre = db.create_digest_job(user['id'], trigger_source='freeze_build')
    assert main._already_sent_recently(db, user['id'], pre, 'pre@example.com') is False
    late = db.create_digest_job(user['id'], trigger_source='catch_up')
    assert main._already_sent_recently(db, user['id'], late, 'pre@example.com') is True
