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
    import source_provider_deadline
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
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda user, **kwargs: user)
    calls = []

    def build(api, version, **kwargs):
        transport = kwargs.get('http')
        credentials = getattr(transport, 'credentials', None) or kwargs.get('credentials')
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
    class FakeHttp:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeAuthorizedHttp:
        def __init__(self, credentials, **kwargs):
            self.credentials = credentials
            self.kwargs = kwargs

    def provider_modules():
        return (FakeAuthorizedHttp, FakeHttp,
                googleapiclient.discovery.build)

    monkeypatch.setattr(source_provider_deadline, '_provider_modules', provider_modules)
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


def test_uploaded_source_download_is_item_and_owner_bound(client, sources,
                                                          monkeypatch):
    db, uid, other, calls = sources
    source = 'upload-job-123456'
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    db.save_uploaded_source(uid, uid, source, 'school.pdf', 'application/pdf',
                            b'%PDF-upload')
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_email_id=? WHERE event_id=?",
                     (source, 'first'))
    import source_email_links
    url = source_email_links.signed_item_upload_url(
        'https://dailynest.io', uid, 'event', 'first', source)
    response = client.get(path(url))
    assert response.status_code == 200
    assert response.data == b'%PDF-upload'
    assert response.headers['Content-Type'].startswith('application/octet-stream')
    assert response.headers['Content-Disposition'].startswith('attachment;')
    assert response.headers['X-Content-Type-Options'] == 'nosniff'
    assert 'private' in response.headers['Cache-Control']
    assert 'no-store' in response.headers['Cache-Control']
    tampered = url.replace('u=' + uid, 'u=' + other)
    assert client.get(path(tampered)).status_code == 401
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_email_id='upload-job-other' WHERE event_id='first'")
    assert client.get(path(url)).status_code == 404
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_email_id=? WHERE event_id=?",
                     (source, 'first'))
    db.update_user(uid, is_active=0)
    assert client.get(path(url)).status_code == 404
    assert calls == []


def test_owned_upload_wins_over_calendar_enrichment_in_renderer(client, sources,
                                                                monkeypatch):
    db, uid, _, _ = sources
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    source = 'upload-job-calendar'
    db.save_uploaded_source(uid, uid, source, 'calendar.pdf', 'ignored', b'%PDF-calendar')
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_email_id=? WHERE event_id=?",
                     (source, 'first'))
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    url = sender._v2_source_url('', 'published school calendar', {
        'event_id': 'first', 'source_email_id': source,
        '_school_calendar': True,
    })
    assert '/upload/source/event/first?' in url


