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
    log: tuple = field(default_factory=tuple)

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

# Bound the OCR output. A flyer is a paragraph or two; this cap keeps a
# pathological image (dense newspaper page) from blowing the downstream
# parser's token budget.
MAX_OCR_TOKENS = 1500

_OCR_PROMPT = (
    "This is a photo a parent texted in. Transcribe ALL the readable text you "
    "see, verbatim, preserving dates, times, names, and any 'RSVP by' / 'due' "
    "lines exactly as written. Keep the image's LINE STRUCTURE: output one "
    "line of text per visual line, in reading order (downstream code "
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
        if im.mode not in ('RGB', 'L'):
            im = im.convert('RGB')
        elif im.mode == 'L':
            im = im.convert('RGB')
        w, h = im.size
        if max(w, h) > _OCR_MAX_EDGE:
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


def _make_ocr_client():
    """The image-read client owns its retries, so the SDK's are OFF here.

    `make_client` forwards kwargs to anthropic.Anthropic, whose default
    `max_retries` is 2. Left on, a transient failure would be retried by the
    SDK and then again by the loop below — the stacked-retry class the cost
    plan names. This is the ONLY client with SDK retries disabled; the
    writer, scanner, parser and checker keep theirs.
    """
    return llm_client.make_client(timeout=120.0, max_retries=0)


def ocr_image_outcome(image_bytes: bytes, content_type: str,
                      client=None, attempts_used: int = 0,
                      caller: str = 'sms_ocr') -> OcrOutcome:
    """Read an image and say exactly what happened.

    `attempts_used` is how many attempts an earlier run of the SAME
    extraction job already spent (a checkpointed build that restarted). The
    budget is MAX_ATTEMPTS per job, not per process, so a restart cannot
    quietly buy three more paid tries. When the budget is already spent the
    call returns `failed` without touching the provider; the caller decides
    whether a later deliberate recovery is due.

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
    request = {
        'model': model,
        'max_tokens': MAX_OCR_TOKENS,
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

    log_lines = []
    attempt = attempts_used
    started = time.monotonic()
    response = None
    last_exc = None
    last_class = ''
    while attempt < MAX_ATTEMPTS:
        attempt += 1
        try:
            # VENDOR FAILOVER (2026-08-30). Was a direct anthropic.Anthropic()
            # — the picture-to-words path missed when the org went dark.
            client = client or _make_ocr_client()
            response = client.messages.create(**request)
            last_exc = None
            break
        except Exception as e:                        # noqa: BLE001
            last_exc = e
            last_class = classify_error(e)
            # The MESSAGE, not just the class. `AuthenticationError` alone
            # reads like a transient blip; "organization has been disabled"
            # is the sentence that would have named that outage on day one.
            line = (f"[image-ocr] attempt {attempt}/{MAX_ATTEMPTS} failed "
                    f"({last_class}): {type(e).__name__}: {str(e)[:200]}")
            log_lines.append(line)
            if last_class != ERR_TRANSIENT or attempt >= MAX_ATTEMPTS:
                print(line + " — not retrying")
                break
            delay = _BACKOFF_SECONDS[min(attempt - 1, len(_BACKOFF_SECONDS) - 1)]
            print(line + f" — retrying in {delay:g}s")
            _sleep(delay)

    duration_ms = int((time.monotonic() - started) * 1000)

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
            duration_ms=duration_ms, log=tuple(log_lines))

    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller=caller, model=model)
    except Exception:
        pass

    stop_reason = str(getattr(response, 'stop_reason', '') or '')
    try:
        # Grok (and Sonnet 5) may lead with a thinking block; the shared
        # helper skips it. One implementation, in llm_client (2026-08-30).
        text = llm_client.response_text(response).strip()
    except Exception as e:                            # noqa: BLE001
        return OcrOutcome(STATUS_UNCERTAIN, reason='unreadable_response',
                          attempts=attempt, stop_reason=stop_reason,
                          error_type=type(e).__name__,
                          duration_ms=duration_ms, log=tuple(log_lines))

    if stop_reason == 'max_tokens':
        # The transcription was cut off: we have part of the flyer. Hand it
        # on (a partial read beats none) but never call it complete.
        print(f"[image-ocr] reply cut off at {MAX_OCR_TOKENS} tokens; "
              f"keeping the partial text, marking it uncertain")
        return OcrOutcome(STATUS_UNCERTAIN, text=text, reason='truncated',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines))
    if not text:
        return OcrOutcome(STATUS_UNCERTAIN, reason='blank_reply',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines))
    if text.strip().upper() == 'NONE':
        return OcrOutcome(STATUS_NO_TEXT, reason='model_said_none',
                          attempts=attempt, stop_reason=stop_reason,
                          duration_ms=duration_ms, log=tuple(log_lines))
    return OcrOutcome(STATUS_TEXT, text=text, attempts=attempt,
                      stop_reason=stop_reason, duration_ms=duration_ms,
                      log=tuple(log_lines))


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
