"""Digest 2.0 model client. Default stays Anthropic (byte-identical).

ONESHOT_XAI_ENABLED (default OFF): the 2.0 engine talks to Grok through
the Anthropic SDK pointed at xAI. The old 1.0 parser / scanner / judge
are NOT wired here — one brain to test, not twenty.

Read at call time. Rollback = unset. SUNSET: retire when 2.0+Grok is
the only path, or when Anthropic is restored and the founder picks a
winner — delete the flag and the losing branch.
"""

from __future__ import annotations

import os

DEFAULT_GROK_MODEL = 'grok-4.6'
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


# --- The referee (2026-08-25) ---------------------------------------
# The letter's checker must be a DIFFERENT brain from its writer (Grok
# grading Grok hid real kid rows, 2026-08-22). The referee is the
# check-call client only; the writer path above is untouched.
#
# Vendor pick, in order, skipping the writer's own vendor:
#   OPENAI_API_KEY      -> OpenAI chat completions via a thin
#                          Anthropic-shaped adapter (no new dependency)
#   ANTHROPIC_API_KEY   -> stock Anthropic (only when Grok writes)
#   XAI_API_KEY         -> Grok (only when Anthropic writes)
# REFEREE_VENDOR forces one ('openai'|'anthropic'|'grok'|'off'). A
# forced-but-unusable vendor returns none — never silently fall back
# to the writer's brain.

DEFAULT_OPENAI_REFEREE_MODEL = 'gpt-5.6-sol'
DEFAULT_ANTHROPIC_REFEREE_MODEL = 'claude-sonnet-4-6'
OPENAI_CHAT_COMPLETIONS_URL = 'https://api.openai.com/v1/chat/completions'


def openai_referee_model():
    raw = (os.environ.get('OPENAI_REFEREE_MODEL') or '').strip()
    return raw or DEFAULT_OPENAI_REFEREE_MODEL


def anthropic_referee_model():
    raw = (os.environ.get('ANTHROPIC_REFEREE_MODEL') or '').strip()
    return raw or DEFAULT_ANTHROPIC_REFEREE_MODEL


class _RefereeBlock:
    """Anthropic-shaped content block (type + text)."""
    type = 'text'

    def __init__(self, text):
        self.text = text


class _RefereeUsage:
    def __init__(self, input_tokens=0, output_tokens=0):
        self.input_tokens = int(input_tokens or 0)
        self.output_tokens = int(output_tokens or 0)


class _RefereeResponse:
    def __init__(self, text, model='', input_tokens=0, output_tokens=0,
                 stop_reason='end_turn'):
        self.content = [_RefereeBlock(text)]
        self.model = model
        self.usage = _RefereeUsage(input_tokens, output_tokens)
        self.stop_reason = stop_reason


class _OpenAIMessages:
    """messages.create with the Anthropic call shape, over OpenAI's
    chat completions HTTP API. Temperature is never sent (reasoning
    models reject it); max_tokens maps to max_completion_tokens with
    one retry for older models that still want max_tokens."""

    def __init__(self, api_key, timeout):
        self._api_key = api_key
        self._timeout = timeout

    def create(self, model=None, max_tokens=1024, messages=None, **kw):
        import requests
        payload = {
            'model': (model or openai_referee_model()),
            'messages': [
                {'role': (m.get('role') or 'user'),
                 'content': m.get('content') or ''}
                for m in (messages or [])
            ],
            'max_completion_tokens': int(max_tokens or 1024),
        }
        headers = {
            'Authorization': f'Bearer {self._api_key}',
            'Content-Type': 'application/json',
        }
        resp = requests.post(OPENAI_CHAT_COMPLETIONS_URL, json=payload,
                             headers=headers, timeout=self._timeout)
        if (resp.status_code == 400
                and 'max_completion_tokens' in (resp.text or '')):
            payload['max_tokens'] = payload.pop('max_completion_tokens')
            resp = requests.post(OPENAI_CHAT_COMPLETIONS_URL, json=payload,
                                 headers=headers, timeout=self._timeout)
        resp.raise_for_status()
        data = resp.json()
        choice = (data.get('choices') or [{}])[0]
        text = ((choice.get('message') or {}).get('content')) or ''
        usage = data.get('usage') or {}
        return _RefereeResponse(
            text,
            model=data.get('model') or payload['model'],
            input_tokens=usage.get('prompt_tokens') or 0,
            output_tokens=usage.get('completion_tokens') or 0,
            stop_reason=choice.get('finish_reason') or 'end_turn')


class OpenAIRefereeClient:
    """Anthropic-shaped client over OpenAI. Check calls only."""

    def __init__(self, api_key, timeout=120.0):
        self.messages = _OpenAIMessages(api_key, timeout)


def _referee_model_for(vendor):
    if vendor == 'openai':
        return openai_referee_model()
    if vendor == 'anthropic':
        return anthropic_referee_model()
    return grok_model_name()


def referee_vendor():
    """(vendor, model) for the second brain, or (None, None).

    Never the writer's own vendor. Read at call time."""
    writer = 'grok' if oneshot_xai_enabled() else 'anthropic'

    def _usable(v):
        if v == 'openai':
            return bool((os.environ.get('OPENAI_API_KEY') or '').strip())
        if v == 'anthropic':
            return (writer != 'anthropic'
                    and bool((os.environ.get('ANTHROPIC_API_KEY')
                              or '').strip()))
        if v == 'grok':
            return (writer != 'grok'
                    and bool((os.environ.get('XAI_API_KEY') or '').strip()))
        return False

    forced = (os.environ.get('REFEREE_VENDOR') or '').strip().lower()
    if forced == 'off':
        return (None, None)
    if forced:
        if _usable(forced):
            return (forced, _referee_model_for(forced))
        return (None, None)
    for v in ('openai', 'anthropic', 'grok'):
        if _usable(v):
            return (v, _referee_model_for(v))
    return (None, None)


def make_referee_client(timeout=120.0, max_retries=None):
    """(client, model) for the check call, or (None, None) when no
    second-vendor key exists. The client is Anthropic-shaped either way.

    max_retries is honored on Anthropic/Grok SDK clients (first-two
    look-and-fix wants 0). OpenAI has no SDK retry loop."""
    vendor, model = referee_vendor()
    if not vendor:
        return (None, None)
    if vendor == 'openai':
        key = (os.environ.get('OPENAI_API_KEY') or '').strip()
        return (OpenAIRefereeClient(key, timeout=timeout), model)
    import anthropic
    kw = {'timeout': timeout}
    if max_retries is not None:
        kw['max_retries'] = max_retries
    if vendor == 'anthropic':
        key = (os.environ.get('ANTHROPIC_API_KEY') or '').strip()
        return (anthropic.Anthropic(api_key=key, **kw), model)
    key = (os.environ.get('XAI_API_KEY') or '').strip()
    inner = anthropic.Anthropic(
        api_key=key, base_url=anthropic_base_url(), **kw)
    return (_RemapClient(inner), model)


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
