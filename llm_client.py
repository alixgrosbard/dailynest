"""Digest 2.0 model client. Default stays Anthropic (byte-identical).

ONESHOT_XAI_ENABLED (default OFF): the 2.0 engine talks to Grok through
the Anthropic SDK pointed at xAI. The old 1.0 parser / scanner / judge
are NOT wired here — one brain to test, not twenty.

Read at call time. Rollback = unset. SUNSET: retire when 2.0+Grok is
the only path, or when Anthropic is restored and the founder picks a
winner — delete the flag and the losing branch.

THE CHECKER IS A DIFFERENT VENDOR FROM THE WRITER. Always. A model
that grades its own letter hid real kid rows, so the writer's vendor is
never the checker's vendor. Grok writes; ChatGPT reads it back
(CHECK_VENDOR, 2026-08-26 — the Anthropic organisation was disabled, so
for two days nothing read anything at all).
"""

from __future__ import annotations

import json
import os

DEFAULT_GROK_MODEL = 'grok-4.6'
DEFAULT_CHECK_OPENAI_MODEL = 'gpt-5.6-sol'
# Anthropic SDK appends /v1/messages. Official xAI Anthropic-compat
# examples use https://api.x.ai (no /v1). Override if a ping 404s.
DEFAULT_XAI_ANTHROPIC_BASE_URL = 'https://api.x.ai'

_CLAUDE_TO_GROK = {
    'claude-sonnet-4-6': DEFAULT_GROK_MODEL,
    'claude-sonnet-4-5': DEFAULT_GROK_MODEL,
    'claude-sonnet-4-20250514': DEFAULT_GROK_MODEL,
    'claude-opus-4-7': DEFAULT_GROK_MODEL,
    'claude-opus-4-6': DEFAULT_GROK_MODEL,
    'claude-haiku-4-5-20251001': DEFAULT_GROK_MODEL,
}


def _truthy(raw):
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def oneshot_xai_enabled():
    """Call-time read. Default OFF = every 2.0 call still hits Anthropic."""
    return _truthy(os.environ.get('ONESHOT_XAI_ENABLED'))


def anthropic_base_url():
    raw = (os.environ.get('XAI_ANTHROPIC_BASE_URL') or '').strip()
    return raw or DEFAULT_XAI_ANTHROPIC_BASE_URL


def grok_model_name():
    raw = (os.environ.get('ONESHOT_XAI_MODEL') or '').strip()
    return raw or DEFAULT_GROK_MODEL


def resolve_model(model):
    """Identity when the xAI switch is off. Maps Claude names to Grok when on.

    An already-Grok name is left alone. Unknown Claude names still map to
    grok-4.6 so a forgotten hardcoded snapshot cannot silently keep
    calling a dead Anthropic org.
    """
    name = (model or '').strip() or 'claude-sonnet-4-6'
    if not oneshot_xai_enabled():
        return name
    lower = name.lower()
    if lower.startswith('grok-'):
        return name
    mapped = _CLAUDE_TO_GROK.get(lower)
    if mapped:
        return mapped
    if lower.startswith('claude-'):
        return grok_model_name()
    return grok_model_name()


def is_grok_model(model):
    return (model or '').strip().lower().startswith('grok-')


# Image-OCR reasoning-effort experiment (AI-cost plan, Step E). Explicit
# low/medium/high Grok OCR uses xAI's native Responses API; this env var only
# touches `sms_media.ocr_image_outcome`, never the writer's reasoning. The
# legacy Anthropic-shaped route remains only for unsupported media formats and
# budget experiments, where native effort cannot be claimed as applied.
IMAGE_REASONING_EFFORT_ENV = 'IMAGE_OCR_REASONING_EFFORT'
_IMAGE_REASONING_LEVELS = ('low', 'medium', 'high')


