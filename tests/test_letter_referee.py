"""ONESHOT_REFEREE_CHECK (unset = ON) — the letter's second brain.

A checker that is never the writer's vendor runs the full rubric and may
act on every class, including recoverable HIDE. Self-disarming: no
second-vendor key means the old safe-act / report-only behavior exactly.
Explicit report-only=1 wins over the referee.

Offline — mocked model clients, injected emails, no Gmail, no HTTP.
"""
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import oneshot_digest
from tests.test_oneshot_digest import CANNED_JSON, EMAILS, _mock_client, _mock_db


PICTURE = 'Picture day — wear uniform'


def _db(email='alixgrosbard@gmail.com'):
    db = _mock_db(user={'id': 'u1', 'email': email, 'display_name': 'Alix'})
    db.add_action_item.side_effect = lambda **kw: 'a-' + kw['task'][:8]
    db.add_pending_event.side_effect = lambda **kw: 'e-' + kw['title'][:8]
    db.is_action_done.return_value = False
    db.is_action_dismissed.return_value = False
    db.is_event_dismissed.return_value = False
    db.log_quality_event = MagicMock()
    return db


@pytest.fixture
def clean_env(monkeypatch):
    for var in ('ONESHOT_XAI_ENABLED', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
                'XAI_API_KEY', 'REFEREE_VENDOR', 'OPENAI_REFEREE_MODEL',
                'ANTHROPIC_REFEREE_MODEL', 'ONESHOT_REFEREE_CHECK',
                'ONESHOT_CHECK_SAFE_ACT', 'ONESHOT_CHECK_REPORT_ONLY'):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def grok_mode(monkeypatch):
    monkeypatch.setattr(oneshot_digest, 'model_check_enabled', lambda: False)


# ------------------------------------------------------------- vendor pick

def test_flag_default_on(clean_env, monkeypatch):
    assert oneshot_digest.referee_check_enabled() is True
    monkeypatch.setenv('ONESHOT_REFEREE_CHECK', '0')
    assert oneshot_digest.referee_check_enabled() is False


def test_openai_first_when_grok_writes(clean_env, monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-key')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-openai')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant')
    vendor, model = llm_client.referee_vendor()
    assert vendor == 'openai'
    assert model == llm_client.DEFAULT_OPENAI_REFEREE_MODEL


