from copy import deepcopy
import base64
import sys
import types


DAY = '2026-09-18'
AMENDMENT = (
    'GHS Girls Varsity Soccer Team Youth Appreciation Night has an amended '
    'kick off time of 5pm - not 7pm as originally scheduled, on September 18.'
)


def _current(source_id='current-update'):
    return {
        'gmail_id': source_id,
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-17 08:00:00',
        'subject': 'Soccer update',
        'body': AMENDMENT,
    }


def _event(event_id='game-1', original_id='original-invite'):
    return {
        'event_id': event_id,
        'title': 'GHS Girls Varsity Soccer Team Youth Appreciation Night',
        'start_time': f'{DAY} 19:00:00',
        'source_email_id': original_id,
        'source_mailbox_user_id': 'mailbox-a',
    }


def _original(source_id='original-invite', *, mailbox='mailbox-a',
              timestamp='2026-09-12 08:00:00', body='Original soccer invitation'):
    return {
        'gmail_id': source_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': timestamp,
        'date': timestamp,
        'subject': 'Original soccer invitation',
        'body': body,
    }


def test_supplement_appends_exact_original_without_mutating_inputs():
    from amendment_source_context import supplement_amendment_original_sources

    emails = [_current()]
    open_events = [_event()]
    before = deepcopy((open_events, emails))
    calls = []

    def fetch(mailbox, source_id):
        calls.append((mailbox, source_id))
        return _original(source_id)

    result = supplement_amendment_original_sources(
        open_events, {}, emails, fetch_source=fetch)

    assert calls == [('mailbox-a', 'original-invite')]
    assert [row['gmail_id'] for row in result] == [
        'current-update', 'original-invite']
    assert (open_events, emails) == before
    assert result[0] is not emails[0]


def test_supplement_does_not_fetch_original_already_present_for_same_mailbox():
    from amendment_source_context import supplement_amendment_original_sources

    calls = []
    result = supplement_amendment_original_sources(
        [_event()], {}, [_current(), _original()],
        fetch_source=lambda *args: calls.append(args))

    assert calls == []
    assert [row['gmail_id'] for row in result] == [
        'current-update', 'original-invite']


def test_supplement_without_injected_fetcher_makes_no_fetch_or_append():
    from amendment_source_context import supplement_amendment_original_sources

    emails = [_current()]
    result = supplement_amendment_original_sources([_event()], {}, emails)

    assert result == emails
    assert result is not emails


def test_supplement_fails_closed_for_wrong_or_incomplete_original_source():
    from amendment_source_context import supplement_amendment_original_sources

    for returned in (
        _original('wrong-id'),
        _original(mailbox='mailbox-b'),
        _original(timestamp=''),
        _original(timestamp='2026-09-18 08:00:00'),
        _original(body=''),
        dict(_original(), truncated=True),
        dict(_original(), body_truncated=True),
    ):
        result = supplement_amendment_original_sources(
            [_event()], {}, [_current()], fetch_source=lambda *_: returned)
        assert [row['gmail_id'] for row in result] == ['current-update']

    result = supplement_amendment_original_sources(
        [_event()], {}, [_current()],
        fetch_source=lambda *_: (_ for _ in ()).throw(RuntimeError('offline')))
    assert [row['gmail_id'] for row in result] == ['current-update']


def test_supplement_rejects_truncated_current_amendment_source():
    from amendment_source_context import supplement_amendment_original_sources

    calls = []
    current = dict(_current(), truncated=True)
    result = supplement_amendment_original_sources(
        [_event()], {}, [current],
        fetch_source=lambda *args: calls.append(args) or _original(args[1]))

    assert calls == []
    assert [row['gmail_id'] for row in result] == ['current-update']


def _b64(value):
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')


