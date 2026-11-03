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


def test_projected_outreach_link_records_button_visit_not_consent(client, temp_db, monkeypatch):
    import web_server

    user_id = temp_db.create_user('parent@example.com', 'google-parent')
    assert temp_db.create_gmail_renewal_outreach(user_id, '2026-11-10')
    token = URLSafeTimedSerializer(
        web_server.app.secret_key, salt='gmail-renewal-v1').dumps(
            {'user_id': user_id, 'expiry_date': '2026-11-10'})
    monkeypatch.setattr(web_server, 'get_authorization_url',
                        lambda force_consent: ('https://accounts.google.com/consent', 'state'))

    response = client.get(f'/renew-gmail/{token}')

    assert response.status_code == 302
    row = temp_db.get_gmail_renewal_outreach(user_id, '2026-11-10')
    assert row['link_opened_at']
    assert row['consent_completed_at'] is None


def test_prior_account_link_binds_only_one_open_reconciled_cycle(client, temp_db, monkeypatch):
    from datetime import date, timedelta
    import web_server

    user_id = temp_db.create_user('parent@example.com', 'google-parent')
    expiry = (date.today() + timedelta(days=20)).isoformat()
    assert temp_db.create_gmail_renewal_outreach(user_id, expiry)
    token = URLSafeTimedSerializer(
        web_server.app.secret_key, salt='gmail-renewal-v1').dumps(user_id)
    seen = {}
    def fake_google_url(force_consent):
        from flask import session
        seen['expiry'] = session.get('gmail_renewal_expiry_date')
        return 'https://accounts.google.com/consent', 'state'
    monkeypatch.setattr(web_server, 'get_authorization_url',
                        fake_google_url)

    assert client.get(f'/renew-gmail/{token}').status_code == 302
    assert seen['expiry'] == expiry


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


def test_an_old_or_broken_link_lands_on_a_working_button(client, temp_db, monkeypatch):
    """Before 2026-11-01 a too-old link was one line of text asking the
    parent to email us. It now shows a page with the reconnect button."""
    import time
    import web_server
    from itsdangerous import TimestampSigner

    response = client.get('/renew-gmail/changed-token')
    assert response.status_code == 400
    body = response.get_data(as_text=True)
    assert 'Keep DailyNest coming' in body
    assert '/auth/google?force_consent=1' in body

    # A link from the first warning (27 days out) still works a month after
    # the deadline; only a 120-day-old one is refused.
    user_id = temp_db.create_user('parent@example.com', 'google-parent')
    monkeypatch.setattr(web_server, 'get_authorization_url',
                        lambda force_consent: ('https://accounts.google.com/consent', 'state'))

    def _token(days_ago):
        from unittest.mock import patch
        stamp = int(time.time()) - days_ago * 24 * 60 * 60
        with patch.object(TimestampSigner, 'get_timestamp', lambda self: stamp):
            return URLSafeTimedSerializer(
                web_server.app.secret_key, salt='gmail-renewal-v1').dumps(user_id)

    assert client.get(f'/renew-gmail/{_token(58)}').status_code == 302
    assert client.get(f'/renew-gmail/{_token(150)}').status_code == 400
