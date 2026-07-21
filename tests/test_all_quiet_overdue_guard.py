"""ALL_QUIET_OVERDUE_GUARD — prevent 'All quiet' hero when overdue open action
items are visible in the digest body.

Root defect: _v2_hero_horizon calls _v2_soonest_future_item which only considers
deadlines strictly AFTER today. Open action items with PAST deadlines are visible in
the digest body (they still need doing) but invisible to the future-item check, so
state TODAY_EMPTY_NO_TOMORROW + only overdue actions → 'All quiet, {name}' hero
contradicting the body. (2026-07-20 spot-check, shireen.husain12, #1 most important.)

Fix: ALL_QUIET_OVERDUE_GUARD (default OFF). When on, _v2_hero_horizon detects overdue
actions and returns a 'N items still need you' hero+narrative instead of 'All quiet'.
"""
import datetime
import re

import pytest

from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TOMORROW_EMPTY,
)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('ALL_QUIET_OVERDUE_GUARD', raising=False)
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)


def _sender(today=(2026, 7, 20, 8, 0)):
    s = DigestSender.__new__(DigestSender)
    s._v2_now_local = lambda: datetime.datetime(*today)
    s._v2_evening_actual = lambda: False
    s._v2_first_name = lambda: 'Shireen'
    s._cached_user_email = 'shireen.husain12@gmail.com'
    s._is_sunday_send = False
    return s


def _horizon(s, state, actions, this_week=None, coming_up=None):
    today = s._v2_now_local()
    first_name = s._v2_first_name()
    return s._v2_hero_horizon(
        state, this_week or [], actions or [], coming_up or [],
        first_name, today)


# ---- Flag OFF: byte-identical to baseline -----------------------------------

def test_flag_off_all_quiet_fires_with_overdue_actions(monkeypatch):
    """Flag OFF: existing behavior unchanged — 'All quiet' fires even when
    overdue actions exist (this documents the known defect)."""
    monkeypatch.delenv('ALL_QUIET_OVERDUE_GUARD', raising=False)
    s = _sender()
    overdue = [{'task': 'Submit permission slip', 'deadline': '2026-07-18'}]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, overdue)
    assert result is not None
    hero, narrative = result
    assert 'quiet' in hero.lower() or 'all' in hero.lower(), (
        f"Expected 'All quiet' hero when flag is OFF. Got: {hero!r}")


def test_flag_off_all_clear_fires_with_overdue_actions(monkeypatch):
    """Flag OFF: TOMORROW_EMPTY state also fires 'All quiet' (quiet/clear family)."""
    monkeypatch.delenv('ALL_QUIET_OVERDUE_GUARD', raising=False)
    s = _sender()
    overdue = [{'task': 'Call the pediatrician', 'deadline': '2026-07-15'}]
    result = _horizon(s, DIGEST_STATE_TOMORROW_EMPTY, overdue)
    assert result is not None


# ---- Flag ON: overdue actions suppress 'All quiet' --------------------------

def test_flag_on_suppresses_all_quiet_for_single_overdue_action(monkeypatch):
    """Flag ON: single overdue action → hero says '1 item still needs you'."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    overdue = [{'task': 'Submit permission slip', 'deadline': '2026-07-18'}]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, overdue)
    assert result is not None, "Expected a non-None return for overdue actions"
    hero, narrative = result
    assert 'quiet' not in hero.lower(), (
        f"'All quiet' should not appear when overdue actions exist. Got: {hero!r}")
    assert '1' in hero, f"Expected count '1' in hero. Got: {hero!r}"
    assert 'still' in hero.lower() or 'need' in hero.lower(), (
        f"Expected 'needs you' phrasing. Got: {hero!r}")
    assert narrative, "Expected non-empty narrative for overdue guard"


def test_flag_on_suppresses_all_quiet_for_two_overdue_actions(monkeypatch):
    """Flag ON: 2 overdue actions → hero says '2 items still need you'."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    overdue = [
        {'task': 'Sign field-trip form', 'deadline': '2026-07-18'},
        {'task': 'Submit Magnus Health form', 'deadline': '2026-07-19'},
    ]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, overdue)
    assert result is not None
    hero, _ = result
    assert 'quiet' not in hero.lower(), (
        f"'All quiet' must not appear with overdue actions. Got: {hero!r}")
    assert '2' in hero, f"Expected count '2' in hero. Got: {hero!r}"
    assert 'need' in hero.lower(), f"Expected 'need' in hero. Got: {hero!r}"


def test_flag_on_tomorrow_empty_state_also_guarded(monkeypatch):
    """Flag ON: TOMORROW_EMPTY state with overdue action also suppresses quiet."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    overdue = [{'task': 'Renew library books', 'deadline': '2026-07-17'}]
    result = _horizon(s, DIGEST_STATE_TOMORROW_EMPTY, overdue)
    assert result is not None
    hero, _ = result
    assert 'quiet' not in hero.lower(), (
        f"Expected overdue guard to fire on TOMORROW_EMPTY. Got: {hero!r}")


def test_flag_on_future_only_actions_unaffected(monkeypatch):
    """Flag ON: actions with FUTURE deadlines are handled by the normal
    countdown path ('Clear until Thursday'), not by the overdue guard."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    future = [{'task': 'RSVP for birthday party', 'deadline': '2026-07-25'}]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, future)
    assert result is not None
    hero, _ = result
    # Future item → countdown hero, not the overdue guard
    assert 'still' not in hero.lower(), (
        f"Overdue guard should not fire for future actions. Got: {hero!r}")
    assert 'need' not in hero.lower() or 'thursday' in hero.lower() or (
        'clear' in hero.lower()), (
        f"Expected countdown hero for future action. Got: {hero!r}")


def test_flag_on_truly_empty_digest_keeps_all_quiet(monkeypatch):
    """Flag ON: no actions at all → 'All quiet' hero is correct and unchanged."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, [])
    assert result is not None
    hero, _ = result
    assert 'quiet' in hero.lower(), (
        f"Expected 'All quiet' for a truly empty digest. Got: {hero!r}")


def test_flag_on_dateless_actions_do_not_trigger_overdue_guard(monkeypatch):
    """Flag ON: actions with no deadline field are not counted as overdue."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    dateless = [{'task': 'Remember to ask about the field trip'}]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, dateless)
    assert result is not None
    hero, _ = result
    # Dateless actions are not overdue — 'All quiet' is correct.
    assert 'quiet' in hero.lower(), (
        f"Expected 'All quiet' for dateless actions. Got: {hero!r}")


def test_flag_on_mixed_overdue_and_future_actions_uses_countdown(monkeypatch):
    """Flag ON: when future actions exist alongside overdue ones, the normal
    countdown path fires (soonest_future_item finds the future action).
    The overdue guard only activates when soonest is None (all actions are past)."""
    monkeypatch.setenv('ALL_QUIET_OVERDUE_GUARD', '1')
    s = _sender()
    actions = [
        {'task': 'Late form', 'deadline': '2026-07-15'},      # overdue
        {'task': 'RSVP by Friday', 'deadline': '2026-07-24'},  # future
    ]
    result = _horizon(s, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions)
    assert result is not None
    hero, _ = result
    # soonest_future_item finds the Jul-24 action → countdown hero fires
    assert 'still' not in hero.lower(), (
        f"Overdue guard should not fire when future actions exist. Got: {hero!r}")
    assert 'quiet' not in hero.lower(), (
        f"All quiet should not fire when future actions exist. Got: {hero!r}")
