"""Countdown hero (HERO_HORIZON_ENABLED, 4-account cohort).

Founder 2026-07-05: her live digest showed hero "All clear, Alix." + narrative
"Nothing on the radar." directly above a populated This Week list (Favorite Team
Day, Thursday, Jack & Lucie). The empty-state copy only considered today/tomorrow
and contradicted the body. The countdown hero replaces it with a coherence guard
that counts down to the soonest rendered survivor.
"""
import datetime
import html as _html
import re

import pytz
import pytest

from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
    DIGEST_STATE_TOMORROW_EMPTY,
)

COHORT = 'alixgrosbard@gmail.com'


@pytest.fixture(autouse=True)
def _default_on(monkeypatch):
    # Default ON for the cohort — no env needed; clear any inherited off-value.
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)


def _sender(email=COHORT, today=(2026, 7, 6, 7, 0), name='Alix', evening=False):
    s = DigestSender.__new__(DigestSender)
    s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
        datetime.datetime(*today))
    s._cached_user_email = email
    s._recipient_first_name_override = name
    s._v2_marquee_time_aware = lambda: False
    s._v2_evening_actual = lambda: evening
    return s


def _hero(s, this_week, state, actions=None, coming_up=None):
    coral, _ = s._v2_compose_daily_headline(
        [], actions or [], this_week, state=state, coming_up=coming_up or [])
    return coral


def _narr(s, this_week, state, actions=None, coming_up=None):
    out = s._v2_narrative_html({}, [], actions or [], this_week,
                               coming_up or [], state=state)
    # Strip tags + unescape entities (the renderer HTML-escapes ' and &).
    return _html.unescape(re.sub(r'<[^>]+>', '', out))


FTD = [{'title': 'Favorite Team Day', 'date': '2026-07-09', 'child': 'Jack,Lucie'}]


# ---- the founder's exact case ---------------------------------------------

def test_founder_case_hero_and_narrative():
    s = _sender()  # today = Mon 2026-07-06; Favorite Team Day = Thu 2026-07-09
    assert _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'Nothing until Thursday'
    narr = _narr(_sender(), FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert narr == "Next up: Jack & Lucie's Favorite Team Day. Nothing needs you before then."


def test_founder_case_never_says_all_clear_or_radar():
    s = _sender()
    assert 'All clear' not in _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert 'Nothing on the radar' not in _narr(
        _sender(), FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)


# ---- weekday / >6-day forms -----------------------------------------------

def test_within_week_uses_weekday():
    s = _sender()
    # day-after-tomorrow (Wed) — within 6 days
    tw = [{'title': 'Recital', 'date': '2026-07-08', 'child': 'Mia'}]
    assert _hero(s, tw, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'Nothing until Wednesday'


def test_beyond_six_days_uses_clear_this_week_and_dates_narrative():
    s = _sender()
    tw = [{'title': 'Camp Ramapo Picnic', 'date': '2026-07-20', 'child': 'Jack'}]
    assert _hero(s, tw, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'Clear this week'
    narr = _narr(_sender(), tw, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert narr == "Next up: Jack's Camp Ramapo Picnic on July 20. Nothing needs you before then."


def test_coming_up_item_counts_as_future():
    s = _sender()
    cu = [{'title': 'Book Fair', 'start_time': '2026-07-10', 'child': 'Family'}]
    assert _hero(s, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, coming_up=cu) == 'Nothing until Friday'
    narr = _narr(_sender(), [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, coming_up=cu)
    # Family item -> no possessive.
    assert narr == "Next up: Book Fair. Nothing needs you before then."


# ---- truly empty ----------------------------------------------------------

def test_truly_empty_says_all_quiet():
    s = _sender()
    assert _hero(s, [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'All quiet, Alix'
    narr = _narr(_sender(), [], DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert narr == "We're watching the inbox. You'll know the moment something needs you."


# ---- states left unchanged ------------------------------------------------

def test_with_tomorrow_state_unchanged():
    # Tomorrow is populated -> not a today+tomorrow-empty case; existing copy.
    s = _sender()
    assert _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW) == "Today's clear, Alix"


def test_populated_today_unchanged():
    s = _sender()
    # A today item -> populated hero path (count/title), never the countdown.
    tw = [{'title': 'Soccer', 'date': '2026-07-06', 'child': 'Jack'}]
    assert _hero(s, tw, None) in ('Jack: Soccer', 'Soccer')


def test_tomorrow_empty_evening_uses_countdown():
    s = _sender(today=(2026, 7, 6, 20, 0), evening=True)
    assert _hero(s, FTD, DIGEST_STATE_TOMORROW_EMPTY) == 'Nothing until Thursday'


# ---- gating ---------------------------------------------------------------

def test_fleet_non_cohort_gets_countdown(monkeypatch):
    # FLEET as of 2026-07-06: every mailbox gets the countdown hero; the old
    # contradictory empty copy is gone unless the kill switch is off.
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)
    s = _sender(email='someone@else.com')
    assert _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'Nothing until Thursday'
    assert _narr(_sender(email='someone@else.com'), FTD,
                 DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW).startswith('Next up:')


def test_kill_switch_byte_identical(monkeypatch):
    monkeypatch.setenv('HERO_HORIZON_ENABLED', 'off')
    s = _sender()
    assert _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW) == 'All clear, Alix'


# ---- coherence guard + copy hygiene ---------------------------------------

def test_coherence_guard_forces_countdown_when_future_exists():
    # Even in the NO_TOMORROW state whose fixed copy is 'All clear', a future
    # item flips it to the countdown form.
    s = _sender()
    hero = _hero(s, FTD, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert hero.startswith('Nothing until')


def test_no_emdash_or_exclamation():
    s = _sender()
    for state, tw, cu in [
        (DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, FTD, []),
        (DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW, [], []),
    ]:
        hero = _hero(_sender(), tw, state, coming_up=cu)
        narr = _narr(_sender(), tw, state, coming_up=cu)
        for s_ in (hero, narr):
            assert '!' not in s_
            assert '—' not in s_ and '--' not in s_