def test_item_source_viewer_exposes_nested_attachment_download(client, sources,
                                                               monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, _ = sources
    attachment = {
        'mimeType': 'application/pdf',
        'filename': 'school/..\\calendar\r\n".pdf',
        'body': {'attachmentId': 'att-1', 'size': 4},
    }
    payload = {'id': 'original-mail', 'payload': {
        'mimeType': 'multipart/mixed', 'parts': [{
            'mimeType': 'multipart/alternative', 'parts': [
                {'mimeType': 'text/plain', 'body': {
                    'data': base64.urlsafe_b64encode(b'body').decode()}},
            ]}, attachment]}}
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.return_value = payload
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': base64.urlsafe_b64encode(b'%PDF').decode()}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(item_url(uid)))
    assert viewer.status_code == 200
    assert b'calendar' in viewer.data
    attachment_url = html.unescape(re.search(
        rb'href="([^"]*/email/item/event/first/attachment/att-1[^"]*)"',
        viewer.data).group(1).decode())
    downloaded = client.get(attachment_url)
    assert downloaded.status_code == 200
    assert downloaded.data == b'%PDF'
    assert downloaded.headers['Content-Disposition'].startswith('attachment;')
    assert 'calendar_' in downloaded.headers['Content-Disposition']
    assert 'school/' not in downloaded.headers['Content-Disposition']
    assert '\r' not in downloaded.headers['Content-Disposition']
    assert '\n' not in downloaded.headers['Content-Disposition']
    assert '".pdf' not in downloaded.headers['Content-Disposition']
    assert downloaded.headers['X-Content-Type-Options'] == 'nosniff'


def test_attachment_link_uses_stable_part_id_when_gmail_attachment_id_rotates(
        client, sources, monkeypatch):
    """The viewer's old attachmentId must not be reused after a fresh read."""
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, _ = sources
    first = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'proof.pdf',
        'body': {'attachmentId': 'ephemeral-A', 'size': 4},
    }]}
    refreshed = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'proof.pdf',
        'body': {'attachmentId': 'ephemeral-B', 'size': 4},
    }]}
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.side_effect = [
        {'payload': first}, {'payload': refreshed}]
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': base64.urlsafe_b64encode(b'%PDF').decode()}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(item_url(uid)))
    assert viewer.status_code == 200
    attachment_url = html.unescape(re.search(
        rb'href="([^"]*/email/item/event/first/attachment/1\?[^\"]*p=1[^\"]*)"',
        viewer.data).group(1).decode())
    downloaded = client.get(attachment_url)
    assert downloaded.status_code == 200
    assert downloaded.data == b'%PDF'
    attachment_get = service.users.return_value.messages.return_value.attachments.return_value.get
    assert attachment_get.call_args.kwargs['id'] == 'ephemeral-B'
    assert [call.kwargs['id'] for call in attachment_get.call_args_list] == ['ephemeral-B']
    assert source_email_links.verify_item_attachment_token(
        uid, 'event', 'first', 'original-mail', '1',
        parse_qs(urlsplit(attachment_url).query)['t'][0], part_id='1')


def test_stable_attachment_selector_accepts_empty_root_part_id_and_rejects_duplicate(
        monkeypatch):
    import web_server
    root = {'partId': '', 'mimeType': 'application/pdf',
            'body': {'attachmentId': 'root-A', 'size': 2}}
    assert web_server._gmail_attachment_part_for_part_id(
        {'payload': root}, '__root__') is root
    duplicate = {'mimeType': 'multipart/mixed', 'parts': [
        {'partId': '7', 'mimeType': 'application/pdf',
         'body': {'attachmentId': 'a', 'size': 2}},
        {'partId': '7', 'mimeType': 'application/pdf',
         'body': {'attachmentId': 'b', 'size': 2}},
    ]}
    with pytest.raises(ValueError, match='not uniquely'):
        web_server._gmail_attachment_part_for_part_id(duplicate, '7')


def test_item_source_viewer_keeps_body_and_marks_oversized_attachment(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import web_server
    monkeypatch.setattr(web_server, 'MAX_SOURCE_ATTACHMENT_BYTES', 4)
    payload = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {
            'data': base64.urlsafe_b64encode(b'body remains readable').decode()}},
        {'mimeType': 'application/pdf', 'filename': 'large.pdf',
         'body': {'attachmentId': 'large', 'size': 5}},
    ]}
    service = _attachment_service(payload)
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(item_url(sources[1])))
    assert viewer.status_code == 200
    assert b'body remains readable' in viewer.data
    assert b'large.pdf' in viewer.data
    assert b'Too large to download.' in viewer.data
    assert b'href=' not in viewer.data.split(b'large.pdf', 1)[1][:100]


def test_item_source_viewer_keeps_body_when_attachment_tree_is_invalid(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    duplicate = {'mimeType': 'application/pdf', 'filename': 'dup.pdf',
                 'body': {'attachmentId': 'same', 'size': 4}}
    payload = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {
            'data': base64.urlsafe_b64encode(b'body remains readable').decode()}},
        duplicate, dict(duplicate),
    ]}
    service = _attachment_service(payload)
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(item_url(sources[1])))
    assert viewer.status_code == 200
    assert b'body remains readable' in viewer.data
    assert b'Attachments are unavailable for this email.' in viewer.data


