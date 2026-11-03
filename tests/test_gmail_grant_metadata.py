from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from alembic.config import Config
from alembic.script import ScriptDirectory

import auth
from database import Database
from gmail_renewal_tracking import grant_tracking_rows


def test_google_grant_lifetime_parsing_is_explicit():
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': 1800}) == (1800, 'reported')
    assert auth._gmail_grant_metadata({}) == (None, 'not_reported')
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': '1800'}) == (
        None, 'invalid_duration')
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': 0}) == (
        None, 'invalid_duration')
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': True}) == (
        None, 'invalid_duration')


def test_grant_metadata_requires_matching_google_account(tmp_path):
    db = Database(str(tmp_path / 'grant.sqlite'))
    uid = db.create_user('parent@example.com', 'google-1')
    db.upsert_user_tokens(uid, 'encrypted-access', 'encrypted-refresh')
    consent_at = datetime(2026, 10, 7, 12, 0)

    assert not db.record_gmail_grant_metadata(
        uid, 'google-2', 1800, 'reported', consent_at)
    row = db.get_user_tokens(uid)
    assert row['gmail_grant_status'] is None

    assert db.record_gmail_grant_metadata(
        uid, 'google-1', None, 'not_reported', consent_at)
    row = db.get_user_tokens(uid)
    assert row['gmail_grant_expires_in_seconds'] is None
    assert row['gmail_grant_status'] == 'not_reported'
    assert str(row['gmail_consent_completed_at']) == str(consent_at)
    assert row['refresh_token'] == 'encrypted-refresh'

    tracking = grant_tracking_rows(db)
    assert tracking == [{
        'user_id': uid,
        'email': 'parent@example.com',
        'consent_completed_at': '2026-10-07 12:00:00',
        'google_lifetime_status': 'not_reported',
        'estimated_next_deadline': None,
    }]

    assert db.record_gmail_grant_metadata(
        uid, 'google-1', 1800, 'reported', consent_at)
    assert grant_tracking_rows(db)[0]['estimated_next_deadline'] == (
        '2026-10-07T12:30:00+00:00')


