"""OCR for inbound-SMS photo attachments (SMS inbound Phase 1).

A parent texts our number a photo of a flyer / permission slip / camp
schedule. This module turns that image's BYTES into plain text via Claude's
image content block, which the SMS orchestrator then feeds through the normal
extraction pipeline (as the body of a synthetic email).

Call pattern + error idiom mirror calendar_pdf_parser.extract_events (the
model comes from config.yaml; usage is logged via claude_usage; any failure
returns None rather than raising so the webhook stays fail-open — a missed OCR
becomes a "want me to add this?" confirm ask, never a 500 that makes Twilio
retry). Nothing is written to disk; the bytes live in memory only for the call.
"""

import base64
import io
import time
from dataclasses import dataclass, field

import llm_client


# ---------------------------------------------------------------------------
# Typed outcomes (AI-cost plan, Step B, 2026-09-15)
# ---------------------------------------------------------------------------
# Before this, `ocr_image` answered None for four different things — the
# image had no text, the model's reply was cut off, the provider timed out,
# and the provider rejected the request — and every caller stored that None
# as "read it, nothing there". A provider outage read as a week of blank
# flyers, and a checkpointed build marked a failed read `empty` so it was
# never retried. The outcome below tells them apart; `ocr_image` stays as
# the adapter that collapses it back to text-or-None for existing callers.
STATUS_TEXT = 'text'            # complete transcription
STATUS_NO_TEXT = 'no_text'      # the model looked and found no legible text
STATUS_UNCERTAIN = 'uncertain'  # reply cut off (max_tokens) or came back blank
STATUS_FAILED = 'failed'        # the read did not happen (provider / transport)
STATUS_SKIPPED = 'skipped'      # we chose not to read (vision off, bad type)

# Application-owned retry policy for image reads: one attempt plus at most
# two retries for TRANSIENT failures (timeout, connection, 429, 5xx). The
# SDK's own retries are turned off on this client in the same change so the
# two layers cannot stack (SDK 2 x app 3 = 9 paid attempts for one flyer).
MAX_ATTEMPTS = 3
_BACKOFF_SECONDS = (1.0, 3.0)

# Error classes, matched by exception NAME and status code rather than by
# importing anthropic types, so the OpenAI-shaped checker client and any
# future vendor classify through the same predicate (same idiom as
# llm_client.is_timeout_error).
ERR_TRANSIENT = 'transient'   # retry now, within budget
ERR_AUTH = 'auth'             # never retry now; the whole vendor is dark
ERR_INVALID = 'invalid'       # never retry, ever: the request itself is bad
ERR_OTHER = 'other'           # unknown; leave for later deliberate recovery


@dataclass(frozen=True)
class OcrOutcome:
    """What one image read actually produced.

    `retryable` is only meaningful when status == 'failed': True means a
    later deliberate recovery may try again (transient exhausted, auth
    outage, unknown error); False means the request can never succeed as
    sent (provider rejected the image, unsupported type) and a build should
    stop asking.
    """
    status: str
    text: str = ''
    reason: str = ''
    retryable: bool = False
    attempts: int = 0
    stop_reason: str = ''
    error_class: str = ''
    error_type: str = ''
    duration_ms: int = 0
    max_tokens: int = 0
    log: tuple = field(default_factory=tuple)
    # AI-cost plan Step E: what reasoning effort was actually asked for
    # ('' = provider default, nothing was asked), what the provider
    # reported back about the call, and how much it visibly thought before
    # answering. See llm_client.reasoning_kwargs / usage_summary /
    # thinking_chars for what populates these.
    reasoning_effort: str = ''
    usage: dict = field(default_factory=dict)
    thinking_chars: int = 0

    @property
    def complete(self) -> bool:
        """A typed completion the build can stop retrying on."""
        return self.status in (STATUS_TEXT, STATUS_NO_TEXT)

    @property
    def terminal(self) -> bool:
        """Nothing more will come of asking again in this build."""
        return (self.complete or self.status == STATUS_SKIPPED
                or (self.status == STATUS_FAILED and not self.retryable))

    @property
    def text_or_none(self):
        """The legacy `ocr_image` contract: text when we have any, else None.

        An `uncertain` (cut-off) reply still hands back what was read — a
        half-transcribed flyer beats an invisible one for a parent asking
        "what's on it" — while the typed status keeps it out of any
        cross-day reuse.
        """
        t = (self.text or '').strip()
        return t or None


