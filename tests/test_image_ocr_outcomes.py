"""Image reads say what happened, and own their retries (cost plan, Step B).

Before this, one image read answered None for four different things — the
picture had no text, the model's reply was cut off, the provider timed out,
and the provider rejected the request — and every caller stored that None as
"read it, nothing there". A checkpointed build marked a failed read `empty`
and never retried it; a provider outage read as a week of blank flyers.

Pinned here:
  * typed outcomes: text / no_text / uncertain / failed / skipped
  * one application-owned retry policy: 1 + at most 2 retries, transient
    only, with backoff; auth and invalid-request errors never retry
  * SDK retries are OFF on the image client so the two layers cannot stack
  * the attempt budget is per extraction JOB: a restarted checkpointed build
    resumes the count instead of buying three more paid tries, and a spent
    budget is renewed only by a deliberate recovery after a cooldown
  * a provider-rejected image (xAI's 512-pixel minimum on a signature logo)
    is terminal for the build, never retried, never called "no text"
"""

import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import llm_client
import sms_media
from briefing_checkpoints import CheckpointContext, Checkpoints
from database import Database


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

class _Block:
    type = 'text'

    def __init__(self, t):
        self.text = t


class _Resp:
    def __init__(self, text, stop_reason='end_turn'):
        self.content = [_Block(text)]
        self.stop_reason = stop_reason
        self.usage = None


class _StatusError(Exception):
    def __init__(self, status, msg=''):
        super().__init__(msg or f'status {status}')
        self.status_code = status


class APITimeoutError(Exception):
    pass


class RateLimitError(_StatusError):
    def __init__(self):
        super().__init__(429, 'rate limited')


class AuthenticationError(_StatusError):
    def __init__(self):
        super().__init__(401, 'organization has been disabled')


class BadRequestError(_StatusError):
    def __init__(self):
        super().__init__(400, "{'code': 'invalid_image', 'error': 'Image has "
                              "437 total pixels (23x19), which is below the "
                              "minimum of 512 pixels.'}")


