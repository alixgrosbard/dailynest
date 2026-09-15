"""Spend telemetry for every LLM call in the codebase (claude_calls table).

Historically this only ever saw Anthropic responses and only ever stored
the model name the CALLER passed. That broke the day a call could be
silently remapped to a different vendor: `llm_client._RemapClient` swaps
`claude-*` for Grok (`grok-4.6`) inside `messages.create` whenever
ONESHOT_XAI_ENABLED is on, and `llm_client._OpenAICheckClient` does the
same for the second-reader check on OpenAI. The row still said
"claude-sonnet-4-6" either way, so the /admin spend card priced Grok and
OpenAI traffic at Claude list prices and showed the wrong model. Failed
calls (timeouts, 5xx, rate limits) were never recorded at all, so their
real cost (or at least their latency) was invisible. Cache-read,
cache-write and reasoning tokens were dropped on the floor.

This module now records: the model that actually SERVED the request
(`response.model`) separately from the model the caller ASKED for, an
inferred provider, an outcome (`ok` / `ok_no_usage` / `timeout` /
`rate_limited` / `error`), call duration, cache/reasoning token counts,
and the provider's own billed cost in USD when it reports one (xAI's
`cost_in_usd_ticks` on some endpoints). See `llm_pricing.py` for how
those fields turn into a dollar estimate at read time.

KEEP CUSTOMER CONTENT OUT OF SPEND TELEMETRY. This module must never
store prompt text, response text, email subjects, or exception messages
(only the exception's CLASS NAME) — a Claude Code review here should be
enough to prove `claude_calls` cannot leak a family's mail.

Used by every LLM caller in the codebase (claude_parser, smart_scanner,
briefing_generator, blog_drafter, kid_discovery, calendar_pdf_parser,
digest_sender, oneshot_digest, judgment_layer, resend_grader, sim_september,
sms_inbound, sms_media, september_class_audit). Pulls token usage off
response.usage, persists to the DB. Never raises — telemetry must not
break a real model call.

Usage (unchanged, ~30 call sites already do exactly this):
    from claude_usage import log as log_claude_call
    response = client.messages.create(model=..., messages=...)
    log_claude_call(response, caller='parser_batch', model=model, user_id=user_id)

caller is a free-form short string used to slice spend on /admin
(e.g. 'parser_batch', 'parser_verify', 'scanner_classify',
'briefing', 'blog_drafter', 'hero_compose'). Keep it consistent
across calls so the rollup actually rolls up. See `llm_pricing.
classify_caller` for how caller strings bucket into a cost category.

New optional pieces, for callers that want them (nothing in the
codebase is wired to bind_job yet — that lands in a follow-up once
PR #426's job-identity plumbing merges into main.run_digest_for_user):

    from claude_usage import bind_job, begin_call
    with bind_job(job_id, attempt=1, source_kind='scheduled'):
        begin_call()
        response = client.messages.create(...)
        log(response, caller='...', model=...)  # job_id/attempt/source_kind
                                                  # come from bind_job
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Optional


# ---------------------------------------------------------------------------
# Provider inference
# ---------------------------------------------------------------------------

def infer_provider(model_name) -> str:
    """'xai' | 'openai' | 'anthropic' | '' from a model name string.

    Prefix-based, case-insensitive. Unknown/empty -> ''. Never guesses —
    an unrecognized prefix means we genuinely don't know who served the
    call, and callers (llm_pricing, the admin card) must treat '' as its
    own bucket, not silently default to Anthropic."""
    name = (model_name or '').strip().lower()
    if not name:
        return ''
    if name.startswith('grok-') or name == 'grok':
        return 'xai'
    if (name.startswith('gpt-') or name == 'gpt'
            or name.startswith('o1') or name.startswith('o3')
            or name.startswith('o4') or name.startswith('chatgpt')):
        return 'openai'
    if name.startswith('claude-') or name == 'claude':
        return 'anthropic'
    return ''


# ---------------------------------------------------------------------------
# Usage-object field extraction
# ---------------------------------------------------------------------------

def _get(obj, *names):
    """First non-None value for any of `names` on `obj`, checked in this
    order: (1) a direct attribute (works for Anthropic/OpenAI pydantic
    models AND plain objects like our own llm_client._Usage), (2)
    `obj.model_extra` as a dict (pydantic v2's home for fields the model
    doesn't declare, e.g. xAI's `cost_in_usd_ticks` riding the
    Anthropic-shaped Usage type), (3) `dict(obj)` or `obj.__dict__` for a
    plain dict/object that doesn't expose the field as an attribute."""
    if obj is None:
        return None
    for name in names:
        v = getattr(obj, name, None)
        if v is not None:
            return v
    extra = getattr(obj, 'model_extra', None)
    if isinstance(extra, dict):
        for name in names:
            v = extra.get(name)
            if v is not None:
                return v
    d = obj if isinstance(obj, dict) else None
    if d is None:
        try:
            d = dict(obj)
        except Exception:
            d = getattr(obj, '__dict__', None)
    if isinstance(d, dict):
        for name in names:
            v = d.get(name)
            if v is not None:
                return v
    return None


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def usage_fields(usage) -> dict:
    """Normalize any vendor's usage object into one shape:
    {input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
    reasoning_tokens, billed_usd}.

    Field spellings accepted:
      Anthropic:   input_tokens, output_tokens, cache_read_input_tokens,
                   cache_creation_input_tokens.
      OpenAI-shaped (our llm_client._Usage, or raw openai usage):
                   prompt_tokens/completion_tokens fallbacks;
                   prompt_tokens_details.cached_tokens /
                   input_tokens_details.cached_tokens -> cache_read;
                   input_tokens_details.cache_write_tokens -> cache_write;
                   completion_tokens_details.reasoning_tokens /
                   output_tokens_details.reasoning_tokens -> reasoning.
      xAI:         cached_tokens, reasoning_tokens, cost_in_usd_ticks
                   (-> billed_usd = ticks / 1e10), also cost_usd (float).

    billed_usd is None when no vendor reported a real cost — never 0
    (0 would read as "this call was free"). Token counts default to 0.
    """
    out = {
        'input_tokens': 0,
        'output_tokens': 0,
        'cache_read_tokens': 0,
        'cache_write_tokens': 0,
        'reasoning_tokens': 0,
        'billed_usd': None,
    }
    if usage is None:
        return out

    out['input_tokens'] = _int(_get(usage, 'input_tokens', 'prompt_tokens'))
    out['output_tokens'] = _int(_get(usage, 'output_tokens', 'completion_tokens'))

    cache_read = _get(usage, 'cache_read_input_tokens', 'cached_tokens')
    cache_write = _get(usage, 'cache_creation_input_tokens')

    details_in = _get(usage, 'prompt_tokens_details', 'input_tokens_details')
    if details_in is not None:
        if cache_read is None:
            cache_read = _get(details_in, 'cached_tokens')
        if cache_write is None:
            cache_write = _get(details_in, 'cache_write_tokens')

    out['cache_read_tokens'] = _int(cache_read)
    out['cache_write_tokens'] = _int(cache_write)

    reasoning = _get(usage, 'reasoning_tokens')
    details_out = _get(usage, 'completion_tokens_details', 'output_tokens_details')
    if details_out is not None:
        r2 = _get(details_out, 'reasoning_tokens')
        if r2 is not None:
            reasoning = r2
    out['reasoning_tokens'] = _int(reasoning)

    billed = None
    ticks = _get(usage, 'cost_in_usd_ticks')
    if ticks is not None:
        try:
            billed = float(ticks) / 1e10
        except (TypeError, ValueError):
            billed = None
    if billed is None:
        cost_usd = _get(usage, 'cost_usd')
        if cost_usd is not None:
            try:
                billed = float(cost_usd)
            except (TypeError, ValueError):
                billed = None
    out['billed_usd'] = billed
    return out


