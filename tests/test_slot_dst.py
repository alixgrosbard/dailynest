"""A family's send slot is the same wall-clock time on a clock-change day.

pytz keeps the offset of the datetime it starts from, so ``replace`` and
``+ timedelta(days=1)`` put a 07:00 slot an hour early across fall back.
"""
from datetime import datetime, timedelta, timezone

import pytest

import digest_recovery
import first_letter_freeze
import letter_ledger_live
import overnight_hold


def _utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


NY = {'digest_time': '07:00', 'timezone': 'America/New_York'}
LA = {'digest_time': '07:00', 'timezone': 'America/Los_Angeles'}


def test_fall_back_day_before_the_change_gets_standard_offset():
    # 01:30 EDT on Nov 1 2026, before clocks fall back at 2am.
    slot = digest_recovery.scheduled_send_local(NY, _utc(2026, 11, 1, 5, 30))
    assert (slot.hour, slot.minute) == (7, 0)
    assert slot.utcoffset() == timedelta(hours=-5)
    assert slot.astimezone(timezone.utc) == _utc(2026, 11, 1, 12, 0)


def test_next_day_slot_crosses_fall_back():
    slot = digest_recovery.scheduled_send_local(NY, _utc(2026, 10, 31, 12, 52))
    nxt = digest_recovery.next_day_slot_local(NY, slot)
    assert nxt.astimezone(timezone.utc) == _utc(2026, 11, 1, 12, 0)
    assert nxt.hour == 7


def test_slot_and_release_at_for_tomorrow_across_fall_back():
    # 08:52 EDT Oct 31: today's 07:00 is behind us, tomorrow is Nov 1.
    slot_iso, release_iso = first_letter_freeze.slot_and_release_at_for(
        NY, _utc(2026, 10, 31, 12, 52))
    assert slot_iso == '2026-11-01T12:00:00+00:00'
    assert release_iso == (
        _utc(2026, 11, 1, 12, 0)
        + timedelta(seconds=first_letter_freeze.RELEASE_DELAY_SECONDS)
    ).isoformat()


def test_spring_forward_nonexistent_slot_does_not_crash():
    user = {'digest_time': '02:30', 'timezone': 'America/New_York'}
    # 2027-03-14 02:30 does not exist; documented choice: 03:30 EDT.
    slot = digest_recovery.scheduled_send_local(user, _utc(2027, 3, 14, 5, 0))
    assert slot.astimezone(timezone.utc) == _utc(2027, 3, 14, 7, 30)
    assert (slot.hour, slot.minute) == (3, 30)
    nxt = digest_recovery.next_day_slot_local(
        user, digest_recovery.scheduled_send_local(user, _utc(2027, 3, 13, 12, 0)))
    assert nxt.astimezone(timezone.utc) == _utc(2027, 3, 14, 7, 30)


def test_spring_forward_ordinary_slot_offset():
    slot = digest_recovery.scheduled_send_local(NY, _utc(2027, 3, 14, 5, 0))
    assert slot.astimezone(timezone.utc) == _utc(2027, 3, 14, 11, 0)  # EDT
    prev = digest_recovery.scheduled_send_local(NY, _utc(2027, 3, 13, 12, 0))
    nxt = digest_recovery.next_day_slot_local(NY, prev)
    assert nxt == slot


def test_fall_back_ambiguous_slot_takes_standard_time():
    user = {'digest_time': '01:30', 'timezone': 'America/New_York'}
    slot = digest_recovery.scheduled_send_local(user, _utc(2026, 11, 1, 5, 0))
    assert slot.utcoffset() == timedelta(hours=-5)
    assert slot.astimezone(timezone.utc) == _utc(2026, 11, 1, 6, 30)


def test_ordinary_day_unchanged():
    slot = digest_recovery.scheduled_send_local(NY, _utc(2026, 9, 15, 5, 0))
    assert slot.astimezone(timezone.utc) == _utc(2026, 9, 15, 11, 0)
    nxt = digest_recovery.next_day_slot_local(NY, slot)
    assert nxt.astimezone(timezone.utc) == _utc(2026, 9, 16, 11, 0)
    # Default 07:00 when no time is stored; bad timezone falls back to NY.
    d = digest_recovery.scheduled_send_local({}, _utc(2026, 9, 15, 5, 0))
    assert d.astimezone(timezone.utc) == _utc(2026, 9, 15, 11, 0)


def test_pacific_fall_back():
    slot = digest_recovery.scheduled_send_local(LA, _utc(2026, 11, 1, 8, 0))
    # 01:00 PDT before fall back at 2am; 07:00 PST = 15:00Z.
    assert slot.astimezone(timezone.utc) == _utc(2026, 11, 1, 15, 0)
    prev = digest_recovery.scheduled_send_local(LA, _utc(2026, 10, 31, 20, 0))
    assert prev.astimezone(timezone.utc) == _utc(2026, 10, 31, 14, 0)
    assert digest_recovery.next_day_slot_local(LA, prev) == slot


def test_pacific_spring_forward():
    slot = digest_recovery.scheduled_send_local(LA, _utc(2027, 3, 14, 9, 0))
    assert slot.astimezone(timezone.utc) == _utc(2027, 3, 14, 14, 0)  # PDT


def test_overnight_morning_release_across_fall_back():
    # 23:00 EDT Oct 31 -> next 06:00 is Nov 1 06:00 EST = 11:00Z (+60s).
    iso = overnight_hold.morning_release_at(NY, _utc(2026, 11, 1, 3, 0))
    assert iso == '2026-11-01T11:01:00+00:00'


def test_ledger_scheduled_letter_day_across_fall_back():
    class _DB:
        def get_user(self, uid):
            return NY
    # After Oct 31's slot: the next served day is Nov 1.
    assert letter_ledger_live._scheduled_letter_day(
        _DB(), 1, _utc(2026, 10, 31, 12, 52)) == '2026-11-01'


# ---- next day's slot comes from the configured slot, not the shifted one

def test_gap_day_slot_does_not_leak_into_the_following_day():
    user = {'digest_time': '02:30', 'timezone': 'America/New_York'}
    # 2027-03-14 02:30 does not exist: today's slot is 03:30 EDT.
    gap_slot = digest_recovery.scheduled_send_local(user, _utc(2027, 3, 14, 5, 0))
    assert (gap_slot.hour, gap_slot.minute) == (3, 30)
    nxt = digest_recovery.next_day_slot_local(user, gap_slot)
    assert (nxt.hour, nxt.minute) == (2, 30)
    assert nxt.astimezone(timezone.utc) == _utc(2027, 3, 15, 6, 30)


def test_slot_and_release_after_gap_day_slot_has_passed():
    user = {'digest_time': '02:30', 'timezone': 'America/New_York'}
    slot_iso, release_iso = first_letter_freeze.slot_and_release_at_for(
        user, _utc(2027, 3, 14, 8, 0))
    assert slot_iso == '2027-03-15T06:30:00+00:00'
    assert release_iso == '2027-03-15T06:31:00+00:00'


def test_first_slot_hm_matches_first_of_a_list_and_defaults():
    assert digest_recovery.first_slot_hm(
        {'digest_time': '07:15,19:00'}) == (7, 15)
    assert digest_recovery.first_slot_hm({'digest_time': 'junk'}) == (7, 0)
    assert digest_recovery.first_slot_hm({}) == (7, 0)
