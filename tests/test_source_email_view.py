"""A failed source-email lookup must never send parents to another message."""
import base64
import html
import re
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

from digest_sender import signed_email_url


def _signed_path():
    parsed = urlsplit(signed_email_url('https://dailynest.io', 'parent-1', 'message-1'))
    return parsed.path + '?' + parsed.query


def _fake_gmail(monkeypatch, error=None, payload=None, attachment_data=None,
                attachment_calls=None):
    import googleapiclient.discovery
    import source_provider_deadline
    service = MagicMock()
    execute = service.users.return_value.messages.return_value.get.return_value.execute
    if error:
        execute.side_effect = error
    else:
        execute.return_value = payload or {
            'id': 'message-1',
            'payload': {
                'mimeType': 'text/plain',
                'headers': [{'name': 'Subject', 'value': 'Dance class details'},
                            {'name': 'From', 'value': 'Dance School'}],
                'body': {'data': base64.urlsafe_b64encode(b'Bring dance shoes.').decode()},
            },
        }
    if attachment_data is not None:
        attachment_get = (
            service.users.return_value.messages.return_value.attachments
            .return_value.get
        )
        def fetch_attachment(**kwargs):
            if attachment_calls is not None:
                attachment_calls.append(kwargs['id'])
            result = MagicMock()
            result.execute.return_value = {'data': attachment_data[kwargs['id']]}
            return result
        attachment_get.side_effect = fetch_attachment
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *args, **kwargs: service)
    class FakeHttp:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeAuthorizedHttp:
        def __init__(self, credentials, **kwargs):
            self.credentials = credentials
            self.kwargs = kwargs

    monkeypatch.setattr(
        source_provider_deadline,
        '_provider_modules',
        lambda: (FakeAuthorizedHttp, FakeHttp, googleapiclient.discovery.build),
    )


def _b64url(text):
    return base64.urlsafe_b64encode(text.encode()).decode()


def _b64url_unpadded(text):
    return _b64url(text).rstrip('=')


def _part(mime_type, text, *, filename='', disposition=None):
    part = {
        'mimeType': mime_type,
        'filename': filename,
        'body': {'data': _b64url(text)},
    }
    if disposition:
        part['headers'] = [{'name': 'Content-Disposition',
                            'value': disposition}]
    return part


def _iframe_srcdoc(response):
    rendered = response.get_data(as_text=True)
    encoded = re.search(r'<iframe srcdoc="([^"]*)"', rendered).group(1)
    return html.unescape(encoded)


@pytest.mark.parametrize('path', ['/email/message-1', '/email/message-1?u=parent-1&t=bad'])
def test_unauthenticated_email_link_shows_unavailable_page(client, monkeypatch, path):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials',
                        lambda uid, **kwargs: pytest.fail('Unauthenticated mailbox accessed'))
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
                        lambda uid, **kwargs: pytest.fail('Wrong mailbox fallback attempted'))
    response = client.get('/email/message-1?u=parent-1&t=bad')
    assert response.status_code == 401
    assert b'Email unavailable' in response.data


def test_missing_mailbox_credentials_explains_reconnection(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: None)
    response = client.get(_signed_path())
    assert response.status_code == 503
    assert b'Email unavailable' in response.data
    assert b'reconnect' in response.data.lower()
    assert b'/dashboard' in response.data
    assert 'Location' not in response.headers


