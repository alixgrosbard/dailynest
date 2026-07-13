"""HORIZON_ACTION_POSS_FIX — skip possessive prefix in 'Next up' narrative when
the action title starts with an imperative verb.

Root defect: _v2_hero_horizon always prepends a possessive label ("Jonah's ")
to the 'Next up' core. For EVENT titles (noun phrases) this works: "Jonah's
Soccer practice." For ACTION titles starting with an imperative verb it reads
as garbled: "Jonah's Review Hannah Senesh TADS invoice." — 2026-07-12
spot-check (joshgold: 'the possessive crammed onto the front makes it sound
like broken text').
"""
import datetime
import html as _html
import re

import pytest

from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    _horizon_imperative_start,
)

COHORT = 'alixgrosbard@gmail.com'


@pytest.fixture(autouse=True)
def _default_flags(monkeypatch):
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)
    monkeypatch.delenv('HORIZON_ACTION_POSS_FIX', raising=False)


def _sender(today=(2026, 7, 12, 8, 0)):
    s = DigestSender.__new__(DigestSender)
    s._v2_now_local = lambda: datetime.datetime(*today)
    s._cached_user_email = COHORT
    s._v2_evening_actual = lambda: False
    return s


def _narr(s, this_week, state, actions=None, coming_up=None):
    html_out = s._v2_narrative_html(
        {}, [], actions or [], this_week, coming_up or [], state=state)
    return _html.unescape(re.sub(r'<[^>]+>', '', html_out)).strip()


# ---- imperative-start detector ----------------------------------------------

def test_imperative_start_review():
    assert _horizon_imperative_start('Review Hannah Senesh TADS invoice')


def test_imperative_start_complete():
    assert _horizon_imperative_start('Complete and bring Julian registration')


def test_imperative_start_submit():
    assert _horizon_imperative_start('Submit the permission slip')


def test_imperative_start_confirm():
    assert _horizon_imperative_start('Confirm final photo selections')


def test_non_imperative_soccer():
    assert not _horizon_imperative_start('Soccer practice')


def test_non_imperative_birthday():
    assert not _horizon_imperative_start("Rory's 3rd Birthday Party")


def test_non_imperative_water_day():
    assert not _horizon_imperative_start('Water Day (Week 3)')


def test_non_imperative_empty():
    assert not _horizon_imperative_start('')


def test_non_imperative_none():
    assert not _horizon_imperative_start(None)


# ---- flag-OFF: existing behavior (possessive + verb ships) ------------------

def test_flag_off_possessive_ships_for_imperative_action(monkeypatch):
    """Flag OFF: possessive still prepends even for imperative-verb actions
    (documents the pre-fix behavior)."""
    monkeypatch.delenv('HORIZON_ACTION_POSS_FIX', raising=False)
    s = _sender()
    # Action item due future date, imperative title.
    actions = [{'task': 'Review Hannah Senesh TADS invoice',
                'deadline': '2026-07-14', 'child': 'Jonah'}]
    text = _narr(s, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions=actions)
    # Flag OFF: possessive ships ("Jonah's Review...").
    assert "Jonah's" in text, (
        f"Flag OFF: possessive should appear for imperative action. Got: {text!r}")


# ---- flag-ON: possessive dropped for imperative verbs -----------------------

def test_flag_on_possessive_dropped_for_review_action(monkeypatch):
    """Flag ON: 'Jonah's Review...' becomes 'Review...' in the narrative."""
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    s = _sender()
    actions = [{'task': 'Review Hannah Senesh TADS invoice',
                'deadline': '2026-07-14', 'child': 'Jonah'}]
    text = _narr(s, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions=actions)
    assert "Jonah's Review" not in text, (
        f"Flag ON: 'Jonah's Review...' should not appear. Got: {text!r}")
    assert 'Review' in text or 'Nothing needs you' in text, (
        f"Core title or fallback should still appear. Got: {text!r}")


def test_flag_on_possessive_kept_for_noun_event(monkeypatch):
    """Flag ON: possessive is preserved for noun-phrase event titles."""
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    s = _sender()
    this_week = [{'title': 'Soccer practice', 'date': '2026-07-14',
                  'child': 'Jonah'}]
    text = _narr(s, this_week, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert "Jonah's" in text, (
        f"Flag ON: possessive should stay for noun event. Got: {text!r}")


def test_flag_on_possessive_kept_for_party_event(monkeypatch):
    """Flag ON: possessive stays for party event ('Jonah's Birthday Party')."""
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    s = _sender()
    # Event (not action — no 'deadline' key) with noun title.
    this_week = [{'title': "Rory's 3rd Birthday Party", 'date': '2026-07-26',
                  'child': 'Millie'}]
    text = _narr(s, this_week, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert "Millie's" in text, (
        f"Flag ON: possessive should stay for party event. Got: {text!r}")


def test_flag_on_complete_action_drops_possessive(monkeypatch):
    """Flag ON: 'Complete and bring...' imperative drops the possessive."""
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    s = _sender()
    actions = [{'task': 'Complete and bring Julian registration forms',
                'deadline': '2026-07-15', 'child': 'Julian'}]
    text = _narr(s, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions=actions)
    assert "Julian's Complete" not in text, (
        f"Flag ON: 'Julian's Complete...' should not appear. Got: {text!r}")


def test_flag_on_byte_identical_when_no_child(monkeypatch):
    """Flag ON: family/unknown item (no possessive to begin with) is unaffected."""
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    s_on = _sender()
    monkeypatch.delenv('HORIZON_ACTION_POSS_FIX', raising=False)
    s_off = _sender()
    actions = [{'task': 'Review the permission slip',
                'deadline': '2026-07-14', 'child': 'family'}]
    t_off = _narr(s_off, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions=actions)
    monkeypatch.setenv('HORIZON_ACTION_POSS_FIX', '1')
    t_on = _narr(s_on, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, actions=actions)
    assert t_off == t_on, (
        "Family-attributed items have no possessive regardless of flag")
