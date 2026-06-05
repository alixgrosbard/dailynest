"""B-10: end-to-end coverage for the hidden-items footer.

Verifies:
1. DB schema migration adds hidden_at + hidden_reason columns
2. mark_event_hidden / unhide_event work
3. mark_action_hidden / unhide_action work
4. get_hidden_items_for_user_since returns the right rows in the right shape
5. _v2_render_hidden_items_block produces the collapsed "We hid N items
   ... Review ->" summary line (2026-06-04: no longer enumerated inline)
6. signed_unhide_url + verify_unhide_token round-trip
7. signed_hidden_review_url + verify_hidden_review_token round-trip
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


# ----- V5 (audit 2026-05-29): user-kept lock --------------------
# After a parent recovers a wrongly-hidden item via the footer "Add"
# button, the NEXT scan re-extracts the same email, fuzzy-dedups to the
# same row, and calls mark_event_hidden again. Without a user-kept lock
# that silently re-hides the item the parent explicitly recovered. The
# fix mirrors the dismiss guard: unhide stamps user_unhidden_at, and
# mark_*_hidden refuses any row that carries it.

def test_unhide_event_survives_next_scan_rehide(db):
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='Before School Music (rising 4th and 5th graders)',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    # Scan 1: grade-mismatch guard hides it; it shows in the footer.
    assert db.mark_event_hidden(uid, eid, 'grade_mismatch') is True
    # Parent clicks "Add" to keep it.
    assert db.unhide_event(uid, eid) is True
    assert db.is_event_hidden(eid) is False
    # Scan 2: persist path re-hides the SAME deduped row.
    assert db.mark_event_hidden(uid, eid, 'grade_mismatch') is False  # no-op
    assert db.is_event_hidden(eid) is False                            # still visible
    assert db.get_hidden_items_for_user_since(uid, '2000-01-01') == {
        'events': [], 'actions': []
    }


def test_unhide_action_survives_next_scan_rehide(db):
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
    assert db.unhide_action(uid, item_id) is True
    assert db.is_action_hidden(item_id) is False
    assert db.mark_action_hidden(uid, item_id, 'grade_mismatch') is False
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


# ----- _v2_render_hidden_items_block (collapsed, 2026-06-04) -----
# Founder call: the Hidden box is now a single muted summary line with a
# COUNT + a "Review ->" link to the signed /digest/hidden page. It no
# longer enumerates titles or per-item Add links inline — the digest body
# stays clean and recovery moves to the Review page. The count is the
# transparency signal (nothing was silently dropped).

def test_render_hidden_block_empty_returns_empty_string(sender):
    assert sender._v2_render_hidden_items_block({}) == ''
    assert sender._v2_render_hidden_items_block({'events': [], 'actions': []}) == ''
    assert sender._v2_render_hidden_items_block(None) == ''


def test_render_hidden_block_is_collapsed_summary_with_count(sender):
    hidden = {
        'events': [{'event_id': 'ev1', 'title': '5th Grade Celebration', 'child': 'Family'}],
        'actions': [{'item_id': 'ac1', 'task': 'Sign up for Music', 'child': 'Jack'}],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    # Summary names the count (2 = 1 event + 1 action) and links to Review.
    assert 'We hid 2 items' in html
    assert 'Review' in html
    assert '/digest/hidden?u=test-uid-1' in html
    # Collapsed: must NOT enumerate titles or per-item unhide links inline.
    assert '5th Grade Celebration' not in html
    assert 'Sign up for Music' not in html
    assert '/digest/unhide/' not in html


def test_render_hidden_block_singular_noun_for_one(sender):
    hidden = {'events': [{'event_id': 'ev1', 'title': 'X', 'child': 'Family'}], 'actions': []}
    html = sender._v2_render_hidden_items_block(hidden)
    assert 'We hid 1 item ' in html  # singular 'item', not 'items'


def test_render_hidden_block_count_skips_rows_missing_id_or_title(sender):
    hidden = {
        'events': [
            {'event_id': '', 'title': 'No id', 'child': 'Family'},        # skipped (no id)
            {'event_id': 'ev1', 'title': '', 'child': 'Family'},          # skipped (no title)
            {'event_id': 'ev2', 'title': 'Counts', 'child': 'Family'},    # counts
        ],
        'actions': [
            {'item_id': 'ac1', 'task': 'Counts too', 'child': 'Jack'},    # counts
        ],
    }
    html = sender._v2_render_hidden_items_block(hidden)
    assert 'We hid 2 items' in html


# ----- signed_hidden_review_url + verify_hidden_review_token -----

def test_signed_hidden_review_url_round_trip():
    from digest_sender import signed_hidden_review_url, verify_hidden_review_token
    url = signed_hidden_review_url('https://dailynest.io', 'user-abc')
    assert url.startswith('https://dailynest.io/digest/hidden?u=user-abc')
    token = url.rsplit('t=', 1)[1]
    assert verify_hidden_review_token('user-abc', token) is True


def test_signed_hidden_review_url_rejects_tampered_and_wrong_user():
    from digest_sender import signed_hidden_review_url, verify_hidden_review_token
    url = signed_hidden_review_url('https://dailynest.io', 'user-abc')
    token = url.rsplit('t=', 1)[1]
    assert verify_hidden_review_token('user-abc', 'badtoken') is False
    assert verify_hidden_review_token('user-DIFFERENT', token) is False
    assert verify_hidden_review_token('', token) is False
    assert verify_hidden_review_token('user-abc', '') is False


# ----- Dismissed items must NOT appear in Hidden footer ---------

def test_dismissed_event_does_not_appear_in_hidden_footer(db):
    """Alix 2026-05-29 ask: if a user dismissed something, it should
    never show up in the 'We hid the following items...' box. The
    Hidden footer is for items the SYSTEM filtered. Dismiss is a
    user signal that means 'I don't want this'."""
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
    # User now dismisses the row
    db.dismiss_event(uid, eid)
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['events'] == [], (
        'a hidden item that gets dismissed must drop out of the Hidden footer'
    )


