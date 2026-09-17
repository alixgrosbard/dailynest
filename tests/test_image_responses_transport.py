"""Native xAI Responses transport for explicit OCR reasoning experiments."""

import sys
import types

import llm_client
import sms_media


class _Usage:
    input_tokens = 21
    output_tokens = 8
    cost_in_usd_ticks = 44_640_000

    class input_tokens_details:
        cached_tokens = 5

    class output_tokens_details:
        reasoning_tokens = 3


class _Response:
    model = 'grok-4.6-vision'
    status = 'completed'
    usage = _Usage()
    reasoning = types.SimpleNamespace(effort='low')
    output = [types.SimpleNamespace(
        type='message',
        content=[types.SimpleNamespace(type='output_text', text='Picture Day')])]


class _Responses:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class _OpenAI:
    def __init__(self, response, **kwargs):
        self.kwargs = kwargs
        self.responses = _Responses(response)


def _install_openai(monkeypatch, response):
    made = []

    def factory(**kwargs):
        client = _OpenAI(response, **kwargs)
        made.append(client)
        return client

    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=factory))
    return made


def test_explicit_grok_effort_serializes_native_responses_multimodal_request(monkeypatch):
    made = _install_openai(monkeypatch, _Response())
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')

    client = llm_client.make_image_client('low', 'grok-4.6', timeout=12)
    response = client.messages.create(
        model='grok-4.6', max_tokens=123,
        messages=[{'role': 'user', 'content': [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg', 'data': 'abc'}},
            {'type': 'text', 'text': 'read every word'},
        ]}],
    )

    assert made[0].kwargs == {
        'api_key': 'test-key', 'base_url': 'https://api.x.ai/v1',
        'timeout': 12, 'max_retries': 0}
    assert made[0].responses.calls == [{
        'model': 'grok-4.6', 'max_output_tokens': 123, 'store': False,
        'reasoning': {'effort': 'low'},
        'input': [{'role': 'user', 'content': [
            {'type': 'input_image', 'image_url': 'data:image/jpeg;base64,abc',
             'detail': 'high'},
            {'type': 'input_text', 'text': 'read every word'},
        ]}],
    }]
    assert response.model == 'grok-4.6-vision'
    assert response.stop_reason == 'end_turn'
    assert llm_client.response_text(response) == 'Picture Day'
    summary = llm_client.usage_summary(response)
    assert summary['input_tokens'] == 21
    assert summary['cache_read_input_tokens'] == 5
    assert summary['reasoning_tokens'] == 3
    assert summary['input_includes_cache'] is True
    assert summary['reasoning_effort_applied'] == 'low'
    assert summary['transport'] == 'xai_responses'
    assert summary['billed_usd'] == 0.004464


def test_all_ocr_transports_receive_the_same_section_aware_prompt(monkeypatch):
    """Legacy, GIF fallback, and native OCR must share one generic contract."""
    legacy_requests = []

    class Legacy:
        class messages:
            @staticmethod
            def create(**kwargs):
                legacy_requests.append(kwargs)
                return types.SimpleNamespace(
                    content=[types.SimpleNamespace(type='text', text='read')],
                    stop_reason='end_turn', usage=None)

    real_make_client = sms_media._make_ocr_client
    monkeypatch.setattr(sms_media, '_make_ocr_client', lambda *_args: Legacy())
    sms_media.ocr_image_outcome(b'tiny', 'image/jpeg',
                                reasoning_effort='default')
    sms_media.ocr_image_outcome(b'tiny', 'image/gif', reasoning_effort='low')

    made = _install_openai(monkeypatch, _Response())
    monkeypatch.setattr(sms_media, '_make_ocr_client', real_make_client)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')
    sms_media.ocr_image_outcome(b'tiny', 'image/jpeg', reasoning_effort='low')

    legacy_prompts = [call['messages'][0]['content'][1]['text']
                      for call in legacy_requests]
    native_prompt = made[0].responses.calls[0]['input'][0]['content'][1]['text']
    assert legacy_prompts == [sms_media._OCR_PROMPT, sms_media._OCR_PROMPT]
    assert native_prompt == sms_media._OCR_PROMPT
    assert 'logical section' in sms_media._OCR_PROMPT.lower()
    assert 'heading' in sms_media._OCR_PROMPT.lower()
    assert 'column' in sms_media._OCR_PROMPT.lower()
    assert not any(word in sms_media._OCR_PROMPT.lower()
                   for word in ('food', 'hygiene', 'scrubzz', 'baby wipes'))