def test_direct_source_viewer_exposes_message_attachment_download(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    from digest_sender import signed_email_url
    _, uid, _, _ = sources
    payload = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {
            'data': base64.urlsafe_b64encode(b'direct body').decode()}},
        {'mimeType': 'application/pdf', 'filename': 'direct.pdf',
         'body': {'attachmentId': 'direct-att', 'size': 4}},
    ]}
    service = _attachment_service(payload, base64.urlsafe_b64encode(b'%PDF').decode())
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(signed_email_url(
        'https://dailynest.io', uid, 'original-mail')))
    assert viewer.status_code == 200
    attachment_url = html.unescape(re.search(
        rb'href="([^"]*/email/original-mail/attachment/direct-att[^"]*)"',
        viewer.data).group(1).decode())
    downloaded = client.get(attachment_url)
    assert downloaded.status_code == 200
    assert downloaded.data == b'%PDF'
    assert service.users.return_value.messages.return_value.attachments.return_value.get.call_count == 1


def test_direct_attachment_link_uses_current_id_after_part_id_selection(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    from digest_sender import signed_email_url
    _, uid, _, _ = sources
    first = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'direct.pdf',
        'body': {'attachmentId': 'direct-A', 'size': 4},
    }]}
    refreshed = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'direct.pdf',
        'body': {'attachmentId': 'direct-B', 'size': 4},
    }]}
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.side_effect = [
        {'payload': first}, {'payload': refreshed}]
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': base64.urlsafe_b64encode(b'%PDF').decode()}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(signed_email_url(
        'https://dailynest.io', uid, 'original-mail')))
    assert viewer.status_code == 200
    attachment_url = html.unescape(re.search(
        rb'href="([^"]*/email/original-mail/attachment/1\?[^\"]*p=1[^\"]*)"',
        viewer.data).group(1).decode())
    downloaded = client.get(attachment_url)
    assert downloaded.status_code == 200
    assert downloaded.data == b'%PDF'
    attachment_get = service.users.return_value.messages.return_value.attachments.return_value.get
    assert [call.kwargs['id'] for call in attachment_get.call_args_list] == ['direct-B']


def test_session_authenticated_direct_viewer_mints_own_attachment_link(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    _, uid, _, _ = sources
    payload = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {
            'data': base64.urlsafe_b64encode(b'session body').decode()}},
        {'mimeType': 'application/pdf', 'filename': 'session.pdf',
         'body': {'attachmentId': 'session-att', 'size': 4}},
    ]}
    service = _attachment_service(payload, base64.urlsafe_b64encode(b'%PDF').decode())
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    monkeypatch.setitem(client.application.config, 'SESSION_COOKIE_DOMAIN', None)
    with client.session_transaction() as session:
        session['user_id'] = uid
    viewer = client.get('/email/original-mail')
    assert viewer.status_code == 200
    assert b'session.pdf' in viewer.data
    assert b'/email/original-mail/attachment/session-att' in viewer.data


def test_unauthenticated_or_invalid_direct_viewer_never_mints_attachment_link(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    from digest_sender import signed_email_url
    _, uid, _, _ = sources
    service = _attachment_service({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'hidden', 'size': 4}})
    build = MagicMock(return_value=service)
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    assert client.get('/email/original-mail').status_code == 401
    invalid = signed_email_url('https://dailynest.io', uid, 'original-mail')
    parsed = urlsplit(invalid)
    params = parse_qs(parsed.query)
    params['t'] = ['invalid']
    response = client.get(parsed.path + '?' + urlencode(params, doseq=True))
    assert response.status_code == 401
    assert b'/attachment/' not in response.data
    build.assert_not_called()


