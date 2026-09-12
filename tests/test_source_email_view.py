"""A failed source-email lookup must never send parents to another message."""
import base64
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

from digest_sender import signed_email_url


def _signed_path():
    parsed = urlsplit(signed_email_url('https://dailynest.io', 'parent-1', 'message-1'))
    return parsed.path + '?' + parsed.query


def _fake_gmail(monkeypatch, error=None):
    import googleapiclient.discovery
    service = MagicMock()
    execute = service.users.return_value.messages.return_value.get.return_value.execute
    if error:
        execute.side_effect = error
    else:
        execute.return_value = {
            'id': 'message-1',
            'payload': {
                'mimeType': 'text/plain',
                'headers': [{'name': 'Subject', 'value': 'Dance class details'},
                            {'name': 'From', 'value': 'Dance School'}],
                'body': {'data': base64.urlsafe_b64encode(b'Bring dance shoes.').decode()},
            },
        }
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *args, **kwargs: service)


@pytest.mark.parametrize('path', ['/email/message-1', '/email/message-1?u=parent-1&t=bad'])
def test_unauthenticated_email_link_shows_unavailable_page(client, monkeypatch, path):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials',
                        lambda uid: pytest.fail('Unauthenticated mailbox accessed'))
    response = client.get(path)
    assert response.status_code == 401
    assert b'Email unavailable' in response.data
    assert b'/auth/login' in response.data
    assert 'Location' not in response.headers


def test_invalid_signed_link_does_not_fall_back_to_another_users_session(client, monkeypatch):
    import web_server
    monkeypatch.setitem(client.application.config, 'SESSION_COOKIE_DOMAIN', None)
    with client.session_transaction() as session:
        session['user_id'] = 'other-parent'
    monkeypatch.setattr(web_server, 'get_user_credentials',
                        lambda uid: pytest.fail('Wrong mailbox fallback attempted'))
    response = client.get('/email/message-1?u=parent-1&t=bad')
    assert response.status_code == 401
    assert b'Email unavailable' in response.data


def test_missing_mailbox_credentials_explains_reconnection(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid: None)
    response = client.get(_signed_path())
    assert response.status_code == 503
    assert b'Email unavailable' in response.data
    assert b'reconnect' in response.data.lower()
    assert b'/dashboard' in response.data
    assert 'Location' not in response.headers


def test_failed_fetch_has_no_inbox_redirect_or_private_error(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid: object())
    _fake_gmail(monkeypatch, RuntimeError('provider-secret-token private-content'))
    response = client.get(_signed_path())
    assert response.status_code == 503
    assert b'Email unavailable' in response.data
    assert b'provider-secret-token' not in response.data
    assert b'private-content' not in response.data
    assert b'#inbox' not in response.data
    assert 'Location' not in response.headers


def test_signed_source_link_still_shows_original_email(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid: object())
    _fake_gmail(monkeypatch)
    response = client.get(_signed_path())
    assert response.status_code == 200
    assert b'Dance class details' in response.data
    assert b'Bring dance shoes.' in response.data


def test_session_source_link_still_shows_original_email(client, monkeypatch):
    import web_server
    monkeypatch.setitem(client.application.config, 'SESSION_COOKIE_DOMAIN', None)
    with client.session_transaction() as session:
        session['user_id'] = 'parent-1'
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid: object())
    _fake_gmail(monkeypatch)
    response = client.get('/email/message-1')
    assert response.status_code == 200
    assert b'Dance class details' in response.data