# ---------------------------------------------------------------------------
# Thread-local call context (job binding + timing)
# ---------------------------------------------------------------------------

_local = threading.local()


@contextmanager
def bind_job(job_id, attempt=None, source_kind=None):
    """Bind job_id/attempt/source_kind for every claude_usage.log()/
    log_failure() call made on this thread inside the with-block, so
    callers don't have to thread those three kwargs through every model
    call by hand.

    NOTHING IN THE CODEBASE CALLS THIS YET. A follow-up will wrap
    `main.run_digest_for_user` in it once PR #426 (the job-identity
    plumbing that gives us a real job_id at that call site) merges.
    Safe to leave unused in the meantime — current_job() just returns
    {} and log()/log_failure() fall back to their own job_id=None."""
    prev = getattr(_local, 'job', None)
    _local.job = {'job_id': job_id, 'attempt': attempt,
                  'source_kind': source_kind}
    try:
        yield
    finally:
        _local.job = prev


def current_job() -> dict:
    """The job context bound by the innermost active bind_job() on this
    thread, or {} outside any bind_job() block."""
    return dict(getattr(_local, 'job', None) or {})


def begin_call():
    """Mark 'a model call is starting' on this thread. Pairs with
    elapsed_ms_since_begin(); call this immediately before
    client.messages.create()."""
    _local.call_started = time.monotonic()


