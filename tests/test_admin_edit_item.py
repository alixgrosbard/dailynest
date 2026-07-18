"""Founder incident 2026-07-16: a Paperless Post host's casual note ("Omg golf
cart riding??") rode into a pool-party event's description and re-flagged for
days because no admin tool could edit a single row. /admin/edit-item is the
repair tool: dry by default, auditable (old values logged to
digest_quality_events kind='admin_edit'), title + description edits only.
"""

import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _seed(temp_db):
    uid = temp_db.create_user('edit@example.com', 'g-edit-1', 'Edit')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)
    event_id = str(uuid.uuid4())
    temp_db.add_pending_event(
        event_id, "Lucie's pool party", '2026-07-26T14:00:00',
        description='Omg golf cart riding??', child_name='Lucie',
        source_email_id='g-pp-1', user_id=uid)
    return uid, event_id


def test_auth_fail_closed(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    resp = client.get('/admin/edit-item?key=wrong&user=x@y.z&kind=event&id=1')
    assert resp.status_code == 404


def test_dry_run_shows_change_without_applying(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&clear_description=1')
    data = resp.get_json()
    assert data['dry_run'] is True
    assert data['would_change'] == {'description': ''}
    with temp_db._connection() as conn:
        row = conn.execute("SELECT description FROM pending_events "
                           "WHERE event_id=?", (event_id,)).fetchone()
    assert row[0] == 'Omg golf cart riding??'


def test_execute_clears_description_and_audits(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&clear_description=1&execute=1')
    data = resp.get_json()
    assert data['dry_run'] is False
    assert data['old']['description'] == 'Omg golf cart riding??'
    with temp_db._connection() as conn:
        row = conn.execute("SELECT description FROM pending_events "
                           "WHERE event_id=?", (event_id,)).fetchone()
        audit = conn.execute("SELECT COUNT(*) FROM digest_quality_events "
                             "WHERE kind='admin_edit' AND user_id=?",
                             (uid,)).fetchone()
    assert row[0] == ''
    assert audit[0] == 1


def test_execute_retitle_event(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&title=Pool party (Lucie)&execute=1')
    assert resp.get_json()['applied']['title'] == 'Pool party (Lucie)'


def test_description_edit_refused_for_actions(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      '&user=edit@example.com&kind=action&id=abc'
                      '&clear_description=1')
    assert resp.status_code == 400


def _seed_with_kids(temp_db):
    uid, event_id = _seed(temp_db)
    temp_db.add_child(uid, 'Caroline', school='PS 41')
    temp_db.add_child(uid, 'Sam', school='PS 41')
    return uid, event_id


def test_child_reassign_to_registered_kid(client, temp_db, monkeypatch):
    # Stale-row repair (2026-07-17): rows minted under old parser rules keep
    # their wrong kid forever — the anne.s.bruder Ramapo "Family" theme days.
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed_with_kids(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&child=caroline&execute=1')
    data = resp.get_json()
    assert data['applied']['child_name'] == 'Caroline'  # roster casing wins
    assert data['old']['child_name'] == 'Lucie'
    with temp_db._connection() as conn:
        row = conn.execute("SELECT child_name FROM pending_events "
                           "WHERE event_id=?", (event_id,)).fetchone()
    assert row[0] == 'Caroline'


def test_child_reassign_rejects_unregistered_name(client, temp_db, monkeypatch):
    # An arbitrary string would recreate the invented-name class this tool
    # exists to repair — must 400, never write.
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed_with_kids(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&child=Randomperson&execute=1')
    assert resp.status_code == 400
    with temp_db._connection() as conn:
        row = conn.execute("SELECT child_name FROM pending_events "
                           "WHERE event_id=?", (event_id,)).fetchone()
    assert row[0] == 'Lucie'  # untouched


def test_child_reassign_accepts_generic_labels(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    uid, event_id = _seed_with_kids(temp_db)
    resp = client.get('/admin/edit-item?key=test-admin-key-only'
                      f'&user=edit@example.com&kind=event&id={event_id}'
                      '&child=unknown&execute=1')
    assert resp.get_json()['applied']['child_name'] == 'Unknown'
