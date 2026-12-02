"""Cost cut (Dec 2026): ONESHOT_XAI_MODEL really picks the Grok model, and
IMAGE_OCR_MODEL picks the picture-reading model on its own.

Unset = byte-identical to before (grok-4.6 everywhere). No live calls.
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import llm_pricing
import sms_media


def _on(monkeypatch, model=None, ocr=None):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    if model is None:
        monkeypatch.delenv('ONESHOT_XAI_MODEL', raising=False)
    else:
        monkeypatch.setenv('ONESHOT_XAI_MODEL', model)
    if ocr is None:
        monkeypatch.delenv('IMAGE_OCR_MODEL', raising=False)
    else:
        monkeypatch.setenv('IMAGE_OCR_MODEL', ocr)


def test_default_is_unchanged_for_every_table_name(monkeypatch):
    _on(monkeypatch)
    for claude_name in llm_client._CLAUDE_TO_GROK:
        assert llm_client.resolve_model(claude_name) == 'grok-4.6'
    assert llm_client.resolve_model('claude-sonnet-4-2099') == 'grok-4.6'
    assert llm_client.resolve_model('') == 'grok-4.6'
    assert llm_client.resolve_model(None) == 'grok-4.6'
    assert llm_client.grok_model_name() == 'grok-4.6'


def test_blank_env_is_the_default(monkeypatch):
    _on(monkeypatch, model='   ')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'


def test_env_moves_every_claude_name(monkeypatch):
    _on(monkeypatch, model='grok-4.3')
    for claude_name in llm_client._CLAUDE_TO_GROK:
        assert llm_client.resolve_model(claude_name) == 'grok-4.3'
    assert llm_client.resolve_model('claude-sonnet-4-2099') == 'grok-4.3'
    assert llm_client.resolve_model('CLAUDE-SONNET-4-6') == 'grok-4.3'


def test_env_is_case_and_space_tolerant(monkeypatch):
    _on(monkeypatch, model='  GROK-4.3 ')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.3'


def test_explicit_grok_names_are_left_alone(monkeypatch):
    _on(monkeypatch, model='grok-4.3')
    assert llm_client.resolve_model('grok-4.6') == 'grok-4.6'
    assert llm_client.resolve_model('grok-4.7') == 'grok-4.7'


def test_switch_off_is_identity_even_with_env(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.setenv('ONESHOT_XAI_MODEL', 'grok-4.3')
    monkeypatch.setenv('IMAGE_OCR_MODEL', 'grok-4.3')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'claude-sonnet-4-6'
    assert llm_client.image_ocr_model() is None


def test_unknown_env_value_falls_back_and_warns_once(monkeypatch, capsys):
    _on(monkeypatch, model='grok-4.3-typo')
    llm_client._WARNED_UNKNOWN.clear()
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'
    assert llm_client.resolve_model('claude-opus-4-7') == 'grok-4.6'
    out = capsys.readouterr().out
    assert out.count('not a known Grok model') == 1


def test_known_models_all_have_a_list_price():
    for name in llm_client.KNOWN_GROK_MODELS:
        assert llm_pricing.price_for(name) is not None, name


def test_grok_43_is_cheaper_than_46_on_the_same_tokens():
    old = llm_pricing.estimate_usd('grok-4.6', 100_000, 50_000, 25_000)
    new = llm_pricing.estimate_usd('grok-4.3', 100_000, 50_000, 25_000)
    assert new < old
    # 75k uncached in, 25k cached, 50k out at list price.
    assert round(old, 4) == round(0.075 * 2 + 0.025 * 0.5 + 0.05 * 6, 4)
    assert round(new, 4) == round(0.075 * 1.25 + 0.025 * 0.2 + 0.05 * 2.5, 4)


def test_new_checker_model_is_priced():
    assert llm_pricing.price_for('gpt-6.2-sol')['output'] == 10.00
    assert llm_pricing.price_for('gpt-5.6-sol')['output'] == 30.00


# --- picture reading ---------------------------------------------------

def _fake_main(monkeypatch, model):
    fake = types.ModuleType('main')
    fake.load_config = lambda: {'claude': {'model': model}}
    monkeypatch.setitem(sys.modules, 'main', fake)


def test_ocr_model_unset_is_the_old_answer(monkeypatch):
    _on(monkeypatch, model='grok-4.3')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    assert llm_client.image_ocr_model() is None
    assert sms_media._model() == 'claude-sonnet-4-6'


def test_ocr_model_override(monkeypatch):
    _on(monkeypatch, ocr='grok-4.20-0309-non-reasoning')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    assert sms_media._model() == 'grok-4.20-0309-non-reasoning'
    # The writer is untouched by the picture setting.
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'
    # A Grok name passes the remap unchanged, so this is what xAI is asked.
    assert (llm_client.resolve_model(sms_media._model())
            == 'grok-4.20-0309-non-reasoning')


def test_ocr_model_unknown_is_ignored(monkeypatch):
    _on(monkeypatch, ocr='gpt-6-luna')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    llm_client._WARNED_UNKNOWN.clear()
    assert sms_media._model() == 'claude-sonnet-4-6'


def test_ocr_request_carries_the_override_model(monkeypatch):
    _on(monkeypatch, ocr='grok-4.3')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    monkeypatch.delenv('IMAGE_OCR_REASONING_EFFORT', raising=False)
    seen = {}

    class _Resp:
        stop_reason = 'end_turn'
        content = [types.SimpleNamespace(type='text', text='Fall carnival Oct 17')]
        usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)
        model = 'grok-4.3'

    class _Messages:
        def create(self, **kw):
            seen.update(kw)
            return _Resp()

    client = types.SimpleNamespace(messages=_Messages())
    out = sms_media.ocr_image_outcome(b'\x89PNG\r\n\x1a\nfake', 'image/png',
                                      client=client, caller='test_ocr')
    assert seen.get('model') == 'grok-4.3'
    assert out.status in (sms_media.STATUS_TEXT, sms_media.STATUS_NO_TEXT,
                          sms_media.STATUS_FAILED)