def image_reasoning_effort():
    """Read-at-call-time env parse. Never raises.

    Accepts `low` / `medium` / `high` (case-insensitive, whitespace
    trimmed) or `budget:<int>` (an Anthropic-shaped thinking-token budget,
    for probing the ONLY control xAI's own docs actually confirm on this
    endpoint). Everything else — unset, blank, the literal `default`, or
    garbage — returns None, which every caller reads as "ask the provider
    for nothing; whatever effort it defaults to is what we get".
    """
    try:
        raw = (os.environ.get(IMAGE_REASONING_EFFORT_ENV) or '').strip().lower()
    except Exception:
        return None
    if not raw or raw == 'default':
        return None
    if raw in _IMAGE_REASONING_LEVELS:
        return raw
    if raw.startswith('budget:'):
        tail = raw[len('budget:'):].strip()
        try:
            n = int(tail)
        except (TypeError, ValueError):
            return None
        return f'budget:{n}'
    return None


def image_reasoning_scope():
    """/admin/flags reporting helper. 'default' when nothing is asked for,
    else the family of control in use. Never echoes the raw budget number
    (that would leak an env value straight into a read-only status page)."""
    effort = image_reasoning_effort()
    if effort is None:
        return 'default'
    if effort.startswith('budget:'):
        return 'budget'
    return effort


def reasoning_kwargs(effort, model):
    """`messages.create` kwargs that ask the vendor for `effort`, or `{}`.

    `{}` — a no-op merge, so a caller that always does
    `request.update(reasoning_kwargs(...))` stays byte-identical to today
    when nothing is asked for — for: `effort` unset/blank/'default';
    `ONESHOT_XAI_ENABLED` off (this is a Grok-only experiment; the Claude
    paths this codebase still uses for the writer, checker, scanner and
    parser are never touched by it); or `model` resolving to a non-Grok
    name (so a stray env value can never leak a `reasoning_effort` or
    `thinking` field onto an Anthropic call, which would 400).

    `low|medium|high` maps to `extra_body={'reasoning_effort': effort}` only
    for the retained legacy media fallback. Native JPEG/PNG OCR bypasses this
    helper and uses the documented Responses `reasoning` field. `budget:<N>`
    maps to the Anthropic-shaped
    `thinking` control instead, clamped to a 1,024-token floor (the SDK's
    own minimum) so a tiny requested budget cannot silently become an
    invalid request.
    """
    if not effort or effort == 'default':
        return {}
    if not oneshot_xai_enabled():
        return {}
    if not is_grok_model(resolve_model(model)):
        return {}
    if effort in _IMAGE_REASONING_LEVELS:
        return {'extra_body': {'reasoning_effort': effort}}
    if effort.startswith('budget:'):
        try:
            n = int(effort.split(':', 1)[1])
        except (TypeError, ValueError):
            n = 1024
        return {'thinking': {'type': 'enabled', 'budget_tokens': max(1024, n)}}
    return {}