def classify_error(exc) -> str:
    """Bucket a provider/transport exception for the retry policy."""
    if exc is None:
        return ERR_OTHER
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    status = getattr(exc, 'status_code', None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status in (401, 403) or 'authentication' in name or 'permissiondenied' in name:
        return ERR_AUTH
    if (status in (400, 404, 413, 415, 422) or 'badrequest' in name
            or 'unprocessable' in name or 'notfound' in name
            or 'invalid_image' in msg):
        return ERR_INVALID
    if llm_client.is_timeout_error(exc):
        return ERR_TRANSIENT
    if (status in (408, 409, 425, 429, 502, 503, 504, 529)
            or (status is not None and 500 <= status < 600)
            or 'ratelimit' in name or 'connection' in name
            or 'internalserver' in name or 'overloaded' in msg):
        return ERR_TRANSIENT
    return ERR_OTHER


def _sleep(seconds: float) -> None:
    """Backoff seam; tests replace it so nothing really sleeps."""
    time.sleep(seconds)

# Phone photos are often 4–8MB. The model does not need that, and
# base64-ing the original on a 2GB box is how /upload ran out of RAM.
_OCR_MAX_EDGE = 1600
_OCR_JPEG_QUALITY = 80


# Content types we can hand to the Claude image block. Kept in sync with the
# webhook's download allowlist — anything else never reaches OCR.
SUPPORTED_IMAGE_TYPES = ('image/jpeg', 'image/png', 'image/gif', 'image/webp')
# xAI Responses image understanding accepts JPEG and PNG. GIF/WEBP stay on
# the existing Messages route; flattening or resampling could discard frames.
NATIVE_RESPONSE_IMAGE_TYPES = ('image/jpeg', 'image/png')

# Bound the OCR output. A flyer is a paragraph or two; this cap keeps a
# pathological image (dense newspaper page) from blowing the downstream
# parser's token budget.
MAX_OCR_TOKENS = 1500

# Escalation cap for a re-read after a `max_tokens` cutoff. A flyer's own
# text never needs more than this; the usual reason 1500 cuts it off is that
# Grok's thinking tokens are spent out of the same `max_tokens` budget, not
# that the flyer itself is that long.
MAX_OCR_TOKENS_RETRY = 6000


def _native_image_transport(effort, model, content_type):
    """Use xAI Responses only for documented image formats."""
    return (content_type in NATIVE_RESPONSE_IMAGE_TYPES
            and llm_client.image_responses_transport(effort, model))

_OCR_PROMPT = (
    "This is a photo a parent texted in. Transcribe ALL the readable text you "
    "see, verbatim, preserving dates, times, names, and any 'RSVP by' / 'due' "
    "lines exactly as written. Preserve the image's logical sections: for a "
    "table, schedule, menu, or multi-column layout, keep each heading with "
    "the cells or lines it owns in that column or section. Read one complete "
    "logical section, including its heading, before moving to the next; do not "
    "flatten across columns in simple top-to-bottom order. Within each section, "
    "output one line per visual line in reading order (downstream code "
    "associates each to-do with the day word on its own line). Do not "
    "summarize, interpret, or add anything that is not printed in the image. "
    "Do not invent a date. If the image has no legible text, reply with the "
    "single word NONE.")


def _shrink_for_ocr(image_bytes: bytes, content_type: str):
    """Downscale a phone photo so OCR does not copy 8MB into RAM twice.

    Failure is identity: a tiny test JPEG, a truncated file, or a missing
    Pillow still OCRs the original bytes.
    """
    if not image_bytes or len(image_bytes) < 32_000:
        return image_bytes, content_type
    try:
        from PIL import Image
    except Exception:
        return image_bytes, content_type
    try:
        im = Image.open(io.BytesIO(image_bytes))
        im.load()
        w, h = im.size
        # The provider can read this image at its source fidelity. Re-encoding
        # an already in-bounds JPEG adds loss without reducing its dimensions.
        if max(w, h) <= _OCR_MAX_EDGE:
            return image_bytes, content_type
        if im.mode not in ('RGB', 'L'):
            im = im.convert('RGB')
        elif im.mode == 'L':
            im = im.convert('RGB')
        im.thumbnail((_OCR_MAX_EDGE, _OCR_MAX_EDGE))
        out = io.BytesIO()
        im.save(out, format='JPEG', quality=_OCR_JPEG_QUALITY, optimize=True)
        small = out.getvalue()
        if small and len(small) < len(image_bytes):
            return small, 'image/jpeg'
    except Exception:  # noqa: BLE001
        return image_bytes, content_type
    return image_bytes, content_type


def _model():
    """Resolve the digest model from config the same way the rest of the
    pipeline does; fall back to the pinned default if config is unreadable."""
    try:
        from main import load_config
        return (load_config().get('claude', {}).get('model')
                or 'claude-sonnet-4-6')
    except Exception:
        return 'claude-sonnet-4-6'


def _make_ocr_client(effort=None, model=None):
    """The image-read client owns its retries, so the SDK's are OFF here.

    `make_client` forwards kwargs to anthropic.Anthropic, whose default
    `max_retries` is 2. Left on, a transient failure would be retried by the
    SDK and then again by the loop below — the stacked-retry class the cost
    plan names. This is the ONLY client with SDK retries disabled; the
    writer, scanner, parser and checker keep theirs.
    """
    return llm_client.make_image_client(
        effort, model or _model(), timeout=120.0, max_retries=0)


_REASONING_REJECT_MARKERS = (
    'reasoning', 'thinking', 'unknown parameter', 'unrecognized parameter',
    'unexpected parameter')


def _looks_like_reasoning_rejection(err_text: str) -> bool:
    low = (err_text or '').lower()
    return any(marker in low for marker in _REASONING_REJECT_MARKERS)


def ocr_image_outcome(image_bytes: bytes, content_type: str,
                      client=None, attempts_used: int = 0,
                      caller: str = 'sms_ocr',
                      reasoning_effort=None, on_attempt=None,
                      max_tokens=None) -> OcrOutcome:
    """Read an image and say exactly what happened.

    `attempts_used` is how many attempts an earlier run of the SAME
    extraction job already spent (a checkpointed build that restarted). The
    budget is MAX_ATTEMPTS per job, not per process, so a restart cannot
    quietly buy three more paid tries. When the budget is already spent the
    call returns `failed` without touching the provider; the caller decides
    whether a later deliberate recovery is due.

    `max_tokens` is the STARTING cap for this call (`None` -> `MAX_OCR_TOKENS`).
    A caller resuming a saved `partial` (cut off, then the escalation attempt
    itself was interrupted) passes `MAX_OCR_TOKENS_RETRY` so the resumed read
    does not waste an attempt re-truncating at the small cap. Within the
    loop, a `max_tokens` stop is escalated once to `MAX_OCR_TOKENS_RETRY` (if
    budget remains) before giving up on the transcription — a flyer's own
    text is never longer than that; the usual reason 1500 cuts it off is
    Grok's thinking tokens sharing the same budget.

    `on_attempt(attempt_number, event, error_class='')` is an optional hook
    called `'reserved'` right before each provider call and `'failed'` /
    `'truncated'` right after, so a checkpointed caller can persist the
    spent attempt BEFORE the process can be killed mid-flight or during
    backoff — otherwise a restart re-reads the checkpoint's post-loop
    `attempts` count and buys the whole budget again. A hook failure is
    printed and ignored; it must never break a read.

    `reasoning_effort` is the AI-cost plan Step E experiment (Grok-only;
    see `llm_client.reasoning_kwargs`). `None` (the default) reads the LIVE
    flag (`llm_client.image_reasoning_effort()`) so every existing caller
    picks up a Render env change with no code change. The explicit string
    `'default'` means something different on purpose — it asks the
    provider for nothing at all, bypassing whatever the live flag says,
    which is how the bench compares "today" against a candidate even while
    the flag is set for a live experiment elsewhere. With the flag unset
    and no override, the outgoing request is byte-identical to before this
    parameter existed: no new keys are added.

    A provider that 400s specifically because it does not understand the
    reasoning control (an "unknown parameter" / "reasoning" / "thinking"
    complaint) gets that control stripped and the read continues at the
    provider's own default — a live flag flip must never be able to stop
    picture reading from working. This costs one attempt from the budget;
    it does not buy a fresh one.

    Never raises. `client` is an injectable seam for tests.
    """
    if not image_bytes:
        return OcrOutcome(STATUS_SKIPPED, reason='empty_bytes')
    ctype = (content_type or '').split(';')[0].strip().lower()
    if ctype not in SUPPORTED_IMAGE_TYPES:
        print(f"[sms-media] unsupported OCR content-type {ctype!r} — skipping")
        return OcrOutcome(STATUS_SKIPPED, reason='unsupported_type')

    image_bytes, ctype = _shrink_for_ocr(image_bytes, ctype)

    try:
        b64 = base64.b64encode(image_bytes).decode('ascii')
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-media] base64 encode failed: {type(e).__name__}")
        return OcrOutcome(STATUS_FAILED, reason='encode_failed',
                          retryable=False, error_type=type(e).__name__)

    attempts_used = max(0, int(attempts_used or 0))
    if attempts_used >= MAX_ATTEMPTS:
        print(f"[image-ocr] attempt budget already spent "
              f"({attempts_used}/{MAX_ATTEMPTS}); not calling the provider. "
              f"Left for deliberate recovery.")
        return OcrOutcome(STATUS_FAILED, reason='budget_spent',
                          retryable=True, attempts=attempts_used,
                          error_class=ERR_TRANSIENT)

    model = _model()
    effort = (llm_client.image_reasoning_effort() if reasoning_effort is None
             else reasoning_effort)
    native_responses = _native_image_transport(effort, model, ctype)
    # An injected legacy client is a test/recovery seam. Keep its exact
    # Anthropic-shaped contract; the production candidate is constructed
    # below when no client was supplied, or passed as the marked adapter.
    if client is not None and not getattr(client, 'native_image_responses', False):
        native_responses = False
    # Explicit Grok effort uses the documented native Responses transport.
    # Do not also send the retired Anthropic-compatibility body field.
    extra = {} if native_responses else llm_client.reasoning_kwargs(effort, model)
    # The label reported on the outcome and in the fallback log line — the
    # request literally carries no reasoning control when `extra` is
    # empty, so nothing was asked for regardless of what `effort` says.
    if (effort in ('low', 'medium', 'high') and not native_responses
            and ctype not in NATIVE_RESPONSE_IMAGE_TYPES):
        # Legacy support for this format is retained, but it cannot prove
        # that the native effort control was applied.
        effort_label = f'legacy_unverified:{effort}'
    else:
        effort_label = effort if (native_responses or extra) else ''
    has_reasoning_kwargs = bool(extra) or native_responses
    request = {
        'model': model,
        'max_tokens': max_tokens if max_tokens is not None else MAX_OCR_TOKENS,
        'messages': [{
            "role": "user",
            "content": [
                {"type": "image",
                 "source": {"type": "base64", "media_type": ctype,
                            "data": b64}},
                {"type": "text", "text": _OCR_PROMPT},
            ],
        }],
    }
    request.update(extra)

    def _fire(attempt_number, event, error_class=''):
        # A checkpoint write failing (or any other hook bug) must never
        # stop a read; it just means the reservation is not on disk.
        if on_attempt is None:
            return
        try:
            on_attempt(attempt_number, event, error_class=error_class)
        except Exception as hook_exc:                  # noqa: BLE001
            print(f"[image-ocr] on_attempt hook failed ({event}): "
                  f"{type(hook_exc).__name__}")

    log_lines = []
    attempt = attempts_used
    started = time.monotonic()
    response = None
    truncated_response = None
    response_max_tokens = 0
    last_exc = None
    last_class = ''
    while attempt < MAX_ATTEMPTS:
        attempt += 1
        attempt_started = time.monotonic()
        _fire(attempt, 'reserved')
        try:
            # VENDOR FAILOVER (2026-08-30). Was a direct anthropic.Anthropic()
            # — the picture-to-words path missed when the org went dark.
            # The request shape and constructed client must agree. GIF/WEBP
            # retain their legacy Messages client even when LOW was requested.
            client = client or _make_ocr_client(
                effort if native_responses else 'default', model)
            cap_used = request['max_tokens']
            response = client.messages.create(**request)
            response_max_tokens = cap_used
            last_exc = None
            stop_reason_now = str(getattr(response, 'stop_reason', '') or '')
            if (stop_reason_now == 'max_tokens' and attempt < MAX_ATTEMPTS
                    and cap_used < MAX_OCR_TOKENS_RETRY):
                try:
                    from claude_usage import log as _log_claude
                    _log_claude(response, caller=caller,
                                model=getattr(response, 'model', None) or model)
                except Exception:
                    pass
                truncated_response = response
                print(f"[image-ocr] reply cut off at {cap_used} tokens; "
                      f"re-reading once at {MAX_OCR_TOKENS_RETRY} tokens "
                      f"(attempt {attempt}/{MAX_ATTEMPTS})")
                request['max_tokens'] = MAX_OCR_TOKENS_RETRY
                _fire(attempt, 'truncated')
                continue
            break
        except Exception as e:                        # noqa: BLE001
            last_exc = e
            last_class = classify_error(e)
            err_text = str(e)
            attempt_ms = int((time.monotonic() - attempt_started) * 1000)
            _fire(attempt, 'failed', error_class=last_class)
            try:
                import claude_usage
                served = llm_client.resolve_model(model)
                claude_usage.log_failure(
                    e, caller=caller, model=served,
                    provider=claude_usage.infer_provider(served) or None,
                    duration_ms=attempt_ms, attempt=attempt,
                    source_kind='image')
            except Exception:
                pass
            if (last_class == ERR_INVALID
                    and has_reasoning_kwargs
                    and _looks_like_reasoning_rejection(err_text)):
                # The reasoning control itself, not the picture, is what
                # the provider rejected. A live flag flip must never be
                # able to stop picture reading from working, so this
                # strips the control and keeps going at whatever attempt
                # budget is left — it does not buy a fresh one. Once the
                # control is gone a later 400 is about the picture and
                # takes the normal terminal path below.
                line = (f"[image-ocr] provider rejected the reasoning "
                        f"control ({effort_label}): {err_text[:160]} — "
                        f"reading at provider default")
                print(line)
                log_lines.append(line)
                request.pop('extra_body', None)
                request.pop('thinking', None)
                if native_responses:
                    client = llm_client.make_image_client(
                        'default', model, timeout=120.0, max_retries=0)
                    native_responses = False
                has_reasoning_kwargs = False
                effort_label = f'rejected:{effort_label}'
                if attempt < MAX_ATTEMPTS:
                    continue
                break
            # The MESSAGE, not just the class. `AuthenticationError` alone
            # reads like a transient blip; "organization has been disabled"
            # is the sentence that would have named that outage on day one.
            line = (f"[image-ocr] attempt {attempt}/{MAX_ATTEMPTS} failed "
                    f"({last_class}): {type(e).__name__}: {err_text[:200]}")
            log_lines.append(line)
            if last_class != ERR_TRANSIENT or attempt >= MAX_ATTEMPTS:
                print(line + " — not retrying")
                break
            delay = _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)]
            print(line + f" — retrying in {delay:g}s")
            _sleep(delay)

    duration_ms = int((time.monotonic() - started) * 1000)

    if response is None and truncated_response is not None:
        # A partial read beats none: the escalation attempt itself either
        # ran out of budget or failed, so fall back to the cut-off reply
        # instead of reporting a total failure.
        response = truncated_response

    if response is None:
        # Permanent request problems (the provider rejected the image, e.g.
        # xAI's 512-pixel minimum on a signature logo) are not worth a
        # fourth try in any build; everything else is left visible for a
        # later deliberate recovery.
        retryable = last_class != ERR_INVALID
        return OcrOutcome(
            STATUS_FAILED,
            reason=('provider_rejected' if last_class == ERR_INVALID
                    else 'auth_error' if last_class == ERR_AUTH
                    else 'transient_exhausted' if last_class == ERR_TRANSIENT
                    else 'call_failed'),
            retryable=retryable, attempts=attempt,
            error_class=last_class,
            error_type=type(last_exc).__name__ if last_exc else '',
            duration_ms=duration_ms, log=tuple(log_lines),
            reasoning_effort=effort_label)

    if response is not truncated_response:
        # Already logged inside the loop when this same response object
        # triggered the escalation (the `response is None` fallback above).
        try:
            from claude_usage import log as _log_claude
            _log_claude(response, caller=caller,
                        model=getattr(response, 'model', None) or model)
        except Exception:
            pass

    # AI-cost plan Step E: read once here so every return below (text,
    # no_text, and each uncertain variant) carries the same evidence about
    # what the provider actually reported for this call.
    usage_dict = llm_client.usage_summary(response)
    think_chars = llm_client.thinking_chars(response)

    stop_reason = str(getattr(response, 'stop_reason', '') or '')
    try:
        # Grok (and Sonnet 5) may lead with a thinking block; the shared
        # helper skips it. One implementation, in llm_client (2026-08-30).
        text = llm_client.response_text(response).strip()
    except Exception as e:                            # noqa: BLE001
        return OcrOutcome(STATUS_UNCERTAIN, reason='unreadable_response',
                          attempts=attempt, stop_reason=stop_reason,
                          error_type=type(e).__name__,
                          duration_ms=duration_ms, log=tuple(log_lines),
                          reasoning_effort=effort_label, usage=usage_dict,
                          thinking_chars=think_chars,
                          max_tokens=response_max_tokens)

    if stop_reason == 'max_tokens':
        # The transcription was cut off: we have part of the flyer. Hand it
        # on (a partial read beats none) but never call it complete. If the
        # escalation itself already ran (response is truncated_response),
        # the cap could not be raised further this attempt.
        print(f"[image-ocr] reply cut off at {response_max_tokens} tokens; "
              f"keeping the partial text, marking it uncertain")
        return OcrOutcome(STATUS_UNCERTAIN, text=text, reason='truncated',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines),
                          reasoning_effort=effort_label, usage=usage_dict,
                          thinking_chars=think_chars,
                          max_tokens=response_max_tokens)
    failure_reason = getattr(response, 'failure_reason', '')
    if failure_reason:
        return OcrOutcome(STATUS_FAILED, reason='provider_incomplete',
                          retryable=False, attempts=attempt,
                          stop_reason=stop_reason, error_type=failure_reason,
                          duration_ms=duration_ms, log=tuple(log_lines),
                          reasoning_effort=effort_label, usage=usage_dict,
                          thinking_chars=think_chars,
                          max_tokens=response_max_tokens)
    if not text:
        return OcrOutcome(STATUS_UNCERTAIN, reason='blank_reply',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines),
                          reasoning_effort=effort_label, usage=usage_dict,
                          thinking_chars=think_chars,
                          max_tokens=response_max_tokens)
    if text.strip().upper() == 'NONE':
        return OcrOutcome(STATUS_NO_TEXT, reason='model_said_none',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines),
                          reasoning_effort=effort_label, usage=usage_dict,
                          thinking_chars=think_chars,
                          max_tokens=response_max_tokens)
    return OcrOutcome(STATUS_TEXT, text=text, attempts=attempt,
                      stop_reason=stop_reason, duration_ms=duration_ms,
                      log=tuple(log_lines), reasoning_effort=effort_label,
                      usage=usage_dict, thinking_chars=think_chars,
                      max_tokens=response_max_tokens)


def ocr_image(image_bytes: bytes, content_type: str,
              client=None, caller: str = 'sms_ocr') -> str:
    """Legacy adapter: the transcribed text, or None when there's nothing
    usable (empty bytes, unsupported type, the model says NONE, or any
    error). Never raises — SMS, invite cards, uploads and the calendar PDF
    reader all treat None as "OCR was thin" and take their own fallback.

    New code that needs to know WHY there is no text (a failed read that
    must stay retryable vs. a flyer with nothing on it) calls
    `ocr_image_outcome` instead.
    """
    return ocr_image_outcome(image_bytes, content_type,
                             client=client, caller=caller).text_or_none
