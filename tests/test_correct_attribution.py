"""A6 — tests for /coming-up/<kind>/<id>/correct-attribution endpoint.

Direct-call pattern matching tests/test_web.py — uses
test_request_context so we can set session['user_id'] explicitly,
bypassing the cookie round-trip. Tests exercise the actual route
function against a temp DB.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


def _seed_user_with_event(temp_db):
    """Create a user with 2 kids + one pending event attributed to Charles.
    Returns (uid, event_id)."""
    uid = temp_db.create_user('a6@x.com', 'g-a6', 'A6 Tester')
    temp_db.add_child(uid, 'Charles', 'ECFS', '1st', 'kid1')
    temp_db.add_child(uid, 'Luca', 'ECFS', 'Pre-K', 'kid2')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id=eid, title='Closing assembly',
        start_time='2026-06-09', user_id=uid, child_name='Charles',
    )
    return uid, eid


def _call(app, uid, item_kind, item_id, form_data):
    """Call the correct-attribution route directly with session set."""
    from flask import session
    from web_server import coming_up_correct_attribution
    with app.test_request_context(
        f'/coming-up/{item_kind}/{item_id}/correct-attribution',
        method='POST', data=form_data,
    ):
        session['user_id'] = uid
        return coming_up_correct_attribution(item_kind, item_id)


def test_correct_attribution_flips_event_to_family(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', eid, {'new_child': 'Family'})
    assert status == 200, body
    assert body['changed'] is True
    assert body['from'] == 'Charles'
    assert body['to'] == 'Family'
    row = temp_db.get_pending_event(eid)
    assert row['child_name'] == 'Family'


def test_correct_attribution_flips_event_to_other_kid(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', eid, {'new_child': 'Luca'})
    assert status == 200
    assert body['changed'] is True
    assert body['to'] == 'Luca'


def test_correct_attribution_idempotent_on_same_kid(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', eid, {'new_child': 'Charles'})
    assert status == 200
    assert body['changed'] is False


def test_correct_attribution_rejects_unknown_kid(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', eid, {'new_child': 'Nobody'})
    assert status == 400
    assert 'error' in body


def test_correct_attribution_404_on_unknown_item(app, temp_db):
    uid, _ = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', 'never-existed', {'new_child': 'Luca'})
    assert status == 404


def test_correct_attribution_rejects_invalid_kind(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'notathing', eid, {'new_child': 'Luca'})
    assert status == 400


def test_correct_attribution_missing_new_child(app, temp_db):
    uid, eid = _seed_user_with_event(temp_db)
    body, status = _call(app, uid, 'event', eid, {})
    assert status == 400