def test_default_and_budget_efforts_keep_existing_image_client(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(llm_client, 'make_client', lambda **kwargs: sentinel)

    assert llm_client.make_image_client(None, 'grok-4.6') is sentinel
    assert llm_client.make_image_client('default', 'grok-4.6') is sentinel
    assert llm_client.make_image_client('budget:2048', 'grok-4.6') is sentinel
    assert llm_client.make_image_client('low', 'claude-sonnet-4-6') is sentinel


def test_responses_limit_maps_to_legacy_max_tokens_stop(monkeypatch):
    response = _Response()
    response.status = 'incomplete'
    response.incomplete_details = types.SimpleNamespace(reason='max_output_tokens')
    _install_openai(monkeypatch, response)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')

    client = llm_client.make_image_client('low', 'grok-4.6')
    out = client.messages.create(model='grok-4.6', max_tokens=5,
                                 messages=[{'role': 'user', 'content': []}])

    assert out.stop_reason == 'max_tokens'


def test_responses_refusal_is_not_exposed_as_ocr_text(monkeypatch):
    response = _Response()
    response.output = [types.SimpleNamespace(
        type='message', content=[types.SimpleNamespace(
            type='refusal', refusal='cannot read')])]
    _install_openai(monkeypatch, response)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')

    client = llm_client.make_image_client('low', 'grok-4.6')
    out = client.messages.create(model='grok-4.6', max_tokens=5,
                                 messages=[{'role': 'user', 'content': []}])

    assert out.stop_reason == 'refusal'
    assert llm_client.response_text(out) == ''


def test_native_transport_resolves_the_configured_claude_name_to_grok(monkeypatch):
    made = _install_openai(monkeypatch, _Response())
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')

    client = llm_client.make_image_client('medium', 'claude-sonnet-4-6')
    client.messages.create(model='claude-sonnet-4-6', max_tokens=5,
                           messages=[{'role': 'user', 'content': []}])

    assert made[0].responses.calls[0]['model'] == llm_client.DEFAULT_GROK_MODEL


def test_noncompleted_response_fails_closed_in_ocr(monkeypatch):
    response = _Response()
    response.status = 'failed'
    _install_openai(monkeypatch, response)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')

    out = sms_media.ocr_image_outcome(
        b'jpeg', 'image/jpeg', reasoning_effort='low')

    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'provider_incomplete'
    assert out.stop_reason == 'failed'


def test_missing_provider_effort_echo_stays_unknown(monkeypatch):
    response = _Response()
    response.reasoning = types.SimpleNamespace()
    _install_openai(monkeypatch, response)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')

    out = llm_client.make_image_client('low', 'grok-4.6').messages.create(
        model='grok-4.6', max_tokens=5,
        messages=[{'role': 'user', 'content': []}])

    assert llm_client.usage_summary(out)['reasoning_effort_applied'] is None


def test_native_control_rejection_uses_legacy_fallback_within_attempt_budget(
        monkeypatch):
    class BadRequestError(Exception):
        status_code = 400

    class Native:
        native_image_responses = True

        class messages:
            @staticmethod
            def create(**kwargs):
                raise BadRequestError('unknown parameter: reasoning')

    class Legacy:
        class messages:
            @staticmethod
            def create(**kwargs):
                return types.SimpleNamespace(
                    content=[types.SimpleNamespace(type='text', text='read')],
                    stop_reason='end_turn', usage=None)

    calls = []

    def make(effort, model, **kwargs):
        calls.append(effort)
        return Legacy()

    monkeypatch.setattr(llm_client, 'make_image_client', make)
    monkeypatch.setattr(llm_client, 'image_responses_transport',
                        lambda effort, model: effort == 'low')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')

    out = sms_media.ocr_image_outcome(
        b'jpeg', 'image/jpeg', client=Native(), reasoning_effort='low')

    assert out.status == sms_media.STATUS_TEXT
    assert out.attempts == 2
    assert out.reasoning_effort == 'rejected:low'
    assert calls == ['default']


def test_gif_and_webp_explicit_effort_keep_legacy_transport_unverified(
        monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')

    for content_type in ('image/gif', 'image/webp'):
        calls = []

        class Legacy:
            class messages:
                @staticmethod
                def create(**kwargs):
                    calls.append(kwargs)
                    return types.SimpleNamespace(
                        content=[types.SimpleNamespace(
                            type='text', text='legacy read')],
                        stop_reason='end_turn', usage=None)

        monkeypatch.setattr(sms_media, '_make_ocr_client',
                            lambda *args: Legacy())
        out = sms_media.ocr_image_outcome(
            b'tiny', content_type, reasoning_effort='low')

        assert out.status == sms_media.STATUS_TEXT
        assert out.reasoning_effort == 'legacy_unverified:low'
        assert calls[0]['extra_body'] == {'reasoning_effort': 'low'}


def test_jpeg_explicit_effort_still_uses_native_transport(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')
    native = types.SimpleNamespace(native_image_responses=True)
    monkeypatch.setattr(sms_media, '_make_ocr_client', lambda *args: native)

    assert sms_media._native_image_transport('low', 'grok-4.6', 'image/jpeg')
    assert sms_media._native_image_transport('low', 'grok-4.6', 'image/png')


def test_gif_constructs_legacy_client_and_sends_anthropic_image_source(
        monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')
    made = []

    class Legacy:
        class messages:
            @staticmethod
            def create(**kwargs):
                made.append(kwargs)
                return types.SimpleNamespace(
                    content=[types.SimpleNamespace(type='text', text='read')],
                    stop_reason='end_turn', usage=None)

    monkeypatch.setattr(llm_client, 'make_client', lambda **kwargs: Legacy())
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(
        OpenAI=lambda **kwargs: (_ for _ in ()).throw(
            AssertionError('GIF must not construct OpenAI'))))

    out = sms_media.ocr_image_outcome(
        b'tiny', 'image/gif', reasoning_effort='low')

    assert out.status == sms_media.STATUS_TEXT
    assert len(made) == 1
    assert made[0]['messages'][0]['content'][0]['source'] == {
        'type': 'base64', 'media_type': 'image/gif', 'data': 'dGlueQ=='}


def test_native_refusal_fails_closed_in_ocr(monkeypatch):
    response = _Response()
    response.output = [types.SimpleNamespace(
        type='message', content=[types.SimpleNamespace(
            type='refusal', refusal='cannot read')])]
    _install_openai(monkeypatch, response)
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')

    out = sms_media.ocr_image_outcome(
        b'jpeg', 'image/jpeg', reasoning_effort='low')

    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'provider_incomplete'
    assert out.stop_reason == 'refusal'
    assert out.retryable is False