def elapsed_ms_since_begin() -> Optional[int]:
    """Milliseconds since the last begin_call() on this thread, or None
    if begin_call() was never called (or was already consumed).

    ONE-SHOT: reading this clears the timer, so a stale begin_call()
    from an earlier, unrelated request can never attach its elapsed
    time to a later call that never called begin_call() itself."""
    started = getattr(_local, 'call_started', None)
    if started is None:
        return None
    _local.call_started = None
    try:
        return int((time.monotonic() - started) * 1000)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------

def log(response, caller: str, model: str = '', user_id: Optional[str] = None,
        *, provider: Optional[str] = None, duration_ms: Optional[int] = None,
        started: Optional[float] = None, job_id=None, attempt=None,
        source_kind=None) -> None:
    """Record one model call's token usage + outcome. Fail-soft — this
    must never break a real model call.

    response: anthropic.types.Message-shaped (or any object with a
              .model and a .usage attribute in one of the shapes
              usage_fields() understands).
    caller:   short identifier for /admin slicing (see
              llm_pricing.classify_caller for how it buckets).
    model:    the model name the CALLER asked for. Stored as
              requested_model; the row's `model` column is whichever
              actually served the request (response.model), falling
              back to the requested name if the response doesn't say.
    user_id:  optional — set when the call was made on behalf of a
              specific user. Leave None for system-level callers.
    provider: explicit override; otherwise inferred from the served
              model, falling back to the requested model.
    duration_ms / started: explicit call duration, or a monotonic
              start time to compute it from. If neither is given, falls
              back to elapsed_ms_since_begin() (set by the caller's own
              begin_call(), one-shot).
    job_id / attempt / source_kind: explicit values, else pulled from
              current_job() (see bind_job — unused today).

    Never stores prompt/response text, email subjects, or exception
    messages — only the fields named above."""
    try:
        served = getattr(response, 'model', '') or ''
        requested_model = model or ''
        stored_model = served or requested_model

        if provider is None:
            provider = infer_provider(served) or infer_provider(requested_model)
        provider = provider or ''

        if duration_ms is None:
            if started is not None:
                try:
                    duration_ms = int((time.monotonic() - started) * 1000)
                except Exception:
                    duration_ms = None
            else:
                duration_ms = elapsed_ms_since_begin()

        job = current_job()
        if job_id is None:
            job_id = job.get('job_id')
        if attempt is None:
            attempt = job.get('attempt')
        if source_kind is None:
            source_kind = job.get('source_kind')

        usage = getattr(response, 'usage', None)
        if usage is None:
            fields = {
                'input_tokens': 0, 'output_tokens': 0,
                'cache_read_tokens': 0, 'cache_write_tokens': 0,
                'reasoning_tokens': 0, 'billed_usd': None,
            }
            outcome = 'ok_no_usage'
        else:
            fields = usage_fields(usage)
            outcome = 'ok'

        from database import Database
        db = Database()
        db.record_claude_call(
            caller=caller,
            model=stored_model,
            input_tokens=fields['input_tokens'],
            output_tokens=fields['output_tokens'],
            user_id=user_id,
            provider=provider,
            requested_model=requested_model,
            outcome=outcome,
            duration_ms=duration_ms,
            cache_read_tokens=fields['cache_read_tokens'],
            cache_write_tokens=fields['cache_write_tokens'],
            reasoning_tokens=fields['reasoning_tokens'],
            billed_usd=fields['billed_usd'],
            job_id=job_id,
            attempt=attempt,
            source_kind=source_kind,
            error_class=None,
        )
    except Exception as e:
        print(f"[claude_usage] log failed: {e}")