def test_direct_attachment_token_binds_message_path(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    _, uid, _, _ = sources
    build = MagicMock()
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    direct = source_email_links.signed_email_attachment_url(
        'https://dailynest.io', uid, 'original-mail', 'att-1')
    parsed = urlsplit(direct)
    tampered_path = parsed.path.replace('/original-mail/', '/other-mail/')
    assert client.get(tampered_path + '?' + parsed.query).status_code == 401
    build.assert_not_called()


def test_direct_attachment_capability_rejects_tamper_revoke_and_item_token(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, other, calls = sources
    build = MagicMock()
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    direct = source_email_links.signed_email_attachment_url(
        'https://dailynest.io', uid, 'original-mail', 'direct-att')
    parsed = urlsplit(direct)
    params = parse_qs(parsed.query)
    params['u'] = [other]
    assert client.get(parsed.path + '?' + urlencode(params, doseq=True)).status_code == 401
    params = parse_qs(parsed.query)
    params['a'] = ['other-att']
    assert client.get(parsed.path + '?' + urlencode(params, doseq=True)).status_code == 401
    item = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'direct-att')
    item_params = parse_qs(urlsplit(item).query)
    assert client.get(parsed.path + '?' + urlencode(item_params, doseq=True)).status_code == 401
    with db._connection() as conn:
        conn.execute('UPDATE users SET is_active=0 WHERE id=?', (uid,))
    assert client.get(path(direct)).status_code == 404
    assert client.get(path(item)).status_code == 404
    assert calls == []
    build.assert_not_called()


def test_attachment_capability_rejects_item_source_and_attachment_mismatch(
        client, sources, monkeypatch):
    import source_email_links
    db, uid, _, calls = sources
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'att-1')
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    params['s'] = ['private-mail']
    response = client.get(parsed.path + '?' + urlencode(params, doseq=True))
    assert response.status_code == 401
    assert calls == []


def test_attachment_capability_rejects_item_mismatch_source_change_and_unknown_part(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, calls = sources
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        'payload': {'mimeType': 'multipart/mixed', 'parts': [{
            'mimeType': 'application/pdf', 'filename': 'ok.pdf',
            'body': {'attachmentId': 'att-1', 'size': 4}}]}}
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': base64.urlsafe_b64encode(b'%PDF').decode()}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'att-1')
    parsed = urlsplit(url)
    wrong_item = parsed.path.replace('/event/first/', '/event/second/')
    assert client.get(wrong_item + '?' + parsed.query).status_code == 401
    change_source(db, 'first', 'changed-mail')
    assert client.get(path(url)).status_code == 404
    assert calls == []

    # A valid item capability cannot turn an arbitrary attachment id into a
    # download when the current Gmail payload does not contain that part.
    change_source(db, 'first', 'original-mail')
    unknown = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'att-2')
    assert client.get(path(unknown)).status_code == 404
    assert calls == []
    params = parse_qs(urlsplit(url).query)
    params['a'] = ['other-attachment']
    response = client.get(urlsplit(url).path + '?' + urlencode(params, doseq=True))
    assert response.status_code == 401
    assert calls == []


def test_attachment_download_rejects_duplicate_attachment_ids(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, calls = sources
    service = MagicMock()
    duplicate = {'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'duplicate', 'size': 4}}
    service.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        'payload': {'mimeType': 'multipart/mixed',
                    'parts': [duplicate, dict(duplicate)]}}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail',
        'duplicate')
    assert client.get(path(url)).status_code == 404
    assert calls == []


def test_attachment_download_rejects_foreign_owner_and_mailbox(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, other, calls = sources
    build = MagicMock()
    monkeypatch.setattr(googleapiclient.discovery, 'build', build)
    foreign = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', other, 'event', 'first', 'original-mail', 'att-1')
    assert client.get(path(foreign)).status_code == 404
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?',
                     (other, 'first'))
    owned = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'att-1')
    assert client.get(path(owned)).status_code == 404
    assert calls == []
    build.assert_not_called()


def _attachment_service(payload, attachment_data=None):
    from unittest.mock import MagicMock
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        'payload': payload}
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': attachment_data if attachment_data is not None else base64.urlsafe_b64encode(b'%PDF').decode()}
    return service


