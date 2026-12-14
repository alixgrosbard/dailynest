"""CHECK_VENDOR — ChatGPT reads the letter back (2026-08-26).

The writer's vendor is never the checker's vendor. Grok writes; ChatGPT
checks. Built the day the Anthropic organisation went dark and it turned
out nothing had been reading any letter for two days.

Every test here is mocked. No real API call, ever.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import oneshot_digest


# ============ who checks ============

def test_default_is_claude_without_an_openai_key(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('CHECK_VENDOR', raising=False)
    assert llm_client.check_vendor() == 'anthropic'


def test_openai_preferred_once_the_key_exists(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    assert llm_client.check_vendor() == 'openai'


def test_env_can_force_either_vendor(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
    assert llm_client.check_vendor() == 'anthropic'
    monkeypatch.setenv('CHECK_VENDOR', 'claude')
    assert llm_client.check_vendor() == 'anthropic'
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setenv('CHECK_VENDOR', 'openai')
    assert llm_client.check_vendor() == 'openai'
    monkeypatch.setenv('CHECK_VENDOR', 'chatgpt')
    assert llm_client.check_vendor() == 'openai'


def test_off_means_nobody_reads_it(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    monkeypatch.setenv('CHECK_VENDOR', 'off')
    assert llm_client.check_vendor() == 'off'
    with pytest.raises(RuntimeError) as exc:
        llm_client.make_check_client()
    assert 'switched off' in str(exc.value)


def test_writer_vendor_is_never_the_default_checker(monkeypatch):
    """Grok must not grade Grok, and Claude must not grade Claude."""
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert llm_client.writer_vendor() == 'xai'
    assert llm_client.check_vendor_is_writer_vendor() is False
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert llm_client.writer_vendor() == 'anthropic'
    assert llm_client.check_vendor_is_writer_vendor() is False
    monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
    assert llm_client.check_vendor_is_writer_vendor() is True


def test_model_defaults_to_sol(monkeypatch):
    assert llm_client.check_openai_model() == 'gpt-5.6-sol'
    monkeypatch.setenv('CHECK_OPENAI_MODEL', 'gpt-5.6')
    assert llm_client.check_openai_model() == 'gpt-5.6'


def test_openai_client_needs_a_key(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'openai')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    with pytest.raises(RuntimeError) as exc:
        llm_client.make_check_client()
    assert 'OPENAI_API_KEY' in str(exc.value)


def test_make_check_client_builds_the_openai_adapter(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    captured = {}

    class _FakeOpenAI:
        def __init__(self, **kw):
            captured.update(kw)

    monkeypatch.setattr(sys.modules['openai'], 'OpenAI', _FakeOpenAI,
                        raising=False)
    client = llm_client.make_check_client(timeout=7)
    assert isinstance(client, llm_client._OpenAICheckClient)
    assert captured['api_key'] == 'sk-proj-test'
    assert captured['timeout'] == 7


# ============ the adapter ============

class _Msg:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content):
        self.message = _Msg(content)


class _Usage:
    prompt_tokens = 31
    completion_tokens = 7


class _Resp:
    model = 'gpt-5.6-sol'
    usage = _Usage()

    def __init__(self, content):
        self.choices = [_Choice(content)]


class _Completions:
    """Records every attempt and raises whatever the test queued."""

    def __init__(self, reply='{"flag": []}', errors=()):
        self.reply = reply
        self.errors = list(errors)
        self.calls = []

    def create(self, **kw):
        self.calls.append(dict(kw))
        if self.errors:
            raise self.errors.pop(0)
        return _Resp(self.reply)


class _Chat:
    def __init__(self, completions):
        self.completions = completions


class _Inner:
    def __init__(self, completions):
        self.chat = _Chat(completions)


def _client(completions):
    return llm_client._OpenAICheckClient(_Inner(completions), 'gpt-5.6-sol')


def test_anthropic_shaped_call_becomes_an_openai_one():
    comp = _Completions(reply='{"flag": [{"title": "x"}]}')
    resp = _client(comp).messages.create(
        model='claude-sonnet-4-6', max_tokens=1024, temperature=0,
        system='be careful',
        messages=[{'role': 'user', 'content': 'the briefing'}])

    sent = comp.calls[0]
    assert sent['model'] == 'gpt-5.6-sol'
    assert sent['messages'] == [
        {'role': 'system', 'content': 'be careful'},
        {'role': 'user', 'content': 'the briefing'},
    ]
    assert sent['max_completion_tokens'] >= 1024
    assert resp.content[0].text == '{"flag": [{"title": "x"}]}'
    assert resp.usage.input_tokens == 31
    assert resp.usage.output_tokens == 7
    # What run_check actually reads.
    assert oneshot_digest._response_text(resp) == '{"flag": [{"title": "x"}]}'


def test_an_explicit_openai_model_is_left_alone():
    comp = _Completions()
    _client(comp).messages.create(
        model='gpt-4.1', max_tokens=10,
        messages=[{'role': 'user', 'content': 'hi'}])
    assert comp.calls[0]['model'] == 'gpt-4.1'


def test_block_content_is_flattened():
    comp = _Completions()
    _client(comp).messages.create(
        model='grok-4.6', max_tokens=10,
        messages=[{'role': 'user',
                   'content': [{'type': 'text', 'text': 'one'},
                               {'type': 'text', 'text': 'two'}]}])
    assert comp.calls[0]['messages'][0]['content'] == 'one\ntwo'
    assert comp.calls[0]['model'] == 'gpt-5.6-sol'


def test_thinking_models_get_room_and_no_temperature():
    """A 1k cap can come back empty with the whole budget spent on
    thinking, and Sol rejects temperature outright."""
    comp = _Completions()
    _client(comp).messages.create(
        model='claude-sonnet-4-6', max_tokens=1024, temperature=0,
        messages=[{'role': 'user', 'content': 'hi'}])
    assert comp.calls[0]['max_completion_tokens'] >= 8000
    assert 'temperature' not in comp.calls[0]
    assert len(comp.calls) == 1


def test_temperature_rejection_retries_without_it():
    comp = _Completions(errors=[Exception(
        "400 Unsupported value: 'temperature' does not support 0")])
    _client(comp).messages.create(
        model='gpt-4.1', max_tokens=64, temperature=0,
        messages=[{'role': 'user', 'content': 'hi'}])
    assert 'temperature' in comp.calls[0]
    assert 'temperature' not in comp.calls[1]


def test_max_completion_tokens_rejection_falls_back_to_max_tokens():
    comp = _Completions(errors=[Exception(
        "400 Unrecognized request argument: max_completion_tokens")])
    _client(comp).messages.create(
        model='gpt-4.1', max_tokens=64,
        messages=[{'role': 'user', 'content': 'hi'}])
    assert comp.calls[0]['max_completion_tokens'] == 64
    assert comp.calls[1]['max_tokens'] == 64


def test_anthropic_only_arguments_are_dropped():
    comp = _Completions()
    _client(comp).messages.create(
        model='claude-sonnet-4-6', max_tokens=64,
        stop_sequences=['x'], top_k=3,
        messages=[{'role': 'user', 'content': 'hi'}])
    assert 'stop_sequences' not in comp.calls[0]
    assert 'top_k' not in comp.calls[0]


def test_a_real_error_still_raises():
    comp = _Completions(errors=[RuntimeError('insufficient_quota')])
    with pytest.raises(RuntimeError):
        _client(comp).messages.create(
            model='claude-sonnet-4-6', max_tokens=64,
            messages=[{'role': 'user', 'content': 'hi'}])


# ============ saying why nobody read it ============

def test_no_credit_reads_like_a_billing_errand():
    plain = llm_client.plain_check_error(Exception(
        "Error code: 429 - {'error': {'message': 'You exceeded your "
        "current quota, please check your plan and billing details.', "
        "'type': 'insufficient_quota'}}"))
    assert 'no credit' in plain
    assert 'billing' in plain


def test_dead_anthropic_org_still_reads_plainly():
    plain = llm_client.plain_check_error(Exception(
        '400 This organization has been disabled.'))
    assert 'switched off' in plain


def test_unknown_error_passes_through():
    plain = llm_client.plain_check_error(Exception('kaboom'))
    assert plain == 'kaboom'


def test_the_letter_still_sends_and_the_outage_is_named(monkeypatch):
    """Fail-open, but never silent: run_check returns no findings and the
    outage marker carries the plain-English reason."""
    comp = _Completions(errors=[Exception(
        "Error code: 429 - insufficient_quota: You exceeded your current "
        "quota, please check your plan and billing details.")])
    oneshot_digest.clear_check_outage()
    flags = oneshot_digest.run_check(
        {'summary': '', 'events': [], 'action_items': []},
        [{'name': 'Jack', 'grade': 1}], '2026-08-26',
        _client(comp), 'gpt-5.6-sol', user_id='u1', force_rubric=True)
    assert flags == []
    outage = oneshot_digest.last_check_outage()
    assert outage and 'no credit' in outage['reason']
    oneshot_digest.clear_check_outage()


# ============ the writer is untouched ============

def test_writer_client_ignores_the_checker_settings(monkeypatch):
    """The checker's vendor must never reach the writer."""
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    monkeypatch.setenv('CHECK_VENDOR', 'openai')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test')
    captured = {}

    def _anthropic(**kw):
        captured.update(kw)
        return object()

    monkeypatch.setattr(sys.modules['anthropic'], 'Anthropic', _anthropic,
                        raising=False)
    client = llm_client.make_client(timeout=12)
    assert isinstance(client, llm_client._RemapClient)
    assert captured['api_key'] == 'xai-test'
    assert captured['base_url'] == llm_client.anthropic_base_url()
    assert llm_client.resolve_model('claude-sonnet-4-6') == 'grok-4.6'


