"""Door-blank must not print Family, fill a sibling, or text a leftover name.

Marker-gated: no door_kid_source → existing resolver behavior (Family when
BLANK_ATTRIBUTION is off).
"""
import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender
from enrollment_attribution import resolve_enrolled_kids
import sms_moments


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + '/door_blank.db')
    uid = db.create_user('doorblank@example.com', 'g-door', 'Door User')
    s = DigestSender(gmail_client=MagicMock(), base_url='http://localhost:5000',
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for f in ('PROGRAM_PREFIX_ENABLED', 'BLANK_ATTRIBUTION_ENABLED',
              'ENROLLMENT_PILL_ENABLED', 'CLUE_ATTRIBUTION_ENABLED'):
        monkeypatch.delenv(f, raising=False)


def test_door_blank_never_prints_family_even_when_blank_attr_off(sender):
    item = {
        'title': 'ECFS weekly newsletter',
        'child': '',
        'door_kid_source': 'blank',
    }
    pill, title = sender._v2_resolve_pill(item, 'ECFS weekly newsletter')
    assert pill is None
    assert title == 'ECFS weekly newsletter'


def test_door_blank_beats_coerced_family_child(sender):
    """Assembly may have already written Family onto a blank child."""
    item = {
        'title': 'ECFS weekly newsletter',
        'child': 'Family',
        'door_kid_source': 'blank',
    }
    pill, _ = sender._v2_resolve_pill(item, 'ECFS weekly newsletter')
    assert pill is None


def test_no_stamp_still_prints_family_when_flags_off(sender):
    item = {'title': 'ECFS weekly newsletter', 'child': ''}
    pill, _ = sender._v2_resolve_pill(item, 'ECFS weekly newsletter')
    assert pill == 'Family'


def test_enrollment_fill_refuses_door_blank():
    kids = [{'name': 'Eddie', 'camp': 'NORY', 'school': 'Fieldston Middle'}]
    item = {
        'title': 'NORY Explorers Week 3',
        'source_sender': 'NORY <hello@nory.com>',
        'child': '',
        'door_kid_source': 'blank',
    }
    assert resolve_enrolled_kids(item, kids, current_label='') is None


def test_sms_honors_door_blank():
    events = [{
        'title': 'Spirit wear due tomorrow',
        'child_name': 'Eddie',
        'door_kid_source': 'blank',
        'event_id': 'e1',
        'source_email_id': 'g1',
        'created_at': '2026-01-01 00:00:00',
        'start_time': '2026-07-10',
    }]
    # qualify_items needs a surfaced gear/form item. Use an action form.
    actions = [{
        'task': 'Return the health form',
        'item_type': 'form',
        'child_name': 'Eddie',
        'door_kid_source': 'blank',
        'item_id': 'a1',
        'source_email_id': 'g1',
        'created_at': '2026-01-01 00:00:00',
        'deadline': '2026-07-10',
    }]
    items = sms_moments.qualify_items([], actions, '2026-07-09 11:00:00')
    assert items
    assert items[0]['kid'] == ''


def test_sms_keeps_named_kid_without_blank_stamp():
    actions = [{
        'task': 'Return the health form',
        'item_type': 'form',
        'child_name': 'Eddie',
        'item_id': 'a1',
        'source_email_id': 'g1',
        'created_at': '2026-01-01 00:00:00',
        'deadline': '2026-07-10',
    }]
    items = sms_moments.qualify_items([], actions, '2026-07-09 11:00:00')
    assert items
    assert items[0]['kid'] == 'Eddie'
