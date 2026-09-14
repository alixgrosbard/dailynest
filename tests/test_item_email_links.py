"""Saved-item links repair one item's source without redirecting shared mail."""
import base64
import html
import re
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import MagicMock

import pytest

from digest_sender import DigestSender, signed_email_url, signed_track_url


def path(url):
    parts = urlsplit(url)
    return parts.path + '?' + parts.query


@pytest.fixture
def sources(client, monkeypatch):
    import web_server
    import googleapiclient.discovery
    monkeypatch.setenv('SECRET_KEY', 'item-source-test-secret')
    db = web_server.Database()
    uid = db.create_user('source-parent@example.com', 'google-source', 'Parent')
    other = db.create_user('other-parent@example.com', 'google-other', 'Other')
    for item_id in ('first', 'second'):
        db.add_pending_event(item_id, item_id, '2026-09-15', user_id=uid,
                             source_email_id='original-mail', source_subject='Original')
    db.add_pending_event('foreign', 'Other child', '2026-09-15', user_id=other,
                         source_email_id='private-mail')
    db.add_action_item('task-first', 'Return form', uid, source_email_id='original-mail')
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=user_id')
        conn.execute('UPDATE action_items SET source_mailbox_user_id=user_id')
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda user: user)
    calls = []

    def build(api, version, credentials):
        service = MagicMock()
        def fetch(**kwargs):
            calls.append((credentials, kwargs['id']))
            result = MagicMock()
            result.execute.return_value = {
                'id': kwargs['id'], 'payload': {
                    'mimeType': 'text/html',
                    'headers': [{'name': 'Subject', 'value': kwargs['id']}],
                    'body': {'data': base64.urlsafe_b64encode(
                        ('<p>Source ' + kwargs['id'] + '</p>').encode()).decode()}}}
            return result
        service.users.return_value.messages.return_value.get.side_effect = fetch
        return service
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    return db, uid, other, calls


def item_url(uid, kind='event', item_id='first', source='original-mail'):
    import source_email_links
    return source_email_links.signed_item_email_url(
        'https://dailynest.io', uid, kind, item_id, source)


def change_source(db, item_id, value):
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_email_id=? WHERE event_id=?',
                     (value, item_id))


def test_rendered_saved_link_follows_only_the_repaired_item(client, sources):
    db, uid, _, calls = sources
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    urls = [sender._v2_source_url('original-mail', item={
        'event_id': row_id, 'source_email_id': 'original-mail'})
        for row_id in ('first', 'second')]
    change_source(db, 'first', 'correct-mail')
    for url in urls:
        assert client.get(path(url), follow_redirects=True).status_code == 200
    assert calls == [(uid, 'correct-mail'), (uid, 'original-mail')]


def test_historical_item_capability_downloads_attachment_from_current_source(
        client, sources, monkeypatch):
    db, uid, _, calls = sources
    import googleapiclient.discovery
    def build(api, version, credentials):
        service = MagicMock()
        def fetch(**kwargs):
            calls.append((credentials, kwargs['id']))
            payload = {'mimeType': 'multipart/mixed', 'parts': [
                {'mimeType': 'text/plain', 'body': {'data': 'Qm9keQ==' }},
                {'mimeType': 'application/pdf', 'filename': 'new.pdf',
                 'body': {'attachmentId': 'new-pdf', 'size': 8}},
            ]}
            result = MagicMock()
            result.execute.return_value = {'id': kwargs['id'], 'payload': payload}
            return result
        service.users.return_value.messages.return_value.get.side_effect = fetch
        def attachment(**kwargs):
            result = MagicMock()
            result.execute.return_value = {'data': 'TkVXIFBERg=='}
            return result
        service.users.return_value.messages.return_value.attachments.return_value.get.side_effect = attachment
        return service
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    old_url = item_url(uid, source='original-mail')
    change_source(db, 'first', 'correct-mail')
    page = client.get(path(old_url))
    assert page.status_code == 200
    assert b'new.pdf' in page.data
    href = re.search(rb'href="([^"]*attachment/new-pdf[^"]*)"', page.data).group(1)
    response = client.get(html.unescape(href.decode()))
    assert response.status_code == 200
    assert response.data == b'NEW PDF'
    assert calls == [(uid, 'correct-mail'), (uid, 'correct-mail')]


