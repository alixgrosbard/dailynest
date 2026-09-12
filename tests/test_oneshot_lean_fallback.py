"""Lean-window retry when the provider cannot finish a fat inbox in time.

Anchor: Allison R, 2026-08-24. A ~90k-token window timed out (and
sometimes answered with 25 tokens of prose) nine runs in a row. Plain
SDK retries re-send the same oversized request. After a provider-unwell
error, retry ONCE with the newest 60 emails and shorter bodies. The
full window still feeds recoverers. Kill switch ONESHOT_LEAN_FALLBACK=0
restores fail-closed immediately.
"""

import types
import json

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
    assert all(len(em['body']) <= oneshot_digest.LEAN_BODY_CHARS for em in lean)
    assert len(src[0]['body']) == 3000  # original untouched


def test_brief_daily_resolves_classroom_opening_from_exact_writer_view(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    email = {'gmail_id': 'class-1', 'sender': 'teacher@example.org',
             'mailbox': 'parent@example.org', 'subject': 'Room 4 News',
             'date': 'Mon, 24 Aug 2026 09:00:00 -0400',
             'body': 'Students built bridges and tested how much weight they held.'}
    payload = {'summary': 'ok', 'events': [], 'action_items': [],
               'classroom_openings': [{
                   'paragraph': 'The class built bridges and tested their strength.',
                   'child': 'Sam', 'source_subject': 'Room 4 News',
                   'source_email_num': 1,
                   'source_quote': 'built bridges and tested how much weight',
                   'photo_urls': []}]}
    parsed, *_ = _run(_FakeClient([json.dumps(payload)]), [email])
    assert parsed['_classroom_openings'][0]['source_email_id'] == 'class-1'


def test_lean_retry_rejects_quote_trimmed_out_of_writer_view(monkeypatch):
    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    emails = _fat_emails(n=80, body_len=oneshot_digest.LEAN_BODY_CHARS + 500)
    emails[0].update({'gmail_id': 'class-1', 'mailbox': 'parent@example.org',
                      'subject': 'Room 4 News', 'date': '2026-08-24'})
    hidden_quote = 'UNSEEN CLASSROOM DETAIL BEYOND THE LEAN CUT'
    emails[0]['body'] = ('x' * (oneshot_digest.LEAN_BODY_CHARS + 50)
                         + hidden_quote)
    payload = {'summary': 'ok', 'events': [], 'action_items': [],
               'classroom_openings': [{
                   'paragraph': 'A detail the retry could not see.', 'child': 'Sam',
                   'source_subject': 'Room 4 News', 'source_email_num': 1,
                   'source_quote': hidden_quote, 'photo_urls': []}]}
    parsed, *_ = _run(_FakeClient([json.dumps(payload)], fail_first=True), emails)
    assert parsed['_classroom_openings'] == []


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
    assert len(lean[0]['body']) <= oneshot_digest.LEAN_BODY_CHARS
    assert 'Log in to Packer+' not in lean[0]['body']
    assert len(src[0]['body']) == len(body)  # original untouched


def test_kill_switch_default_is_on(monkeypatch):
    monkeypatch.delenv('ONESHOT_LEAN_FALLBACK', raising=False)
    assert oneshot_digest.lean_fallback_enabled()


def test_classroom_opening_and_bound_item_survive_same_brief(monkeypatch):
    """A newsletter opening must coexist with the item's exact mailbox citation."""
    from oneshot_source_binding import build_registry

    monkeypatch.setenv('CLASSROOM_OPENINGS_ENABLED', '1')
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '1')
    email = {
        'gmail_id': 'school-original', 'source_mailbox_user_id': 'mailbox-parent',
        'mailbox': 'parent@x.com', 'sender': 'teacher@example.org',
        'subject': 'Room 4 News', 'date': '2026-08-24',
        'body': ('Students built bridges and tested how much weight they held. '
                 'Picture Day is September 18, 2026.'),
    }
    ref = build_registry([email], 'parent@x.com', mailbox_user_id='u1').entries[0].source_ref
    payload = {
        'summary': 'ok', 'events': [], 'action_items': [],
        'source_groups': [{
            'source_ref': ref,
            'events': [{'title': 'Picture Day', 'date': '2026-09-18', 'child': 'Sam',
                        'source_evidence': {'identity': 'Picture Day',
                                            'date': 'September 18, 2026'}}],
            'action_items': [],
        }],
        'classroom_openings': [{
            'paragraph': 'The class built bridges and tested their strength.',
            'child': 'Sam', 'source_subject': 'Room 4 News', 'source_email_num': 1,
            'source_quote': 'built bridges and tested how much weight',
            'photo_urls': [],
        }],
    }
    parsed, *_ = oneshot_digest._brief_daily(
        {'email': 'parent@x.com', 'display_name': 'Pat'}, [{'name': 'Sam'}],
        [email], '2026-08-24', _FakeClient([json.dumps(payload)]),
        'grok-4.6', 'u1', '', 'test.brief', one_brain=True)
    assert parsed['events'][0]['source_email_id'] == 'school-original'
    assert parsed['events'][0]['source_mailbox_user_id'] == 'mailbox-parent'
    assert parsed['_classroom_openings'][0]['source_email_id'] == 'school-original'
