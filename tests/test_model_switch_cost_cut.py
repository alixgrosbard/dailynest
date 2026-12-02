"""Cost cut (Dec 2026): a cheaper Grok model is OPT-IN, never a side effect
of merging.

- ONESHOT_XAI_WRITER_MODEL (new name) picks the Grok model for every
  Claude-named call, and IMAGE_OCR_MODEL (new name) picks the picture
  reader's model. Neither name is read anywhere on main, and neither is in
  render.yaml, so merging changes nothing until someone sets one.
- ONESHOT_XAI_MODEL keeps exactly its old meaning (a fallback for Claude
  names missing from the table; it never touched the live writer). That is
  why tests/test_llm_client.py is the file from main, unedited.
- The owner-only shadow path (admin &model=grok-4.3) can try the cheaper
  writer without touching any family's letter.

No live calls.
"""
import itertools
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import llm_pricing
import sms_media

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WRITER = 'ONESHOT_XAI_WRITER_MODEL'
LEGACY = 'ONESHOT_XAI_MODEL'
OCR = 'IMAGE_OCR_MODEL'

DEFAULT = 'grok-4.6'


def _on(monkeypatch, writer=None, ocr=None, legacy=None, enabled='1'):
    if enabled is None:
        monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    else:
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', enabled)
    for name, val in ((WRITER, writer), (OCR, ocr), (LEGACY, legacy)):
        if val is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, val)


# ---------------------------------------------------------------------------
# Merging alone changes nothing: the old logic, copied from main, against the
# new code, over every combination of today's settings.
# ---------------------------------------------------------------------------

def _main_resolve_model(model, env):
    """llm_client.resolve_model exactly as it is on main (e301c3b)."""
    def truthy(raw):
        return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')

    def grok_model_name():
        return (env.get(LEGACY) or '').strip() or 'grok-4.6'

    name = (model or '').strip() or 'claude-sonnet-4-6'
    if not truthy(env.get('ONESHOT_XAI_ENABLED')):
        return name
    lower = name.lower()
    if lower.startswith('grok-'):
        return name
    mapped = llm_client._CLAUDE_TO_GROK.get(lower)
    if mapped:
        return mapped
    return grok_model_name()


NAMES = list(llm_client._CLAUDE_TO_GROK) + [
    'claude-sonnet-4-2099', 'CLAUDE-SONNET-4-6', 'claude-mystery', '', None,
    'grok-4.6', 'grok-4.7', 'grok-4.3', 'gpt-6.1-sol', 'something-else']


@pytest.mark.parametrize('enabled', [None, '', '0', '1', 'true'])
@pytest.mark.parametrize('legacy', [None, '', '  ', 'grok-4.3', 'grok-4.5',
                                    'grok-4.20-0309-non-reasoning',
                                    'not-a-model'])
@pytest.mark.parametrize('writer', [None, '', '   '])
def test_merge_alone_changes_no_model_choice(monkeypatch, enabled, legacy,
                                             writer):
    """Whatever a production environment holds today (the xAI switch on or
    off, ONESHOT_XAI_MODEL anything at all), with the NEW writer setting
    unset or blank every name resolves exactly as it does on main."""
    _on(monkeypatch, writer=writer, legacy=legacy, enabled=enabled)
    env = {'ONESHOT_XAI_ENABLED': enabled, LEGACY: legacy}
    for name in NAMES:
        assert llm_client.resolve_model(name) == _main_resolve_model(
            name, env), (name, enabled, legacy, writer)
    assert llm_client.grok_model_name() == (
        (legacy or '').strip() or DEFAULT)


def test_the_live_writer_name_is_grok_46_by_default(monkeypatch):
    _on(monkeypatch)
    assert llm_client.resolve_model('claude-sonnet-4-6') == DEFAULT
    assert llm_client.resolve_model(None) == DEFAULT
    for claude_name in llm_client._CLAUDE_TO_GROK:
        assert llm_client.resolve_model(claude_name) == DEFAULT


def test_an_old_ONESHOT_XAI_MODEL_cannot_move_the_live_writer(monkeypatch):
    """The worry in review: production may already have ONESHOT_XAI_MODEL
    set. It never reached the config-named writer before and still does
    not."""
    _on(monkeypatch, legacy='grok-4.3')
    assert llm_client.resolve_model('claude-sonnet-4-6') == DEFAULT
    assert llm_client.writer_model_override() is None
    assert llm_client.image_ocr_model() is None


def test_nothing_in_the_render_blueprint_sets_the_new_names():
    with open(os.path.join(REPO, 'render.yaml'), encoding='utf-8') as fh:
        blueprint = fh.read()
    assert WRITER not in blueprint
    assert OCR not in blueprint


def test_the_new_names_are_not_the_old_ones():
    assert llm_client.WRITER_MODEL_ENV == WRITER != LEGACY
    assert llm_client.IMAGE_OCR_MODEL_ENV == OCR


# ---------------------------------------------------------------------------
# Opt-in: the writer setting
# ---------------------------------------------------------------------------

def test_writer_setting_moves_every_claude_name(monkeypatch):
    _on(monkeypatch, writer='grok-4.3')
    for claude_name in llm_client._CLAUDE_TO_GROK:
        assert llm_client.resolve_model(claude_name) == 'grok-4.3'
    assert llm_client.resolve_model('claude-sonnet-4-2099') == 'grok-4.3'
    assert llm_client.resolve_model('CLAUDE-SONNET-4-6') == 'grok-4.3'
    assert llm_client.resolve_model(None) == 'grok-4.3'


