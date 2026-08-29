"""The digest editor must survive an SDK build that rejects `temperature`.

Prod, 2026-08-28: Cursor's five-family shadow test found the "second AI pass"
logging `[editor] review failed (no-op): Messages.create() got an unexpected
keyword argument 'temperature'` on every single run — the pass had never once
returned a decision. The nightly QA reviewers already carry a shared retry for
exactly this (digest_spotcheck._create_dropping_rejected_temperature); the
editor did not. This pins that it does now.
"""
import sys
import types

import qc_quality_review


class _RejectingMessages:
    def __init__(self, calls):
        self.calls = calls

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if 'temperature' in kwargs:
            raise TypeError(
                "Messages.create() got an unexpected keyword argument "
                "'temperature'")
        block = types.SimpleNamespace(text='{"rows":[],"surfaces":{}}')
        return types.SimpleNamespace(content=[block])


class _RejectingClient:
    def __init__(self):
        self.calls = []
        self.messages = _RejectingMessages(self.calls)


def _install_fake_anthropic(monkeypatch, client):
    module = types.ModuleType('anthropic')
    module.Anthropic = lambda **kwargs: client
    monkeypatch.setitem(sys.modules, 'anthropic', module)


def test_editor_retries_without_temperature(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    client = _RejectingClient()
    _install_fake_anthropic(monkeypatch, client)

    rows, surfaces = qc_quality_review.ai_editor_review(
        now='Friday 2026-08-28 17:00', timezone='America/New_York',
        kids=[{'name': 'Jack'}],
        sections={'actions': [], 'this_week': [], 'coming_up': []},
        surfaces={'subject': 'Today: something'},
        dismissed_titles=[])

    assert len(client.calls) == 2, (
        'the editor must retry once without temperature, not give up')
    assert 'temperature' in client.calls[0]
    assert 'temperature' not in client.calls[1]
    assert rows == []
    assert surfaces == {}


def test_editor_still_fails_open_on_a_real_error(monkeypatch):
    """A retry must not turn a genuine outage into a crash: still ([], {})."""
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')

    class _Boom:
        def __init__(self):
            self.messages = types.SimpleNamespace(
                create=self._create)

        def _create(self, **kwargs):
            raise RuntimeError('overloaded')

    _install_fake_anthropic(monkeypatch, _Boom())
    rows, surfaces = qc_quality_review.ai_editor_review(
        now='Friday 2026-08-28 17:00', timezone='America/New_York',
        kids=[], sections={'actions': [], 'this_week': [], 'coming_up': []},
        surfaces={}, dismissed_titles=[])
    assert (rows, surfaces) == ([], {})