def test_dismissed_action_does_not_appear_in_hidden_footer(db):
    uid = 'u1'
    aid = str(uuid.uuid4())
    db.add_action_item(
        item_id=aid,
        task='Sign up for Before School Music (rising 4th and 5th graders)',
        user_id=uid, deadline='2026-06-15', urgency='low',
        child_name='Family', source_email_id='', source_subject='',
        item_type='action', activity_type='school', priority=False,
    )
    db.mark_action_hidden(uid, aid, 'grade_mismatch')
    db.dismiss_action_item(uid, aid)
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['actions'] == []


def test_hidden_event_dismissed_later_still_excluded_even_after_unhide_attempt(db):
    """Edge: user dismissed an event. Tomorrow's parse re-emits the
    same title and the guard tries to mark it hidden again. Even if
    that happens, the dismissed row should NOT appear in the footer
    (it's been actively rejected by the user)."""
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
    db.dismiss_event(uid, eid)
    # Now system tries to re-hide it (next day's run)
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['events'] == []


# ----- mark_event_hidden no-ops on dismissed rows ---------------

def test_mark_event_hidden_refuses_dismissed_rows(db):
    """The pre-mark skip: when the persisted_id resolves to a row that's
    already dismissed (because add_pending_event's fuzzy dedup matched
    a prior-dismissed row), mark_event_hidden should be a no-op so we
    don't keep resurrecting dismissed items into the Hidden footer."""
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
    db.dismiss_event(uid, eid)
    # Try to hide a dismissed row
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    # is_event_hidden checks hidden_at IS NOT NULL — should be False
    # because the dismissed-row check refused the set
    assert db.is_event_hidden(eid) is False


def test_mark_action_hidden_refuses_dismissed_rows(db):
    uid = 'u1'
    aid = str(uuid.uuid4())
    db.add_action_item(
        item_id=aid, task='Sign up for X',
        user_id=uid, deadline='2026-06-15', urgency='low',
        child_name='Family', source_email_id='', source_subject='',
        item_type='action', activity_type='school', priority=False,
    )
    db.dismiss_action_item(uid, aid)
    db.mark_action_hidden(uid, aid, 'grade_mismatch')
    assert db.is_action_hidden(aid) is False


# ----- B-19: marketing_sender items NEVER appear in Hidden footer ---

def test_marketing_hidden_event_excluded_from_footer(db):
    """Alix 2026-05-29: we don't want marketing emails to appear ANYWHERE
    for any user. Even the "We hid the following" footer should not
    surface them. Audit trail stays in DB + Render logs."""
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='VIP Bring a Friend Day',
        start_time='2026-06-08', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='other',
        priority=False,
    )
    db.mark_event_hidden(uid, eid, 'marketing_sender')
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['events'] == [], (
        'marketing_sender hidden items must NOT appear in the footer query'
    )


def test_grade_mismatch_hidden_event_still_appears(db):
    """Other hidden_reasons should still surface in the footer — only
    marketing is totally suppressed."""
    uid = 'u1'
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title='5th Grade Graduation',
        start_time='2026-06-10', end_time=None, description='',
        all_day=True, child_name='Family',
        source_email_id='', source_subject='', source_sender='',
        user_id=uid, memory_type='durable', activity_type='school',
        priority=False,
    )
    db.mark_event_hidden(uid, eid, 'grade_mismatch')
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert len(result['events']) == 1, (
        'grade_mismatch items still appear in the footer for transparency'
    )


def test_marketing_hidden_action_excluded_from_footer(db):
    uid = 'u1'
    aid = str(uuid.uuid4())
    db.add_action_item(
        item_id=aid, task='Soccer jersey bonus tickets perk',
        user_id=uid, deadline='2026-06-15', urgency='low',
        child_name='Family', source_email_id='', source_subject='',
        item_type='action', activity_type='other', priority=False,
    )
    db.mark_action_hidden(uid, aid, 'marketing_sender')
    since = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    result = db.get_hidden_items_for_user_since(uid, since)
    assert result['actions'] == []
