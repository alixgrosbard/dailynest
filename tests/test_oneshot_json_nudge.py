"""The JSON-only nudge retry for non-JSON briefing replies (2026-08-24).

Anchor: Allison R's morning letter. Grok read her ~92k-token window and
answered with ~25 tokens of prose — no JSON anywhere — nine runs in a
row, each one fail-closed, no letter sent. A plain retry repeats the
refusal; extending the conversation with a strict "JSON only" user turn
is what breaks it.

Pins:
- a prose first reply triggers exactly ONE nudge call, and the nudge's
  message list carries [original prompt, the bad reply, the nudge turn]
- a good first reply never makes a second call (happy path untouched)
- a nudge that ALSO fails re-raises, so fail-closed still catches it
- the kill switch (ONESHOT_JSON_NUDGE_RETRY=0) restores the old
  raise-immediately behavior
"""

import types

import pytest

import oneshot_digest


GOOD_JSON = '{"summary": "ok", "events": [], "action_items": []}'
PROSE = "I'm sorry, but I can't help with analyzing these emails."


class _FakeResp:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(type='text', text=text)]
        self.usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)


class _FakeClient:
    """Returns canned texts in order; records every create() kwargs."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                return _FakeResp(outer._texts.pop(0))

        self.messages = _Messages()


def _run(client, first_text, monkeypatch=None):
    resp = _FakeResp(first_text)
    return oneshot_digest._extract_json_or_nudge(
        client, 'grok-4.6', 'THE PROMPT', resp, user_id='u1',
        caller='test.brief')


def test_prose_reply_gets_one_nudge_and_succeeds():
    client = _FakeClient([GOOD_JSON])
    data, used = _run(client, PROSE)
    assert data['summary'] == 'ok'
    assert len(client.calls) == 1
    msgs = client.calls[0]['messages']
    assert len(msgs) == 3
    assert msgs[0] == {'role': 'user', 'content': 'THE PROMPT'}
    assert msgs[1]['role'] == 'assistant'
    assert PROSE in msgs[1]['content']
    assert msgs[2]['role'] == 'user'
    assert 'ONLY the JSON object' in msgs[2]['content']
    # usage accounting follows the reply that produced the letter
    assert used is not None and used.usage.output_tokens == 5


def test_empty_reply_sends_placeholder_assistant_turn():
    # The Anthropic API rejects an empty assistant message; the nudge must
    # never build one.
    client = _FakeClient([GOOD_JSON])
    data, _ = _run(client, '')
    assert data['summary'] == 'ok'
    assert client.calls[0]['messages'][1]['content'] == '(empty reply)'


def test_good_reply_never_calls_again():
    client = _FakeClient([])
    data, used = _run(client, GOOD_JSON)
    assert data['summary'] == 'ok'
    assert client.calls == []


def test_nudge_that_also_fails_reraises():
    client = _FakeClient([PROSE])
    with pytest.raises(Exception):
        _run(client, PROSE)
    assert len(client.calls) == 1  # tried the nudge exactly once


def test_kill_switch_restores_raise_immediately(monkeypatch):
    monkeypatch.setenv('ONESHOT_JSON_NUDGE_RETRY', '0')
    client = _FakeClient([GOOD_JSON])
    with pytest.raises(Exception):
        _run(client, PROSE)
    assert client.calls == []  # no second model call when switched off


def test_kill_switch_default_is_on(monkeypatch):
    monkeypatch.delenv('ONESHOT_JSON_NUDGE_RETRY', raising=False)
    assert oneshot_digest._json_nudge_retry_enabled()


def test_almost_json_reply_never_nudges(monkeypatch):
    # Meg Sawyer, 2026-09-18: a reply starting `{ "summary": ...` is
    # malformed JSON, not prose. It must go back to the caller (the
    # existing chunk split in _brief_gathered) instead of spending a
    # full writer retry on a nudge that was never going to help.
    almost_json = '{ not-json-at-all'
    client = _FakeClient([GOOD_JSON])
    with pytest.raises(Exception):
        _run(client, almost_json)
    assert client.calls == []


def _capture_make_client(monkeypatch):
    captured = {}

    def fake_make_client(**kw):
        captured.update(kw)
        return object()

    import llm_client
    monkeypatch.setattr(llm_client, 'make_client', fake_make_client)
    return captured


def test_grok_client_gets_600s_and_no_sdk_retry(monkeypatch):
    # SDK retries are 0: the app retries once with a LEAN window instead
    # of re-sending the same oversized request. 600s + 600s lean = 20 min,
    # under the 25-minute stale-job check so a slow-but-alive run is never
    # re-spawned into a duplicate send.
    captured = _capture_make_client(monkeypatch)
    oneshot_digest._oneshot_client('grok-4.6')
    assert captured == {'timeout': 600.0, 'max_retries': 0}


def test_claude_client_timeout_unchanged(monkeypatch):
    captured = _capture_make_client(monkeypatch)
    oneshot_digest._oneshot_client('claude-sonnet-4-6')
    assert captured == {'timeout': 180.0}