def _usage_get(obj, name):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def usage_summary(resp):
    """One vendor-agnostic reading of `resp.usage`. Never raises.

    `reasoning_tokens` is read from `usage.output_tokens_details
    .reasoning_tokens` first, then `usage.reasoning_tokens`, else None —
    None means "the provider did not report this field", never 0, so the
    bench can tell "reported zero reasoning" apart from "reports nothing
    at all here" (the answer to whether a lower effort was actually
    applied depends on which of those two is true). `raw` is the whole
    usage object, JSON-safe, for a report that wants to see everything a
    caller did not think to ask for by name.
    """
    out = {'input_tokens': None, 'output_tokens': None,
           'cache_read_input_tokens': None, 'reasoning_tokens': None,
           'billed_usd': None, 'input_includes_cache': None,
           'reasoning_effort_applied': None, 'transport': None, 'raw': None}
    try:
        usage = getattr(resp, 'usage', None)
        out['input_includes_cache'] = getattr(
            resp, 'input_includes_cache', False)
        out['reasoning_effort_applied'] = getattr(
            resp, 'reasoning_effort_applied', None)
        out['transport'] = getattr(resp, 'transport', None)
        if usage is None:
            return out
        out['input_tokens'] = _usage_get(usage, 'input_tokens')
        out['output_tokens'] = _usage_get(usage, 'output_tokens')
        out['cache_read_input_tokens'] = _usage_get(
            usage, 'cache_read_input_tokens')
        if out['cache_read_input_tokens'] is None:
            input_details = _usage_get(usage, 'input_tokens_details')
            out['cache_read_input_tokens'] = _usage_get(
                input_details, 'cached_tokens')
        details = _usage_get(usage, 'output_tokens_details')
        reasoning = (_usage_get(details, 'reasoning_tokens')
                    if details is not None else None)
        if reasoning is None:
            reasoning = _usage_get(usage, 'reasoning_tokens')
        out['reasoning_tokens'] = reasoning
        ticks = _usage_get(usage, 'cost_in_usd_ticks')
        if ticks is not None:
            try:
                out['billed_usd'] = float(ticks) / 1e10
            except (TypeError, ValueError):
                pass
        if out['billed_usd'] is None:
            cost = _usage_get(usage, 'cost_usd')
            if cost is not None:
                try:
                    out['billed_usd'] = float(cost)
                except (TypeError, ValueError):
                    pass

        raw = None
        dump = getattr(usage, 'model_dump', None)
        if callable(dump):
            raw = dump()
        elif isinstance(usage, dict):
            raw = dict(usage)
        else:
            raw = {k: v for k, v in vars(usage).items()
                  if not str(k).startswith('_')}
        try:
            raw = json.loads(json.dumps(raw, default=str))
        except Exception:
            raw = None
        out['raw'] = raw
    except Exception:
        pass
    return out


def thinking_chars(resp) -> int:
    """Total length of every `thinking`-block's `.thinking` text in
    `resp.content`. 0 when there is none. Never raises — a malformed or
    missing content list is the same as "no thinking shown"."""
    total = 0
    try:
        for block in (getattr(resp, 'content', None) or []):
            btype = getattr(block, 'type', None)
            if btype is None and isinstance(block, dict):
                btype = block.get('type')
            if btype != 'thinking':
                continue
            text = getattr(block, 'thinking', None)
            if text is None and isinstance(block, dict):
                text = block.get('thinking')
            if isinstance(text, str):
                total += len(text)
    except Exception:
        return total
    return total


class _Messages:
    """Remap model + drop temperature Grok rejects, then pass through."""

    def __init__(self, inner):
        self._inner = inner

    def create(self, **kw):
        kw = dict(kw)
        kw['model'] = resolve_model(kw.get('model'))
        if is_grok_model(kw['model']):
            kw.pop('temperature', None)
        try:
            return self._inner.messages.create(**kw)
        except Exception as e:
            msg = str(e).lower()
            if 'temperature' in kw and 'temperature' in msg:
                kw.pop('temperature', None)
                return self._inner.messages.create(**kw)
            raise


class _RemapClient:
    """Thin stand-in for anthropic.Anthropic. Only 2.0 uses this."""

    def __init__(self, inner):
        self._inner = inner
        self.messages = _Messages(inner)

    def __getattr__(self, name):
        return getattr(self._inner, name)


DEFAULT_XAI_RESPONSES_BASE_URL = 'https://api.x.ai/v1'


def image_responses_transport(effort, model):
    """Whether this explicit Grok OCR experiment uses xAI's native API."""
    return (oneshot_xai_enabled() and effort in _IMAGE_REASONING_LEVELS
            and is_grok_model(resolve_model(model)))


class _ResponseTextBlock:
    type = 'text'

    def __init__(self, text):
        self.text = text


