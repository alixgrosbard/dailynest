"""Opus 5.5 as a bake-off writer (founder 2026-10-23): it must really be
Claude writing (never remapped to Grok), it gets room to think, and it
never sends temperature."""
import oneshot_digest as od


def test_opus_aliases_resolve():
    for raw in ('opus', 'opus-5-5', 'opus-5.5', 'claude-opus-5-5'):
        assert od.resolve_oneshot_model(raw) == 'claude-opus-5-5'


def test_opus_is_not_remapped_to_grok(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert od._oneshot_model('claude-opus-5-5') == 'claude-opus-5-5'


def test_opus_kwargs_have_effort_and_no_temperature():
    kw = od._oneshot_create_kwargs('claude-opus-5-5', 'hello')
    assert kw['extra_body'] == {'output_config': {'effort': 'high'}}
    assert 'temperature' not in kw
    assert kw['max_tokens'] >= od.WRITER_TRIAL_MAX_TOKENS


def test_opus_split_prompt_uses_cached_system_block(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    prompt = 'RULES' + od.PROMPT_SPLIT_MARKER + 'THIS BRIEFING'
    kw = od._oneshot_create_kwargs('claude-opus-5-5', prompt)
    assert isinstance(kw['system'], list)
    assert 'extra_headers' not in kw


def test_opus_client_needs_claude_key(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    try:
        od._oneshot_client('claude-opus-5-5')
    except RuntimeError as e:
        assert 'ANTHROPIC_API_KEY' in str(e)
    else:
        raise AssertionError('expected a missing-key error')


def test_other_writers_unchanged(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert not od.is_direct_claude_trial('claude-sonnet-4-6')
    assert od._oneshot_model('claude-sonnet-4-6').startswith('grok-')
