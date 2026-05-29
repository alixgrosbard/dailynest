"""B-14: tests for /admin/inspect-emails diagnostic endpoint."""
import json
import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    """Use a known admin key for tests."""
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    """Seed DB with a user + a few processed_emails / action_items /
    pending_events for predictable assertions."""
    from database import Database
    db = Database(db_path)
    uid = 'test-uid-1'
    # Use a separate connection for the user/processed_emails seed so
    # the with-block closes BEFORE we call db.add_action_item (which
    # opens its own connection — overlapping write locks were causing
    # 'database is locked' under default SQLite isolation).
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO users (id, email, google_id, timezone)
               VALUES (?, ?, ?, ?)""",
            (uid, 'alixgrosbard@gmail.com', 'fake-google-id-for-test',
             'America/New_York'),
        )
        for gmail_id, subject, sender, when_offset in [
            ('gmail-mia', "Mia's 7th Birthday Party",
             'Abby <paperlesspost@paperlesspost.com>', timedelta(days=10)),
            ('gmail-franny', "Franny & Roma's 7th Birthday",
             'Catherine <paperlesspost@paperlesspost.com>', timedelta(days=5)),
            ('gmail-sheera', "Reminder to RSVP to Sheera's Birthday",
             'Swati <paperlesspost@paperlesspost.com>', timedelta(days=3)),
        ]:
            cur.execute(
                """INSERT INTO processed_emails
                   (email_id, user_id, subject, sender, processed_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (gmail_id, uid, subject, sender,
                 (datetime.now() - when_offset).strftime('%Y-%m-%d %H:%M:%S')),
            )
        conn.commit()
    # Now (outside the with-block) the action_items writes are safe.
    db.add_action_item(
        item_id=str(uuid.uuid4()),
        task="Open Paperless Post invitation to RSVP for Franny & Roma's 7th Birthday",
        user_id=uid, deadline=None, urgency='medium',
        child_name='Family',
        source_email_id='gmail-franny',
        source_subject="Franny & Roma's 7th Birthday",
        item_type='action', activity_type='kid_party', priority=False,
    )
    mia_aid = str(uuid.uuid4())
    db.add_action_item(
        item_id=mia_aid,
        task="Open Paperless Post invitation to RSVP for Mia's 7th Birthday Party",
        user_id=uid, deadline=None, urgency='medium',
        child_name='Family',
        source_email_id='gmail-mia',
        source_subject="Mia's 7th Birthday Party",
        item_type='action', activity_type='kid_party', priority=False,
    )
    db.dismiss_action_item(uid, mia_aid)
    # Sheera — NOTHING extracted (parser emitted nothing)
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    """Spin a Flask test client AFTER env is set so web_server picks up
    ADMIN_KEY + DATABASE_PATH correctly. Import-time reads env, so a
    fresh import is needed if env changed — but in this fixture order
    monkeypatch happens before import."""
    # Force reimport to pick up fresh env
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


# ----- Auth ------------------------------------------------------

def test_endpoint_404_without_admin_key(client):
    r = client.get('/admin/inspect-emails?user=alixgrosbard@gmail.com&sender=paperlesspost')
    assert r.status_code == 404


def test_endpoint_404_with_wrong_admin_key(client):
    r = client.get('/admin/inspect-emails?key=wrong&user=alixgrosbard@gmail.com&sender=paperlesspost')
    assert r.status_code == 404


# ----- Param validation ------------------------------------------

def test_endpoint_400_missing_user(client, admin_key):
    r = client.get(f'/admin/inspect-emails?key={admin_key}&sender=paperlesspost')
    assert r.status_code == 400


def test_endpoint_400_missing_sender(client, admin_key):
    r = client.get(f'/admin/inspect-emails?key={admin_key}&user=alixgrosbard@gmail.com')
    assert r.status_code == 400


def test_endpoint_404_unknown_user(client, admin_key):
    r = client.get(f'/admin/inspect-emails?key={admin_key}&user=nobody@example.com&sender=paperlesspost')
    assert r.status_code == 404


# ----- Happy path: returns the 3 paperlesspost emails -----------

def test_returns_all_three_paperlesspost_emails(client, admin_key):
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost&days=30'
    )
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['user_email'] == 'alixgrosbard@gmail.com'
    assert body['sender_filter'] == 'paperlesspost'
    assert len(body['emails']) == 3
    titles = {e['subject'] for e in body['emails']}
    assert "Mia's 7th Birthday Party" in titles
    assert "Franny & Roma's 7th Birthday" in titles
    assert "Reminder to RSVP to Sheera's Birthday" in titles


# ----- Verdict per email ---------------------------------------

def test_verdict_for_email_with_no_extraction(client, admin_key):
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost'
    )
    body = json.loads(r.data)
    sheera = next(e for e in body['emails'] if 'Sheera' in e['subject'])
    assert sheera['action_items'] == []
    assert sheera['pending_events'] == []
    assert 'parser emitted NOTHING' in sheera['verdict']


def test_verdict_for_email_with_active_action(client, admin_key):
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost'
    )
    body = json.loads(r.data)
    franny = next(e for e in body['emails'] if 'Franny' in e['subject'])
    assert len(franny['action_items']) == 1
    assert franny['action_items'][0]['is_active'] is True
    assert '1 active action' in franny['verdict']


def test_verdict_for_email_with_dismissed_action(client, admin_key):
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost'
    )
    body = json.loads(r.data)
    mia = next(e for e in body['emails'] if 'Mia' in e['subject'])
    assert len(mia['action_items']) == 1
    assert mia['action_items'][0]['dismissed_at'] is not None
    assert mia['action_items'][0]['is_active'] is False
    assert 'dismissed' in mia['verdict']


# ----- Top-level summary ---------------------------------------

def test_summary_counts_are_right(client, admin_key):
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost'
    )
    body = json.loads(r.data)
    assert body['summary']['total_emails_in_window'] == 3
    assert body['summary']['emails_scanned_but_no_extraction'] == 1  # Sheera
    assert body['summary']['emails_with_extraction'] == 2  # Mia + Franny


# ----- Window filtering ----------------------------------------

def test_window_excludes_old_emails(client, admin_key, seeded_db):
    """days=1 should exclude the Mia email (10 days old)."""
    r = client.get(
        f'/admin/inspect-emails?key={admin_key}'
        f'&user=alixgrosbard@gmail.com&sender=paperlesspost&days=1'
    )
    body = json.loads(r.data)
    # Sheera is 3 days old, Franny is 5, Mia is 10 — 1-day window catches none
    # (or might catch Sheera depending on exact second). Should NOT catch Mia.
    titles = {e['subject'] for e in body['emails']}
    assert "Mia's 7th Birthday Party" not in titles
