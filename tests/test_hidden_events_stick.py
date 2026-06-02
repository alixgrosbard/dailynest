"""Hidden events must STAY hidden in the digest body (don't un-hide themselves).

Bug: get_week_ahead_events filtered dismissed_at but NOT hidden_at (the actions
query, get_open_action_items, has the hidden_at IS NULL clause). So an event the
system hid — family-noise, grade-mismatch — reloaded into the body on the next
digest. Fix: add `AND hidden_at IS NULL` to get_week_ahead_events. Recoverability
is preserved: the footer query still surfaces it, and the "Add" button
(unhide_event) clears hidden_at so it returns, while user_unhidden_at stops a
guard from re-hiding what the user explicitly re-added.
"""
import uuid
from datetime import datetime, timedelta
import pytest
from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'test.db'))


def _add_future_event(db, uid, title='Junk Promo Event'):
    eid = str(uuid.uuid4())
    future = (datetime.now() + timedelta(days=10)).strftime('%Y-%m-%d')
    return db.add_pending_event(event_id=eid, title=title, start_time=future,
                                child_name='Family', user_id=uid) or eid


def _in_body(db, uid, title='Junk Promo Event'):
    return any(e.get('title') == title for e in (db.get_week_ahead_events(uid) or []))


def test_hidden_event_does_not_reappear_in_body(db):
    pid = _add_future_event(db, 'u1')
    assert _in_body(db, 'u1')                       # visible before hide
    db.mark_event_hidden('u1', pid, 'family_noise')
    assert not _in_body(db, 'u1')                   # THE FIX: stays hidden


def test_hidden_event_still_recoverable_in_footer(db):
    pid = _add_future_event(db, 'u2')
    db.mark_event_hidden('u2', pid, 'family_noise')
    since = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    hid = db.get_hidden_items_for_user_since('u2', since)
    titles = []
    if isinstance(hid, dict):
        for v in hid.values():
            if isinstance(v, list):
                titles += [x.get('title') if isinstance(x, dict) else str(x) for x in v]
    assert 'Junk Promo Event' in titles             # footer keeps it recoverable


def test_add_button_brings_it_back(db):
    pid = _add_future_event(db, 'u3')
    db.mark_event_hidden('u3', pid, 'family_noise')
    assert not _in_body(db, 'u3')
    db.unhide_event('u3', pid)                       # the "Add" button
    assert _in_body(db, 'u3')                        # re-added -> shows again


def test_readded_event_is_not_rehidden_by_a_guard(db):
    pid = _add_future_event(db, 'u4')
    db.mark_event_hidden('u4', pid, 'family_noise')
    db.unhide_event('u4', pid)                       # user clicked Add (sets user_unhidden_at)
    db.mark_event_hidden('u4', pid, 'family_noise')  # a guard tries to hide it again
    assert _in_body(db, 'u4')                        # honors the explicit Add