def test_attachment_download_rejects_declared_size_before_fetch(client, sources,
                                                                 monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    _, uid, _, calls = sources
    service = _attachment_service({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'large', 'size': 26 * 1024 * 1024}})
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'large')
    assert client.get(path(url)).status_code == 413
    assert service.users.return_value.messages.return_value.attachments.return_value.get.call_count == 0
    assert calls == []


@pytest.mark.parametrize('size,data,expected', [
    (4, 'A' * 20, 413),
    (4, base64.urlsafe_b64encode(b'12345').decode(), 413),
    (4, '%%%not-base64%%%', 404),
])
def test_attachment_download_bounds_and_validates_payload(client, sources,
                                                          monkeypatch, size, data,
                                                          expected):
    import googleapiclient.discovery
    import source_email_links
    import web_server
    _, uid, _, calls = sources
    monkeypatch.setattr(web_server, 'MAX_SOURCE_ATTACHMENT_BYTES', 4)
    service = _attachment_service({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'bounded', 'size': size}}, data)
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'bounded')
    assert client.get(path(url)).status_code == expected
    assert calls == []


@pytest.mark.parametrize('declared_size', ['unknown', -1])
def test_attachment_download_rejects_malformed_declared_size(
        client, sources, monkeypatch, declared_size):
    import googleapiclient.discovery
    import source_email_links
    _, uid, _, calls = sources
    service = _attachment_service({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'malformed', 'size': declared_size}})
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'malformed')
    assert client.get(path(url)).status_code == 404
    assert service.users.return_value.messages.return_value.attachments.return_value.get.call_count == 0
    assert calls == []


def test_attachment_download_rejects_excessively_deep_mime_tree(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, calls = sources
    payload = {'mimeType': 'multipart/mixed', 'parts': []}
    root = payload
    for _ in range(40):
        child = {'mimeType': 'multipart/mixed', 'parts': []}
        root['parts'].append(child)
        root = child
    root['parts'].append({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'deep', 'size': 4}})
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.return_value = {
        'payload': payload}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'deep')
    assert client.get(path(url)).status_code == 404
    assert calls == []


def test_attachment_download_rejects_excessively_broad_mime_tree(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    import web_server
    _, uid, _, calls = sources
    monkeypatch.setattr(web_server, 'MAX_SOURCE_MIME_PARTS', 3)
    payload = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {}},
        {'mimeType': 'text/plain', 'body': {}},
        {'mimeType': 'application/pdf', 'body': {
            'attachmentId': 'broad', 'size': 4}},
    ]}
    service = _attachment_service(payload)
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'broad')
    assert client.get(path(url)).status_code == 404
    assert calls == []


def test_attachment_filename_fallback_is_fixed_and_safe():
    import web_server
    assert web_server._attachment_filename({'filename': ''}, 'bad"\r\n') == 'attachment.bin'


def test_mime_part_limit_allows_exact_boundary_and_rejects_next_part(monkeypatch):
    import web_server
    monkeypatch.setattr(web_server, 'MAX_SOURCE_MIME_PARTS', 3)
    valid = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {}},
        {'mimeType': 'text/plain', 'body': {}},
    ]}
    assert len(list(web_server._gmail_attachment_parts(valid))) == 0
    invalid = {'mimeType': 'multipart/mixed', 'parts': [
        {'mimeType': 'text/plain', 'body': {}},
        {'mimeType': 'text/plain', 'body': {}},
        {'mimeType': 'text/plain', 'body': {}},
    ]}
    with pytest.raises(ValueError, match='too many parts'):
        list(web_server._gmail_attachment_parts(invalid))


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
    db, uid, _, calls = sources
    change_source(db, 'first', 'fwd-source')
    received = []
    def retained(self, owner, source):
        received.append((owner, source))
        if (owner, source) == (uid, 'fwd-source'):
            return {'user_id': uid, 'source_id': source, 'source_kind': 'forwarded_email',
                    'subject': 'Forwarded rehearsal', 'sender': 'school@example.com',
                    'body': 'Bring shoes. <script>unsafe()</script>', 'truncated': False}
    # type(db), not Database: on Postgres the app's database is a PostgresDatabase.
    monkeypatch.setattr(type(db), 'get_submitted_source', retained, raising=False)
    response = client.get(path(item_url(uid)), follow_redirects=True)
    assert response.status_code == 200
    assert b'Forwarded rehearsal' in response.data
    assert b'&lt;script&gt;unsafe()&lt;/script&gt;' in response.data
    assert b'<script>unsafe()' not in response.data
    assert received == [(uid, 'fwd-source')]
    assert calls == []


