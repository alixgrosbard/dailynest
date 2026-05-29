"""B-10: end-to-end coverage for the hidden-items footer.

Verifies:
1. DB schema migration adds hidden_at + hidden_reason columns
2. mark_event_hidden / unhide_event work
3. mark_action_hidden / unhide_action work
4. get_hidden_items_for_user_since returns the right rows in the right shape
5. _v2_render_hidden_items_block produces "We hid the following..." HTML
   with Add buttons
6. signed_unhide_url + verify_unhide_token round-trip
"""
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def db_path(monkeypatch):
    """Fresh DB per test so hidden-state doesn't bleed."""
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def db(db_path):
    from database import Database
    return Database(db_path)


@pytest.fixture
def sender():
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s.user_id = 'test-uid-1'
    s.base_url = 'https://dailynest.io'
    s.db = None
    return s


# ----- Schema migration -----------------------------------------

def test_hidden_at_column_exists_on_events(db):
    """If we can SELECT the column without error, the migration worked."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT hidden_at FROM pending_events LIMIT 1')


def test_hidden_reason_column_exists_on_events(db):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT hidden_reason FROM pending_events LIMIT 1')


def test_hidden_columns_exist_on_actions(db):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT hidden_at, hidden_reason FROM action_items LIMIT 1')


# ----- mark_event_hidden / unhide_event -------------------------

def test_mark_event_hidden_sets_columns(db):
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='5th Grade Celebration',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    assert db.mark_event_hidden(uid, eid, 'grade_mismatch') is True
    assert db.is_event_hidden(eid) is True


def test_unhide_event_clears_columns(db):
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='5th Grade Celebration',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    assert db.is_event_hidden(eid) is True
    assert db.unhide_event(uid, eid) is True
    assert db.is_event_hidden(eid) is False


def test_mark_action_hidden_and_unhide(db):
    uid = 'u1'
    item_id = str(uuid.uuid4())
    db.add_action_item(
        item_id=item_id,
        task='Sign up for Before School Music (rising 4th and 5th graders)',
        user_id=uid, deadline='2026-06-15', urgency='low',
        child_name='Family', source_email_id='', source_subject='',
        item_type='action', activity_type='school', priority=False,
    )
    assert db.mark_action_hidden(uid, item_id, 'grade_mismatch') is True
    assert db.is_action_hidden(item_id) is True
    assert db.unhide_action(uid, item_id) is True
    assert db.is_action_hidden(item_id) is False


# ----- get_hidden_items_for_user_since --------------------------

def test_get_hidden_items_returns_recent_hidden(db):
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='5th Grade Celebration',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='gmail123', source_subject='ECFS Newsletter',
        source_sender='', user_id=uid, memory_type='durable',
        activity_type='school', priority=False,
    )
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert len(result['events']) == 1
    assert result['events'][0]['title'] == '5th Grade Celebration'
    assert result['events'][0]['hidden_reason'] == 'grade_mismatch'
    assert result['actions'] == []


def test_get_hidden_items_filters_by_since(db):
    """Old hidden items (before since cutoff) shouldn't appear."""
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='Ancient Event',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    # since = 2 days FROM NOW -> nothing should be after that
    future = (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, future)
    assert result['events'] == []


def test_get_hidden_items_does_not_return_unhidden(db):
    """Items that were hidden then unhidden shouldn't appear."""
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='Was hidden', start_time='2026-06-08',
        end_time=None, description='', all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    db.unhide_event(uid, eid)
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['events'] == []


# ----- signed_unhide_url + verify_unhide_token round-trip -------

def test_signed_unhide_url_round_trip():
    from digest_sender import signed_unhide_url, verify_unhide_token
    uid = 'user-abc'
    eid = 'event-xyz'
    url = signed_unhide_url('https://dailynest.io', uid, 'event', eid)
    assert url.startswith('https://dailynest.io/digest/unhide/event/event-xyz')
    # Pull the token out of the URL
    token = url.rsplit('t=', 1)[1]
    assert verify_unhide_token(uid, 'event', eid, token) is True


def test_signed_unhide_url_rejects_tampered_token():
    from digest_sender import verify_unhide_token
    assert verify_unhide_token('user-abc', 'event', 'event-xyz', 'badbad') is False


def test_signed_unhide_url_rejects_wrong_user():
    from digest_sender import signed_unhide_url, verify_unhide_token
    url = signed_unhide_url('https://dailynest.io', 'user-abc', 'event', 'event-xyz')
    token = url.rsplit('t=', 1)[1]
    # Different user, same item -> reject
    assert verify_unhide_token('user-DIFFERENT', 'event', 'event-xyz', token) is False


# ----- _v2_render_hidden_items_block ----------------------------

def test_render_hidden_block_empty_returns_empty_string(sender):
    assert sender._v2_render_hidden_items_block({}) == ''
    assert sender._v2_render_hidden_items_block({'events': [], 'actions': []}) == ''
    assert sender._v2_render_hidden_items_block(None) == ''


def test_render_hidden_block_has_headline(sender):
    hidden = {
        'events': [{
            'event_id': 'ev1',
            'title': '5th Grade Celebration',
            'child': 'Family',
        }],
        'actions': [],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    assert "We hid the following items because they aren't relevant" in html
    assert 'Click "Add" if any of them should be added back' in html


def test_render_hidden_block_includes_title_and_add(sender):
    hidden = {
        'events': [{
            'event_id': 'ev1',
            'title': '5th Grade Celebration',
            'child': 'Family',
        }],
        'actions': [],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    assert '5th Grade Celebration' in html
    assert '>Add</a>' in html
    assert '/digest/unhide/event/ev1' in html


def test_render_hidden_block_renders_actions_too(sender):
    hidden = {
        'events': [],
        'actions': [{
            'item_id': 'ac1',
            'task': 'Sign up for Before School Music',
            'child': 'Jack',
        }],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    assert 'Sign up for Before School Music' in html
    assert '/digest/unhide/action/ac1' in html


def test_render_hidden_block_skips_rows_missing_id(sender):
    hidden = {
        'events': [
            {'event_id': '', 'title': 'No id', 'child': 'Family'},
            {'event_id': 'ev1', 'title': 'Has id', 'child': 'Family'},
        ],
        'actions': [],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    assert 'No id' not in html
    assert 'Has id' in html