def test_legacy_required_refresh_token_table_migrates_safely(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    db = Database(str(path))
    uid = db.create_user('p@example.com', 'g1')
    db.upsert_user_tokens(uid, 'a', 'r')
    with db._connection() as conn:
        conn.execute('ALTER TABLE user_tokens RENAME TO tokens_new')
        conn.execute("""CREATE TABLE user_tokens (
            user_id TEXT PRIMARY KEY REFERENCES users(id), access_token TEXT NOT NULL,
            refresh_token TEXT NOT NULL, token_expiry TIMESTAMP, scopes TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""INSERT INTO user_tokens
            (user_id, access_token, refresh_token, token_expiry, scopes, updated_at)
            SELECT user_id, access_token, 'r', token_expiry, scopes, updated_at
              FROM tokens_new WHERE user_id = ?""", (uid,))
        conn.execute('DROP TABLE tokens_new')
    db._init_db()
    row = db.get_user_tokens(uid)
    assert row['refresh_token'] == 'r'
    assert row['gmail_grant_status'] is None


def test_postgres_migration_chain_includes_grant_metadata():
    config = Config('alembic.ini')
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ['0071']
    assert script.get_revision('0071').down_revision == '0070'


@pytest.mark.parametrize('kind', ['new', 'adopted', 'renewal', 'legacy_renewal', 'ambiguous_legacy', 'login', 'connect'])
def test_verified_callback_records_only_real_connection_moments(kind, app, temp_db, monkeypatch):
    import requests
    import email_service
    import token_manager
    from flask import session
    uid = None
    email = 'parent@example.com'
    google_id = 'google-real'
    before = datetime(2026, 10, 1, 12, 0)
    if kind in ('adopted', 'connect'):
        uid = temp_db.create_user(email, 'pending:parent@example.com')
    elif kind in ('renewal', 'legacy_renewal', 'ambiguous_legacy', 'login'):
        uid = temp_db.create_user(email, google_id)
        temp_db.upsert_user_tokens(uid, 'old-access', 'old-refresh')
        temp_db.record_gmail_grant_metadata(uid, google_id, 999, 'reported', before)
    expiry = (datetime.utcnow() + timedelta(days=20)).date().isoformat()
    token_data = {'access_token': 'new-access', 'refresh_token': 'new-refresh',
                  'expires_in': 3600, 'refresh_token_expires_in': 86400,
                  'scope': 'https://www.googleapis.com/auth/gmail.readonly'}
    monkeypatch.setattr(requests, 'post', lambda *a, **kw:
                        SimpleNamespace(status_code=200, json=lambda: token_data))
    info = {'id': google_id, 'email': email, 'name': 'Parent'}
    service = SimpleNamespace(userinfo=lambda: SimpleNamespace(
                              get=lambda: SimpleNamespace(execute=lambda: info)))
    monkeypatch.setattr(auth, 'build', lambda *a, **kw: service)
    monkeypatch.setattr(auth, 'get_google_client_config', lambda: {'web': {
        'client_id': 'test-client', 'client_secret': 'test-secret'}})
    monkeypatch.setattr(auth, 'Database', lambda: temp_db)
    monkeypatch.setattr(token_manager, 'encrypt_token', lambda value: value)
    monkeypatch.setattr(email_service, 'send_gmail_connected_email', lambda **kw: None)
    with app.test_request_context('/auth/callback'):
        session['oauth_state'] = 'state'
        if kind in ('renewal', 'legacy_renewal', 'ambiguous_legacy'):
            temp_db.create_gmail_renewal_outreach(uid, expiry)
            session['gmail_renewal_user_id'] = uid
            if kind == 'renewal':
                session['gmail_renewal_expiry_date'] = expiry
            elif kind == 'ambiguous_legacy':
                temp_db.create_gmail_renewal_outreach(
                    uid, (datetime.utcnow() + timedelta(days=21)).date().isoformat())
        elif kind == 'connect':
            session['connect_account_id'] = uid
            session['connect_token'] = temp_db.mint_connect_token(uid)
        result = auth.handle_oauth_callback({'code': 'code', 'state': 'state'})
    uid = result['user_id']
    row = temp_db.get_user_tokens(uid)
    assert row['refresh_token'] == 'new-refresh'
    if kind == 'login':
        assert row['gmail_grant_expires_in_seconds'] == 999
        assert str(row['gmail_consent_completed_at']) == str(before)
    else:
        assert row['gmail_grant_expires_in_seconds'] == 86400
        assert row['gmail_grant_status'] == 'reported'
        assert datetime.fromisoformat(str(row['gmail_consent_completed_at'])) > before
    if kind in ('renewal', 'legacy_renewal'):
        assert temp_db.get_gmail_renewal_outreach(uid, expiry)['consent_completed_at']
    elif kind == 'ambiguous_legacy':
        assert not temp_db.get_gmail_renewal_outreach(uid, expiry)['consent_completed_at']


def test_actual_token_refresh_preserves_grant_metadata(temp_db, monkeypatch):
    import token_manager as tm
    uid = temp_db.create_user('parent@example.com', 'g1')
    temp_db.upsert_user_tokens(uid, 'old-access', 'refresh', datetime.utcnow() - timedelta(hours=1), '[]')
    consent_at = datetime(2026, 10, 7, 12, 0)
    temp_db.record_gmail_grant_metadata(uid, 'g1', 86400, 'reported', consent_at)
    monkeypatch.setattr(tm, 'decrypt_token', lambda value: value)
    monkeypatch.setattr(tm, 'encrypt_token', lambda value: value)
    class Credentials:
        def __init__(self, **kwargs):
            self.token = kwargs['token']
            self.refresh_token = kwargs['refresh_token']
            self.expiry = kwargs['expiry']
            self.scopes = None
            self.expired = True
            self.valid = False
        def refresh(self, request):
            self.token = 'fresh-access'
            self.expiry = datetime.utcnow() + timedelta(hours=1)
    monkeypatch.setattr(tm, 'Credentials', Credentials)
    assert tm.TokenManager(temp_db).get_credentials(uid).token == 'fresh-access'
    row = temp_db.get_user_tokens(uid)
    assert row['gmail_grant_expires_in_seconds'] == 86400
    assert row['gmail_grant_status'] == 'reported'
    assert str(row['gmail_consent_completed_at']) == str(consent_at)


def test_metadata_write_failure_does_not_break_successful_connection():
    class Broken:
        def record_gmail_grant_metadata(self, *args):
            raise RuntimeError('unavailable')
    assert auth._record_gmail_grant_metadata(Broken(), 'u', 'g', {}) is False