class _ImageResponsesReply:
    """The small Anthropic-shaped surface the OCR caller already consumes."""

    def __init__(self, raw):
        self.raw = raw
        self.model = _usage_get(raw, 'model')
        self.usage = _usage_get(raw, 'usage')
        self.input_includes_cache = True
        self.transport = 'xai_responses'
        self.reasoning_effort_applied = _usage_get(
            _usage_get(raw, 'reasoning'), 'effort')
        self.content = []
        self.failure_reason = ''
        status = str(_usage_get(raw, 'status') or '')
        incomplete = _usage_get(raw, 'incomplete_details')
        incomplete_reason = str(_usage_get(incomplete, 'reason') or '')
        if status == 'incomplete' and incomplete_reason in (
                'max_output_tokens', 'max_tokens'):
            self.stop_reason = 'max_tokens'
        elif status == 'incomplete':
            self.stop_reason = 'incomplete'
            self.failure_reason = incomplete_reason or 'incomplete'
        elif status == 'completed':
            self.stop_reason = 'end_turn'
        else:
            self.stop_reason = status or 'unknown'
            self.failure_reason = status or 'unknown_status'

        for item in (_usage_get(raw, 'output') or []):
            for part in (_usage_get(item, 'content') or []):
                kind = _usage_get(part, 'type')
                if kind == 'output_text':
                    text = _usage_get(part, 'text')
                    if isinstance(text, str):
                        self.content.append(_ResponseTextBlock(text))
                elif kind == 'refusal':
                    self.stop_reason = 'refusal'
                    self.failure_reason = 'refusal'


class _ImageResponsesMessages:
    def __init__(self, inner, effort):
        self._inner = inner
        self._effort = effort

    @staticmethod
    def _input(messages):
        translated = []
        for message in messages or []:
            content = []
            for block in message.get('content', []):
                if block.get('type') == 'text':
                    content.append({'type': 'input_text',
                                    'text': block.get('text', '')})
                elif block.get('type') == 'image':
                    source = block.get('source') or {}
                    content.append({
                        'type': 'input_image',
                        'image_url': 'data:{media};base64,{data}'.format(
                            media=source.get('media_type', ''),
                            data=source.get('data', '')),
                        'detail': 'high',
                    })
            translated.append({'role': message.get('role', 'user'),
                               'content': content})
        return translated

    def create(self, **kwargs):
        response = self._inner.responses.create(
            model=resolve_model(kwargs.get('model')),
            input=self._input(kwargs.get('messages')),
            max_output_tokens=kwargs.get('max_tokens'),
            reasoning={'effort': self._effort},
            store=False,
        )
        return _ImageResponsesReply(response)


class _ImageResponsesClient:
    """OCR-only Messages facade backed by xAI's documented Responses API."""

    native_image_responses = True

    def __init__(self, inner, effort):
        self._inner = inner
        self.messages = _ImageResponsesMessages(inner, effort)


def make_image_client(effort, model, timeout=120.0, api_key=None, **kwargs):
    """Return native xAI Responses only for explicit Grok OCR efforts.

    Unset/default and unsupported budget experiments keep the existing
    Anthropic-shaped client untouched, including their serialized requests.
    """
    if not image_responses_transport(effort, model):
        return make_client(timeout=timeout, api_key=api_key, **kwargs)
    import openai
    key = (api_key or os.environ.get('XAI_API_KEY') or '').strip()
    if not key:
        raise RuntimeError('explicit Grok image effort needs XAI_API_KEY')
    native_kwargs = dict(kwargs)
    native_kwargs.update({
        'api_key': key,
        'base_url': DEFAULT_XAI_RESPONSES_BASE_URL,
        'timeout': timeout,
        'max_retries': 0,
    })
    return _ImageResponsesClient(openai.OpenAI(**native_kwargs), effort)


def _writer_native_request(kwargs):
    headers = kwargs.get('extra_headers') or {}
    key = headers.get('x-grok-conv-id')
    system = kwargs.get('system')
    return (isinstance(key, str) and key.startswith('dn-writer-')
            and isinstance(system, str) and bool(system.strip()))


def _writer_input(system, messages):
    out = [{'role': 'system', 'content': [
        {'type': 'input_text', 'text': system}]}]
    for message in messages or []:
        content = message.get('content', '')
        if isinstance(content, list):
            parts = []
            for block in content:
                kind = _usage_get(block, 'type')
                text = _usage_get(block, 'text')
                if kind in ('text', 'input_text') and isinstance(text, str):
                    parts.append({'type': 'input_text', 'text': text})
                else:
                    raise ValueError('unsupported writer content block')
        else:
            parts = [{'type': 'input_text', 'text': str(content)}]
        out.append({'role': message.get('role', 'user'), 'content': parts})
    return out


