from copy import deepcopy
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


def test_runtime_adapter_fails_closed_for_missing_credentials_mismatch_and_truncation(
        monkeypatch):
    from amendment_source_context import fetch_original_source

    class FakeClient:
        details = None

        def __init__(self, *, credentials):
            self.credentials = credentials

        def _get_email_details(self, source_id, include_source_parts=False):
            assert include_source_parts is False
            return self.details

    auth = types.ModuleType('auth')
    gmail = types.ModuleType('gmail_client')
    gmail.GmailClient = FakeClient
    monkeypatch.setitem(sys.modules, 'auth', auth)
    monkeypatch.setitem(sys.modules, 'gmail_client', gmail)

    auth.get_user_credentials = lambda mailbox: None
    assert fetch_original_source('mailbox-a', 'original-invite') is None

    auth.get_user_credentials = lambda mailbox: object()
    FakeClient.details = dict(_original('wrong-id'))
    assert fetch_original_source('mailbox-a', 'original-invite') is None

    FakeClient.details = dict(_original(), truncated=True)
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