def test_failed_fetch_has_no_inbox_redirect_or_private_error(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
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
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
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
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    _fake_gmail(monkeypatch)
    response = client.get('/email/message-1')
    assert response.status_code == 200
    assert b'Dance class details' in response.data


def test_mixed_email_keeps_plain_body_and_html_signature_in_order(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [
                _part('text/plain', 'Real body <script>alert(1)</script>'),
                _part('text/html', '<p>Signature block</p>'),
                _part('text/plain', 'SECRET ATTACHMENT', filename='private.txt',
                      disposition='attachment'),
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert rendered.index('Real body') < rendered.index('Signature block')
    assert 'SECRET ATTACHMENT' not in rendered
    srcdoc = _iframe_srcdoc(response)
    assert '<base target="_blank">' in srcdoc
    assert 'sandbox="allow-popups allow-popups-to-escape-sandbox"' in rendered
    assert '<script>alert(1)</script>' not in srcdoc
    assert '&lt;script&gt;' in srcdoc


def test_unpadded_base64url_body_still_decodes(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'text/plain',
            'body': {'data': _b64url_unpadded('Unpadded body')},
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'Unpadded body' in response.data


def test_nested_alternative_uses_html_once_without_plain_duplicate(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [{
                'mimeType': 'multipart/alternative',
                'parts': [
                    _part('text/plain', 'PLAIN ALTERNATIVE COPY'),
                    _part('text/html', '<p>HTML ALTERNATIVE COPY</p>'),
                ],
            }, _part('text/html', '<p>Trailing signature</p>')],
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'HTML ALTERNATIVE COPY' in rendered
    assert 'PLAIN ALTERNATIVE COPY' not in rendered
    assert rendered.index('HTML ALTERNATIVE COPY') < rendered.index('Trailing signature')


def test_mixed_text_attachment_is_excluded_but_inline_plain_body_remains(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [
                _part('text/plain', 'Visible inline body'),
                _part('text/plain', 'DO NOT DISPLAY ATTACHMENT', filename='notes.txt'),
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'Visible inline body' in rendered
    assert 'DO NOT DISPLAY ATTACHMENT' not in rendered


def test_related_email_uses_declared_root_and_excludes_resources(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/related',
            'headers': [{'name': 'Content-Type',
                         'value': 'multipart/related; start="<root@example>"'}],
            'parts': [
                _part('text/html', '<p>RESOURCE MUST STAY HIDDEN</p>'),
                {
                    **_part('text/html', '<p>Declared root body</p>'),
                    'headers': [{'name': 'Content-ID',
                                 'value': '<root@example>'}],
                },
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'Declared root body' in rendered
    assert 'RESOURCE MUST STAY HIDDEN' not in rendered


def test_inline_attachment_body_is_fetched_only_for_selected_main_part(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [
                {
                    'mimeType': 'text/plain',
                    'body': {'attachmentId': 'main-body'},
                },
                _part('text/html', '<p>Signature block</p>'),
                {
                    'mimeType': 'image/png',
                    'body': {'attachmentId': 'inline-image'},
                },
            ],
        },
    }
    attachment_calls = []
    _fake_gmail(
        monkeypatch,
        payload=payload,
        attachment_data={'main-body': _b64url('Fetched main body')},
        attachment_calls=attachment_calls,
    )

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert rendered.index('Fetched main body') < rendered.index('Signature block')
    assert 'inline-image' not in rendered
    assert attachment_calls == ['main-body']


def test_alternative_prefers_html_root_inside_related(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/alternative',
            'parts': [
                _part('text/plain', 'PLAIN ALTERNATIVE FALLBACK'),
                {
                    'mimeType': 'multipart/related',
                    'headers': [{'name': 'Content-Type',
                                 'value': 'multipart/related; start="<root@example>"'}],
                    'parts': [
                        _part('text/html', '<p>RESOURCE HIDDEN</p>'),
                        {
                            **_part('text/html', '<p>RELATED HTML ROOT</p>'),
                            'headers': [{'name': 'Content-ID',
                                         'value': '<root@example>'}],
                        },
                    ],
                },
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload)

    response = client.get(_signed_path())
    rendered = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'RELATED HTML ROOT' in rendered
    assert 'PLAIN ALTERNATIVE FALLBACK' not in rendered
    assert 'RESOURCE HIDDEN' not in rendered


def test_failed_html_attachment_falls_back_to_plain_alternative(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/alternative',
            'parts': [
                _part('text/plain', 'PLAIN FALLBACK BODY'),
                {
                    'mimeType': 'text/html',
                    'body': {'attachmentId': 'missing-html'},
                },
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload, attachment_data={})

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'PLAIN FALLBACK BODY' in response.data


def test_failed_html_alternatives_are_capped_by_attempts(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/alternative',
            'parts': [
                _part('text/plain', 'PLAIN FALLBACK BODY'),
                {'mimeType': 'text/html', 'body': {'attachmentId': 'first-failure'}},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'second-failure'}},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'third-failure'}},
            ],
        },
    }
    attachment_calls = []
    _fake_gmail(monkeypatch, payload=payload, attachment_data={},
                attachment_calls=attachment_calls)

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'PLAIN FALLBACK BODY' in response.data
    assert attachment_calls == ['third-failure', 'second-failure']


def test_repeated_failed_inline_attachment_is_fetched_once(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/alternative',
            'parts': [
                _part('text/plain', 'PLAIN FALLBACK BODY'),
                {'mimeType': 'text/html', 'body': {'attachmentId': 'same-failure'}},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'same-failure'}},
            ],
        },
    }
    attachment_calls = []
    _fake_gmail(monkeypatch, payload=payload, attachment_data={},
                attachment_calls=attachment_calls)

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'PLAIN FALLBACK BODY' in response.data
    assert attachment_calls == ['same-failure']


def test_related_source_fetches_declared_late_html_root_only(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/related',
            'headers': [{'name': 'Content-Type',
                         'value': 'multipart/related; start="<root@example>"'}],
            'parts': [
                {'mimeType': 'text/html', 'body': {'attachmentId': 'resource-one'},
                 'headers': [{'name': 'Content-ID', 'value': '<resource-one>'}]},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'resource-two'},
                 'headers': [{'name': 'Content-ID', 'value': '<resource-two>'}]},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'root-body'},
                 'headers': [{'name': 'Content-ID', 'value': '<root@example>'}]},
            ],
        },
    }
    attachment_calls = []
    _fake_gmail(monkeypatch, payload=payload,
                attachment_data={
                    'resource-one': _b64url('<p>wrong resource</p>'),
                    'resource-two': _b64url('<p>wrong resource</p>'),
                    'root-body': _b64url('<p>DECLARED ROOT</p>'),
                }, attachment_calls=attachment_calls)

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'DECLARED ROOT' in response.data
    assert b'wrong resource' not in response.data
    assert attachment_calls == ['root-body']