class _WriterMessages:
    def __init__(self, legacy, timeout, api_key):
        self._legacy = legacy
        self._timeout = timeout
        self._api_key = api_key
        self._native = None

    def create(self, **kwargs):
        if not _writer_native_request(kwargs):
            return self._legacy.messages.create(**kwargs)
        if self._native is None:
            import openai
            key = (self._api_key or os.environ.get('XAI_API_KEY') or '').strip()
            if not key:
                raise RuntimeError('split Grok writer needs XAI_API_KEY')
            self._native = openai.OpenAI(
                api_key=key, base_url=DEFAULT_XAI_RESPONSES_BASE_URL,
                timeout=self._timeout, max_retries=0)
        response = self._native.responses.create(
            model=resolve_model(kwargs.get('model')),
            input=_writer_input(kwargs['system'], kwargs.get('messages')),
            max_output_tokens=kwargs.get('max_tokens'),
            prompt_cache_key=kwargs['extra_headers']['x-grok-conv-id'],
            store=False,
        )
        reply = _ImageResponsesReply(response)
        # A writer must never parse a partial/refused native reply as a
        # complete letter. Raise through the established caller error path.
        if reply.failure_reason or reply.stop_reason == 'max_tokens':
            raise RuntimeError('native writer response incomplete: ' +
                               (reply.failure_reason or 'max_tokens'))
        return reply


class _WriterClient:
    def __init__(self, legacy, timeout, api_key):
        self._inner = legacy
        self.messages = _WriterMessages(legacy, timeout, api_key)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def make_writer_client(model, timeout=180.0, api_key=None, **kwargs):
    """Writer client whose marked split Grok calls use Responses caching."""
    legacy_kwargs = {'timeout': timeout}
    if api_key:
        legacy_kwargs['api_key'] = api_key
    legacy_kwargs.update(kwargs)
    legacy = make_client(**legacy_kwargs)
    if not (oneshot_xai_enabled() and is_grok_model(resolve_model(model))):
        return legacy
    return _WriterClient(legacy, timeout, api_key)


# A vendor swap changes how long a call takes, and every timeout in this
# codebase was tuned against Anthropic. On 2026-08-30 the parser moved onto
# Grok keeping its 120s ceiling and started timing out on the big inbox
# prompt: 8 batches and 53 emails dropped in one day, logged at level INFO
# so nothing surfaced it. A slower vendor needs a longer rope.
DEFAULT_XAI_TIMEOUT = 300.0


def client_timeout(default=120.0):
    """The timeout to use for the vendor that is actually active.

    Anthropic (switch off) keeps whatever the caller tuned. Grok gets
    XAI_TIMEOUT_SECONDS, default 300s. Read at call time; a junk value
    falls back to the default rather than raising into a model call.
    """
    if not oneshot_xai_enabled():
        return default
    raw = (os.environ.get('XAI_TIMEOUT_SECONDS') or '').strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    return max(float(default or 0), DEFAULT_XAI_TIMEOUT)


def is_timeout_error(exc) -> bool:
    """Is this the SDK's request-timeout, whichever vendor raised it?

    Matched by class NAME plus the message, not by importing
    anthropic.APITimeoutError, so the OpenAI checker path and any future
    vendor answer the same question through one predicate.
    """
    if exc is None:
        return False
    name = type(exc).__name__.lower()
    if 'timeout' in name:
        return True
    return 'timed out' in str(exc).lower()


def make_client(timeout=120.0, api_key=None, **kwargs):
    """Return an Anthropic-shaped client. OFF = stock Anthropic().

    ON requires XAI_API_KEY. Never silently falls back to the disabled
    Anthropic org — that would look like "Grok is on" while still dying.
    """
    import anthropic
    if oneshot_xai_enabled():
        key = (api_key or os.environ.get('XAI_API_KEY') or '').strip()
        if not key:
            raise RuntimeError(
                'ONESHOT_XAI_ENABLED is on but XAI_API_KEY is missing')
        inner = anthropic.Anthropic(
            api_key=key,
            base_url=anthropic_base_url(),
            timeout=timeout,
            **kwargs)
        return _RemapClient(inner)
    kw = {'timeout': timeout}
    if api_key:
        kw['api_key'] = api_key
    kw.update(kwargs)
    return anthropic.Anthropic(**kw)


