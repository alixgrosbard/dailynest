"""The emailed Gmail renewal link stays bound to its intended account."""

from itsdangerous import URLSafeTimedSerializer


def test_renewal_link_starts_consent_for_existing_user(client, temp_db, monkeypatch):
    import web_server

    user_id = temp_db.create_user('parent@example.com', 'google-parent')
    token = URLSafeTimedSerializer(
        web_server.app.secret_key, salt='gmail-renewal-v1').dumps(user_id)
    seen = {}

    def fake_google_url(force_consent):
        from flask import session
        seen.update(force_consent=force_consent,
                    user_id=session.get('gmail_renewal_user_id'),
                    login_hint=session.get('oauth_login_hint'))
        return 'https://accounts.google.com/consent', 'state'

    monkeypatch.setattr(web_server, 'get_authorization_url', fake_google_url)

    response = client.get(f'/renew-gmail/{token}')

    assert response.status_code == 302
    assert response.headers['Location'] == 'https://accounts.google.com/consent'
    assert seen == {'force_consent': True, 'user_id': user_id,
                    'login_hint': 'parent@example.com'}


def test_renewal_link_rejects_tampering(client):
    response = client.get('/renew-gmail/changed-token')
    assert response.status_code == 400


def test_renewal_message_is_short_and_account_specific(monkeypatch):
    import email_service

    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    message = email_service.gmail_renewal_email('user-123', 'Sam', 'Maya')
    token = message['url'].rsplit('/', 1)[1]
    assert URLSafeTimedSerializer(
        'test-secret', salt='gmail-renewal-v1').loads(token) == 'user-123'
    assert '6-month routine check-in' in message['text']
    assert 'Maya’s school and activity emails' in message['text']
    assert 'Keep my briefing coming' in message['html']
    assert 'Questions? Just reply here.' in message['text']
    assert message['text'].endswith('Questions? Just reply here.\n\nDailyNest')
    assert '<p>Questions? Just reply here.</p><p>DailyNest</p>' in message['html']
