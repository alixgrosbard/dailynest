import threading
import time

import pytest


def test_provider_phase_builds_bounded_transport_and_disables_api_retries(monkeypatch):
    import source_provider_deadline as spd

    calls = {}

    class FakeHttp:
        def __init__(self, **kwargs):
            calls['http'] = kwargs

    class FakeAuthorizedHttp:
        def __init__(self, creds, **kwargs):
            calls['authorized'] = (creds, kwargs)

    def fake_build(service_name, version, **kwargs):
        calls['build'] = ((service_name, version), kwargs)
        return object()

    monkeypatch.setattr(spd, '_provider_modules', lambda: (
        FakeAuthorizedHttp, FakeHttp, fake_build))

    service = spd.build_gmail_service('credentials')

    assert service is not None
    assert calls['http'] == {'timeout': 3}
    assert calls['authorized'][0] == 'credentials'
    assert calls['authorized'][1]['max_refresh_attempts'] == 1
    assert calls['build'][1]['num_retries'] == 0
    assert calls['build'][1]['static_discovery'] is True
    assert 'credentials' not in calls['build'][1]


def test_installed_google_build_accepts_authorized_transport_without_network():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    class NoNetworkTransport:
        def request(self, *args, **kwargs):
            raise AssertionError('discovery attempted network I/O')

    service = build(
        'gmail', 'v1',
        http=NoNetworkTransport(),
        static_discovery=True,
        num_retries=0,
    )
    assert service is not None
    assert Credentials(token='test-token').token == 'test-token'


def test_production_wrapper_builds_with_real_authorized_http_without_network():
    import source_provider_deadline as spd
    from google.oauth2.credentials import Credentials

    service = spd.build_gmail_service(Credentials(token='test-token'))
    assert service is not None


def test_source_scoped_credential_refresh_timeout_is_three_seconds(monkeypatch):
    import token_manager

    seen = {}

    class Transport:
        def __call__(self, *args, **kwargs):
            seen['timeout'] = kwargs.get('timeout')
            return object()

    monkeypatch.setattr(token_manager, 'Request', lambda: Transport())
    manager = token_manager.TokenManager(object(), refresh_timeout_seconds=3)
    manager._refresh_request()('token-endpoint')
    assert seen['timeout'] == 3


def test_provider_phase_timeout_includes_blocked_credentials_and_keeps_slot(monkeypatch):
    import source_provider_deadline as spd

    started = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(spd, '_provider_slots', threading.BoundedSemaphore(1))
    monkeypatch.setattr(spd, '_provider_executor', spd.ThreadPoolExecutor(max_workers=1))

    def blocked_credentials():
        started.set()
        release.wait(5)

    with pytest.raises(spd.ProviderTimedOut):
        spd.run_provider_phase(blocked_credentials, timeout=0.05)
    assert started.wait(1)

    with pytest.raises(spd.ProviderBusy):
        spd.run_provider_phase(lambda: 'must not queue', timeout=0.05)

    release.set()
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        try:
            assert spd.run_provider_phase(lambda: 'ready', timeout=0.2) == 'ready'
            break
        except spd.ProviderBusy:
            time.sleep(0.01)
    else:
        pytest.fail('provider slot was not released after worker completion')


def test_provider_phase_rejects_when_both_slots_are_busy_without_queueing(monkeypatch):
    import source_provider_deadline as spd

    release = threading.Event()
    started = [threading.Event(), threading.Event()]
    monkeypatch.setattr(spd, '_provider_slots', threading.BoundedSemaphore(2))
    monkeypatch.setattr(spd, '_provider_executor', spd.ThreadPoolExecutor(max_workers=2))

    def blocked(index):
        started[index].set()
        release.wait(5)

    futures = []
    for index in range(2):
        futures.append(spd.start_provider_phase(lambda i=index: blocked(i)))
    assert all(event.wait(1) for event in started)

    with pytest.raises(spd.ProviderBusy):
        spd.run_provider_phase(lambda: 'must not queue', timeout=0.05)

    release.set()
    for future in futures:
        future.result(timeout=1)


def test_attachment_phase_uses_exact_message_and_attachment_calls(monkeypatch):
    import source_provider_deadline as spd

    calls = []

    class Request:
        def __init__(self, value):
            self.value = value

        def execute(self, **kwargs):
            calls.append(kwargs)
            return self.value

    class Attachments:
        def get(self, **kwargs):
            return Request({'data': 'Ynl0ZXM='})

    class Messages:
        def get(self, **kwargs):
            return Request({'payload': {'parts': []}})

        def attachments(self):
            return Attachments()

    class Users:
        def messages(self):
            return Messages()

    class Service:
        def users(self):
            return Users()

    result = spd.run_provider_phase(
        lambda: spd.fetch_attachment_pair(Service(), 'message', 'attachment'),
        timeout=1,
    )

    assert result[1] == b'bytes'
    assert len(calls) == 2
    assert all(call == {'num_retries': 0} for call in calls)


def test_source_message_phase_caps_inline_attachment_calls_at_two(monkeypatch):
    import source_provider_deadline as spd

    calls = []

    class Request:
        def __init__(self, value):
            self.value = value

        def execute(self, **kwargs):
            calls.append(kwargs)
            return self.value

    class Attachments:
        def get(self, **kwargs):
            return Request({'data': 'inline-' + kwargs['id']})

    class Messages:
        def get(self, **kwargs):
            return Request({'payload': {'parts': []}})

        def attachments(self):
            return Attachments()

    class Users:
        def messages(self):
            return Messages()

    class Service:
        def users(self):
            return Users()

    monkeypatch.setattr(spd, 'build_gmail_service', lambda creds: Service())
    message, inline_data = spd.run_provider_phase(
        lambda: spd.fetch_message_with_inline_attachments(
            lambda mailbox: 'credentials', 'mailbox', 'message',
            lambda message: ['one', 'two', 'three'], max_inline=2),
        timeout=1,
    )

    assert message['payload'] == {'parts': []}
    assert sorted(inline_data) == ['one', 'two']
    assert len(calls) == 3
    assert all(call == {'num_retries': 0} for call in calls)