def response_text(resp) -> str:
    """Every text block of a model reply, thinking blocks skipped.

    THE VENDOR OUTAGE OF 2026-08-30 ENDED TWICE. The first fix moved the
    live path off the disabled Anthropic org onto Grok; the parser then
    kept dropping every batch, now on
    `AttributeError: 'ThinkingBlock' object has no attribute 'text'`,
    because `content[0].text` assumes the first block is prose. Grok (and
    Sonnet 5) lead with a thinking block, so a vendor swap silently turns
    that idiom into a hard failure — the same hole that killed the first
    Jordan 2.0 shadow and was then fixed twice by copy-paste
    (`oneshot_digest._response_text`, an inline loop in `sms_media`)
    instead of once, which is why the parser never got it.

    One helper, imported by name, so a third vendor cannot reopen this per
    call site. Returns '' rather than raising: a caller that gets no text
    takes its own empty-response branch, which is a recoverable skip,
    where an AttributeError is a dropped batch nobody re-reads."""
    parts = []
    for block in (getattr(resp, 'content', None) or []):
        btype = getattr(block, 'type', None) or ''
        if btype in ('thinking', 'redacted_thinking'):
            continue
        text = getattr(block, 'text', None)
        if isinstance(text, str) and text:
            parts.append(text)
    return ''.join(parts)


def active_vendor_key_present() -> bool:
    """True when the vendor that make_client would actually use has a key.

    Callers used to gate on `os.environ['ANTHROPIC_API_KEY']` and then
    pass that key in explicitly. Under the xAI switch that is wrong in
    both directions: it hands an Anthropic key to api.x.ai, and it
    reports "no AI available" when only XAI_API_KEY is set. Every
    live-path caller asks this instead, then calls make_client() with no
    api_key and lets the switch decide. Same fail-open contract: no key
    -> the caller skips its model call and its default answer stands."""
    if oneshot_xai_enabled():
        return bool((os.environ.get('XAI_API_KEY') or '').strip())
    return bool((os.environ.get('ANTHROPIC_API_KEY') or '').strip())


def writer_vendor():
    """Who writes the letter: 'xai' when Grok is on, else 'anthropic'."""
    return 'xai' if oneshot_xai_enabled() else 'anthropic'


def check_openai_model():
    raw = (os.environ.get('CHECK_OPENAI_MODEL') or '').strip()
    return raw or DEFAULT_CHECK_OPENAI_MODEL


def check_vendor():
    """Who reads the letter back: 'openai' | 'anthropic' | 'off'.

    CHECK_VENDOR wins when set. Unset means ChatGPT whenever an OpenAI
    key exists, and Claude otherwise, because the checker must come from
    a different house than the writer.
    """
    raw = (os.environ.get('CHECK_VENDOR') or '').strip().lower()
    if raw in ('openai', 'chatgpt', 'gpt'):
        return 'openai'
    if raw in ('anthropic', 'claude'):
        return 'anthropic'
    if raw in ('off', 'none', 'no', '0', 'false'):
        return 'off'
    if (os.environ.get('OPENAI_API_KEY') or '').strip():
        return 'openai'
    return 'anthropic'


def check_vendor_is_writer_vendor():
    """True when the checker would be grading its own house's letter.

    Only an explicit CHECK_VENDOR can get here — the default picker
    avoids it. Callers log it; nothing silently disables the check,
    because a same-vendor read still beats no read.
    """
    vendor = check_vendor()
    if vendor == 'off':
        return False
    return vendor == writer_vendor()