class _ScriptedClient:
    """Each entry in `script` is an exception (raised), a response, or a
    callable invoked with the call's kwargs whose return value (or raised
    exception) becomes this call's result. `requests` records the kwargs
    of every call, in order."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.requests = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls += 1
                outer.requests.append(kw)
                step = outer.script.pop(0)
                if callable(step):
                    step = step(**kw)
                if isinstance(step, BaseException):
                    raise step
                return step

        self.messages = _Messages()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(sms_media, '_sleep', lambda s: slept.append(s))
    monkeypatch.setattr(sms_media, '_model', lambda: 'grok-4.6')
    return slept


JPEG = b'\xff\xd8jpeg-bytes'


def test_ocr_keeps_a_decoded_jpeg_at_or_below_the_size_boundary():
    """A valid in-bounds photo must not lose detail to a needless re-encode."""
    from PIL import Image

    image = Image.effect_noise((768, 1024), 100).convert('RGB')
    original = __import__('io').BytesIO()
    image.save(original, format='JPEG', quality=100)
    original = original.getvalue()
    assert len(original) > 32_000

    prepared, content_type = sms_media._shrink_for_ocr(original, 'image/jpeg')

    assert prepared == original
    assert content_type == 'image/jpeg'


# ---------------------------------------------------------------------------
# 1. Typed outcomes
# ---------------------------------------------------------------------------

def test_complete_text_is_text():
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=_ScriptedClient([_Resp('Picture Day Oct 3')]))
    assert out.status == sms_media.STATUS_TEXT
    assert out.text == 'Picture Day Oct 3'
    assert out.attempts == 1
    assert out.complete and out.terminal
    assert out.text_or_none == 'Picture Day Oct 3'


def test_model_none_is_no_text_not_failure():
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=_ScriptedClient([_Resp('NONE')]))
    assert out.status == sms_media.STATUS_NO_TEXT
    assert out.complete
    assert out.text_or_none is None


def test_cut_off_reply_is_uncertain_but_keeps_the_partial_text():
    client = _ScriptedClient([
        _Resp('Monday: Picture Day\nTuesday: Ba', stop_reason='max_tokens'),
        APITimeoutError('t'), APITimeoutError('t')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_UNCERTAIN
    assert out.reason == 'truncated'
    assert not out.complete
    assert out.attempts == 3
    assert out.max_tokens == sms_media.MAX_OCR_TOKENS
    # The legacy adapter still hands the partial text on.
    assert out.text_or_none.startswith('Monday: Picture Day')


def test_cut_off_reply_is_re_read_at_the_bigger_cap():
    client = _ScriptedClient([
        _Resp('First event only', stop_reason='max_tokens'),
        _Resp('First event. Second event Oct 3.')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_TEXT
    assert out.text == 'First event. Second event Oct 3.'
    assert out.attempts == 2
    assert out.max_tokens == sms_media.MAX_OCR_TOKENS_RETRY
    assert client.requests[1]['max_tokens'] == sms_media.MAX_OCR_TOKENS_RETRY


def test_still_cut_off_after_escalation_is_uncertain_with_the_longer_text():
    client = _ScriptedClient([
        _Resp('A', stop_reason='max_tokens'),
        _Resp('A B C', stop_reason='max_tokens')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_UNCERTAIN
    assert out.reason == 'truncated'
    assert out.text == 'A B C'
    assert out.attempts == 2
    assert client.calls == 2, 'no third call once escalation is already spent'


def test_resumed_partial_starts_at_the_bigger_cap():
    client = _ScriptedClient([_Resp('Full text now')])
    sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=client,
        max_tokens=sms_media.MAX_OCR_TOKENS_RETRY)
    assert client.requests[0]['max_tokens'] == sms_media.MAX_OCR_TOKENS_RETRY


def test_truncated_transcription_must_stay_incomplete():
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg',
        client=_ScriptedClient([_Resp('First event only',
                                      stop_reason='max_tokens')]))
    assert 'First event' in out.text
    assert out.complete is False


def test_blank_reply_is_uncertain_not_no_text():
    out = sms_media.ocr_image_outcome(
        JPEG, 'image/jpeg', client=_ScriptedClient([_Resp('')]))
    assert out.status == sms_media.STATUS_UNCERTAIN
    assert out.reason == 'blank_reply'
    assert out.text_or_none is None


def test_unsupported_type_and_empty_bytes_are_skipped_not_no_text():
    assert sms_media.ocr_image_outcome(b'', 'image/jpeg').status == \
        sms_media.STATUS_SKIPPED
    out = sms_media.ocr_image_outcome(b'%PDF', 'application/pdf')
    assert out.status == sms_media.STATUS_SKIPPED
    assert out.reason == 'unsupported_type'
    assert out.terminal


# ---------------------------------------------------------------------------
# 2. Retry ownership
# ---------------------------------------------------------------------------

def test_transient_failure_retries_with_backoff_then_succeeds(_no_sleep):
    client = _ScriptedClient([APITimeoutError('Request timed out'),
                              RateLimitError(),
                              _Resp('Field trip Friday')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_TEXT
    assert out.attempts == 3
    assert client.calls == 3
    assert _no_sleep == [1.0, 3.0]
    assert len(out.log) == 2


def test_transient_failures_stop_at_the_budget(_no_sleep):
    client = _ScriptedClient([APITimeoutError('t'), APITimeoutError('t'),
                              APITimeoutError('t'), _Resp('never')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'transient_exhausted'
    assert out.retryable is True
    assert out.attempts == sms_media.MAX_ATTEMPTS == 3
    assert client.calls == 3, 'no fourth paid attempt'
    assert not out.terminal


def test_auth_error_is_not_retried_now_but_stays_retryable_later(_no_sleep):
    client = _ScriptedClient([AuthenticationError(), _Resp('never')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'auth_error'
    assert out.retryable is True
    assert client.calls == 1
    assert _no_sleep == []
    assert 'organization has been disabled' in out.log[0]


def test_provider_rejected_image_is_never_retried(_no_sleep):
    """xAI refuses a 23x19 signature logo with 400 invalid_image on every
    attempt. Asking again is pure waste, and it is NOT 'no text'."""
    client = _ScriptedClient([BadRequestError(), _Resp('never')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'provider_rejected'
    assert out.retryable is False
    assert out.terminal
    assert client.calls == 1
    assert out.text_or_none is None


def test_classify_error_buckets():
    assert sms_media.classify_error(APITimeoutError()) == sms_media.ERR_TRANSIENT
    assert sms_media.classify_error(RateLimitError()) == sms_media.ERR_TRANSIENT
    assert sms_media.classify_error(_StatusError(503)) == sms_media.ERR_TRANSIENT
    assert sms_media.classify_error(_StatusError(529)) == sms_media.ERR_TRANSIENT
    assert sms_media.classify_error(AuthenticationError()) == sms_media.ERR_AUTH
    assert sms_media.classify_error(_StatusError(403)) == sms_media.ERR_AUTH
    assert sms_media.classify_error(BadRequestError()) == sms_media.ERR_INVALID
    assert sms_media.classify_error(_StatusError(422)) == sms_media.ERR_INVALID
    assert sms_media.classify_error(ValueError('odd')) == sms_media.ERR_OTHER


def test_image_client_has_sdk_retries_off(monkeypatch):
    """The one place SDK retries are disabled, in the same change that
    installs the application policy. Everyone else keeps theirs."""
    seen = {}

    def fake_make_client(timeout=None, **kw):
        seen.update(kw, timeout=timeout)
        return _ScriptedClient([_Resp('x')])

    monkeypatch.setattr(llm_client, 'make_client', fake_make_client)
    sms_media.ocr_image_outcome(JPEG, 'image/jpeg')
    assert seen.get('max_retries') == 0
    assert seen.get('timeout') == 120.0, 'image timeout unchanged'


def test_make_client_forwards_max_retries(monkeypatch):
    """`max_retries` really reaches the SDK constructor on both vendors."""
    import anthropic
    built = {}

    class _Fake:
        def __init__(self, **kw):
            built.update(kw)
            self.messages = None

    monkeypatch.setattr(anthropic, 'Anthropic', _Fake)
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    llm_client.make_client(timeout=120.0, max_retries=0)
    assert built['max_retries'] == 0
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'k')
    built.clear()
    llm_client.make_client(timeout=120.0, max_retries=0)
    assert built['max_retries'] == 0


# ---------------------------------------------------------------------------
# 3. Per-job attempt budget
# ---------------------------------------------------------------------------

def test_spent_budget_never_touches_the_provider():
    client = _ScriptedClient([_Resp('never')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client,
                                      attempts_used=3)
    assert out.status == sms_media.STATUS_FAILED
    assert out.reason == 'budget_spent'
    assert out.retryable is True
    assert client.calls == 0


def test_resumed_job_only_spends_what_is_left(_no_sleep):
    client = _ScriptedClient([APITimeoutError('t'), APITimeoutError('t')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client,
                                      attempts_used=2)
    assert client.calls == 1, 'two were spent before the restart'
    assert out.attempts == 3


# ---------------------------------------------------------------------------
# 4. Legacy adapter is unchanged for its callers
# ---------------------------------------------------------------------------

def test_ocr_image_adapter_keeps_text_or_none_contract():
    assert sms_media.ocr_image(
        JPEG, 'image/jpeg', client=_ScriptedClient([_Resp(' hi ')])) == 'hi'
    assert sms_media.ocr_image(
        JPEG, 'image/jpeg', client=_ScriptedClient([_Resp('NONE')])) is None
    assert sms_media.ocr_image(
        JPEG, 'image/jpeg',
        client=_ScriptedClient([AuthenticationError()])) is None


def test_usage_log_gets_the_caller_label(monkeypatch):
    import claude_usage
    seen = []
    monkeypatch.setattr(claude_usage, 'log',
                        lambda resp, caller, model='', user_id=None:
                        seen.append(caller))
    sms_media.ocr_image_outcome(JPEG, 'image/jpeg',
                                client=_ScriptedClient([_Resp('x')]),
                                caller='gmail_image_ocr')
    sms_media.ocr_image(JPEG, 'image/jpeg', client=_ScriptedClient([_Resp('x')]))
    assert seen == ['gmail_image_ocr', 'sms_ocr']


# ---------------------------------------------------------------------------
# 4b. Spend telemetry for failed attempts (P2-A)
# ---------------------------------------------------------------------------

def test_failed_attempts_reach_spend_telemetry(monkeypatch, _no_sleep):
    import claude_usage
    seen = []
    monkeypatch.setattr(claude_usage, 'log_failure',
                        lambda exc, **kw: seen.append(kw))
    client = _ScriptedClient([APITimeoutError('t'), _Resp('School event')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_TEXT
    assert len(seen) == 1
    call = seen[0]
    assert call['attempt'] == 1
    assert call['source_kind'] == 'image'
    assert call['model'] == 'grok-4.6'
    assert call['provider'] == 'xai'
    assert isinstance(call['duration_ms'], int) and call['duration_ms'] >= 0


def test_exhausted_attempts_log_one_failure_each(monkeypatch, _no_sleep):
    import claude_usage
    seen = []
    monkeypatch.setattr(claude_usage, 'log_failure',
                        lambda exc, **kw: seen.append(kw))
    client = _ScriptedClient([APITimeoutError('t'), APITimeoutError('t'),
                              APITimeoutError('t')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_FAILED
    assert [c['attempt'] for c in seen] == [1, 2, 3]


def test_telemetry_write_failure_never_breaks_a_read(monkeypatch, _no_sleep):
    import claude_usage
    monkeypatch.setattr(claude_usage, 'log_failure',
                        lambda exc, **kw: (_ for _ in ()).throw(RuntimeError()))
    client = _ScriptedClient([APITimeoutError('t'), _Resp('fine')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client)
    assert out.status == sms_media.STATUS_TEXT
    assert out.text == 'fine'


def test_attempt_hook_failure_never_breaks_a_read(_no_sleep):
    def bad_hook(attempt_number, event, error_class=''):
        raise RuntimeError('hook is broken')
    client = _ScriptedClient([APITimeoutError('t'), _Resp('fine')])
    out = sms_media.ocr_image_outcome(JPEG, 'image/jpeg', client=client,
                                      on_attempt=bad_hook)
    assert out.status == sms_media.STATUS_TEXT
    assert out.text == 'fine'


# ---------------------------------------------------------------------------
# 5. Checkpointed Gmail image parts
# ---------------------------------------------------------------------------

def _real_gmail_client_class():
    path = Path(__file__).parents[1] / 'gmail_client.py'
    spec = importlib.util.spec_from_file_location('ocr_outcomes_real_gmail', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _context(tmp_path, owner='family-a'):
    path = tmp_path / 'resume.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=3600)
    claim = store.claim(owner, '2026-09-15T11:00:00-04:00', 'daily', 1,
                        'worker', input_manifest={'mailbox': owner},
                        pipeline_version='ocr-outcomes-test')
    assert claim.acquired
    return CheckpointContext(store, claim.build_id, claim.lease_token)


def _reopen(ctx):
    return CheckpointContext(
        Checkpoints(str(ctx.store.db_path), enabled=True, lease_seconds=3600),
        ctx.build_id, ctx.lease_token)


PART = {'mimeType': 'image/jpeg', 'filename': 'flyer.jpg',
        'body': {'data': 'ZGF0YQ==', 'size': 4}}
PAYLOAD = {'parts': [PART]}


def _client_with_reader(module, ctx, script):
    client = module.GmailClient.__new__(module.GmailClient)
    client._briefing_checkpoint_context = ctx
    client._inline_image_ocr_enabled = lambda: False
    client._pdf_picture_ocr_enabled = lambda: True
    scripted = _ScriptedClient(script)

    def outcome(raw, ctype, allow_vision=False, attempts_used=0, caller='',
                message_id='', on_attempt=None, max_tokens=None):
        return sms_media.ocr_image_outcome(raw, ctype, client=scripted,
                                           attempts_used=attempts_used,
                                           on_attempt=on_attempt,
                                           max_tokens=max_tokens)

    client._ocr_image_outcome = outcome
    return client, scripted


def test_checkpointed_failure_is_pending_not_empty(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(
        module, ctx, [APITimeoutError('t'), APITimeoutError('t'),
                      APITimeoutError('t')])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert text == ''
    assert complete is False, 'a failed read must not read as a blank picture'
    assert scripted.calls == 3


def test_restart_resumes_the_spent_budget_and_then_waits(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    # First run: two transient failures then the process dies (we model the
    # death by a reader that only ever fails; the checkpoint records 3).
    client, scripted = _client_with_reader(
        module, ctx, [APITimeoutError('t')] * 3 + [_Resp('never')])
    client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted.calls == 3
    # Restart of the SAME build: the budget is spent, so no provider call
    # and the part stays pending.
    client2, scripted2 = _client_with_reader(
        module, _reopen(ctx), [_Resp('never')])
    text, complete = client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert (text, complete) == ('', False)
    assert scripted2.calls == 0, 'a restart must not buy three more tries'


def test_partial_budget_carries_across_restart(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    # Script a reader that fails once and then RAISES an auth error, which
    # ends the loop with 2 attempts spent and the part still retryable.
    client, scripted = _client_with_reader(
        module, ctx, [APITimeoutError('t'), AuthenticationError()])
    client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted.calls == 2
    client2, scripted2 = _client_with_reader(
        module, _reopen(ctx), [APITimeoutError('t'), _Resp('never')])
    text, complete = client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted2.calls == 1, 'exactly the one attempt that was left'
    assert complete is False


def test_deliberate_recovery_after_cooldown_gets_a_fresh_budget(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(
        module, ctx, [APITimeoutError('t')] * 3)
    client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    # Age the failure past the cooldown.
    stage_prefix = 'gmail-extraction:m1:image:'
    import json, sqlite3
    with sqlite3.connect(ctx.store.db_path) as conn:
        rows = conn.execute(
            'SELECT stage_key, payload FROM briefing_checkpoints '
            'WHERE stage_key LIKE ?', (stage_prefix + '%',)).fetchall()
    assert len(rows) == 1
    saved = json.loads(rows[0][1])
    assert saved['status'] == 'failed' and saved['attempts'] == 3
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    saved['failed_at'] = old
    ctx2 = _reopen(ctx)
    client2, scripted2 = _client_with_reader(module, ctx2, [_Resp('Picnic Sept 20')])
    # Re-save through the store so the checksum stays valid.
    inputs = {
        'provider': 'gmail', 'message_id': 'm1', 'kind': 'image',
        'attachment_id': client2._attachment_part_id(PART, 0),
        'source_version': PART,
        'extractor_version': client2._IMAGE_OCR_EXTRACTOR_VERSION,
    }
    ctx2.save(rows[0][0], inputs, saved)
    text, complete = client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted2.calls == 1
    assert complete is True
    assert 'Picnic Sept 20' in text


def test_provider_rejected_part_is_terminal_and_not_no_text(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(module, ctx, [BadRequestError()])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert (text, complete) == ('', True), 'the build must not wait on it'
    import json, sqlite3
    with sqlite3.connect(ctx.store.db_path) as conn:
        payload = conn.execute(
            'SELECT payload FROM briefing_checkpoints WHERE stage_key LIKE ?',
            ('gmail-extraction:m1:image:%',)).fetchone()[0]
    saved = json.loads(payload)
    assert saved['status'] == 'unreadable'
    assert saved['status'] != 'empty', 'a rejected request is not a blank flyer'
    # Same build again: no second paid call.
    client2, scripted2 = _client_with_reader(module, _reopen(ctx), [_Resp('x')])
    client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted2.calls == 0


def test_complete_text_is_reused_within_the_build(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(module, ctx, [_Resp('Bake sale Oct 1')])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert complete and text == '[flyer.jpg]\nBake sale Oct 1'
    client2, scripted2 = _client_with_reader(module, _reopen(ctx), [_Resp('x')])
    assert client2._extract_image_parts_checkpointed(PAYLOAD, 'm1') == (
        '[flyer.jpg]\nBake sale Oct 1', True)
    assert scripted2.calls == 0


def test_truncated_read_stays_pending_and_keeps_its_text(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(
        module, ctx,
        [_Resp('Week 1: Mon Sep 14 Picture Day', 'max_tokens'),
         _Resp('Week 1: Mon Sep 14 Picture Day', 'max_tokens')])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert 'Picture Day' in text
    assert complete is False
    import json, sqlite3
    with sqlite3.connect(ctx.store.db_path) as conn:
        payload = conn.execute(
            'SELECT payload FROM briefing_checkpoints WHERE stage_key LIKE ?',
            ('gmail-extraction:m1:image:%',)).fetchone()[0]
    saved = json.loads(payload)
    assert saved['status'] == 'partial'
    assert saved['attempts'] == 2

    # Resume: budget remains (2 of 3 spent), so it reads once more at the
    # bigger cap, without wasting the attempt re-truncating at 1500.
    client2, scripted2 = _client_with_reader(
        module, _reopen(ctx),
        [_Resp('Week 1: Mon Sep 14 Picture Day. Week 2: full flyer text.')])
    text2, complete2 = client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted2.calls == 1
    assert scripted2.requests[0]['max_tokens'] == sms_media.MAX_OCR_TOKENS_RETRY
    assert complete2 is True
    assert 'full flyer text' in text2
    with sqlite3.connect(ctx.store.db_path) as conn:
        payload2 = conn.execute(
            'SELECT payload FROM briefing_checkpoints WHERE stage_key LIKE ?',
            ('gmail-extraction:m1:image:%',)).fetchone()[0]
    assert json.loads(payload2)['status'] == 'completed'


def test_spent_partial_keeps_its_text_while_waiting_for_recovery(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    # Fresh job: truncated at the small cap, escalated to the bigger cap,
    # still cut off there -> partial, 2 of 3 attempts spent.
    client, scripted = _client_with_reader(
        module, ctx,
        [_Resp('First event', 'max_tokens'),
         _Resp('First event', 'max_tokens')])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert complete is False
    assert 'First event' in text

    # Resume: one attempt left, read at the bigger cap, still cut off ->
    # the budget is now fully spent.
    client2, scripted2 = _client_with_reader(
        module, _reopen(ctx), [_Resp('First event', 'max_tokens')])
    text2, complete2 = client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert complete2 is False
    assert 'First event' in text2

    # Second resume: budget spent and no recovery due yet -> no provider
    # call, and the partial text from the store is still what renders.
    client3, scripted3 = _client_with_reader(
        module, _reopen(ctx), [_Resp('never')])
    text3, complete3 = client3._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted3.calls == 0
    assert complete3 is False
    assert 'First event' in text3


def test_kill_during_retry_does_not_reset_attempt_budget(tmp_path, monkeypatch):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)
    client, scripted = _client_with_reader(module, ctx, [APITimeoutError('t')])
    monkeypatch.setattr(sms_media, '_sleep',
                        lambda s: (_ for _ in ()).throw(SystemExit()))
    with pytest.raises(SystemExit):
        client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted.calls == 1
    import json, sqlite3
    with sqlite3.connect(ctx.store.db_path) as conn:
        row = conn.execute(
            'SELECT payload FROM briefing_checkpoints WHERE stage_key LIKE ?',
            ('gmail-extraction:m1:image:%',)).fetchone()
    assert json.loads(row[0])['attempts'] == 1

    # Restore the no-op sleep (do not undo the autouse `_model` stub) and
    # model the restarted process: only what is left of the budget spends.
    monkeypatch.setattr(sms_media, '_sleep', lambda s: None)
    client2, scripted2 = _client_with_reader(
        module, _reopen(ctx), [APITimeoutError('t')] * 3)
    client2._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted.calls + scripted2.calls <= sms_media.MAX_ATTEMPTS


def test_reservation_is_on_disk_before_the_provider_is_called(tmp_path):
    module = _real_gmail_client_class()
    ctx = _context(tmp_path)

    def _check_reservation_then_fail(**kw):
        import json, sqlite3
        with sqlite3.connect(ctx.store.db_path) as conn:
            row = conn.execute(
                'SELECT payload FROM briefing_checkpoints '
                'WHERE stage_key LIKE ?',
                ('gmail-extraction:m1:image:%',)).fetchone()
        assert row is not None, 'the reservation must be on disk before the call'
        saved = json.loads(row[0])
        assert saved['attempts'] == 1
        assert saved['outcome'] == 'in_flight'
        raise APITimeoutError('t')

    client, scripted = _client_with_reader(
        module, ctx, [_check_reservation_then_fail, _Resp('School event')])
    text, complete = client._extract_image_parts_checkpointed(PAYLOAD, 'm1')
    assert scripted.calls == 2
    assert complete is True
    assert 'School event' in text


# ---------------------------------------------------------------------------
# 6. Non-checkpointed scan (today's prod default)
# ---------------------------------------------------------------------------

def test_plain_scan_logs_failure_and_raises_only_when_asked(capsys):
    module = _real_gmail_client_class()
    client = module.GmailClient.__new__(module.GmailClient)
    client._briefing_checkpoint_context = None
    client._inline_image_ocr_enabled = lambda: False
    client._pdf_picture_ocr_enabled = lambda: True
    scripted = _ScriptedClient([APITimeoutError('t')] * 3 + [BadRequestError()])
    client._ocr_image_outcome = (
        lambda raw, ctype, allow_vision=False, attempts_used=0, caller='',
        message_id='', on_attempt=None, max_tokens=None:
        sms_media.ocr_image_outcome(raw, ctype, client=scripted,
                                    attempts_used=attempts_used))
    assert client._extract_image_attachments(PAYLOAD, 'm1') == ''
    out = capsys.readouterr().out
    assert 'image read FAILED' in out
    assert 'retryable=True' in out
    with pytest.raises(module.ImageReadFailed):
        scripted.script = [APITimeoutError('t')] * 3
        client._extract_image_attachments(PAYLOAD, 'm1', _raise_errors=True)
    # A permanent rejection is not raised: nothing later can fix it.
    scripted.script = [BadRequestError()]
    assert client._extract_image_attachments(PAYLOAD, 'm1', _raise_errors=True) == ''
