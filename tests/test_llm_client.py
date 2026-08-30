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
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'
    # Override only applies to unmapped leftover names, not the table.
    assert llm_client.grok_model_name() == 'grok-4.5'
    assert llm_client.resolve_model('claude-mystery') == 'grok-4.5'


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


# ------------------------------------------------ vendor-key gate (2026-08-30)

def test_xai_on_with_only_an_anthropic_key_is_not_ready(monkeypatch):
    """THE BUG. Callers gated on ANTHROPIC_API_KEY, then handed that key
    to make_client. Under the xAI switch that is wrong both ways: it
    reports 'no AI' when only XAI_API_KEY is set, and it would send an
    Anthropic key to api.x.ai. First-digest review, residue, todos,
    radar, calendar PDFs, and the judge sweep all ask this now."""
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-dead')
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    assert llm_client.active_vendor_key_present() is False


def test_xai_on_with_xai_key_is_ready(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test-key')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    assert llm_client.active_vendor_key_present() is True


def test_xai_off_uses_the_anthropic_key_only(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-live')
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    assert llm_client.active_vendor_key_present() is True

    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.setenv('XAI_API_KEY', 'xai-ignored')
    assert llm_client.active_vendor_key_present() is False


def test_blank_keys_are_not_ready(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', '   ')
    assert llm_client.active_vendor_key_present() is False
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', '')
    assert llm_client.active_vendor_key_present() is False


# Six live-path callers were still building anthropic.Anthropic() the
# morning the org was disabled (2026-08-30). Measurement tools stay
# pinned to Anthropic on purpose — switching them invalidates comparisons.
_LIVE_VENDOR_FAILOVER = (
    'digest_safety_gate.py',
    'family_filters.py',
    'todo_reasoner.py',
    'radar_critic.py',
    'calendar_pdf_parser.py',
)


def test_live_path_callers_build_through_make_client():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    offenders = []
    missing_helper = []
    for name in _LIVE_VENDOR_FAILOVER:
        src = (root / name).read_text(encoding='utf-8')
        if 'anthropic.Anthropic(' in src or 'Anthropic(api_key=' in src:
            offenders.append(name)
        if 'make_client' not in src:
            missing_helper.append(name)
    assert not offenders, (
        'live path rebuilt a direct Anthropic client: %s' % offenders)
    assert not missing_helper, (
        'live path lost llm_client.make_client: %s' % missing_helper)