def test_runtime_adapter_reads_exact_body_only_gmail_message_with_internaldate(
        monkeypatch):
    from amendment_source_context import _parsed_timestamp, fetch_original_source

    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {
                'id': 'original/invite',
                'internalDate': '1789646400000',
                'payload': {
                    'headers': [
                        {'name': 'Subject', 'value': 'Original soccer invitation'},
                        {'name': 'From', 'value': 'coach@example.test'},
                        {'name': 'Date', 'value': 'Fri, 12 Sep 2026 08:00:00 -0400'},
                    ],
                    'mimeType': 'multipart/alternative',
                    'parts': [
                        {'mimeType': 'text/plain', 'body': {'data': _b64('Plain body')}},
                        {'mimeType': 'text/html', 'body': {
                            'data': _b64('<p>HTML first</p><p>HTML second</p>')}},
                        {'mimeType': 'application/pdf',
                         'body': {'attachmentId': 'must-not-fetch'}},
                    ],
                },
            }

    auth = types.ModuleType('auth')
    requests = types.ModuleType('requests')
    credential_calls = []
    auth.get_user_credentials = lambda mailbox, **kwargs: (
        credential_calls.append((mailbox, kwargs)) or
        types.SimpleNamespace(token='test-token'))
    requests.get = lambda *args, **kwargs: calls.append((args, kwargs)) or Response()
    monkeypatch.setitem(sys.modules, 'auth', auth)
    monkeypatch.setitem(sys.modules, 'requests', requests)

    result = fetch_original_source('mailbox-a', 'original/invite')

    assert calls == [(
        ('https://gmail.googleapis.com/gmail/v1/users/me/messages/original%2Finvite',),
        {'params': {'format': 'full'},
         'headers': {'Authorization': 'Bearer test-token'}, 'timeout': 15.0},
    )]
    assert credential_calls == [('mailbox-a', {'refresh_timeout_seconds': 15.0})]
    assert result == {
        'gmail_id': 'original/invite',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-17T12:00:00+00:00',
        'date': 'Fri, 12 Sep 2026 08:00:00 -0400',
        'received_at': '1789646400000',
        'subject': 'Original soccer invitation',
        'sender': 'coach@example.test',
        'body': 'HTML first\n\nHTML second',
        'raw_html': '<p>HTML first</p><p>HTML second</p>',
    }
    assert _parsed_timestamp(result['source_timestamp']) is not None


def test_runtime_adapter_rejects_wrong_id_partial_or_failed_body_only_read(
        monkeypatch):
    from amendment_source_context import fetch_original_source

    message = {
        'id': 'original-invite',
        'internalDate': '1789646400000',
        'payload': {
            'headers': [],
            'mimeType': 'text/plain',
            'body': {'data': _b64('Original body')},
        },
    }

    auth = types.ModuleType('auth')
    requests = types.ModuleType('requests')
    auth.get_user_credentials = lambda mailbox, **kwargs: types.SimpleNamespace(token='test-token')
    def get(*args, **kwargs):
        if message == 'error':
            raise RuntimeError('transport failed')
        return types.SimpleNamespace(status_code=200, json=lambda: message)
    requests.get = get
    monkeypatch.setitem(sys.modules, 'auth', auth)
    monkeypatch.setitem(sys.modules, 'requests', requests)

    for bad in (
        dict(message, id='other-message'),
        dict(message, truncated='yes'),
        dict(message, body_truncated='1'),
        'error',
    ):
        message = bad
        assert fetch_original_source('mailbox-a', 'original-invite') is None


def test_body_only_decoder_rejects_unfetched_inline_text_part():
    from amendment_source_context import _body_only

    body, raw_html = _body_only({
        'mimeType': 'multipart/alternative',
        'parts': [
            {'mimeType': 'text/plain',
             'body': {'attachmentId': 'inline-text-not-downloaded'}},
            {'mimeType': 'text/html', 'body': {'data': _b64('<p>Partial</p>')}},
        ],
    })

    assert (body, raw_html) == ('', '')


def test_body_only_decoder_skips_attachment_and_forwarded_message_parts():
    from amendment_source_context import _body_only

    body, raw_html = _body_only({
        'mimeType': 'multipart/mixed',
        'parts': [
            {'mimeType': 'text/plain', 'body': {'data': _b64('Current message')}},
            {'mimeType': 'text/plain', 'filename': 'notes.txt',
             'body': {'data': _b64('Attachment text')}},
            {'mimeType': 'message/rfc822', 'parts': [
                {'mimeType': 'text/plain', 'body': {'data': _b64('Forwarded message')}},
            ]},
        ],
    })

    assert (body, raw_html) == ('Current message', '')


def test_body_only_decoder_removes_html_quoted_tail_before_context_proof():
    from amendment_source_context import _body_only

    body, raw_html = _body_only({
        'mimeType': 'text/html',
        'body': {'data': _b64(
            '<p>Current Harbor event is still at 7pm.</p>'
            '<blockquote><p>Quoted Springfield school event at 6pm.</p></blockquote>')},
    })

    assert body == 'Current Harbor event is still at 7pm.'
    assert 'Springfield' not in raw_html


def test_body_only_decoder_keeps_all_inline_text_segments():
    from amendment_source_context import _body_only

    body, raw_html = _body_only({
        'mimeType': 'multipart/mixed',
        'parts': [
            {'mimeType': 'text/plain', 'body': {'data': _b64('First current segment.')}},
            {'mimeType': 'text/plain', 'body': {'data': _b64('Second current segment.')}},
        ],
    })

    assert (body, raw_html) == (
        'First current segment.\n\nSecond current segment.', '')


