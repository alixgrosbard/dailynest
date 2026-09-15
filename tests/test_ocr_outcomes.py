"""Typed picture-read outcomes and the owned retry budget.

A failed read must stay a failed read. The SDK retry counter is off on
this path so it cannot stack with the application budget. A restart of
the same extraction job continues the spent count; a later new job is
the identifiable recovery.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import llm_client
import sms_media
from sms_media import (
    COMPLETE_TEXT, COMPLETED_NO_TEXT, FAILURE, INCOMPLETE,
    OCR_MAX_ATTEMPTS, OcrResult,
)


class _Timeout(Exception):
    pass


class _Block:
    type = 'text'

    def __init__(self, t):
        self.text = t


class _Resp:
    def __init__(self, t, stop_reason='end_turn'):
        self.content = [_Block(t)]
        self.stop_reason = stop_reason


class _ScriptedClient:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls += 1
                nxt = outer.answers.pop(0)
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

        self.messages = _Messages()


def _ocr(answers, prior=0, sleeps=None, client=None):
    seen = sleeps if sleeps is not None else []
    return sms_media.ocr_image_result(
        b'\xff\xd8jpeg', 'image/jpeg',
        client=client or _ScriptedClient(answers),
        prior_attempts=prior,
        sleep=lambda s: seen.append(s))


def test_complete_text_is_its_own_outcome():
    result = _ocr([_Resp('Early dismissal Thursday, 12:15')])
    assert result.status == COMPLETE_TEXT
    assert result.text == 'Early dismissal Thursday, 12:15'
    assert result.adapter_text == result.text
    assert result.retryable is False


def test_none_is_completed_no_text_not_a_failure():
    result = _ocr([_Resp('NONE')])
    assert result.status == COMPLETED_NO_TEXT
    assert result.adapter_text is None
    assert result.retryable is False
    assert result.reason == 'none'


def test_adapter_keeps_the_old_none_contract():
    client = _ScriptedClient([_Resp('NONE')])
    assert sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg', client=client) is None
    client = _ScriptedClient([_Resp('Field trip Friday')])
    assert sms_media.ocr_image(
        b'\xff\xd8jpeg', 'image/jpeg', client=client) == 'Field trip Friday'


def test_timeout_retries_then_recovers():
    sleeps = []
    client = _ScriptedClient([
        _Timeout('timed out'),
        _Resp('Picture Day Sept 18'),
    ])
    result = _ocr(None, sleeps=sleeps, client=client)
    assert result.status == COMPLETE_TEXT
    assert result.text == 'Picture Day Sept 18'
    assert client.calls == 2
    assert sleeps == [0.5]


def test_rate_limit_retries_then_reports_retryable_failure():
    client = _ScriptedClient([
        RuntimeError('rate_limit_error: 429'),
        RuntimeError('rate_limit_error: 429'),
        RuntimeError('rate_limit_error: 429'),
    ])
    result = _ocr(None, client=client)
    assert result.status == FAILURE
    assert result.reason == 'rate_limit'
    assert result.retryable is True
    assert result.attempts == OCR_MAX_ATTEMPTS
    assert client.calls == OCR_MAX_ATTEMPTS


def test_auth_error_is_not_retried():
    client = _ScriptedClient([
        RuntimeError('AuthenticationError: organization has been disabled'),
        _Resp('should not run'),
    ])
    result = _ocr(None, client=client)
    assert result.status == FAILURE
    assert result.retryable is False
    assert client.calls == 1


def test_invalid_request_is_not_retried():
    client = _ScriptedClient([
        RuntimeError('invalid_request_error: bad request'),
        _Resp('should not run'),
    ])
    result = _ocr(None, client=client)
    assert result.status == FAILURE
    assert result.retryable is False
    assert client.calls == 1


def test_truncated_output_retries_then_stays_incomplete():
    client = _ScriptedClient([
        _Resp('Meet the teacher', stop_reason='max_tokens'),
        _Resp('Meet the teacher Tuesday', stop_reason='end_turn'),
    ])
    result = _ocr(None, client=client)
    assert result.status == COMPLETE_TEXT
    assert 'Tuesday' in result.text
    assert client.calls == 2


def test_truncated_output_reports_incomplete_after_budget():
    client = _ScriptedClient([
        _Resp('cut off', stop_reason='max_tokens'),
        _Resp('cut off', stop_reason='max_tokens'),
        _Resp('cut off', stop_reason='max_tokens'),
    ])
    result = _ocr(None, client=client)
    assert result.status == INCOMPLETE
    assert result.retryable is True
    assert result.reason == 'truncated'
    assert client.calls == OCR_MAX_ATTEMPTS


def test_owned_client_disables_sdk_retries(monkeypatch):
    built = {}
    stub = _ScriptedClient([_Resp('OK')])

    def _fake_make_client(timeout=None, **kw):
        built['timeout'] = timeout
        built['max_retries'] = kw.get('max_retries')
        return stub

    monkeypatch.setattr(llm_client, 'make_client', _fake_make_client)
    result = sms_media.ocr_image_result(b'\xff\xd8jpeg', 'image/jpeg')
    assert built['max_retries'] == 0
    assert built['timeout'] == sms_media.OCR_TIMEOUT_SECONDS
    assert result.status == COMPLETE_TEXT


def test_restart_continues_the_spent_budget():
    client = _ScriptedClient([
        _Timeout('timed out'),
        _Resp('should not run'),
    ])
    result = _ocr(None, prior=2, client=client)
    assert result.status == FAILURE
    assert result.reason == 'timeout'
    assert result.attempts == 3
    assert client.calls == 1


def test_spent_budget_does_not_call_the_provider():
    client = _ScriptedClient([_Resp('should not run')])
    result = _ocr(None, prior=3, client=client)
    assert result.status == FAILURE
    assert result.reason == 'job_budget_spent'
    assert result.retryable is False
    assert client.calls == 0


def test_classify_timeout_helper_is_used():
    assert sms_media.classify_ocr_error(_Timeout('timed out')) == (
        True, 'timeout')
    assert sms_media.classify_ocr_error(
        RuntimeError('invalid_api_key')) == (False, 'non_retryable')


def test_empty_bytes_are_not_a_successful_none():
    result = sms_media.ocr_image_result(b'', 'image/jpeg')
    assert result.status == FAILURE
    assert result.reason == 'empty_bytes'
    assert result.adapter_text is None
    assert sms_media.ocr_image(b'', 'image/jpeg') is None


def _real_gmail():
    import importlib.util
    path = os.path.join(os.path.dirname(__file__), '..', 'gmail_client.py')
    spec = importlib.util.spec_from_file_location('gmail_client_ocr_outcomes', path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as e:
        import pytest
        pytest.skip(f"real gmail_client not importable here: {type(e).__name__}: {e}")
    return mod


def test_gmail_failed_read_is_not_saved_as_empty(tmp_path):
    from briefing_checkpoints import CheckpointContext, Checkpoints
    from database import Database

    GmailClient = _real_gmail().GmailClient
    path = tmp_path / 'ck.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=60)
    claim = store.claim('owner', '2026-09-15T11:00:00+00:00', 'daily', 1, 'job')
    assert claim.acquired
    ctx = CheckpointContext(store, claim.build_id, claim.lease_token)
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    part = {'filename': 'flyer.png', 'mimeType': 'image/png',
            'body': {'data': 'ZGF0YQ==', 'size': 12}}

    def fail_produce(_part):
        client._last_ocr_attempts = 2
        client._last_image_part_outcome = 'failed'
        return '', 'failed'

    client._extract_image_attachments = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError('image helper should not run in this unit'))
    values, complete = client._checkpoint_attachment_parts(
        'image', 'mail', [part], 'image-ocr-v1', fail_produce)
    assert values == ['']
    assert complete is False
    saved = ctx.load(
        'gmail-extraction:mail:image:' + client._attachment_part_id(part, 0),
        {'provider': 'gmail', 'message_id': 'mail', 'kind': 'image',
         'attachment_id': client._attachment_part_id(part, 0),
         'source_version': part, 'extractor_version': 'image-ocr-v1'})
    assert saved['status'] == 'failed'
    assert saved['attempts'] == 2
    assert saved['recovery'] == 'later'


def test_gmail_restart_does_not_reset_a_spent_image_budget(tmp_path):
    from briefing_checkpoints import CheckpointContext, Checkpoints
    from database import Database

    GmailClient = _real_gmail().GmailClient
    path = tmp_path / 'ck.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=60)
    claim = store.claim('owner', '2026-09-15T11:00:00+00:00', 'daily', 1, 'job')
    assert claim.acquired
    ctx = CheckpointContext(store, claim.build_id, claim.lease_token)
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    part = {'filename': 'flyer.png', 'mimeType': 'image/png',
            'body': {'data': 'ZGF0YQ==', 'size': 12}}
    part_id = client._attachment_part_id(part, 0)
    inputs = {
        'provider': 'gmail', 'message_id': 'mail', 'kind': 'image',
        'attachment_id': part_id, 'source_version': part,
        'extractor_version': 'image-ocr-v1',
    }
    ctx.save(f'gmail-extraction:mail:image:{part_id}', inputs, {
        'status': 'failed', 'value': '', 'attempts': 3, 'recovery': 'later'})

    calls = []

    def boom(_part):
        calls.append(1)
        return 'recovered', 'completed'

    values, complete = client._checkpoint_attachment_parts(
        'image', 'mail', [part], 'image-ocr-v1', boom)
    assert calls == []
    assert complete is False
    assert values == ['']