def test_forward_lookup_is_exact_owner_and_missing_original_is_unavailable(client, sources, monkeypatch):
    db, uid, _, calls = sources
    received = []
    def retained(self, owner, source):
        received.append((owner, source))
        return None
    monkeypatch.setattr(type(db), 'get_submitted_source', retained, raising=False)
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
    def credentials(user, **kwargs):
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


def test_proven_email_origin_wins_over_stale_text_marker(sources):
    db, uid, _, _ = sources
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    item = {'event_id': 'first', 'source_email_id': 'original-mail',
            'source_mailbox_user_id': uid, 'source_kind': 'text'}
    assert sender._v2_source_link_label(item) == 'See email'
    assert urlsplit(sender._v2_source_url('original-mail', item=item)).path == \
        '/email/item/event/first'


def test_rotated_12mb_pdf_downloads_with_stable_part_id(client, sources, monkeypatch):
    """The verified 12,119,689-byte Nora PDF stays bounded and downloadable."""
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, _ = sources
    declared = 12_119_689
    payload_a = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'large.pdf',
        'body': {'attachmentId': 'ephemeral-A', 'size': declared},
    }]}
    payload_b = {'mimeType': 'multipart/mixed', 'parts': [{
        'partId': '1', 'mimeType': 'application/pdf', 'filename': 'large.pdf',
        'body': {'attachmentId': 'ephemeral-B', 'size': declared},
    }]}
    pdf = b'%PDF-' + (b'x' * (declared - 5))
    service = MagicMock()
    service.users.return_value.messages.return_value.get.return_value.execute.side_effect = [
        {'payload': payload_a}, {'payload': payload_b}]
    service.users.return_value.messages.return_value.attachments.return_value.get.return_value.execute.return_value = {
        'data': base64.urlsafe_b64encode(pdf).decode()}
    monkeypatch.setattr(googleapiclient.discovery, 'build',
                        lambda *args, **kwargs: service)
    viewer = client.get(path(item_url(uid)))
    assert viewer.status_code == 200
    attachment_url = html.unescape(re.search(
        rb'href="([^"]*/email/item/event/first/attachment/1\?[^\"]*p=1[^\"]*)"',
        viewer.data).group(1).decode())
    downloaded = client.get(attachment_url)
    assert downloaded.status_code == 200
    assert downloaded.data == pdf
    attachment_get = service.users.return_value.messages.return_value.attachments.return_value.get
    assert [call.kwargs['id'] for call in attachment_get.call_args_list] == ['ephemeral-B']
    assert source_email_links.verify_item_attachment_token(
        uid, 'event', 'first', 'original-mail', '1',
        parse_qs(urlsplit(attachment_url).query)['t'][0], part_id='1')


def test_attachment_declared_size_above_25mb_rejected_before_fetch(
        client, sources, monkeypatch):
    import googleapiclient.discovery
    import source_email_links
    db, uid, _, calls = sources
    service = _attachment_service({'mimeType': 'application/pdf', 'body': {
        'attachmentId': 'too-large', 'size': 25 * 1024 * 1024 + 1}})
    monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    url = source_email_links.signed_item_attachment_url(
        'https://dailynest.io', uid, 'event', 'first', 'original-mail', 'too-large')
    assert client.get(path(url)).status_code == 413
    assert service.users.return_value.messages.return_value.attachments.return_value.get.call_count == 0
    assert calls == []