_PLAIN_CHECK_ERRORS = (
    ('insufficient_quota',
     'the ChatGPT account has no credit — add billing to the OpenAI '
     'account and the second reader starts working'),
    ('exceeded your current quota',
     'the ChatGPT account has no credit — add billing to the OpenAI '
     'account and the second reader starts working'),
    ('billing_not_active',
     'the ChatGPT account has no billing set up yet'),
    ('organization has been disabled',
     'the Claude account is switched off'),
    ('invalid_api_key',
     'the key for the checker was rejected'),
    ('incorrect api key',
     'the key for the checker was rejected'),
    ('model_not_found',
     'the checker was pointed at a model this account cannot use'),
    ('does not exist or you do not have access',
     'the checker was pointed at a model this account cannot use'),
    ('rate limit',
     'the checker got rate-limited and gave up'),
)


def plain_check_error(exc):
    """One human sentence for why nobody read the letter.

    The founder needs "the ChatGPT account has no credit" to read as a
    billing errand, not a stack trace she cannot act on. Unknown errors
    pass through unchanged — inventing a friendly label for something we
    do not recognise would be worse than the raw text.
    """
    raw = str(exc or '').strip()
    low = raw.lower()
    for needle, plain in _PLAIN_CHECK_ERRORS:
        if needle in low:
            # No raw tail: this string is read in an email, and half a
            # truncated JSON error at the end of it helps nobody. The
            # caller still logs the raw text next to it.
            return plain
    return raw[:300]


def _is_reasoning_model(model):
    """gpt-5 (Sol included) and the o-series think before they answer."""
    name = (model or '').strip().lower()
    return (name.startswith('gpt-5') or name.startswith('o1')
            or name.startswith('o3') or name.startswith('o4'))


def _flatten_content(content):
    """Anthropic content (str or list of blocks) → one plain string."""
    if isinstance(content, str):
        return content
    parts = []
    for block in (content or []):
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            text = block.get('text')
            if isinstance(text, str) and text:
                parts.append(text)
    return '\n'.join(parts)


class _TextBlock:
    type = 'text'

    def __init__(self, text):
        self.text = text or ''


class _Usage:
    def __init__(self, input_tokens=0, output_tokens=0,
                 cached_tokens=0, reasoning_tokens=0):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        # Spelled the way claude_usage.usage_fields already reads them,
        # so the spend ledger sees OpenAI's cache hits and reasoning
        # spend instead of only the two headline counts.
        self.cached_tokens = cached_tokens
        self.reasoning_tokens = reasoning_tokens


class _OpenAIReply:
    """OpenAI chat completion wearing an Anthropic response's clothes.

    `_response_text` walks `.content` blocks; `claude_usage.log` reads
    `.usage.input_tokens` / `.output_tokens`. Both keep working.
    """

    def __init__(self, resp, model):
        text = ''
        try:
            text = (resp.choices[0].message.content or '')
        except Exception:
            text = ''
        self.content = [_TextBlock(text)]
        self.model = getattr(resp, 'model', None) or model
        usage = getattr(resp, 'usage', None)
        details_in = getattr(usage, 'prompt_tokens_details', None)
        details_out = getattr(usage, 'completion_tokens_details', None)
        self.usage = _Usage(
            getattr(usage, 'prompt_tokens', 0) or 0,
            getattr(usage, 'completion_tokens', 0) or 0,
            getattr(details_in, 'cached_tokens', 0) or 0,
            getattr(details_out, 'reasoning_tokens', 0) or 0)
        self.stop_reason = None
        self._raw = resp