def test_alternative_source_fetches_last_html_choice_with_two_call_cap(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/alternative',
            'parts': [
                {'mimeType': 'text/html', 'body': {'attachmentId': 'first-html'}},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'second-html'}},
                {'mimeType': 'text/html', 'body': {'attachmentId': 'last-html'}},
            ],
        },
    }
    attachment_calls = []
    _fake_gmail(monkeypatch, payload=payload,
                attachment_data={
                    'first-html': _b64url('<p>first</p>'),
                    'second-html': _b64url('<p>second</p>'),
                    'last-html': _b64url('<p>LAST CHOICE</p>'),
                }, attachment_calls=attachment_calls)

    response = client.get(_signed_path())

    assert response.status_code == 200
    assert b'LAST CHOICE' in response.data
    assert attachment_calls == ['last-html']


def test_missing_mixed_main_attachment_does_not_show_signature_alone(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [
                {'mimeType': 'text/plain', 'body': {'attachmentId': 'missing-main'}},
                _part('text/html', '<p>Signature must not replace body</p>'),
            ],
        },
    }
    _fake_gmail(monkeypatch, payload=payload, attachment_data={})

    response = client.get(_signed_path())

    assert response.status_code == 503
    assert b'Signature must not replace body' not in response.data


def test_failed_nested_main_alternative_does_not_show_signature_alone(client, monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: object())
    payload = {
        'id': 'message-1',
        'payload': {
            'mimeType': 'multipart/mixed',
            'parts': [{
                'mimeType': 'multipart/alternative',
                'parts': [
                    {'mimeType': 'text/plain',
                     'body': {'attachmentId': 'missing-plain'}},
                    {'mimeType': 'text/html',
                     'body': {'attachmentId': 'missing-html'}},
                ],
            }, _part('text/html', '<p>Signature must not replace body</p>')],
        },
    }
    _fake_gmail(monkeypatch, payload=payload, attachment_data={})

    response = client.get(_signed_path())

    assert response.status_code == 503
    assert b'Signature must not replace body' not in response.data
