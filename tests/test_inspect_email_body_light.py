"""Tests for the `light=1` mode of /admin/inspect-email-body.

Light mode reads ONE Gmail message through the family's own token and returns
headers, a text body and attachment filename/mimetype/size only. It must never
download an attachment, run OCR, call a model or follow a link, and every
failure must come back as a JSON body with a short non-secret `error` code.
GmailClient is mocked; no network."""
import base64
import os
import sys
import tempfile
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import httplib2
import pytest
from googleapiclient.errors import HttpError


def _b64(text):
    return base64.urlsafe_b64encode(text.encode('utf-8')).decode('ascii')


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
    uid = 'test-uid-light-1'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """INSERT INTO users (id, email, google_id, timezone)
               VALUES (?, ?, ?, ?)""",
            (uid, 'light-test@example.com', 'fake-google-id-light',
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


HEAVY_HELPERS = (
    '_get_email_details', '_fetch_attachment_data', '_fetch_part_attachment_data',
    '_extract_pdf_text_with_status', '_extract_pdf_attachments',
    '_extract_pdf_parts_checkpointed', '_ocr_pdf_page_images',
    '_extract_ics_attachments', '_extract_docx_attachments',
    '_extract_xlsx_attachments', '_extract_image_attachments',
    '_extract_image_parts_checkpointed', '_ocr_image_bytes',
    '_ocr_image_outcome', '_part_image_data',
)


def _message(plain=None, html=None, attachments=True):
    parts = []
    if plain is not None:
        parts.append({'mimeType': 'text/plain', 'filename': '',
                      'body': {'size': len(plain), 'data': _b64(plain)}})
    if html is not None:
        parts.append({'mimeType': 'text/html', 'filename': '',
                      'body': {'size': len(html), 'data': _b64(html)}})
    if attachments:
        parts.append({'mimeType': 'application/pdf', 'filename': 'menu.pdf',
                      'body': {'size': 48213, 'attachmentId': 'ATT1'}})
        parts.append({'mimeType': 'image/png', 'filename': 'flyer.png',
                      'body': {'size': 9001, 'attachmentId': 'ATT2'}})
    return {
        'id': '19f85ff17469da0d',
        'threadId': 'thread-77',
        'internalDate': '1785578400000',  # 2026-08-01T10:00:00Z
        'payload': {
            'mimeType': 'multipart/mixed',
            'headers': [
                {'name': 'From', 'value': 'School <office@school.example>'},
                {'name': 'To', 'value': 'light-test@example.com'},
                {'name': 'Cc', 'value': 'other@example.com'},
                {'name': 'Subject', 'value': 'Picture Day'},
                {'name': 'Date', 'value': 'Sat, 01 Aug 2026 05:00:00 -0500'},
            ],
            'parts': parts,
        },
    }


def _fake_gmail(message=None, get_side_effect=None):
    gmail = MagicMock()
    request = MagicMock()
    if get_side_effect is not None:
        request.execute.side_effect = get_side_effect
    else:
        request.execute.return_value = message
    gmail.service.users.return_value.messages.return_value.get.return_value = request
    gmail._html_to_text.side_effect = lambda h: 'TEXT:' + h.replace('<p>', '').replace('</p>', '')
    return gmail


def _get(client, key, uid, extra='&light=1', gid='19f85ff17469da0d'):
    return client.get(
        f'/admin/inspect-email-body?key={key}&user={uid}&gmail_id={gid}{extra}')


def _run(client, key, uid, gmail, creds=None, extra='&light=1'):
    with patch('token_manager.TokenManager.get_credentials',
               return_value=creds if creds is not None else MagicMock()), \
         patch('gmail_client.GmailClient', return_value=gmail):
        return _get(client, key, uid, extra)


# ----- admin gate ---------------------------------------------------

def test_light_still_requires_admin_key(client, seeded_db):
    _, uid = seeded_db
    assert client.get(
        f'/admin/inspect-email-body?user={uid}&gmail_id=a&light=1').status_code == 404
    assert client.get(
        f'/admin/inspect-email-body?key=wrong&user={uid}&gmail_id=a&light=1'
    ).status_code == 404


# ----- happy path ---------------------------------------------------

def test_light_returns_fields_and_never_touches_heavy_helpers(
        client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = _fake_gmail(_message(plain='Picture day is Sept 9.', html='<p>x</p>'))
    r = _run(client, admin_key, uid, gmail)
    assert r.status_code == 200
    d = r.get_json()
    assert d['gmail_id'] == '19f85ff17469da0d'
    assert d['thread_id'] == 'thread-77'
    assert d['internal_date'] == '2026-08-01T10:00:00Z'
    assert d['from'] == 'School <office@school.example>'
    assert d['to'] == 'light-test@example.com'
    assert d['cc'] == 'other@example.com'
    assert d['subject'] == 'Picture Day'
    assert d['body'] == 'Picture day is Sept 9.'
    assert d['body_source'] == 'text/plain'
    assert d['body_truncated'] is False
    assert d['attachments'] == [
        {'filename': 'menu.pdf', 'mimetype': 'application/pdf', 'size': 48213},
        {'filename': 'flyer.png', 'mimetype': 'image/png', 'size': 9001},
    ]
    for name in HEAVY_HELPERS:
        getattr(gmail, name).assert_not_called()
    # exactly one Gmail call: messages.get; attachments().get never reached
    gmail.service.users.return_value.messages.return_value.attachments.assert_not_called()
    get = gmail.service.users.return_value.messages.return_value.get
    assert get.call_count == 1
    assert get.call_args.kwargs['id'] == '19f85ff17469da0d'


def test_light_html_only_uses_text_extraction(client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = _fake_gmail(_message(plain=None, html='<p>Hello</p>', attachments=False))
    d = _run(client, admin_key, uid, gmail).get_json()
    assert d['body'] == 'TEXT:Hello'
    assert d['body_source'] == 'text/html'
    assert d['attachments'] == []


def test_light_truncates_large_body(client, admin_key, seeded_db):
    _, uid = seeded_db
    import web_server
    big = 'a' * (web_server.INSPECT_EMAIL_LIGHT_MAX_BODY_CHARS + 500)
    d = _run(client, admin_key, uid, _fake_gmail(_message(plain=big))).get_json()
    assert d['body_truncated'] is True
    assert len(d['body']) == web_server.INSPECT_EMAIL_LIGHT_MAX_BODY_CHARS
    assert d['body_length'] == len(big)


# ----- failure classes ----------------------------------------------

def _http_error(status):
    return HttpError(httplib2.Response({'status': status}), b'{"error": "secret"}')


def test_light_unknown_user_is_json_404(client, admin_key):
    r = client.get(f'/admin/inspect-email-body?key={admin_key}'
                   f'&user=nobody@example.com&gmail_id=abc&light=1')
    assert r.status_code == 404
    assert r.get_json()['error'] == 'user_not_found'


@pytest.mark.parametrize('side_effect,return_value', [
    (ValueError('revoked token abc.def'), None),
    (RuntimeError('boom'), None),
    (None, None),
])
def test_light_credentials_unavailable(client, admin_key, seeded_db,
                                       side_effect, return_value):
    _, uid = seeded_db
    gmail = _fake_gmail(_message(plain='x'))
    with patch('token_manager.TokenManager.get_credentials',
               side_effect=side_effect, return_value=return_value), \
         patch('gmail_client.GmailClient', return_value=gmail):
        r = _get(client, admin_key, uid)
    assert r.status_code == 502
    body = r.get_json()
    assert body['error'] == 'credentials_unavailable'
    assert 'revoked' not in r.get_data(as_text=True)


def test_light_not_found_http_404(client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = _fake_gmail(get_side_effect=_http_error(404))
    r = _run(client, admin_key, uid, gmail)
    assert r.get_json() == {'error': 'not_found', 'gmail_id': '19f85ff17469da0d'}
    assert r.status_code == 404


def test_light_not_found_empty_message(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = _run(client, admin_key, uid, _fake_gmail(message={}))
    assert r.status_code == 404
    assert r.get_json()['error'] == 'not_found'


def test_light_gmail_error(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = _run(client, admin_key, uid, _fake_gmail(get_side_effect=_http_error(500)))
    assert r.status_code == 502
    body = r.get_json()
    assert body['error'] == 'gmail_error'
    assert 'secret' not in r.get_data(as_text=True)


def test_light_timeout(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = _run(client, admin_key, uid, _fake_gmail(get_side_effect=TimeoutError('slow')))
    assert r.status_code == 502
    assert r.get_json()['error'] == 'timeout'


def test_light_other_exception_names_type_only(client, admin_key, seeded_db):
    _, uid = seeded_db
    r = _run(client, admin_key, uid,
             _fake_gmail(get_side_effect=RuntimeError('token=abc123')))
    assert r.status_code == 502
    assert r.get_json()['error'] == 'exception:RuntimeError'
    assert 'abc123' not in r.get_data(as_text=True)


# ----- default behaviour unchanged ----------------------------------

def test_without_light_uses_heavy_path_and_old_shape(client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = MagicMock()
    gmail._get_email_details.return_value = {
        'subject': 'S', 'sender': 'a@b.c', 'to': 'x@y.z', 'date': 'd',
        'body': 'full body', 'snippet': 's',
    }
    r = _run(client, admin_key, uid, gmail, extra='')
    assert r.status_code == 200
    d = r.get_json()
    assert d['body'] == 'full body'
    assert 'light' not in d and 'attachments' not in d
    gmail._get_email_details.assert_called_once_with('19f85ff17469da0d')


def test_without_light_fetch_exception_still_502_old_message(
        client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = MagicMock()
    gmail._get_email_details.side_effect = RuntimeError('boom')
    r = _run(client, admin_key, uid, gmail, extra='')
    assert r.status_code == 502
    assert r.get_json()['error'].startswith('fetch failed: RuntimeError')


def test_light_zero_is_not_light(client, admin_key, seeded_db):
    _, uid = seeded_db
    gmail = MagicMock()
    gmail._get_email_details.return_value = {'body': 'b'}
    r = _run(client, admin_key, uid, gmail, extra='&light=0')
    assert r.status_code == 200
    gmail._get_email_details.assert_called_once()
