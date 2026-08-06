"""Tests for /admin/inspect-email-body — read-only single-message raw-body
diagnostic. Closes the gap /admin/inspect-emails leaves (outcomes only, never
source content). Uses a real user row + a real TokenManager credential
lookup, with GmailClient itself mocked (no live Gmail/OAuth network calls)."""
import os
import sys
import tempfile
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    monkeypatch.setenv('ENCRYPTION_KEY', 'test-fernet-key-not-real-just-for-ci-only')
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
    from database import Database
    db = Database(db_path)
    uid = 'test-uid-body-1'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO users (id, email, google_id, timezone)
               VALUES (?, ?, ?, ?)""",
            (uid, 'morgan-test@example.com', 'fake-google-id-for-test',
             'America/Chicago'),
        )
        conn.commit()
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


# ----- Auth (fail-closed) ----------------------------------------

def test_404_without_admin_key(client, seeded_db):
    _, uid = seeded_db
    r = client.get(f'/admin/inspect-email-body?user={uid}&gmail_id=abc123')
    assert r.status_code == 404


def test_404_with_wrong_admin_key(client, seeded_db):
    _, uid = seeded_db
    r = client.get(f'/admin/inspect-email-body?key=wrong&user={uid}&gmail_id=abc123')
    assert r.status_code == 404


# ----- Param validation --------------------------------------------

def test_400_missing_gmail_id(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = client.get(f'/admin/inspect-email-body?key={admin_key}&user={uid}')
    assert r.status_code == 400


def test_400_missing_user(client, admin_key):
    r = client.get(f'/admin/inspect-email-body?key={admin_key}&gmail_id=abc123')
    assert r.status_code == 400


def test_404_unknown_user(client, admin_key):
    r = client.get(
        f'/admin/inspect-email-body?key={admin_key}'
        f'&user=nobody@example.com&gmail_id=abc123')
    assert r.status_code == 404


# ----- No stored credentials -----------------------------------------

def test_404_no_stored_credentials(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = client.get(f'/admin/inspect-email-body?key={admin_key}&user={uid}&gmail_id=abc123')
    assert r.status_code == 404
    assert 'credentials' in r.get_json()['error'].lower()


# ----- Happy path: real body returned, mocked GmailClient -----------

def _fake_email_data(gmail_id):
    return {
        'id': gmail_id,
        'threadId': 'thread-1',
        'subject': 'Afterschool Forms Needed',
        'sender': 'Primrose School of Southlake <connect-notification@online.procaresoftware.com>',
        'to': 'morgan-test@example.com',
        'date': 'Mon, 03 Aug 2026 09:00:00 -0500',
        'body': 'You have new forms waiting in your Procare account. Log in to review and sign.',
        'raw_html': '<html><body>You have new forms...</body></html>',
        'snippet': 'You have new forms waiting...',
        'has_pdf': False, 'has_ics': False, 'has_docx': False,
        'has_xlsx': False, 'has_image': False,
        'pdf_extraction_failed': False, 'pdf_no_text': False,
        'pdf_no_text_filenames': [],
    }


def test_happy_path_returns_body(client, admin_key, seeded_db, monkeypatch):
    _, uid = seeded_db

    fake_creds = MagicMock()
    fake_gmail = MagicMock()
    fake_gmail._get_email_details.side_effect = lambda gid: _fake_email_data(gid)
    with patch('token_manager.TokenManager.get_credentials', return_value=fake_creds), \
         patch('gmail_client.GmailClient', return_value=fake_gmail):
        r = client.get(
            f'/admin/inspect-email-body?key={admin_key}'
            f'&user={uid}&gmail_id=19f85ff17469da0d')

    assert r.status_code == 200
    data = r.get_json()
    assert data['gmail_id'] == '19f85ff17469da0d'
    assert data['user_id'] == uid
    assert 'Log in to review and sign' in data['body']
    assert data['body_length'] == len(data['body'])
    assert data['subject'] == 'Afterschool Forms Needed'
    # raw_html only included when explicitly asked for
    assert 'raw_html' not in data


def test_raw_html_included_when_requested(client, admin_key, seeded_db):
    _, uid = seeded_db
    fake_creds = MagicMock()
    fake_gmail = MagicMock()
    fake_gmail._get_email_details.side_effect = lambda gid: _fake_email_data(gid)
    with patch('token_manager.TokenManager.get_credentials', return_value=fake_creds), \
         patch('gmail_client.GmailClient', return_value=fake_gmail):
        r = client.get(
            f'/admin/inspect-email-body?key={admin_key}'
            f'&user={uid}&gmail_id=19f85ff17469da0d&raw_html=1')
    assert r.status_code == 200
    data = r.get_json()
    assert 'raw_html' in data
    assert data['raw_html_length'] == len(data['raw_html'])


def test_gmail_returns_none_is_404(client, admin_key, seeded_db):
    """Deleted message / wrong user / transient API error all surface the
    same 'no message' 404 rather than a 500."""
    _, uid = seeded_db
    fake_creds = MagicMock()
    fake_gmail = MagicMock()
    fake_gmail._get_email_details.return_value = None
    with patch('token_manager.TokenManager.get_credentials', return_value=fake_creds), \
         patch('gmail_client.GmailClient', return_value=fake_gmail):
        r = client.get(
            f'/admin/inspect-email-body?key={admin_key}'
            f'&user={uid}&gmail_id=doesnotexist')
    assert r.status_code == 404


def test_fetch_exception_is_502_not_500(client, admin_key, seeded_db):
    """A Gmail API error surfaces a clean error, never an unhandled crash."""
    _, uid = seeded_db
    fake_creds = MagicMock()
    fake_gmail = MagicMock()
    fake_gmail._get_email_details.side_effect = RuntimeError('boom')
    with patch('token_manager.TokenManager.get_credentials', return_value=fake_creds), \
         patch('gmail_client.GmailClient', return_value=fake_gmail):
        r = client.get(
            f'/admin/inspect-email-body?key={admin_key}'
            f'&user={uid}&gmail_id=abc123')
    assert r.status_code == 502


def test_resolves_by_email_not_just_user_id(client, admin_key, seeded_db):
    _, uid = seeded_db
    fake_creds = MagicMock()
    fake_gmail = MagicMock()
    fake_gmail._get_email_details.side_effect = lambda gid: _fake_email_data(gid)
    with patch('token_manager.TokenManager.get_credentials', return_value=fake_creds), \
         patch('gmail_client.GmailClient', return_value=fake_gmail):
        r = client.get(
            f'/admin/inspect-email-body?key={admin_key}'
            f'&user=morgan-test@example.com&gmail_id=abc123')
    assert r.status_code == 200
    assert r.get_json()['user_id'] == uid
