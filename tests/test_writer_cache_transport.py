import sys
import types
import inspect

import llm_client
import oneshot_digest as od


class _Raw:
    model = 'grok-4.6'
    status = 'completed'
    reasoning = types.SimpleNamespace(effort='high')
    usage = types.SimpleNamespace(
        input_tokens=100, output_tokens=20,
        input_tokens_details=types.SimpleNamespace(cached_tokens=80))
    output = [types.SimpleNamespace(type='message', content=[
        types.SimpleNamespace(type='output_text', text='{"events": []}')])]


def test_split_writer_uses_native_responses_and_preserves_all_turns(monkeypatch):
    calls = []
    native = types.SimpleNamespace(responses=types.SimpleNamespace(
        create=lambda **kw: calls.append(kw) or _Raw()))
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: types.SimpleNamespace(
        messages=types.SimpleNamespace(create=lambda **request: None)))
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(
        OpenAI=lambda **kw: native))

    client = llm_client.make_writer_client('grok-4.6', timeout=600)
    out = client.messages.create(
        model='grok-4.6', max_tokens=900, temperature=0,
        system='stable rules',
        extra_headers={'x-grok-conv-id': 'dn-writer-stable-key'},
        messages=[{'role': 'user', 'content': 'first'},
                  {'role': 'assistant', 'content': 'prior'},
                  {'role': 'user', 'content': 'nudge'}])

    assert calls == [{
        'model': 'grok-4.6', 'max_output_tokens': 900, 'store': False,
        'prompt_cache_key': 'dn-writer-stable-key',
        'input': [
            {'role': 'system', 'content': [{'type': 'input_text', 'text': 'stable rules'}]},
            {'role': 'user', 'content': [{'type': 'input_text', 'text': 'first'}]},
            {'role': 'assistant', 'content': [{'type': 'input_text', 'text': 'prior'}]},
            {'role': 'user', 'content': [{'type': 'input_text', 'text': 'nudge'}]},
        ],
    }]
    assert llm_client.response_text(out) == '{"events": []}'
    assert out.model == 'grok-4.6'
    assert llm_client.usage_summary(out)['cache_read_input_tokens'] == 80


def test_unmarked_writer_request_keeps_legacy_messages_bytes(monkeypatch):
    seen = []
    legacy = types.SimpleNamespace(messages=types.SimpleNamespace(
        create=lambda **kw: seen.append(kw) or 'legacy'))
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: legacy)

    client = llm_client.make_writer_client('claude-sonnet-4-6')
    assert client.messages.create(model='claude-sonnet-4-6',
                                  messages=[{'role': 'user', 'content': 'x'}]) == 'legacy'
    assert seen == [{'model': 'claude-sonnet-4-6',
                     'messages': [{'role': 'user', 'content': 'x'}]}]


def test_unmarked_grok_writer_request_stays_legacy_with_xai_enabled(monkeypatch):
    seen = []
    legacy = types.SimpleNamespace(messages=types.SimpleNamespace(
        create=lambda **kw: seen.append(kw) or 'legacy'))
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: legacy)

    client = llm_client.make_writer_client('grok-4.6')
    assert client.messages.create(model='grok-4.6', max_tokens=9,
                                  messages=[{'role': 'user', 'content': 'x'}]) == 'legacy'
    assert seen == [{'model': 'grok-4.6', 'max_tokens': 9,
                     'messages': [{'role': 'user', 'content': 'x'}]}]


def test_writer_rejects_nontext_structured_content_without_dropping_it():
    try:
        llm_client._writer_input('rules', [{
            'role': 'user', 'content': [{'type': 'image', 'source': 'x'}]}])
    except ValueError as exc:
        assert 'unsupported writer content block' in str(exc)
    else:
        raise AssertionError('non-text writer content must not be dropped')


def test_writer_prompt_keeps_school_photo_logistics_and_child_school_signups():
    source = inspect.getsource(od.build_oneshot_prompt)
    assert 'school photo dates, retakes, and genuine conditional order/form deadlines' in source
    assert 'real signup or volunteer request supporting a child\'s named school event' in source
    assert 'photo galleries, and promotional photo offers' in source
    assert 'Skip "if interested", optional,\n   donate, photos.' not in source


def test_writer_prompt_forbids_top_level_mirrors_of_grouped_current_rows():
    source = inspect.getsource(od.build_oneshot_prompt)
    assert 'Never mirror a grouped ' in source
    assert 'top-level events and action_items are []' in source


def test_writer_prompt_preserves_operational_detail_over_description_brevity():
    source = ' '.join(inspect.getsource(od.build_oneshot_prompt).split())
    assert 'preserve every source-backed operational time, location, requirement' in source
    assert 'Never collapse a timed instruction into a vague relative phrase' in source


def test_incomplete_native_writer_response_raises_instead_of_parsing_text(
        monkeypatch):
    raw = _Raw()
    raw.status = 'incomplete'
    raw.incomplete_details = types.SimpleNamespace(reason='max_output_tokens')
    native = types.SimpleNamespace(responses=types.SimpleNamespace(
        create=lambda **kw: raw))
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: types.SimpleNamespace(
        messages=types.SimpleNamespace(create=lambda **request: None)))
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(
        OpenAI=lambda **kw: native))

    client = llm_client.make_writer_client('grok-4.6')
    try:
        client.messages.create(
            model='grok-4.6', max_tokens=10, system='rules',
            extra_headers={'x-grok-conv-id': 'dn-writer-k'},
            messages=[{'role': 'user', 'content': 'body'}])
    except RuntimeError as exc:
        assert 'max_tokens' in str(exc)
    else:
        raise AssertionError('incomplete native writer response must raise')
