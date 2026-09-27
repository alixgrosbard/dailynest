"""Admin Gmail reminders must honor an explicit non-Gmail waitlist choice."""

import email_service
import web_server


def _waitlisted_user(db, email):
    db.create_user(email, f'pending:{email}', 'Jess')
    db.add_to_waitlist(email, source='provider_notify')


def _client(monkeypatch, db):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_manual_reconnect_refuses_non_gmail_waitlist(temp_db, monkeypatch):
    email = 'outlook-parent@example.com'
    _waitlisted_user(temp_db, email)
    sent = []
    monkeypatch.setattr(
        email_service, 'send_reauth_reconnect_email',
        lambda recipient, name='': sent.append(recipient))

    response = _client(monkeypatch, temp_db).get(
        f'/admin/send-reconnect?key=test-admin-key&email={email}')

    assert response.status_code == 409
    assert response.get_json()['error'] == 'non_gmail_waitlist'
    assert sent == []


def test_live_preview_refuses_non_gmail_waitlist(temp_db, monkeypatch):
    email = 'preview-outlook-parent@example.com'
    _waitlisted_user(temp_db, email)
    sent = []
    monkeypatch.setattr(
        email_service, 'send_reauth_reconnect_email',
        lambda recipient, name='': sent.append(recipient))

    response = _client(monkeypatch, temp_db).get(
        f'/admin/preview-reauth?key=test-admin-key&to={email}&live=1')

    assert response.status_code == 409
    assert response.get_json()['error'] == 'non_gmail_waitlist'
    assert sent == []
