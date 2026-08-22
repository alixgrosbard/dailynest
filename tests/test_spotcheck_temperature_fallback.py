"""The QA reviewers must survive an SDK build that rejects `temperature`.

Prod (2026-08-21/22): every nightly spot-check died with
"Messages.create() got an unexpected keyword argument 'temperature'" — the
QA layer that reports wrong-kid classes was silently dark. The 2.0 engine
already guards this (oneshot_digest._messages_create); digest_spotcheck now
does the same: drop the kwarg and retry, never fail the review over it.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_spotcheck as spot


class _Msg:
    def __init__(self, text):
        self.content = [type('B', (), {'text': text})()]
        self.usage = type('U', (), {'input_tokens': 10, 'output_tokens': 5})()
        self.stop_reason = 'end_turn'


class _TemperatureRejectingClient:
    """An SDK build whose Messages.create() has no temperature kwarg."""
    def __init__(self, text):
        self._text = text
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if 'temperature' in kwargs:
            raise TypeError(
                "Messages.create() got an unexpected keyword argument "
                "'temperature'")
        return _Msg(self._text)


def test_review_digest_retries_without_temperature():
    client = _TemperatureRejectingClient(json.dumps({'findings': []}))
    findings, usage = spot.review_digest(client, 'digest text', user='u@x')
    assert findings == []
    assert usage['input_tokens'] == 10, 'the retry must reach the model'
    assert len(client.calls) == 2
    assert 'temperature' not in client.calls[-1]


def test_review_first_digest_retries_without_temperature():
    client = _TemperatureRejectingClient(json.dumps({'findings': []}))
    findings, verdicts, usage = spot.review_first_digest(
        client, 'digest text', [], parsed_data={}, user='u@x')
    assert findings == [] and verdicts == []
    assert not usage.get('call_failed'), (
        'an SDK temperature rejection must not read as a brownout')
    assert len(client.calls) == 2


def test_other_type_errors_still_fail_open():
    class _Broken(_TemperatureRejectingClient):
        def create(self, **kwargs):
            raise TypeError('something unrelated')
    client = _Broken('')
    findings, usage = spot.review_digest(client, 'digest text', user='u@x')
    assert findings == []
    assert usage['input_tokens'] == 0