def test_checker_model_name_follows_the_vendor(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    assert oneshot_digest.check_model_name() == 'gpt-5.6-sol'
    assert oneshot_digest.check_vendor_label() == 'openai'
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    assert oneshot_digest.check_model_name() == \
        oneshot_digest.claude_check_model()
    assert oneshot_digest.check_vendor_label() == 'claude'


def test_the_log_line_names_who_read_it(monkeypatch):
    """The label was the fixed string 'claude' through the switch, so the
    live logs could not answer which vendor ran."""
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    assert oneshot_digest.check_log_tag() == '[oneshot-check-openai]'
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    assert oneshot_digest.check_log_tag() == '[oneshot-check-claude]'


def test_a_failed_read_names_the_model_it_tried(capsys):
    comp = _Completions(errors=[Exception('insufficient_quota')])
    oneshot_digest.clear_check_outage()
    oneshot_digest.run_check(
        {'summary': '', 'events': [], 'action_items': []},
        [{'name': 'Jack', 'grade': 1}], '2026-08-26',
        _client(comp), 'gpt-5.6-sol', user_id='u1', force_rubric=True)
    out = capsys.readouterr().out
    assert 'check call failed' in out
    assert 'model=gpt-5.6-sol' in out
    oneshot_digest.clear_check_outage()


def test_flag_registered():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert "('CHECK_VENDOR', 'enum', None)" in text
    import web_server
    names = [n for (n, _k, _c) in web_server._KNOWN_FLAGS]
    assert 'CHECK_VENDOR' in names
    assert 'CHECK_VENDOR' in web_server._ENUM_FLAGS


def test_openai_is_pinned_for_prod():
    from pathlib import Path
    req = (Path(__file__).resolve().parents[1] / 'requirements.txt').read_text()
    assert 'openai==' in req


# ============ CHECK_VENDOR=openai-letters (Dec 2026) ============

def test_letters_only_reads_with_chatgpt(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'openai-letters')
    assert llm_client.check_vendor() == 'openai'
    assert llm_client.check_letters_only() is True
    assert llm_client.check_vendor_setting() == 'openai-letters'


def test_letters_only_refuses_every_other_caller(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'openai-letters')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    for purpose in (None, 'carry_forward.ai_filter', 'fix_check',
                    'oneshot_digest.check'):
        with pytest.raises(RuntimeError) as exc:
            llm_client.make_check_client(purpose=purpose)
        assert 'switched off' in str(exc.value)


def test_letters_only_builds_the_two_letter_checks(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'openai-letters')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    for purpose in ('date_second_read', 'same_fact_judge'):
        client = llm_client.make_check_client(purpose=purpose)
        assert getattr(client, 'vendor', None) == 'openai'


def test_plain_openai_still_serves_everyone(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'openai')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    assert llm_client.check_letters_only() is False
    assert llm_client.check_vendor_setting() == 'openai'
    assert llm_client.make_check_client().vendor == 'openai'


def test_off_still_refuses_the_letter_checks(monkeypatch):
    monkeypatch.setenv('CHECK_VENDOR', 'off')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    with pytest.raises(RuntimeError):
        llm_client.make_check_client(purpose='date_second_read')


def test_both_letter_checks_name_their_purpose():
    """If a refactor drops the purpose, openai-letters silently turns the
    check off again; this keeps the wiring honest."""
    import inspect
    import date_second_read
    import same_fact_judge
    assert 'purpose=CALLER' in inspect.getsource(date_second_read.read_letter)
    assert "purpose='same_fact_judge'" in inspect.getsource(same_fact_judge.apply)
    assert date_second_read.CALLER in llm_client.LETTERS_ONLY_CALLERS
