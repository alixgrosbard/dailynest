"""Pantry cleanse: stale 1.0 leftover store rows hide recoverably.

Offline — temp SQLite, no Gmail.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pantry_cleanse as pantry


def _user(db, email='betty@example.com', live_at='2026-08-20 12:00:00'):
    uid = db.create_user(email, 'g-' + email, 'Parent')
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET oneshot_live_at = ? WHERE id = ?",
            (live_at, uid))
    return uid


def _action(db, uid, task, created_at, item_id='a1'):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items "
            "(item_id, user_id, task, created_at, done) "
            "VALUES (?, ?, ?, ?, 0)",
            (item_id, uid, task, created_at))


def test_dry_plan_finds_pre_2_0_leftover_only(temp_db):
    uid = _user(temp_db)
    _action(temp_db, uid, 'Open Paperless Post to RSVP',
            '2026-08-01 10:00:00', 'old-leftover')
    _action(temp_db, uid, 'Sign the field trip form',
            '2026-08-01 10:00:00', 'old-homework')
    _action(temp_db, uid, 'Open Paperless Post to RSVP again',
            '2026-08-21 10:00:00', 'new-leftover')
    planned = pantry.plan(temp_db)
    ids = {p['id'] for p in planned}
    assert 'old-leftover' in ids
    assert 'old-homework' not in ids
    assert 'new-leftover' not in ids


def test_not_on_2_0_is_untouched(temp_db):
    uid = temp_db.create_user('one@example.com', 'g-1', 'One')
    _action(temp_db, uid, 'Open Paperless Post to RSVP',
            '2026-08-01 10:00:00', 'left')
    assert pantry.plan(temp_db) == []


def test_execute_hides_recoverably(temp_db):
    uid = _user(temp_db)
    _action(temp_db, uid, 'Open Paperless Post to RSVP',
            '2026-08-01 10:00:00', 'old-leftover')
    planned = pantry.plan(temp_db)
    hidden, refused = pantry.execute(temp_db, planned)
    assert hidden == 1
    assert refused == []
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT hidden_at, hidden_reason FROM action_items "
            "WHERE item_id = ?", ('old-leftover',)).fetchone()
    assert row[0]
    assert row[1] == pantry.REASON
    assert pantry.plan(temp_db) == []


def test_admin_route_registered():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py')).read()
    assert "@app.route('/admin/pantry-cleanse')" in src
