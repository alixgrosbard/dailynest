"""HERO_WITH_TOMORROW_FIX — hero for DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW.

Root defect (2026-07-14): when today is empty but tomorrow has items, the
pre-send subject correctly leads with tomorrow's event ('Jack & Lucie have
Water Day tomorrow') while the hero says 'Today's clear, Alix.' — hero and
subject describe different moments. Pre-send review flagged this twice on
2026-07-14 for alixgrosbard@gmail.com.

When HERO_WITH_TOMORROW_FIX=1: the TODAY_EMPTY_WITH_TOMORROW hero uses the
same 'Tomorrow: <event>' template as TOMORROW_POPULATED so the hero agrees
with the subject. Flag OFF: byte-identical to existing 'Today's clear' copy.
"""
import datetime
import os

import pytz
import pytest

from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TOMORROW_POPULATED,
)

_TZ = pytz.timezone('America/New_York')
_TODAY = (2026, 7, 14, 7, 0)
_TOMORROW_STR = '2026-07-15'


def _sender(name='Alix', today=_TODAY):
    s = DigestSender.__new__(DigestSender)
    s._v2_local_now_cache = _TZ.localize(datetime.datetime(*today))
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._recipient_first_name_override = name
    s._v2_marquee_time_aware = lambda: False
    s._v2_evening_actual = lambda: False
    return s


def _hero(s, this_week, state, actions=None, coming_up=None):
    coral, _ = s._v2_compose_daily_headline(
        [], actions or [], this_week, state=state, coming_up=coming_up or [])
    return coral


WATER_DAY = [{'title': 'Water Day', 'date': _TOMORROW_STR, 'child': 'Jack,Lucie'}]
WATER_DAY_ACTION = [{'task': 'Pack towel for Water Day',
                     'deadline': _TOMORROW_STR, 'child': 'Jack'}]


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv('HERO_WITH_TOMORROW_FIX', '1')
    # Ensure HERO_HORIZON_ENABLED doesn't interfere: it only handles other states.
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.setenv('HERO_WITH_TOMORROW_FIX', '0')
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)


# ---- flag ON: leads with tomorrow's event ------------------------------------

def test_single_tomorrow_event_title(flag_on):
    s = _sender()
    assert _hero(s, WATER_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW) == \
        "Tomorrow: Water Day"


def test_single_tomorrow_action_title(flag_on):
    s = _sender()
    assert _hero(s, [], DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
                 actions=WATER_DAY_ACTION) == "Tomorrow: Pack towel for Water Day"


def test_multiple_tomorrow_items(flag_on):
    s = _sender()
    two_events = [
        {'title': 'Water Day', 'date': _TOMORROW_STR, 'child': 'Jack'},
        {'title': 'Spirit Day', 'date': _TOMORROW_STR, 'child': 'Lucie'},
    ]
    assert _hero(s, two_events, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW) == \
        "Tomorrow: 2 items"


def test_kid_only_fallback(flag_on):
    s = _sender()
    no_title = [{'title': '', 'date': _TOMORROW_STR, 'child': 'Jack'}]
    result = _hero(s, no_title, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW)
    assert result == "Tomorrow: Jack's day"


def test_no_emdash_or_exclamation(flag_on):
    s = _sender()
    hero = _hero(s, WATER_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW)
    assert '!' not in hero
    assert '—' not in hero and '--' not in hero


# ---- flag OFF: byte-identical to today behavior ------------------------------

def test_flag_off_keeps_todays_clear(flag_off):
    s = _sender()
    assert _hero(s, WATER_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW) == \
        "Today's clear, Alix"


def test_flag_off_no_name(flag_off):
    s = _sender(name='')
    assert _hero(s, WATER_DAY, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW) == \
        "Today's clear"


def test_flag_off_other_states_untouched(flag_off):
    s = _sender()
    # TODAY_EMPTY_NO_TOMORROW is handled by hero_horizon, not this fix.
    hero = _hero(s, WATER_DAY, DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    # Hero horizon sees this_week and counts down; our fix doesn't touch it.
    assert 'Today' not in hero or 'clear' in hero.lower()


# ---- edge case: flag ON, tomorrow empty (state mismatch protection) ----------

def test_flag_on_no_tomorrow_items_falls_back(flag_on):
    # State says WITH_TOMORROW but no tomorrow items found (defensive).
    s = _sender()
    past_event = [{'title': 'Old Event', 'date': '2026-07-10', 'child': 'Jack'}]
    result = _hero(s, past_event, DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW)
    assert result == "Today's clear, Alix"


# ---- non-regression: TOMORROW_POPULATED is unchanged ------------------------

def test_tomorrow_populated_unchanged(flag_on):
    s = _sender()
    hero = _hero(s, WATER_DAY, DIGEST_STATE_TOMORROW_POPULATED)
    assert hero == "Tomorrow: Water Day"
