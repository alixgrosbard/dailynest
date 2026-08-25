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


def make_check_client(timeout=180.0, api_key=None, **kwargs):
    """Stock Anthropic for the letter checker. Never the xAI remap.

    Grok writes. Claude checks. Grok must not grade Grok. A missing
    ANTHROPIC_API_KEY raises so the caller can fail open and still send.
    """
    import anthropic
    key = (api_key or os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    if not key:
        raise RuntimeError(
            'ONESHOT_CLAUDE_CHECK needs ANTHROPIC_API_KEY')
    kw = {'timeout': timeout, 'api_key': key}
    kw.update(kwargs)
    return anthropic.Anthropic(**kw)
