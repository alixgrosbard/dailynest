"""EMPTY_STATE_HIDDEN_GUARD (2026-07-07) — soften 'Nothing on the radar' when
hidden items exist.

When the digest state is TODAY_EMPTY_NO_TOMORROW (no visible items today or
tomorrow), but the hidden-items footer has items, the narrative should use calm
softer copy ('Quiet this morning.') instead of the assertive 'Nothing on the
radar.' — which contradicts a footer immediately below saying 'N items held.'

Tests drive _v2_narrative_html directly on a minimal DigestSender stub so the
render pipeline is not involved. The flag EMPTY_STATE_HIDDEN_GUARD_ENABLED is
toggle-tested in both OFF (default, byte-identical) and ON states.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
    DIGEST_STATE_TOMORROW_EMPTY,
)


class _FakeDB:
    def get_user_children(self, uid):
        return []

    def get_user(self, uid):
        return {'digest_time': '07:00', 'timezone': 'America/New_York'}


def _sender(monkeypatch, flag_on=False, has_hidden=False,
            evening=False, user_email='test@example.com'):
    monkeypatch.setenv(
        'EMPTY_STATE_HIDDEN_GUARD_ENABLED', '1' if flag_on else '0')
    # Disable the HERO_HORIZON countdown hero so state-driven copy is
    # directly reachable; otherwise it intercepts TODAY_EMPTY_NO_TOMORROW.
    monkeypatch.setenv('HERO_HORIZON_ENABLED', '0')
    s = DigestSender(None, 'https://dailynest.io', _FakeDB(), user_id='u1')
    s._cached_user_email = user_email
    # Freeze local hour so morning/evening logic is predictable.
    import datetime
    from zoneinfo import ZoneInfo
    hour = 19 if evening else 7
    s._v2_local_now_cache = datetime.datetime(
        2026, 7, 7, hour, 0, 0, tzinfo=ZoneInfo('America/New_York'))
    if has_hidden:
        s._v2_has_hidden_items = True
    return s


def _narrative(s, state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW):
    return s._v2_narrative_html({}, [], [], [], [], state=state)


# ---- flag OFF (default) — always 'Nothing on the radar.' -------------------

def test_flag_off_no_hidden_unchanged(monkeypatch):
    s = _sender(monkeypatch, flag_on=False, has_hidden=False)
    assert 'Nothing on the radar' in _narrative(s)


def test_flag_off_with_hidden_unchanged(monkeypatch):
    """Flag OFF: even when hidden items exist, copy stays 'Nothing on the radar.'"""
    s = _sender(monkeypatch, flag_on=False, has_hidden=True)
    assert 'Nothing on the radar' in _narrative(s)


# ---- flag ON, no hidden items — still 'Nothing on the radar.' --------------

def test_flag_on_no_hidden_unchanged(monkeypatch):
    """Flag ON but no hidden items: 'Nothing on the radar.' is still correct."""
    s = _sender(monkeypatch, flag_on=True, has_hidden=False)
    assert 'Nothing on the radar' in _narrative(s)


# ---- flag ON, hidden items exist — softer copy -----------------------------

def test_flag_on_with_hidden_morning(monkeypatch):
    s = _sender(monkeypatch, flag_on=True, has_hidden=True, evening=False)
    text = _narrative(s)
    assert 'Nothing on the radar' not in text
    assert 'Quiet this morning' in text


def test_flag_on_with_hidden_evening(monkeypatch):
    s = _sender(monkeypatch, flag_on=True, has_hidden=True, evening=True)
    text = _narrative(s)
    assert 'Nothing on the radar' not in text
    assert 'Quiet this evening' in text


# ---- other states are unaffected by the flag --------------------------------

def test_flag_on_other_state_with_hidden_unaffected(monkeypatch):
    """The guard only applies to TODAY_EMPTY_NO_TOMORROW, not other states."""
    s = _sender(monkeypatch, flag_on=True, has_hidden=True)
    # TOMORROW_EMPTY -> 'A quiet day ahead.' (not 'Nothing on the radar.')
    text = _narrative(s, state=DIGEST_STATE_TOMORROW_EMPTY)
    assert 'Quiet this morning' not in text
    assert 'Quiet this evening' not in text


def test_flag_on_with_tomorrow_items_unaffected(monkeypatch):
    """TODAY_EMPTY_WITH_TOMORROW state -> 'Here's what's coming up.' regardless."""
    s = _sender(monkeypatch, flag_on=True, has_hidden=True)
    text = _narrative(s, state=DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW)
    assert 'coming up' in text.lower()
    assert 'Quiet this morning' not in text