def test_writer_setting_is_case_and_space_tolerant(monkeypatch):
    _on(monkeypatch, writer='  GROK-4.3 ')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.3'


def test_writer_setting_leaves_explicit_grok_names_alone(monkeypatch):
    _on(monkeypatch, writer='grok-4.3')
    assert llm_client.resolve_model('grok-4.6') == 'grok-4.6'
    assert llm_client.resolve_model('grok-4.7') == 'grok-4.7'


def test_writer_setting_does_nothing_with_the_xai_switch_off(monkeypatch):
    _on(monkeypatch, writer='grok-4.3', ocr='grok-4.3', enabled=None)
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'claude-sonnet-4-6'
    assert llm_client.writer_model_override() is None
    assert llm_client.image_ocr_model() is None


def test_unknown_writer_value_falls_back_and_warns_once(monkeypatch, capsys):
    _on(monkeypatch, writer='grok-4.3-typo')
    llm_client._WARNED_UNKNOWN.clear()
    assert llm_client.resolve_model('claude-sonnet-4-6') == DEFAULT
    assert llm_client.resolve_model('claude-opus-4-7') == DEFAULT
    out = capsys.readouterr().out
    assert out.count('not a known Grok model') == 1


def test_rollback_is_unsetting_it(monkeypatch):
    _on(monkeypatch, writer='grok-4.3')
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.3'
    monkeypatch.delenv(WRITER)
    assert llm_client.resolve_model('claude-sonnet-4-6') == DEFAULT


# ---------------------------------------------------------------------------
# Owner-only shadow: the founder's own copy can try the cheaper writer while
# every family's letter stays on the default.
# ---------------------------------------------------------------------------

def test_admin_shadow_accepts_grok_43():
    import oneshot_digest
    assert oneshot_digest.resolve_oneshot_model('grok-4.3') == 'grok-4.3'
    assert oneshot_digest.resolve_oneshot_model('grok-4-3') == 'grok-4.3'
    assert oneshot_digest.resolve_oneshot_model(' GROK-4.3 ') == 'grok-4.3'
    # The list is still closed: a typo is refused, not sent to xAI.
    with pytest.raises(ValueError):
        oneshot_digest.resolve_oneshot_model('grok-4.33')
    # What was allowed before is still allowed.
    for old in ('grok-4.6', 'grok-4.7', 'claude-sonnet-4-6', 'gpt-6.1-sol'):
        assert oneshot_digest.resolve_oneshot_model(old) == old


def test_shadow_runs_4_3_while_the_live_letter_stays_on_4_6(monkeypatch):
    import oneshot_digest
    _on(monkeypatch)  # xAI on, nothing else set: today's production
    monkeypatch.setattr(oneshot_digest, '_config_model',
                        lambda: 'claude-sonnet-4-6')
    shadow = oneshot_digest.resolve_oneshot_model('grok-4.3')
    assert oneshot_digest._oneshot_model(shadow) == 'grok-4.3'
    # The live build passes no trial model: config.yaml's name, remapped.
    assert oneshot_digest._oneshot_model(None) == DEFAULT
    kw = oneshot_digest._oneshot_create_kwargs('grok-4.3', 'prompt')
    assert kw['model'] == 'grok-4.3'
    assert 'temperature' not in kw


def test_shadow_goes_to_the_founder_only(monkeypatch):
    """send_shadow_digest sends to shadow_recipient() and nobody else; the
    cheaper writer adds no new send path."""
    import oneshot_digest
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)
    assert oneshot_digest.FOUNDER_SHADOW_TO == 'alixgrosbard@gmail.com'
    assert oneshot_digest.shadow_recipient() == oneshot_digest.FOUNDER_SHADOW_TO


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Picture reading
# ---------------------------------------------------------------------------

def _fake_main(monkeypatch, model):
    fake = types.ModuleType('main')
    fake.load_config = lambda: {'claude': {'model': model}}
    monkeypatch.setitem(sys.modules, 'main', fake)


@pytest.mark.parametrize('enabled,legacy,writer', list(itertools.product(
    [None, '1'], [None, 'grok-4.3'], [None, 'grok-4.3'])))
def test_picture_model_unset_is_the_old_answer(monkeypatch, enabled, legacy,
                                               writer):
    """With IMAGE_OCR_MODEL unset the picture path asks for the config name,
    as on main, under every setting of the other switches."""
    _on(monkeypatch, enabled=enabled, legacy=legacy, writer=writer)
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    assert llm_client.image_ocr_model() is None
    assert sms_media._model() == 'claude-sonnet-4-6'


def test_default_picture_read_still_goes_to_grok_46(monkeypatch):
    _on(monkeypatch)
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    assert llm_client.resolve_model(sms_media._model()) == DEFAULT


def test_picture_model_override(monkeypatch):
    _on(monkeypatch, ocr='grok-4.20-0309-non-reasoning')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    assert sms_media._model() == 'grok-4.20-0309-non-reasoning'
    # The writer is untouched by the picture setting.
    assert llm_client.resolve_model('claude-sonnet-4-6') == DEFAULT
    # A Grok name passes the remap unchanged, so this is what xAI is asked.
    assert (llm_client.resolve_model(sms_media._model())
            == 'grok-4.20-0309-non-reasoning')


def test_picture_model_unknown_is_ignored(monkeypatch):
    _on(monkeypatch, ocr='gpt-6-luna')
    _fake_main(monkeypatch, 'claude-sonnet-4-6')
    llm_client._WARNED_UNKNOWN.clear()
    assert sms_media._model() == 'claude-sonnet-4-6'


def test_picture_request_carries_the_override_model(monkeypatch):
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