def test_item_attachment_rejects_changed_source_before_gmail(client, sources):
    db, uid, _, calls = sources
    change_source(db, 'first', 'correct-mail')
    parsed = urlsplit(item_url(uid))
    response = client.get(parsed.path + '/attachment/pdf-1?' + parsed.query)
    assert response.status_code == 404
    assert calls == []


def test_item_attachment_rejects_wrong_owner_before_gmail(client, sources):
    _, _, other, calls = sources
    parsed = urlsplit(item_url(other))
    response = client.get(parsed.path + '/attachment/pdf-1?' + parsed.query)
    assert response.status_code in (401, 404)
    assert calls == []


def test_item_attachment_rejects_unauthorized_mailbox_before_gmail(client, sources):
    db, uid, other, calls = sources
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?',
                     (other, 'first'))
    parsed = urlsplit(item_url(uid))
    response = client.get(parsed.path + '/attachment/pdf-1?' + parsed.query)
    assert response.status_code == 404
    assert calls == []


def test_direct_historical_link_remains_the_exact_signed_message(client, sources):
    db, uid, _, calls = sources
    change_source(db, 'first', 'correct-mail')
    response = client.get(path(signed_email_url('https://dailynest.io', uid, 'original-mail')))
    assert response.status_code == 200
    assert calls == [(uid, 'original-mail')]


@pytest.mark.parametrize('field,value', [('u', 'another-user'), ('s', 'private-mail'), ('t', 'bad')])
def test_item_link_rejects_tampered_signed_fields(client, sources, field, value):
    _, uid, _, calls = sources
    url = urlsplit(item_url(uid))
    params = parse_qs(url.query)
    params[field] = [value]
    response = client.get(url.path + '?' + urlencode(params, doseq=True), follow_redirects=True)
    assert response.status_code == 401
    assert calls == []


@pytest.mark.parametrize('kind,item_id', [('event', 'foreign'), ('event', 'deleted'),
                                         ('unknown', 'first'), ('action', 'first')])
def test_owned_lookup_does_not_read_another_row(client, sources, kind, item_id):
    _, uid, _, calls = sources
    response = client.get(path(item_url(uid, kind, item_id)), follow_redirects=True)
    assert response.status_code in (401, 404)
    assert calls == []


def test_action_link_uses_owned_action_store(client, sources):
    db, uid, _, calls = sources
    with db._connection() as conn:
        conn.execute("UPDATE action_items SET source_email_id='form-mail' WHERE item_id='task-first'")
    response = client.get(path(item_url(uid, 'action', 'task-first')), follow_redirects=True)
    assert response.status_code == 200
    assert calls == [(uid, 'form-mail')]


@pytest.mark.parametrize('source', ['', 'sms-123', 'fwd-123', '<rfc@example.com>'])
def test_non_gmail_or_missing_source_never_reaches_gmail(client, sources, source):
    db, uid, _, calls = sources
    url = item_url(uid)
    change_source(db, 'first', source)
    response = client.get(path(url), follow_redirects=True)
    assert response.status_code == 404
    assert b'Email unavailable' in response.data
    assert calls == []


def test_valid_legacy_tracker_resolves_current_owned_source(client, sources):
    db, uid, _, calls = sources
    old_url = signed_email_url('https://dailynest.io', uid, 'original-mail')
    tracked = signed_track_url('https://dailynest.io', uid, 'event', 'first',
                               'see_email', old_url)
    change_source(db, 'first', 'correct-mail')
    assert client.get(path(tracked), follow_redirects=True).status_code == 200
    assert calls == [(uid, 'correct-mail')]


def test_invalid_legacy_tracker_cannot_mint_row_source_access(client, sources):
    _, uid, _, calls = sources
    response = client.get('/track?' + urlencode({
        'u': uid, 'kind': 'event', 'id': 'foreign', 'aff': 'see_email', 't': 'bad'}))
    assert response.status_code in (302, 401)
    assert calls == []
    assert '/email/' not in response.headers.get('Location', '')


@pytest.mark.parametrize('source', ['sms-123', 'fwd-123', '<rfc@example.com>', ''])
def test_renderer_never_labels_synthetic_or_subject_search_as_email(sources, source):
    db, uid, _, _ = sources
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    assert sender._v2_source_url(source, 'Repeated school newsletter', item={
        'event_id': 'first', 'source_email_id': source}) == ''


def test_email_viewer_has_no_wrong_browser_account_shortcut(client, sources):
    _, uid, _, _ = sources
    response = client.get(path(signed_email_url('https://dailynest.io', uid, 'original-mail')))
    assert response.status_code == 200
    assert b'mail/u/0' not in response.data


