"""Lean-window retry when the provider cannot finish a fat inbox in time.

Anchor: Allison R, 2026-08-24. A ~90k-token window timed out (and
sometimes answered with 25 tokens of prose) nine runs in a row. Plain
SDK retries re-send the same oversized request. After a provider-unwell
error, retry ONCE with the newest 60 emails and shorter bodies. The
full window still feeds recoverers. Kill switch ONESHOT_LEAN_FALLBACK=0
restores fail-closed immediately.
"""

import types

import pytest

import oneshot_digest


GOOD_JSON = '{"summary": "ok", "events": [], "action_items": []}'


class APITimeoutError(Exception):
    """Same class name the Anthropic/xAI compat SDK raises."""


class _FakeResp:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(type='text', text=text)]
        self.usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)


class _FakeClient:
    def __init__(self, texts, fail_first=False):
        self._texts = list(texts)
        self.fail_first = fail_first
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                if outer.fail_first:
                    outer.fail_first = False
                    raise APITimeoutError('Request timed out or interrupted.')
                return _FakeResp(outer._texts.pop(0))

        self.messages = _Messages()


def _fat_emails(n=80, body_len=2000):
    return [
        {'sender': f'school{i}@x.org', 'subject': f'Note {i}',
         'date': '2026-08-24', 'body': ('soccer practice ' * 200)[:body_len]}
        for i in range(n)
    ]


def _run(client, emails):
    return oneshot_digest._brief_daily(
        {'email': 'parent@x.com', 'display_name': 'Pat'},
        [{'name': 'Sam'}],
        emails,
        '2026-08-24',
        client,
        'grok-4.6',
        'u1',
        '',
        'test.brief',
    )


def test_timeout_retries_once_with_lean_window():
    client = _FakeClient([GOOD_JSON], fail_first=True)
    parsed, _resp, data, used = _run(client, _fat_emails())
    assert used is True
    assert parsed.get('_lean_fallback') is True
    assert data['summary'] == 'ok'
    assert len(client.calls) == 2
    first = client.calls[0]['messages'][0]['content']
    second = client.calls[1]['messages'][0]['content']
    assert len(second) < len(first)


def test_good_first_call_never_retries():
    client = _FakeClient([GOOD_JSON])
    parsed, _resp, data, used = _run(client, _fat_emails())
    assert used is False
    assert not parsed.get('_lean_fallback')
    assert data['summary'] == 'ok'
    assert len(client.calls) == 1


def test_already_lean_window_does_not_retry():
    client = _FakeClient([GOOD_JSON], fail_first=True)
    skinny = _fat_emails(n=3, body_len=40)
    with pytest.raises(APITimeoutError):
        _run(client, skinny)
    assert len(client.calls) == 1


def test_kill_switch_restores_fail_closed(monkeypatch):
    monkeypatch.setenv('ONESHOT_LEAN_FALLBACK', '0')
    client = _FakeClient([GOOD_JSON], fail_first=True)
    with pytest.raises(APITimeoutError):
        _run(client, _fat_emails())
    assert len(client.calls) == 1


def test_lean_emails_copies_and_caps():
    src = _fat_emails(n=90, body_len=3000)
    lean = oneshot_digest._lean_emails(src)
    assert len(lean) == oneshot_digest.LEAN_EMAIL_CAP
    # trim_body may append ' [truncated]'; prose still cannot keep the
    # leftover 1800 characters. A calendar PDF is allowed to exceed
    # this — see test_lean_emails_keeps_calendar_pdf_dates.
    trunc = ' [truncated]'
    prose_cap = oneshot_digest.LEAN_BODY_CHARS + len(trunc)
    assert all(len(em['body']) <= prose_cap for em in lean)
    assert all(em['body'].endswith(trunc) for em in lean)
    assert len(src[0]['body']) == 3000  # original untouched


def test_lean_emails_keeps_calendar_pdf_dates():
    """Lean retry must not throw away a Year at a Glance PDF. That is
    how Danielle's first day would vanish on the timeout path."""
    prose = 'Log in to Packer+ to view the monthly calendar. ' * 40
    pdf = (
        oneshot_digest._PDF_MARKER
        + '\nYear at a Glance\nFirst day of school Tuesday September 8 2026\n'
    )
    body = prose + '\n\n' + pdf
    assert len(body) > oneshot_digest.LEAN_BODY_CHARS
    src = [{'sender': 'noreply@packer.edu', 'subject': '26-27 Calendar',
            'date': '2026-08-30', 'body': body}]
    lean = oneshot_digest._lean_emails(src)
    assert 'First day of school Tuesday September 8 2026' in lean[0]['body']
    assert oneshot_digest._PDF_MARKER in lean[0]['body']
    assert len(src[0]['body']) == len(body)  # original untouched


def test_kill_switch_default_is_on(monkeypatch):
    monkeypatch.delenv('ONESHOT_LEAN_FALLBACK', raising=False)
    assert oneshot_digest.lean_fallback_enabled()
