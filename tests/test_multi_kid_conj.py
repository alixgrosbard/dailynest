"""MULTI_KID_CONJ (2026-07-07) — upgrade single-kid attribution to multi-kid
when item text contains an explicit "X & Y" / "X / Y" / "both X and Y"
conjunction where both names are registered kids.

Root cause: `_v2_render_time_route` skips further routing for items already
tagged to a specific non-Family kid. When a title/body says "Oliver & Millie
are invited" but the parser only caught Oliver, Millie was never promoted.

Fix: before the early `continue`, check the item's text for conjunction
patterns. If found and both names are registered, upgrade child to
comma-multi-kid (e.g. "millie,oliver"). The flag MULTI_KID_CONJ_ENABLED
gates the upgrade; it is DEFAULT OFF and byte-identical when off.

Tests drive `_v2_render_time_route` directly on a minimal DigestSender stub.
"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest
from digest_sender import DigestSender


class _FakeDB:
    def __init__(self, children):
        self._children = children

    def get_user_children(self, uid):
        return self._children

    def get_user(self, uid):
        return {'digest_time': '07:00', 'timezone': 'America/New_York'}


def _sender(monkeypatch, children, flag_on=False):
    monkeypatch.setenv('MULTI_KID_CONJ_ENABLED', '1' if flag_on else '0')
    s = DigestSender(None, 'https://dailynest.io', _FakeDB(children), user_id='u1')
    return s


OLIVER_MILLIE = [
    {'name': 'Oliver', 'grade': 3, 'school': 'PS9'},
    {'name': 'Millie', 'grade': 1, 'school': 'PS9'},
]

BENJI_JONAH = [
    {'name': 'Benji', 'grade': 4, 'school': 'ECFS'},
    {'name': 'Jonah', 'grade': 2, 'school': 'ECFS'},
]


def _route_one(s, item):
    out = s._v2_render_time_route([item])
    assert len(out) == 1, 'item must not be dropped'
    return out[0].get('child') or out[0].get('child_name') or ''


# ---- flag OFF — no upgrade, item stays as-parsed ----------------------------

def test_flag_off_ampersand_stays_single(monkeypatch):
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=False)
    item = {'title': 'Oliver & Millie invited', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    # flag OFF: must not change attribution
    assert child.lower() == 'oliver'


def test_flag_off_both_and_stays_single(monkeypatch):
    s = _sender(monkeypatch, BENJI_JONAH, flag_on=False)
    item = {'title': 'Trip for both Benji and Jonah', 'child': 'jonah', 'source_sender': 'ecfs.org'}
    child = _route_one(s, item)
    assert child.lower() == 'jonah'


# ---- flag ON — conjunction patterns upgrade to multi-kid --------------------

def test_flag_on_ampersand_upgrades(monkeypatch):
    """'Oliver & Millie' in title → comma multi-kid."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Oliver & Millie invited to party', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    assert sorted(child.lower().split(',')) == ['millie', 'oliver']


def test_flag_on_slash_upgrades(monkeypatch):
    """'Oliver / Millie' in title → comma multi-kid."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Oliver / Millie class event', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    assert sorted(child.lower().split(',')) == ['millie', 'oliver']


def test_flag_on_both_and_upgrades(monkeypatch):
    """'both Benji and Jonah' in title → comma multi-kid."""
    s = _sender(monkeypatch, BENJI_JONAH, flag_on=True)
    item = {'title': 'Trip for both Benji and Jonah', 'child': 'jonah', 'source_sender': 'ecfs.org'}
    child = _route_one(s, item)
    assert sorted(child.lower().split(',')) == ['benji', 'jonah']


def test_flag_on_conjunction_in_description(monkeypatch):
    """Conjunction in description, not title."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Class event', 'description': 'For Oliver & Millie',
            'child': 'millie', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    assert sorted(child.lower().split(',')) == ['millie', 'oliver']


def test_flag_on_only_one_registered_no_upgrade(monkeypatch):
    """'Oliver & Sam' where Sam is not a registered kid → no upgrade."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Oliver & Sam soccer', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    # Sam is not a registered kid, so no upgrade
    assert child.lower() == 'oliver'


def test_flag_on_family_item_not_affected(monkeypatch):
    """Family items go through the normal routing; this test confirms no regression."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'School Fair', 'child': 'Family', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    # Family items follow normal routing — could become Oliver or Millie or stay Family
    # Just confirm it doesn't crash or lose the item
    assert child  # non-empty


def test_flag_on_single_kid_no_sibling_no_upgrade(monkeypatch):
    """Single-kid household: no second name to upgrade to."""
    s = _sender(monkeypatch, [{'name': 'Oliver', 'grade': 3, 'school': 'PS9'}], flag_on=True)
    item = {'title': 'Oliver invited', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    assert child.lower() == 'oliver'


def test_flag_on_already_multi_kid_unchanged(monkeypatch):
    """Item already tagged to both kids — no change needed, no crash."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Oliver & Millie party', 'child': 'millie,oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    # Already multi; routing logic may leave as-is or re-confirm
    assert 'millie' in child.lower()
    assert 'oliver' in child.lower()


def test_flag_on_no_conjunction_stays_single(monkeypatch):
    """No conjunction in text → no upgrade; item stays on the originally tagged kid."""
    s = _sender(monkeypatch, OLIVER_MILLIE, flag_on=True)
    item = {'title': 'Oliver class trip', 'child': 'oliver', 'source_sender': 'ps9.org'}
    child = _route_one(s, item)
    assert child.lower() == 'oliver'


def test_flag_on_ampersand_with_spaces_upgrades(monkeypatch):
    """'Benji & Jonah' with spaces around & upgrades."""
    s = _sender(monkeypatch, BENJI_JONAH, flag_on=True)
    item = {'task': 'Permission slip for Benji & Jonah', 'child': 'benji', 'source_sender': 'ecfs.org'}
    child = _route_one(s, item)
    assert sorted(child.lower().split(',')) == ['benji', 'jonah']