def test_durable_control_identity_gets_a_repairable_source_url(client, sources):
    db, uid, _, calls = sources
    saved = db.persist_digest_control_row(uid, 'event', {
        'title': 'New rehearsal', 'date': '2026-09-18', 'child': 'Family',
        'gmail_id': 'original-mail', 'source_subject': 'Rehearsal',
        'source_mailbox_user_id': uid}, 'control-id')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    url = sender._v2_source_url('original-mail', item={
        '_event_id': saved['event_id'], 'source_email_id': 'original-mail'})
    change_source(db, saved['event_id'], 'rehearsal-mail')
    assert client.get(path(url), follow_redirects=True).status_code == 200
    assert calls == [(uid, 'rehearsal-mail')]


def test_null_mailbox_history_retains_existing_exact_capability(client, sources):
    db, uid, _, calls = sources
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=NULL')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    url = sender._v2_source_url('original-mail', item={
        'event_id': 'first', 'source_email_id': 'original-mail'})
    assert urlsplit(url).path == '/email/original-mail'
    tracked = signed_track_url('https://dailynest.io', uid, 'event', 'first', 'see_email', url)
    response = client.get(path(tracked))
    assert response.status_code == 302
    assert response.headers['Location'] == url
    assert client.get(path(response.headers['Location'])).status_code == 200
    assert calls == [(uid, 'original-mail')]


def test_unknown_mailbox_cannot_mint_capability_from_unsigned_legacy_next(client, sources):
    db, uid, _, calls = sources
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=NULL')
    tracked = signed_track_url('https://dailynest.io', uid, 'event', 'first',
                               'see_email', '/email/private-mail')
    assert client.get(path(tracked), follow_redirects=True).status_code == 404
    assert calls == []


def test_explicit_mailbox_uses_that_account_without_primary_fallback(client, sources):
    db, uid, other, calls = sources
    household(db, uid, other)
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?',
                     (other, 'first'))
    assert client.get(path(item_url(uid)), follow_redirects=True).status_code == 200
    assert calls == [(other, 'original-mail')]


def test_item_capabilities_require_a_configured_secret(monkeypatch):
    from source_email_links import signed_item_email_url, verify_item_email_token
    monkeypatch.delenv('SECRET_KEY', raising=False)
    assert signed_item_email_url('https://dailynest.io', 'u', 'event', 'id', 'mail') == ''
    assert not verify_item_email_token('u', 'event', 'id', 'mail', 'anything')


@pytest.mark.parametrize('source', ['null', 'none', 'unknown', 'email 3'])
def test_placeholder_is_not_a_gmail_source(source):
    from source_email_links import native_gmail_id
    assert not native_gmail_id(source)


def test_retained_forward_is_escaped_and_never_looked_up_in_gmail(client, sources, monkeypatch):
    from database import Database
    db, uid, _, calls = sources
    change_source(db, 'first', 'fwd-source')
    received = []
    def retained(self, owner, source):
        received.append((owner, source))
        if (owner, source) == (uid, 'fwd-source'):
            return {'user_id': uid, 'source_id': source, 'source_kind': 'forwarded_email',
                    'subject': 'Forwarded rehearsal', 'sender': 'school@example.com',
                    'body': 'Bring shoes. <script>unsafe()</script>', 'truncated': False}
    monkeypatch.setattr(Database, 'get_submitted_source', retained, raising=False)
    response = client.get(path(item_url(uid)), follow_redirects=True)
    assert response.status_code == 200
    assert b'Forwarded rehearsal' in response.data
    assert b'&lt;script&gt;unsafe()&lt;/script&gt;' in response.data
    assert b'<script>unsafe()' not in response.data
    assert received == [(uid, 'fwd-source')]
    assert calls == []


def test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable(client, sources, monkeypatch):
    from database import Database
    _, uid, _, calls = sources
    received = []
    def retained(self, owner, source):
        received.append((owner, source))
        return None
    monkeypatch.setattr(Database, 'get_submitted_source', retained, raising=False)
    response = client.get(path(signed_email_url('https://dailynest.io', uid, 'fwd-old')))
    assert response.status_code == 404
    assert received == [(uid, 'fwd-old')]
    assert calls == []


