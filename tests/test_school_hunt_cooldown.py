"""The daily first-day hunt runs once a week, not every morning.

Most families' first day is in the PAST by mid-September, so "this
letter has no first day" stays true forever. Without a cooldown the
hunt fires every morning: a second writer call plus an extra Gmail
gather per family per day, on the one gunicorn worker. That is the
shape of job that took the site down during the 7am wave on
2026-08-26 (Alix, 2026-08-31: "many peoples' first day is in the past
or ABOUT to be in the past, that cant be the only flag").
"""

import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


PACKER_KIDS = [{'name': 'Mila', 'school': 'Packer Collegiate'}]
IN_SEASON = '2026-09-20'          # first day already passed
NO_START = {'events': [], 'action_items': []}


def _db(already_hunted=False):
    db = MagicMock()
    db.has_code_test_send.return_value = bool(already_hunted)
    db.claim_code_test_send.return_value = True
    return db


def _should(db, today=IN_SEASON, parsed=None, kids=None, monkeypatch=None):
    return oneshot_digest.should_run_school_start_lookback(
        False, parsed if parsed is not None else NO_START,
        kids if kids is not None else PACKER_KIDS,
        [], today, db=db, user_id='u1')


def test_week_key_is_stable_within_a_week_and_moves_across_weeks():
    mon = oneshot_digest.school_hunt_week_key('u1', '2026-09-14')
    fri = oneshot_digest.school_hunt_week_key('u1', '2026-09-18')
    next_week = oneshot_digest.school_hunt_week_key('u1', '2026-09-21')
    assert mon == fri
    assert mon != next_week
    assert oneshot_digest.school_hunt_week_key('u2', '2026-09-14') != mon


def test_first_hunt_of_the_week_runs(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    assert _should(_db(already_hunted=False)) is True


def test_second_morning_same_week_does_not_hunt(monkeypatch):
    """The letter still has no first day (it is in the past). Without
    the cooldown this is a model call and a Gmail gather every day."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    assert _should(_db(already_hunted=True)) is False


def test_unreadable_cooldown_fails_closed(monkeypatch):
    """A missed hunt costs one school row. A runaway hunt costs the
    morning, so an error means do not hunt."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = MagicMock()
    db.has_code_test_send.side_effect = RuntimeError('db down')
    assert _should(db) is False
    assert oneshot_digest.school_hunt_on_cooldown(
        db, 'u1', IN_SEASON) is True


def test_no_user_id_never_hunts():
    assert oneshot_digest.school_hunt_on_cooldown(
        _db(), '', IN_SEASON) is True


def test_backend_without_the_claim_helper_still_hunts():
    """A db that cannot answer at all must not silently disable the
    hunt for everyone (MagicMock-free backends in tests)."""
    class _Bare:
        pass
    assert oneshot_digest.school_hunt_on_cooldown(
        _Bare(), 'u1', IN_SEASON) is False


def test_first_letter_ignores_the_cooldown(monkeypatch):
    """A family's first letter always looks back, spent slot or not."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    assert oneshot_digest.should_run_school_start_lookback(
        True, NO_START, PACKER_KIDS, [], IN_SEASON,
        db=_db(already_hunted=True), user_id='u1') is True


def test_no_db_keeps_the_old_shape(monkeypatch):
    """Callers that pass no db (offline tests, benches) are unchanged."""
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    assert oneshot_digest.should_run_school_start_lookback(
        False, NO_START, PACKER_KIDS, [], IN_SEASON) is True


def test_letter_that_already_has_first_day_still_skips(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    has_start = {
        'events': [{'title': 'First day of school', 'date': '2026-09-08'}],
        'action_items': [],
    }
    assert _should(_db(already_hunted=False), parsed=has_start) is False


def test_off_season_and_flag_off_still_win(monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    assert _should(_db(already_hunted=False), today='2026-11-02') is False
    monkeypatch.delenv('ONESHOT_FIRST_LETTER_MAY1', raising=False)
    assert _should(_db(already_hunted=False)) is False