def test_runtime_adapter_fails_closed_without_credentials_token_or_success_status(
        monkeypatch):
    from amendment_source_context import fetch_original_source

    auth = types.ModuleType('auth')
    requests = types.ModuleType('requests')
    calls = []
    requests.get = lambda *args, **kwargs: calls.append((args, kwargs)) or (
        types.SimpleNamespace(status_code=503, json=lambda: {}))
    monkeypatch.setitem(sys.modules, 'auth', auth)
    monkeypatch.setitem(sys.modules, 'requests', requests)

    auth.get_user_credentials = lambda mailbox, **kwargs: None
    assert fetch_original_source('mailbox-a', 'original-invite') is None
    assert calls == []

    auth.get_user_credentials = lambda mailbox, **kwargs: object()
    assert fetch_original_source('mailbox-a', 'original-invite') is None
    assert calls == []

    auth.get_user_credentials = lambda mailbox, **kwargs: types.SimpleNamespace(token='token')
    assert fetch_original_source('mailbox-a', 'original-invite') is None
    assert len(calls) == 1


def test_runtime_adapter_returns_none_for_malformed_provider_payload(monkeypatch):
    from amendment_source_context import fetch_original_source

    auth = types.ModuleType('auth')
    requests = types.ModuleType('requests')
    auth.get_user_credentials = lambda mailbox, **kwargs: types.SimpleNamespace(token='token')
    requests.get = lambda *args, **kwargs: types.SimpleNamespace(
        status_code=200,
        json=lambda: {
            'id': 'original-invite', 'internalDate': '1789646400000',
            'payload': {'headers': 42, 'parts': 42},
        })
    monkeypatch.setitem(sys.modules, 'auth', auth)
    monkeypatch.setitem(sys.modules, 'requests', requests)

    assert fetch_original_source('mailbox-a', 'original-invite') is None


def test_supplement_caps_exact_fetches_and_deduplicates_repeated_candidates():
    from amendment_source_context import supplement_amendment_original_sources

    events = [_event(f'game-{index}', f'original-{index}')
              for index in range(9)]
    calls = []

    def fetch(mailbox, source_id):
        calls.append((mailbox, source_id))
        return _original(source_id)

    result = supplement_amendment_original_sources(
        events, {}, [_current(), _current()], fetch_source=fetch)

    assert len(calls) == 8
    assert len(set(calls)) == 8
    assert [row['gmail_id'] for row in result] == [
        'current-update', 'current-update',
        *[f'original-{index}' for index in range(8)],
    ]


def test_supplement_uses_accepted_origin_for_replayed_corrected_event():
    from amendment_source_context import supplement_amendment_original_sources

    event = _event()
    event['start_time'] = f'{DAY} 17:00:00'
    event['source_email_id'] = 'current-update'
    states = {
        'game-1': {
            'schedule_fields': {
                'start_time': {'value': f'{DAY} 17:00:00'},
            },
            'amendment_identity_origin': {
                'source_email_id': 'original-invite',
                'source_mailbox_user_id': 'mailbox-a',
                'source_timestamp': '2026-09-12 08:00:00',
                'old_value': f'{DAY} 19:00:00',
                'target_title': event['title'],
            },
        },
    }
    calls = []

    result = supplement_amendment_original_sources(
        [event], states, [_current()],
        fetch_source=lambda mailbox, source_id: calls.append((mailbox, source_id))
        or _original(source_id))

    assert calls == [('mailbox-a', 'original-invite')]
    assert [row['gmail_id'] for row in result] == [
        'current-update', 'original-invite']


def test_supplement_rejects_malformed_or_untrusted_replay_origin():
    from amendment_source_context import supplement_amendment_original_sources

    event = _event()
    event['start_time'] = f'{DAY} 17:00:00'
    event['source_email_id'] = 'current-update'
    malformed = {
        'game-1': {
            'schedule_fields': {'start_time': {'value': f'{DAY} 17:00:00'}},
            'amendment_identity_origin': {
                'source_email_id': 'original-invite',
                'source_mailbox_user_id': 'mailbox-b',
                'old_value': f'{DAY} 19:00:00',
                'target_title': event['title'],
            },
        },
    }
    calls = []

    result = supplement_amendment_original_sources(
        [event], malformed, [_current()],
        fetch_source=lambda *args: calls.append(args))

    assert calls == []
    assert [row['gmail_id'] for row in result] == ['current-update']
