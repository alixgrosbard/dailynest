"""PAST_DEADLINE_FILTER (2026-07-07) — drop action items whose deadline has
already passed when PAST_DEADLINE_FILTER_ENABLED=1.

`_v2_bucket_items` processes parsed_data items before rendering. The existing
`_has_passed_today` guard only drops items whose clock-time has passed *today*.
Items from previous days with a deadline < today survived because:
  - `get_open_action_items()` (DB path) correctly filters deadline >= today, but
  - freshly-parsed items injected this run bypass the DB gate entirely.

Fix: inside the action_items loop (and items_to_bring), when the flag is ON,
skip any item whose deadline (or date_needed) is strictly < today_str.

Tests drive `_v2_bucket_items` on a minimal DigestSender stub so no DB is needed.
Flag is toggle-tested in both OFF (default, byte-identical) and ON states.
"""
import os
import sys
import datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from digest_sender import DigestSender


class _FakeDB:
    def get_user_children(self, uid):
        return []

    def get_user(self, uid):
        return {'digest_time': '07:00', 'timezone': 'America/New_York'}


def _sender(monkeypatch, flag_on=False):
    monkeypatch.setenv(
        'PAST_DEADLINE_FILTER_ENABLED', '1' if flag_on else '0')
    s = DigestSender(None, 'https://dailynest.io', _FakeDB(), user_id='u1')
    return s


def _today():
    return datetime.date.today().isoformat()


def _yesterday():
    return (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


def _tomorrow():
    return (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


def _bucket_actions(s, items):
    """Run _v2_bucket_items on a minimal parsed_data dict; return the action list."""
    parsed_data = {'action_items': items, 'events': []}
    _, actions, _, _ = s._v2_bucket_items(parsed_data)
    return actions


def _bucket_actions_bring(s, items):
    """Run _v2_bucket_items with items_to_bring; return the action list (items_to_bring are merged in)."""
    parsed_data = {'action_items': [], 'items_to_bring': items, 'events': []}
    _, actions, _, _ = s._v2_bucket_items(parsed_data)
    return actions


# ---- flag OFF (default) — past-deadline items pass through -------------------

def test_flag_off_past_deadline_passes(monkeypatch):
    s = _sender(monkeypatch, flag_on=False)
    item = {'task': 'RSVP to gala', 'deadline': _yesterday(), 'child': 'Family'}
    result = _bucket_actions(s, [item])
    titles = [a.get('task') or a.get('item') or '' for a in result]
    assert any('RSVP' in t for t in titles), "flag OFF must pass through past-deadline items"


def test_flag_off_future_deadline_passes(monkeypatch):
    s = _sender(monkeypatch, flag_on=False)
    item = {'task': 'Return permission slip', 'deadline': _tomorrow(), 'child': 'Family'}
    result = _bucket_actions(s, [item])
    assert len(result) >= 1


def test_flag_off_no_deadline_passes(monkeypatch):
    s = _sender(monkeypatch, flag_on=False)
    item = {'task': 'Bring snacks', 'child': 'Family'}
    result = _bucket_actions(s, [item])
    assert len(result) >= 1


# ---- flag ON — past-deadline items dropped -----------------------------------

def test_flag_on_yesterday_deadline_dropped(monkeypatch):
    s = _sender(monkeypatch, flag_on=True)
    item = {'task': 'RSVP to gala', 'deadline': _yesterday(), 'child': 'Family'}
    result = _bucket_actions(s, [item])
    tasks = [a.get('task') or '' for a in result]
    assert not any('RSVP' in t for t in tasks), "past-deadline item must be dropped when flag ON"


def test_flag_on_today_deadline_kept(monkeypatch):
    """Today's deadline is NOT past — must not be dropped."""
    s = _sender(monkeypatch, flag_on=True)
    item = {'task': 'Return library books', 'deadline': _today(), 'child': 'Family'}
    result = _bucket_actions(s, [item])
    tasks = [a.get('task') or '' for a in result]
    assert any('library' in t.lower() for t in tasks), "today-deadline item must survive"


def test_flag_on_future_deadline_kept(monkeypatch):
    s = _sender(monkeypatch, flag_on=True)
    item = {'task': 'Return permission slip', 'deadline': _tomorrow(), 'child': 'Family'}
    result = _bucket_actions(s, [item])
    assert len(result) >= 1


def test_flag_on_no_deadline_kept(monkeypatch):
    """No deadline field → no filter (fail-open)."""
    s = _sender(monkeypatch, flag_on=True)
    item = {'task': 'Bring snacks', 'child': 'Family'}
    result = _bucket_actions(s, [item])
    assert len(result) >= 1


def test_flag_on_empty_deadline_kept(monkeypatch):
    """Empty string deadline → no filter (fail-open)."""
    s = _sender(monkeypatch, flag_on=True)
    item = {'task': 'Bring snacks', 'deadline': '', 'child': 'Family'}
    result = _bucket_actions(s, [item])
    assert len(result) >= 1


def test_flag_on_drops_past_keeps_future(monkeypatch):
    """Mixed batch: past is dropped, future survives."""
    s = _sender(monkeypatch, flag_on=True)
    items = [
        {'task': 'Old task', 'deadline': _yesterday(), 'child': 'Family'},
        {'task': 'Upcoming task', 'deadline': _tomorrow(), 'child': 'Family'},
    ]
    result = _bucket_actions(s, items)
    tasks = [a.get('task') or '' for a in result]
    assert not any('Old' in t for t in tasks), "past item must be dropped"
    assert any('Upcoming' in t for t in tasks), "future item must survive"


# ---- items_to_bring (date_needed field) --------------------------------------

def test_flag_on_bring_past_date_needed_dropped(monkeypatch):
    s = _sender(monkeypatch, flag_on=True)
    item = {'item': 'Rain jacket', 'date_needed': _yesterday(), 'child': 'Family'}
    result = _bucket_actions_bring(s, [item])
    items_found = [a.get('item') or '' for a in result]
    assert not any('jacket' in i.lower() for i in items_found), \
        "past date_needed item must be dropped when flag ON"


def test_flag_on_bring_future_date_kept(monkeypatch):
    s = _sender(monkeypatch, flag_on=True)
    item = {'item': 'Lunch box', 'date_needed': _tomorrow(), 'child': 'Family'}
    result = _bucket_actions_bring(s, [item])
    assert len(result) >= 1


def test_flag_off_bring_past_date_passes(monkeypatch):
    s = _sender(monkeypatch, flag_on=False)
    item = {'item': 'Rain jacket', 'date_needed': _yesterday(), 'child': 'Family'}
    result = _bucket_actions_bring(s, [item])
    items_found = [a.get('item') or '' for a in result]
    assert any('jacket' in i.lower() for i in items_found), \
        "flag OFF must pass through past date_needed items"