def log_failure(exc, caller: str, model: str = '', user_id: Optional[str] = None,
                 *, provider: Optional[str] = None,
                 duration_ms: Optional[int] = None,
                 started: Optional[float] = None, job_id=None, attempt=None,
                 source_kind=None) -> None:
    """Record a call that raised instead of returning a response.

    Before this, a timeout or 5xx was invisible to spend telemetry: no
    tokens came back, so nothing was recorded, and the /admin card read
    "clean" while a family's letter silently failed. This records the
    attempt with outcome 'timeout' / 'rate_limited' / 'error', zero
    tokens, and billed_usd=None (the charge for a failed call is
    UNKNOWN, not zero — some vendors bill partial/failed generations).

    error_class is `type(exc).__name__` ONLY — never str(exc), which can
    carry request content in some SDK error messages."""
    try:
        is_timeout = False
        try:
            from llm_client import is_timeout_error
            is_timeout = bool(is_timeout_error(exc))
        except Exception:
            name = type(exc).__name__.lower()
            is_timeout = 'timeout' in name or 'timed out' in str(exc).lower()

        if is_timeout:
            outcome = 'timeout'
        else:
            name_lower = type(exc).__name__.lower()
            status_code = getattr(exc, 'status_code', None)
            if 'ratelimit' in name_lower or status_code == 429:
                outcome = 'rate_limited'
            else:
                outcome = 'error'

        error_class = type(exc).__name__

        if provider is None:
            provider = infer_provider(model)
            if not provider:
                try:
                    import llm_client
                    if (llm_client.oneshot_xai_enabled()
                            and (model or '').strip().lower().startswith('claude-')):
                        provider = 'xai'
                except Exception:
                    pass
        provider = provider or ''

        if duration_ms is None:
            if started is not None:
                try:
                    duration_ms = int((time.monotonic() - started) * 1000)
                except Exception:
                    duration_ms = None
            else:
                duration_ms = elapsed_ms_since_begin()

        job = current_job()
        if job_id is None:
            job_id = job.get('job_id')
        if attempt is None:
            attempt = job.get('attempt')
        if source_kind is None:
            source_kind = job.get('source_kind')

        from database import Database
        db = Database()
        db.record_claude_call(
            caller=caller,
            model=model or '',
            input_tokens=0,
            output_tokens=0,
            user_id=user_id,
            provider=provider,
            requested_model=model or '',
            outcome=outcome,
            duration_ms=duration_ms,
            cache_read_tokens=0,
            cache_write_tokens=0,
            reasoning_tokens=0,
            billed_usd=None,
            job_id=job_id,
            attempt=attempt,
            source_kind=source_kind,
            error_class=error_class,
        )
    except Exception as e:
        print(f"[claude_usage] log_failure failed: {e}")


def timed_create(client, caller: str, *, user_id: Optional[str] = None,
                  source_kind=None, **create_kwargs):
    """Convenience wrapper: begin_call() -> client.messages.create(...) ->
    log() on success / log_failure() on exception (then re-raise).

    Not adopted anywhere in the codebase yet except this module's own
    tests — every existing call site still calls .messages.create()
    directly and logs separately. A future cleanup pass can migrate call
    sites onto this one at a time."""
    begin_call()
    try:
        response = client.messages.create(**create_kwargs)
    except Exception as e:
        log_failure(e, caller, model=create_kwargs.get('model', ''),
                    user_id=user_id, source_kind=source_kind)
        raise
    log(response, caller, model=create_kwargs.get('model', ''),
        user_id=user_id, source_kind=source_kind)
    return response