def test_anthropic_second_when_grok_writes(clean_env, monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant')
    vendor, model = llm_client.referee_vendor()
    assert vendor == 'anthropic'
    assert model == llm_client.DEFAULT_ANTHROPIC_REFEREE_MODEL


def test_writer_never_referees_itself(clean_env, monkeypatch):
    # Grok writes; only a Grok key exists -> no referee.
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-key')
    assert llm_client.referee_vendor() == (None, None)
    # Anthropic writes; only an Anthropic key exists -> no referee.
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant')
    assert llm_client.referee_vendor() == (None, None)


def test_grok_can_referee_when_anthropic_writes(clean_env, monkeypatch):
    monkeypatch.setenv('XAI_API_KEY', 'xai-key')
    vendor, model = llm_client.referee_vendor()
    assert vendor == 'grok'
    assert model == llm_client.DEFAULT_GROK_MODEL


def test_forced_vendor_off_and_unusable(clean_env, monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-openai')
    monkeypatch.setenv('REFEREE_VENDOR', 'off')
    assert llm_client.referee_vendor() == (None, None)
    # Forced but keyless: none — never silently fall back to the writer.
    monkeypatch.setenv('REFEREE_VENDOR', 'anthropic')
    assert llm_client.referee_vendor() == (None, None)


def test_no_keys_no_client(clean_env):
    assert llm_client.make_referee_client() == (None, None)


# --------------------------------------------------------- OpenAI adapter

class _FakeHttpResp:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f'http {self.status_code}')

    def json(self):
        return self._payload


def test_openai_adapter_anthropic_shape(clean_env, monkeypatch):
    sent = {}

    def _post(url, json=None, headers=None, timeout=None):
        sent.update(json)
        return _FakeHttpResp(payload={
            'model': 'gpt-5.6-sol',
            'choices': [{'message': {'content': '{"flag": []}'},
                         'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 11, 'completion_tokens': 7},
        })

    import requests
    monkeypatch.setattr(requests, 'post', _post)
    client = llm_client.OpenAIRefereeClient('sk-test')
    resp = client.messages.create(
        model='gpt-5.6-sol', max_tokens=1024,
        messages=[{'role': 'user', 'content': 'check this'}])
    assert resp.content[0].text == '{"flag": []}'
    assert resp.usage.input_tokens == 11
    assert resp.usage.output_tokens == 7
    assert sent['max_completion_tokens'] == 1024
    assert 'temperature' not in sent
    # The oneshot text reader must accept the shape.
    assert oneshot_digest._response_text(resp) == '{"flag": []}'


def test_openai_adapter_retries_max_tokens(clean_env, monkeypatch):
    calls = []

    def _post(url, json=None, headers=None, timeout=None):
        calls.append(dict(json))
        if 'max_completion_tokens' in json:
            return _FakeHttpResp(
                status_code=400,
                text="Unsupported parameter: 'max_completion_tokens'")
        return _FakeHttpResp(payload={
            'choices': [{'message': {'content': 'ok'}}], 'usage': {},
        })

    import requests
    monkeypatch.setattr(requests, 'post', _post)
    client = llm_client.OpenAIRefereeClient('sk-test')
    resp = client.messages.create(
        model='old-model', max_tokens=512,
        messages=[{'role': 'user', 'content': 'x'}])
    assert resp.content[0].text == 'ok'
    assert len(calls) == 2
    assert calls[1].get('max_tokens') == 512


def test_gpt_models_reject_temperature():
    assert oneshot_digest._model_rejects_temperature('gpt-5.6-sol')


# --------------------------------------------------- referee in the engine

def _run(db, monkeypatch, findings, ref_available=True):
    if ref_available:
        monkeypatch.setattr(
            llm_client, 'make_referee_client',
            lambda timeout=120.0: (MagicMock(), 'referee-model'))
    else:
        monkeypatch.setattr(
            llm_client, 'make_referee_client',
            lambda timeout=120.0: (None, None))
    captured = {}

    def _fake_check(parsed, children, today_iso, client, model, **kw):
        captured['model'] = model
        captured['caller'] = kw.get('caller')
        captured['force_rubric'] = kw.get('force_rubric')
        return list(findings)

    monkeypatch.setattr(oneshot_digest, 'run_check', _fake_check)
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=True,
        check=True, as_of='2026-08-14')
    return out, captured


def test_referee_hides_marketing_recoverably(clean_env, grok_mode,
                                             monkeypatch):
    """The whole point: a marketing row the writer kept is HIDDEN by the
    referee — recoverably (Hidden footer), not deleted."""
    findings = [{
        'title': PICTURE, 'reason': 'a retailer promotion',
        'cls': 'marketing', 'action': 'hide', 'severity': 'fixable',
        'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out, captured = _run(db, monkeypatch, findings)
    assert 'error' not in out
    assert captured['caller'].endswith('.check_referee')
    assert captured['force_rubric'] is True
    assert captured['model'] == 'referee-model'
    # Row hidden from the letter, marked recoverably on the account.
    assert db.mark_event_hidden.called
    hidden = [t for (_k, _id, t) in out.get('_hidden_by_check') or []]
    assert PICTURE in hidden
    # Quality event recorded under the referee's own kind.
    kinds = [c.kwargs.get('kind')
             for c in db.log_quality_event.call_args_list]
    assert 'check_referee' in kinds


def test_referee_still_relabels_wrong_kid(clean_env, grok_mode, monkeypatch):
    findings = [{
        'title': PICTURE, 'reason': 'wrong kid', 'cls': 'wrong_kid',
        'action': 'relabel', 'severity': 'fixable', 'kind': 'event',
        'idx': 0,
    }]
    db = _db()
    out, _ = _run(db, monkeypatch, findings)
    picture = next(e for e in out['events'] if e['title'] == PICTURE)
    assert picture['child'] == ''
    db.mark_event_hidden.assert_not_called()


def test_no_second_vendor_falls_back_to_safe_act(clean_env, grok_mode,
                                                 monkeypatch):
    """No referee key: marketing must NOT hide (the safe-act rule)."""
    findings = [{
        'title': PICTURE, 'reason': 'ad', 'cls': 'marketing',
    }]
    db = _db()
    out, captured = _run(db, monkeypatch, findings, ref_available=False)
    assert 'error' not in out
    assert captured['caller'].endswith('.check_grok')
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    db.mark_event_hidden.assert_not_called()


def test_referee_flag_off_forces_safe_act(clean_env, grok_mode, monkeypatch):
    monkeypatch.setenv('ONESHOT_REFEREE_CHECK', '0')
    findings = [{
        'title': PICTURE, 'reason': 'ad', 'cls': 'marketing',
    }]
    db = _db()
    out, captured = _run(db, monkeypatch, findings)
    assert captured['caller'].endswith('.check_grok')
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    db.mark_event_hidden.assert_not_called()


def test_report_only_wins_over_referee(clean_env, grok_mode, monkeypatch):
    """Explicit report-only=1 is the founder's brake: nothing acts."""
    monkeypatch.setenv('ONESHOT_CHECK_REPORT_ONLY', '1')
    findings = [{
        'title': PICTURE, 'reason': 'ad', 'cls': 'marketing',
    }]
    db = _db()
    out, captured = _run(db, monkeypatch, findings)
    assert captured['caller'].endswith('.check_grok')
    assert out.get('_check_report_only') == findings
    titles = [e['title'] for e in out['events']]
    assert PICTURE in titles
    db.mark_event_hidden.assert_not_called()


def test_referee_failure_falls_back_to_safe_act(clean_env, grok_mode,
                                                monkeypatch):
    """A referee crash never blocks the letter; safe-act still runs."""
    monkeypatch.setattr(
        llm_client, 'make_referee_client',
        lambda timeout=120.0: (MagicMock(), 'referee-model'))
    calls = []

    def _check(parsed, children, today_iso, client, model, **kw):
        calls.append(kw.get('caller'))
        if kw.get('caller', '').endswith('.check_referee'):
            raise RuntimeError('referee down')
        return []

    monkeypatch.setattr(oneshot_digest, 'run_check', _check)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert any(c.endswith('.check_referee') for c in calls)
    assert any(c.endswith('.check_grok') for c in calls)


def test_first_send_double_check_uses_referee(clean_env, grok_mode,
                                              monkeypatch):
    """Under Grok, the first-send careful review runs on the referee."""
    monkeypatch.setattr(
        llm_client, 'make_referee_client',
        lambda timeout=120.0: (MagicMock(), 'referee-model'))
    monkeypatch.setattr(oneshot_digest, 'run_check', lambda *a, **k: [])
    seen = {}

    def _fake_first(db_, parsed, children, today_iso, client, model, **kw):
        seen['model'] = model
        return []

    monkeypatch.setattr(
        oneshot_digest, 'run_first_send_double_check', _fake_first)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14', first_double_check=True)
    assert 'error' not in out
    assert seen.get('model') == 'referee-model'
