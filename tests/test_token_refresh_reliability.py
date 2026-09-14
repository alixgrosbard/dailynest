from datetime import datetime, timedelta

import pytest

import main
import token_manager as tm
import auth
import email_service
from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'tokens.db'))


def _seed(db, user_id='u1', access='old-access', refresh='old-refresh'):
    db.upsert_user_tokens(user_id, access, refresh,
                          datetime.utcnow() - timedelta(minutes=5), '[]')
    return db.get_user_tokens(user_id)


def test_conditional_token_mutations_require_exact_snapshot(db):
    old = _seed(db)
    assert db.upsert_user_tokens_if_matches(
        'u1', 'new-access', 'new-refresh', None, '[]', old) is True
    assert db.delete_user_tokens_if_matches('u1', old) is False
    assert db.get_user_tokens('u1')['access_token'] == 'new-access'


def test_invalid_grant_does_not_delete_concurrent_reconnect(db, monkeypatch):
    old = _seed(db)
    manager = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token', lambda value: value)

    class Credentials:
        calls = 0

        def __init__(self, **kwargs):
            self.token = kwargs['token']
            self.refresh_token = kwargs['refresh_token']
            self.expiry = kwargs['expiry']
            self.scopes = None
            self.expired = self.token == 'old-access'
            self.valid = not self.expired

        def refresh(self, request):
            Credentials.calls += 1
            db.upsert_user_tokens('u1', 'fresh-access', 'fresh-refresh',
                                  datetime.utcnow() + timedelta(hours=1), '[]')
            raise Exception('invalid_grant: revoked')

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    result = manager.get_credentials('u1')
    assert result.token == 'fresh-access'
    assert db.get_user_tokens('u1')['refresh_token'] == 'fresh-refresh'
    assert Credentials.calls == 1
    assert db.get_user_tokens('u1')['updated_at'] != old['updated_at']


def test_refresh_does_not_overwrite_concurrent_reconnect(db, monkeypatch):
    _seed(db)
    manager = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token', lambda value: value)
    monkeypatch.setattr(tm, 'encrypt_token', lambda value: value)

    class Credentials:
        def __init__(self, **kwargs):
            self.token = kwargs['token']
            self.refresh_token = kwargs['refresh_token']
            self.expiry = kwargs['expiry']
            self.scopes = None
            self.expired = self.token == 'old-access'
            self.valid = not self.expired

        def refresh(self, request):
            db.upsert_user_tokens('u1', 'fresh-access', 'fresh-refresh',
                                  datetime.utcnow() + timedelta(hours=1), '[]')
            self.token = 'stale-refreshed-access'
            self.expiry = datetime.utcnow() + timedelta(hours=1)

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    result = manager.get_credentials('u1')
    assert result.token == 'fresh-access'
    assert db.get_user_tokens('u1')['access_token'] == 'fresh-access'


def test_successful_refresh_persists_when_snapshot_is_unchanged(db, monkeypatch):
    _seed(db)
    manager = tm.TokenManager(db)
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
            self.token = 'refreshed-access'
            self.expiry = datetime.utcnow() + timedelta(hours=1)

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    assert manager.get_credentials('u1').token == 'refreshed-access'
    assert db.get_user_tokens('u1')['access_token'] == 'refreshed-access'


@pytest.mark.parametrize('error_text', [
    'invalid_scope: Bad Request',
    'client_id and client_secret are required',
    'configuration diagnostic mentions invalid_grant but is not that error',
])
def test_non_revocation_refresh_errors_preserve_tokens_and_do_not_pause(
        db, monkeypatch, error_text):
    _seed(db)
    manager = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token', lambda value: value)

    class Credentials:
        def __init__(self, **kwargs):
            self.token = kwargs['token']
            self.refresh_token = kwargs['refresh_token']
            self.expiry = kwargs['expiry']
            self.scopes = None
            self.expired = True
            self.valid = False

        def refresh(self, request):
            raise Exception(error_text)

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    with pytest.raises(ValueError) as caught:
        manager.get_credentials('u1')
    assert main._is_reauth_error(caught.value) is False
    assert db.get_user_tokens('u1') is not None


def test_decryption_failure_preserves_tokens_and_does_not_pause(db, monkeypatch):
    _seed(db)
    manager = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token',
                        lambda value: (_ for _ in ()).throw(Exception('bad key')))
    with pytest.raises(ValueError) as caught:
        manager.get_credentials('u1')
    assert main._is_reauth_error(caught.value) is False
    assert db.get_user_tokens('u1') is not None


def test_refresh_uses_bounded_request_and_no_low_level_email(db, monkeypatch):
    _seed(db)
    manager = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token', lambda value: value)
    seen = {}
    sent = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kwargs: sent.append(kwargs))

    class Transport:
        def __call__(self, *args, **kwargs):
            seen['timeout'] = kwargs.get('timeout')

    monkeypatch.setattr(tm, 'Request', Transport)

    class Credentials:
        def __init__(self, **kwargs):
            self.token = kwargs['token']
            self.refresh_token = kwargs['refresh_token']
            self.expiry = kwargs['expiry']
            self.scopes = None
            self.expired = True
            self.valid = False

        def refresh(self, request):
            request('https://oauth.example/token', method='POST')
            raise Exception('invalid_grant')

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    with pytest.raises(ValueError):
        manager.get_credentials('u1')
    assert seen['timeout'] == tm.TOKEN_REFRESH_TIMEOUT_SECONDS
    assert db.get_user_tokens('u1') is None
    assert sent == []


def test_successful_refresh_never_returns_stale_creds_after_concurrent_delete(
        db, monkeypatch):
    _seed(db)
    manager = tm.TokenManager(db)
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
            db.delete_user_tokens('u1')
            self.token = 'stale-access'

    monkeypatch.setattr(tm, 'Credentials', Credentials)
    with pytest.raises(ValueError) as caught:
        manager.get_credentials('u1')
    assert 'changed during refresh' in str(caught.value)


def test_paused_callback_requires_a_durable_refresh_credential(db):
    uid = db.create_user('paused@example.com', 'google-paused')
    db.mark_reauth_required(uid)

    class AccessOnly:
        refresh_token = None

    with pytest.raises(ValueError) as caught:
        auth._require_durable_reconnect(db, uid, AccessOnly())
    assert 'full consent screen' in str(caught.value)
    assert db.is_reauth_required(uid) is True


def test_paused_callback_rejects_access_only_even_with_old_refresh(db):
    uid = db.create_user('paused@example.com', 'google-paused')
    db.upsert_user_tokens(uid, 'access', 'refresh', None, '[]')
    db.mark_reauth_required(uid)

    class AccessOnly:
        refresh_token = None

    with pytest.raises(auth.ReconnectConsentRequired):
        auth._require_durable_reconnect(db, uid, AccessOnly())


def test_reauth_pause_does_not_race_a_fresh_reconnect(db, monkeypatch):
    uid = db.create_user('race@example.com', 'google-race')
    db.upsert_user_tokens(uid, 'fresh-access', 'fresh-refresh', None, '[]')
    job = db.create_digest_job(uid)
    sent = []
    monkeypatch.setattr(main, '_maybe_send_reauth_email',
                        lambda *args: sent.append(args))
    main._handle_reauth_pause(
        db, uid, db.get_user(uid), job,
        tm.OAuthReauthRequired('Please re-authenticate.'))
    assert db.is_reauth_required(uid) is False
    assert sent == []
    assert db.get_digest_job(job)['status'] == 'failed'
