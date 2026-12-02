"""ONESHOT_XAI_ENABLED — 2.0-only Grok client. Default OFF is identity."""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import oneshot_digest


def test_off_resolve_model_is_identity(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'claude-sonnet-4-6'
    assert llm_client.resolve_model('claude-opus-4-7') == 'claude-opus-4-7'


def test_on_maps_claude_to_grok(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'
    assert llm_client.resolve_model('claude-opus-4-7') == 'grok-4.6'
    assert llm_client.resolve_model('grok-4.6') == 'grok-4.6'


def test_on_unknown_claude_still_maps(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert llm_client.resolve_model('claude-sonnet-4-2099') == 'grok-4.6'


def test_on_model_override(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_XAI_MODEL', 'grok-4.5')
    # Dec 2026: the override now reaches the table too, so one Render env
    # var really picks the model (it used to touch only unmapped names).
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.5'
    assert llm_client.grok_model_name() == 'grok-4.5'
    assert llm_client.resolve_model('claude-mystery') == 'grok-4.5'


def test_on_model_override_reaches_the_writer(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_XAI_MODEL', 'grok-4.3')
    assert oneshot_digest._oneshot_model('claude-sonnet-4-6') == 'grok-4.3'
    assert oneshot_digest._oneshot_model(None) == 'grok-4.3'
    kw = oneshot_digest._oneshot_create_kwargs('grok-4.3', 'prompt')
    assert kw['model'] == 'grok-4.3'
    assert 'temperature' not in kw


def test_on_without_key_raises(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    try:
        llm_client.make_client()
        assert False, 'should have raised'
    except RuntimeError as e:
        assert 'XAI_API_KEY' in str(e)


def test_off_make_client_is_stock_anthropic(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    fake = object()

    def _anthropic(**kwargs):
        assert 'base_url' not in kwargs
        assert kwargs.get('timeout') == 12
        return fake

    with patch.object(llm_client, 'oneshot_xai_enabled', return_value=False):
        with patch('anthropic.Anthropic', side_effect=_anthropic):
            out = llm_client.make_client(timeout=12)
    assert out is fake


def test_on_make_client_points_at_xai(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test-key')
    captured = {}

    class Inner:
        def __init__(self):
            self.messages = MagicMock()

    def _anthropic(**kwargs):
        captured.update(kwargs)
        return Inner()

    with patch('anthropic.Anthropic', side_effect=_anthropic):
        client = llm_client.make_client(timeout=9)
    assert captured['api_key'] == 'xai-test-key'
    assert captured['base_url'] == 'https://api.x.ai'
    assert captured['timeout'] == 9
    assert isinstance(client, llm_client._RemapClient)


def test_make_check_client_ignores_xai_remap(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test-key')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    captured = {}

    def _anthropic(**kwargs):
        captured.update(kwargs)
        return object()

    with patch('anthropic.Anthropic', side_effect=_anthropic):
        client = llm_client.make_check_client(timeout=11)
    assert captured['api_key'] == 'sk-ant-test'
    assert 'base_url' not in captured
    assert captured['timeout'] == 11
    assert not isinstance(client, llm_client._RemapClient)


def test_make_check_client_without_key_raises(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test-key')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    try:
        llm_client.make_check_client()
        assert False, 'should have raised'
    except RuntimeError as e:
        assert 'ANTHROPIC_API_KEY' in str(e)


def test_remap_drops_temperature_for_grok(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    inner = MagicMock()
    wrapper = llm_client._Messages(inner)
    wrapper.create(model='claude-sonnet-4-6', temperature=0, max_tokens=8,
                   messages=[])
    kw = inner.messages.create.call_args.kwargs
    assert kw['model'] == 'grok-4.6'
    assert 'temperature' not in kw


def test_oneshot_model_off_stays_claude(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert oneshot_digest._oneshot_model('claude-sonnet-4-6') == (
        'claude-sonnet-4-6')


def test_oneshot_model_on_is_grok(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert oneshot_digest._oneshot_model('claude-sonnet-4-6') == 'grok-4.6'


def test_grok_rejects_temperature():
    assert oneshot_digest._model_rejects_temperature('grok-4.6')
    assert not oneshot_digest._model_rejects_temperature('claude-sonnet-4-6')


def test_flag_is_registered():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert "('ONESHOT_XAI_ENABLED', 'bool', None)" in text