def test_retained_forward_rendered_link_uses_real_owned_storage(client, sources, monkeypatch):
    db, uid, other, calls = sources
    monkeypatch.setenv('ENCRYPTION_KEY', 'test-encryption-key')
    db.save_submitted_source(uid, 'fwd-kept', uid, 'Original rehearsal',
                             'teacher@example.com', 'Bring your blue folder.', truncated=True)
    change_source(db, 'first', 'fwd-kept')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    url = sender._v2_source_url('fwd-kept', item={'event_id': 'first'})
    assert urlsplit(url).path == '/email/item/event/first'
    response = client.get(path(url), follow_redirects=True)
    assert response.status_code == 200
    assert b'Bring your blue folder.' in response.data
    assert b'shortened' in response.data
    foreign = client.get(path(signed_email_url('https://dailynest.io', other, 'fwd-kept')))
    assert foreign.status_code == 404
    assert b'blue folder' not in foreign.data
    assert calls == []


def test_tampered_item_path_cannot_switch_rows(client, sources):
    _, uid, _, calls = sources
    url = item_url(uid).replace('/event/first?', '/event/second?')
    assert client.get(path(url), follow_redirects=True).status_code == 401
    assert calls == []


def test_disconnected_explicit_mailbox_never_retries_primary(client, sources, monkeypatch):
    import web_server
    db, uid, other, calls = sources
    household(db, uid, other)
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?',
                     (other, 'first'))
    requested = []
    def credentials(user):
        requested.append(user)
        return None if user == other else user
    monkeypatch.setattr(web_server, 'get_user_credentials', credentials)
    response = client.get(path(item_url(uid)), follow_redirects=True)
    assert response.status_code == 503
    assert requested == [other]
    assert calls == []


def household(db, owner, partner):
    with db._connection() as conn:
        conn.execute("INSERT INTO households (id,primary_user_id) VALUES ('shared-household',?)", (owner,))
        conn.execute("UPDATE users SET household_id='shared-household' WHERE id IN (?,?)", (owner, partner))


@pytest.mark.parametrize('case', ['foreign', 'missing', 'inactive', 'not_primary'])
def test_explicit_unauthorized_mailbox_never_grants_source_access(client, sources, case):
    db, uid, other, calls = sources
    mailbox = other
    if case == 'missing':
        mailbox = 'missing-user'
    elif case in ('inactive', 'not_primary'):
        household(db, uid, other)
        with db._connection() as conn:
            if case == 'inactive':
                conn.execute('UPDATE users SET is_active=0 WHERE id=?', (other,))
            else:
                conn.execute('UPDATE households SET primary_user_id=?', (other,))
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?', (mailbox, 'first'))
    response = client.get(path(item_url(uid)), follow_redirects=True)
    assert response.status_code == 404
    assert calls == []


def test_item_route_missing_secret_is_unavailable_not_server_error(client, sources, monkeypatch):
    _, uid, _, calls = sources
    url = item_url(uid)
    monkeypatch.delenv('SECRET_KEY')
    assert client.get(path(url)).status_code == 401
    assert calls == []


def test_non_ascii_signature_is_invalid_without_server_error(client, sources):
    _, uid, _, calls = sources
    url = urlsplit(item_url(uid))
    fields = parse_qs(url.query)
    fields['t'] = ['☃']
    assert client.get(url.path + '?' + urlencode(fields, doseq=True)).status_code == 401
    assert calls == []


def test_gmail_message_id_can_be_all_numeric():
    from source_email_links import native_gmail_id
    assert native_gmail_id('1920345678901234')


def test_null_active_values_preserve_authorized_household_access(client, sources):
    db, uid, other, calls = sources
    household(db, uid, other)
    with db._connection() as conn:
        conn.execute('UPDATE users SET is_active=NULL WHERE id IN (?,?)', (uid, other))
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?', (other, 'first'))
    assert client.get(path(item_url(uid)), follow_redirects=True).status_code == 200
    assert calls == [(other, 'original-mail')]


def test_calendar_stamping_preserves_proven_email_origin(sources):
    db, uid, _, _ = sources
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    item = {'event_id': 'first', 'source_email_id': 'original-mail',
            'source_mailbox_user_id': uid, '_school_calendar': True,
            'source': 'school_calendar', 'source_subject': 'Original',
            'source_url': 'https://school.example/calendar'}
    assert sender._v2_source_link_label(item) == 'See email'
    assert urlsplit(sender._v2_source_url('original-mail', item=item)).path == '/email/item/event/first'