class _OpenAIMessages:
    """`.messages.create(...)` in Anthropic's shape, over OpenAI's SDK.

    Differences that actually bite, all handled by retry rather than a
    model-name list that goes stale: gpt-5 reasoning models want
    `max_completion_tokens` instead of `max_tokens`, and several reject
    `temperature` outright.
    """

    _ANTHROPIC_ONLY = ('stop_sequences', 'top_k', 'metadata', 'system',
                       'thinking', 'tools', 'tool_choice')
    # Reasoning tokens are spent out of the same budget as the reply, so
    # a 1,024-token cap can come back empty with the whole allowance
    # burnt on thinking. Same trap Sonnet 5 set on Jordan.
    _REASONING_FLOOR = 8000

    def __init__(self, inner, default_model):
        self._inner = inner
        self._default_model = default_model

    def _model(self, model):
        name = (model or '').strip()
        lower = name.lower()
        if not name or lower.startswith('claude-') or lower.startswith('grok-'):
            return self._default_model
        return name

    def create(self, **kw):
        kw = dict(kw)
        chat = []
        system = kw.pop('system', None)
        if system:
            chat.append({'role': 'system',
                         'content': _flatten_content(system)})
        for msg in (kw.pop('messages', None) or []):
            chat.append({'role': (msg.get('role') or 'user'),
                         'content': _flatten_content(msg.get('content'))})
        model = self._model(kw.pop('model', None))
        reasoning = _is_reasoning_model(model)
        args = {'model': model, 'messages': chat}
        max_tokens = kw.pop('max_tokens', None)
        if max_tokens:
            budget = int(max_tokens)
            if reasoning:
                budget = max(budget, self._REASONING_FLOOR)
            args['max_completion_tokens'] = budget
        temperature = kw.pop('temperature', None)
        # Reasoning models 400 on any temperature but the default. The
        # retry below would recover, but that is a wasted round trip on
        # every single letter.
        if temperature is not None and not reasoning:
            args['temperature'] = temperature
        for name in self._ANTHROPIC_ONLY:
            kw.pop(name, None)
        args.update(kw)

        for _ in range(4):
            try:
                resp = self._inner.chat.completions.create(**args)
                return _OpenAIReply(resp, model)
            except Exception as e:
                msg = str(e).lower()
                if 'temperature' in args and 'temperature' in msg:
                    args.pop('temperature', None)
                    continue
                if ('max_completion_tokens' in args
                        and ('max_completion_tokens' in msg
                             or 'max_tokens' in msg)):
                    args['max_tokens'] = args.pop('max_completion_tokens')
                    continue
                if 'max_tokens' in args and 'max_tokens' in msg:
                    args.pop('max_tokens', None)
                    continue
                raise
        return _OpenAIReply(
            self._inner.chat.completions.create(**args), model)


class _OpenAICheckClient:
    """Anthropic-shaped stand-in so `run_check` needs no vendor branch."""

    vendor = 'openai'

    def __init__(self, inner, default_model):
        self._inner = inner
        self.messages = _OpenAIMessages(inner, default_model)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def make_openai_check_client(timeout=180.0, api_key=None, **kwargs):
    """ChatGPT as the second reader. Missing key raises so the caller
    fails open and the letter still sends."""
    import openai
    key = (api_key or os.environ.get('OPENAI_API_KEY') or '').strip()
    if not key:
        raise RuntimeError('the letter double-check needs OPENAI_API_KEY')
    kw = {'api_key': key, 'timeout': timeout}
    kw.update(kwargs)
    inner = openai.OpenAI(**kw)
    return _OpenAICheckClient(inner, check_openai_model())


def make_anthropic_check_client(timeout=180.0, api_key=None, **kwargs):
    """Stock Anthropic for the letter checker. Never the xAI remap."""
    import anthropic
    key = (api_key or os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    if not key:
        raise RuntimeError(
            'ONESHOT_CLAUDE_CHECK needs ANTHROPIC_API_KEY')
    kw = {'timeout': timeout, 'api_key': key}
    kw.update(kwargs)
    return anthropic.Anthropic(**kw)


def make_check_client(timeout=180.0, api_key=None, **kwargs):
    """A checker from a different house than the writer.

    Grok writes; ChatGPT reads it back. A missing key or an off switch
    raises so the caller can fail open and still send the letter.
    """
    vendor = check_vendor()
    if vendor == 'off':
        raise RuntimeError('the letter double-check is switched off')
    if check_vendor_is_writer_vendor():
        print(f'[check-vendor] WARNING: {vendor} is grading its own letter')
    if vendor == 'openai':
        return make_openai_check_client(
            timeout=timeout, api_key=api_key, **kwargs)
    return make_anthropic_check_client(
        timeout=timeout, api_key=api_key, **kwargs)
